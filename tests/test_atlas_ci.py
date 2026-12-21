"""解析対象の CI に置く雛形と、その部品（#114・#115）の単体テスト。

PR に貼るコメントが同じ差分と台帳から同じになること、PR のコメントの /atlas-review 行が書いた人の名前で記録され、
ボット・権限の無い人・コードブロックの中の行は読まず、やり直しても重ならないこと、確認・否認の率が数えられること、
雛形が名前を埋めて出せて、雛形の中のコマンドがすべていまのコマンドの形に合うことを確かめる。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_ci  # noqa: E402
import atlas_review  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_review import DIFF, UNIT, ReviewCase  # noqa: E402
from test_atlas_run import ROOT, run, sh  # noqa: E402
from test_atlas_unit import NET_C  # noqa: E402

TEMPLATES = ROOT / "ci-templates" / "github"
NET_CHANGED = NET_C.replace("return fd > 0;", "return fd >= 0;") + "\n"


def comment(cid: int, login: str, body: str, at: str = "2026-12-20T01:00:00Z", **extra) -> dict:
    user = {"login": login, "type": extra.pop("type", "User")}
    return {"id": cid, "user": user, "body": body, "created_at": at, "author_association": "MEMBER", **extra}


class ParseTest(unittest.TestCase):
    def test_lines_become_statements_of_the_person_who_wrote_them(self):
        comments = [
            comment(2, "bob", f"/atlas-review {UNIT} disputed fix 戻り値が違う", at="2026-12-20T02:00:00Z"),
            comment(
                1, "alice", f"見ました\n/atlas-review {UNIT} confirmed\n/atlas-review UNIT-x not_applicable dead_code"
            ),
            comment(3, "github-actions[bot]", f"/atlas-review {UNIT} confirmed", type="Bot"),
            comment(4, "mallory", f"/atlas-review {UNIT} confirmed", author_association="NONE"),
            comment(5, "carol", f"```\n/atlas-review {UNIT} confirmed\n```\n/atlas-review {UNIT} disputed"),
        ]
        found, problems, ignored = atlas_ci.parse_comments(comments, 7)
        self.assertEqual(
            [(f["reviewer"], f["unit"], f["status"]) for f in found],
            [
                ("github:alice", UNIT, "confirmed"),
                ("github:alice", "UNIT-x", "not_applicable"),
                ("github:bob", UNIT, "disputed"),
            ],
        )
        self.assertEqual(found[2]["action"], "fix")
        self.assertEqual(found[2]["notes"], "戻り値が違う")
        self.assertEqual(found[1]["justification"], "dead_code")
        self.assertEqual({f["via"] for f in found}, {"pr:#7"})
        self.assertEqual(ignored, {"bot": 1, "untrusted": 1})
        self.assertEqual(len(problems), 1)
        self.assertIn("carol", problems[0])
        found, _, ignored = atlas_ci.parse_comments(comments, 7, None)
        self.assertIn("github:mallory", {f["reviewer"] for f in found})

    def test_lines_written_before_the_merged_head_are_refused(self):
        """コメントの後に積まれたコミットは、書いた人が見ていないので確認済みにしない（#174）。"""
        old, head = "a" * 40, "b" * 40
        mark = f"{atlas_ci.COMMENT_MARKER}\n...\n<!-- codebase-atlas:head {head} since 2026-12-20T03:00:00Z -->\n"
        line = f"/atlas-review {UNIT} confirmed"
        comments = [
            comment(1, "github-actions[bot]", mark, type="Bot"),
            comment(2, "mallory", mark.replace("03:00", "00:00"), author_association="NONE"),  # 人の書いた印は読まない
            comment(3, "early", line, at="2026-12-20T02:00:00Z"),
            comment(4, "late", line, at="2026-12-20T04:00:00Z"),
        ]
        reviews = [
            {**comment(9, who, line), "created_at": None, "submitted_at": at, "commit_id": sha, "state": state}
            for who, at, sha, state in (
                ("saw-old", "2026-12-20T04:00:00Z", old, "APPROVED"),
                ("saw-head", "2026-12-20T04:30:00Z", head, "COMMENTED"),
                ("gone", "2026-12-20T04:30:00Z", head, "DISMISSED"),
            )
        ]
        found, problems, _ = atlas_ci.parse_comments(comments + reviews, 7, head=head, merged_at="2026-12-21T00:00:00Z")
        self.assertEqual([f["reviewer"] for f in found], ["github:late", "github:saw-head"])
        self.assertEqual(found[1]["at"], "2026-12-20T04:30:00Z")
        self.assertEqual(len(problems), 2)
        # 印が無い（雛形が古い）ときは確かめられないので記録しない。マージの後のコメントは受け付ける
        after = comment(5, "after", line, at="2026-12-21T01:00:00Z")
        found, problems, _ = atlas_ci.parse_comments(
            [comments[3], after], 7, head=head, merged_at="2026-12-21T00:00:00Z"
        )
        self.assertEqual([f["reviewer"] for f in found], ["github:after"])
        self.assertEqual(len(problems), 1)
        # 同じ人が後で確認し直していれば、古い行は不合格にしない
        redo = comment(6, "early", line, at="2026-12-20T05:00:00Z")
        found, problems, _ = atlas_ci.parse_comments([comments[0], comments[2], redo], 7, head=head)
        self.assertEqual(([f["at"] for f in found], problems), (["2026-12-20T05:00:00Z"], []))

    def test_comment_json_may_be_paginated(self):
        pages = json.dumps([comment(1, "a", "x")]) + "\n" + json.dumps([comment(2, "b", "y")])
        self.assertEqual([c["id"] for c in atlas_ci.load_comments(pages)], [1, 2])
        self.assertEqual(atlas_ci.load_comments(""), [])
        with self.assertRaises(ValueError):
            atlas_ci.load_comments("[1, 2]")

    def test_stats_count_human_statements_by_where(self):
        statements = [
            {"reviewer": "github:a", "status": "confirmed", "via": {"kind": "pr", "ref": "#1"}},
            {"reviewer": "github:a", "status": "disputed", "via": {"kind": "pr", "ref": "#2"}},
            {"reviewer": "github:b", "status": "confirmed"},
            {"reviewer": "generator:audit", "status": "stale"},
        ]
        stats = atlas_ci.review_stats(statements)
        self.assertEqual(sorted(stats), ["direct", "pr"])
        self.assertEqual((stats["pr"]["total"], stats["pr"]["disputed_rate"]), (2, 0.5))
        self.assertIn("50.0%", atlas_ci.render_stats(stats))


class CommentFlowTest(ReviewCase):
    def comments_file(self, comments: list[dict]) -> str:
        path = self.tmp / "comments.json"
        path.write_text(json.dumps(comments, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def test_map_comment_is_deterministic(self):
        diff = self.tmp / "change.diff"
        diff.write_text(DIFF, encoding="utf-8")
        rc, first, err = self.rv("map", "--diff", str(diff), "--comment")
        self.assertEqual(rc, 0, err)
        self.assertTrue(first.startswith(atlas_ci.COMMENT_MARKER))
        self.assertIn(f"- [ ] {UNIT}", first)
        self.assertIn("/atlas-review <単位> confirmed", first)
        self.assertEqual(self.rv("map", "--diff", str(diff), "--comment")[1], first)

    def test_comments_are_recorded_once_with_the_reviewers_name(self):
        good = comment(1, "alice", f"/atlas-review {UNIT} confirmed 根拠を読んだ")
        bad = comment(2, "bob", "/atlas-review UNIT-nothing confirmed", at="2026-12-20T02:00:00Z")
        path = self.comments_file([good, bad])
        rc, out, _ = self.rv("from-comments", "--file", path, "--pr", "7", "--dry-run")
        self.assertEqual(rc, 1)
        self.assertIn("would record", out)
        self.assertEqual(self.ledger(), [])
        rc, out, err = self.rv("from-comments", "--file", path, "--pr", "7")
        self.assertEqual(rc, 1)  # 記録できない行があることを知らせる（記録できる分は書く）
        self.assertIn("UNIT-nothing", err)
        [s] = self.ledger()
        self.assertEqual(
            (s["reviewer"], s["status"], s["via"]), ("github:alice", "confirmed", {"kind": "pr", "ref": "#7"})
        )
        self.assertEqual(s["reviewed_at"], "2026-12-20T01:00:00Z")
        self.assertEqual(self.states()["units"][UNIT], "confirmed")
        rc, out, _ = self.rv("from-comments", "--file", self.comments_file([good]), "--pr", "7")
        self.assertEqual(rc, 0, out)
        self.assertIn("記録済み 1", out)
        self.assertEqual(len(self.ledger()), 1)
        rc, out, _ = self.rv("stats", "--json")
        self.assertEqual(json.loads(out)["pr"]["confirmed"], 1)

    def test_bots_cannot_record(self):
        bot = comment(1, "renovate[bot]", f"/atlas-review {UNIT} confirmed")
        rc, out, _ = self.rv("from-comments", "--file", self.comments_file([bot]), "--pr", "3")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.ledger(), [])

    def test_templates_are_filled_and_copied_with_the_tool(self):
        rc, out, err = run("ci-template", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.split(), ["atlas-audit", "atlas-pr-review"])
        cfg = atlas_run.load_config(self.repo)
        for name in ("atlas-audit", "atlas-pr-review"):
            rc, text, err = run("ci-template", name, "--repo", str(self.repo))
            self.assertEqual(rc, 0, err)
            self.assertNotIn("__ATLAS_", text)
            self.assertIn(f"ATLAS_MAINLINE: {atlas_run.mainline(cfg)}", text)
            copied = self.repo / atlas_run.TOOL_DIR / "ci-templates" / "github" / f"{name}.yml"
            self.assertEqual(copied.read_text("utf-8"), (TEMPLATES / f"{name}.yml").read_text("utf-8"))
        self.assertEqual(run("ci-template", "nothing", "--repo", str(self.repo))[0], 2)


def steps(name: str) -> dict[str, list[tuple[str, str]]]:
    """雛形のジョブごとの run の段（名前, スクリプト）。この雛形の書き方（run: | の塊か 1 行）だけを読む。"""
    jobs: dict[str, list[tuple[str, str]]] = {}
    lines = (TEMPLATES / f"{name}.yml").read_text("utf-8").splitlines()
    job, step, i = "", "", 0
    while i < len(lines):
        line = lines[i]
        if m := re.match(r"^  ([\w-]+):$", line):
            job = m.group(1)
        elif m := re.match(r"^\s+- name: (.*)$", line):
            step = m.group(1)
        elif m := re.match(r"^(\s+)run: (.*)$", line):
            if m.group(2) != "|":
                jobs.setdefault(job, []).append((step, m.group(2)))
            else:
                indent, body = len(m.group(1)), []
                while i + 1 < len(lines) and (
                    not lines[i + 1].strip() or len(lines[i + 1]) - len(lines[i + 1].lstrip()) > indent
                ):
                    i += 1
                    body.append(lines[i][indent + 2 :])
                jobs.setdefault(job, []).append((step, "\n".join(body)))
        i += 1
    return jobs


class EndToEndTest(ReviewCase):
    """雛形の run の段を、手元の解析対象（origin は裸のリポジトリ）でそのまま走らせる（GitHub の代わり）。"""

    def setUp(self) -> None:
        super().setUp()
        # 本線の代わり（解析用ブランチの外。本線の検査は設定の本線を見るので、ここでは邪魔しない）
        self.mainline = "ci-mainline"
        sh(self.repo, "git", "switch", "-q", "-c", self.mainline)
        self.origin = self.tmp / "origin.git"
        sh(self.tmp, "git", "init", "-q", "--bare", str(self.origin))
        sh(self.source, "git", "remote", "add", "origin", str(self.origin))
        sh(self.source, "git", "push", "-q", "origin", "--all")
        self.runner_temp = self.tmp / "runner"
        self.runner_temp.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()

    def env(self, **extra: str) -> dict[str, str]:
        return {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "ATLAS_MAINLINE": self.mainline,
            "ATLAS_TOOL": "codebase-atlas/tool/tools/atlas_run.py",
            "RUNNER_TEMP": str(self.runner_temp),
            "GITHUB_ENV": str(self.runner_temp / "github_env"),
            "GITHUB_REPOSITORY": "example/legacy",
            **extra,
        }

    def run_job(self, template: str, job: str, env: dict[str, str], last: int = 0) -> None:
        """last: 最後の段の終了コード。"""
        todo = steps(template)[job]
        for i, (name, script) in enumerate(todo):
            for line in (
                (self.runner_temp / "github_env").read_text("utf-8").splitlines()
                if (self.runner_temp / "github_env").is_file()
                else []
            ):
                key, _, value = line.partition("=")
                env[key] = value
            r = subprocess.run(["bash", "-e", "-c", script], cwd=self.source, env=env, capture_output=True, text=True)
            want = last if i == len(todo) - 1 else 0
            self.assertEqual(r.returncode, want, f"{template} {job} {name}\n{r.stdout}\n{r.stderr}")

    def remote_log(self) -> list[str]:
        return sh(self.origin, "git", "log", "--format=%s", self.mainline).splitlines()

    def test_audit_template_commits_the_report(self):
        self.record()
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "review")
        sh(self.source, "git", "push", "-q", "origin", self.mainline)
        target = self.source_commit(NET_CHANGED)  # 解析対象の main が進んだ（監査で根拠の変化を見つける）
        sh(self.source, "git", "push", "-q", "origin", "main")
        sh(self.source, "git", "switch", "-q", self.mainline)
        self.run_job("atlas-audit", "audit", self.env(GITHUB_SHA=target))
        self.assertTrue(self.remote_log()[0].startswith("atlas: audit "))
        files = sh(self.origin, "git", "show", "--name-only", "--format=", self.mainline).splitlines()
        self.assertTrue(any(f.startswith("codebase-atlas/review/audit/") for f in files), files)
        self.assertIn(f"codebase-atlas/{atlas_review.STATUS_FILE}", files)
        self.assertTrue((self.runner_temp / "atlas-worklist" / "worklist.txt").is_file())

    def test_pr_review_template_comments_and_records(self):
        base = sh(self.source, "git", "rev-parse", "main")
        sh(self.source, "git", "switch", "-q", "main")
        head = self.source_commit(NET_CHANGED)
        sh(self.source, "git", "push", "-q", "origin", f"{head}:refs/pull/7/head")
        sh(self.source, "git", "reset", "-q", "--hard", base)
        sh(self.source, "git", "switch", "-q", self.mainline)
        # squash で入ったコミット（PR の head は main の履歴に残らない）
        sh(self.source, "git", "switch", "-q", "main")
        merged = self.source_commit(NET_CHANGED)
        sh(self.source, "git", "commit", "-q", "--amend", "-m", "squash")
        merged = sh(self.source, "git", "rev-parse", "HEAD")
        sh(self.source, "git", "push", "-q", "origin", "main")
        sh(self.source, "git", "switch", "-q", self.mainline)
        self.assertNotEqual(merged, head)
        early = comment(1, "early", f"/atlas-review {UNIT} disputed fix 古い")  # 最初の印より前に書かれた
        comments = [{**early, "created_at": "2026-12-01T00:00:00Z"}]
        review = {**comment(1, "alice", f"/atlas-review {UNIT} confirmed"), "commit_id": head, "state": "APPROVED"}
        review["submitted_at"] = review.pop("created_at")
        (self.tmp / "reviews.json").write_text(json.dumps([review]), encoding="utf-8")
        (self.tmp / "comments.json").write_text(json.dumps(comments), encoding="utf-8")
        gh = self.bin / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            f'echo "$@" >> "{self.tmp}/gh.log"\n'
            'case "$*" in\n'
            f'  *"pulls/7 --jq"*) echo "true {merged} {head} 2026-12-20T09:00:00Z";;\n'
            f'  *"pulls/7/reviews"*) cat "{self.tmp}/reviews.json";;\n'
            '  *"--jq"*) ;;\n'
            f'  *"issues/7/comments"*"body=@"*) cat "$(echo "$*" | sed "s/.*body=@//")" > "{self.tmp}/posted.md";;\n'
            f'  *"issues/7/comments"*) cat "{self.tmp}/comments.json";;\n'
            "esac\n",
            encoding="utf-8",
        )
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.run_job("atlas-pr-review", "map", self.env(PR="7", HEAD_SHA=head, BASE_SHA=base))
        posted = (self.tmp / "posted.md").read_text("utf-8")
        self.assertTrue(posted.startswith(atlas_ci.COMMENT_MARKER))
        self.assertIn(UNIT, posted)
        self.assertRegex(posted, f"(?m)^<!-- codebase-atlas:head {head} since [0-9TZ:-]+ -->$")
        self.run_job("atlas-pr-review", "record", self.env(PR="7"), last=1)  # 古い行があることを知らせて exit 1
        self.assertEqual(self.remote_log()[0], "atlas: review from PR #7")
        sh(self.source, "git", "pull", "-q", "origin", self.mainline)
        [s] = self.ledger()
        self.assertEqual((s["reviewer"], s["via"]), ("github:alice", {"kind": "pr", "ref": "#7"}))
        self.assertEqual(s["basis_commit"], merged)


class TemplateTest(unittest.TestCase):
    def test_every_tool_call_in_the_templates_parses(self):
        parser = atlas_run.build_parser()
        calls = 0
        for path in sorted(TEMPLATES.glob("*.yml")):
            text = path.read_text("utf-8")
            self.assertNotIn("\t", text, path.name)
            for line in text.splitlines():
                m = re.search(r'python3 "\$ATLAS_TOOL" (.*?)(?:\s*>.*)?$', line)
                if not m:
                    continue
                argv = [re.sub(r"\$\w+|\$\{\w+\}", "x", a) for a in shlex.split(m.group(1))]
                argv = ["7" if a == "x" and argv[i - 1] == "--pr" else a for i, a in enumerate(argv)]
                parser.parse_args(argv)  # 合わなければ SystemExit
                calls += 1
        self.assertGreaterEqual(calls, 5)

    def test_write_permissions_are_given_per_job(self):
        """fork の PR でも動くので、PR を読むだけのジョブに本線へ書く権限を渡さない（#174）。"""
        text = (TEMPLATES / "atlas-pr-review.yml").read_text("utf-8")
        top, jobs = text.split("\njobs:\n")
        self.assertNotIn(": write", top)
        first, second = jobs.split("\n  record:\n")
        self.assertIn("contents: read", first)
        self.assertNotIn("contents: write", first)
        self.assertIn("contents: write", second)

    def test_templates_never_check_out_pr_code(self):
        text = (TEMPLATES / "atlas-pr-review.yml").read_text("utf-8")
        self.assertNotIn("head.ref", text)
        for m in re.finditer(r"ref: (.*)", text):
            self.assertEqual(m.group(1).strip(), "${{ env.ATLAS_MAINLINE }}")


if __name__ == "__main__":
    unittest.main()
