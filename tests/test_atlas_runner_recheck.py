"""調査ランナー（tools/atlas_run.py）の再点検で直した動きの単体テスト（#198・#199・#206・#211〜#214・#218）。"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_ops  # noqa: E402
import atlas_review  # noqa: E402
import atlas_run  # noqa: E402
import atlas_units  # noqa: E402
from test_atlas_run import RunnerCase, run, sh  # noqa: E402
from test_atlas_unit import FAKE, UnitPipelineCase, output  # noqa: E402

TOOLS = Path(atlas_run.__file__).resolve().parent
ODD = "区切り\u2028の\u2029ある\x85主張"


class NewestRunTest(UnitPipelineCase):
    def past(self, name: str, started: str, title: str) -> None:
        self.commit(f"runs/{name}/run.json", json.dumps({"started_at": started}))
        self.commit(f"runs/{name}/outputs/mod__old.json", json.dumps({"title": title}))

    def test_the_latest_run_wins_whatever_its_folder_is_called(self):
        # 名前の順では 20261219-ffffff0 と -2 が後ろに来る
        self.past("explore-20261219-0000001-10", "2026-12-19T09:00:00Z", "いちばん新しい")
        self.past("explore-20261219-0000001-2", "2026-12-19T02:00:00Z", "古い")
        self.past("update-20261219-ffffff0", "2026-12-19T01:00:00Z", "もっと古い")
        self.assertEqual(atlas_run.find_output(self.repo, self.branch(), "mod/old")["title"], "いちばん新しい")

    def test_runs_of_the_same_second_are_ordered_by_history(self):
        self.past("update-20261219-fffffff", "2026-12-19T01:00:00Z", "先")
        self.past("explore-20261219-0000001", "2026-12-19T01:00:00Z", "後")
        self.assertEqual(atlas_run.find_output(self.repo, self.branch(), "mod/old")["title"], "後")


class JsonLinesTest(UnitPipelineCase):
    def test_unicode_line_separators_survive_the_whole_pipeline(self):
        # json.dumps(ensure_ascii=False) は U+2028 などをそのまま書く。提供元（Node）の stream-json も同じ
        fake = FAKE.replace("print(json.dumps(result))", "print(json.dumps(result, ensure_ascii=False))")
        (self.tmp / "fake_claude.py").write_text("# -*- coding: utf-8 -*-\n" + fake, encoding="utf-8")
        os.environ["PYTHONIOENCODING"] = "utf-8"
        os.environ["FAKE_OUTPUT"] = json.dumps(output(text=ODD))
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        [fact] = atlas_run.read_ledger(self.repo)
        self.assertEqual(fact["claim"], " ".join(ODD.split()))
        self.assertEqual(atlas_run.find_output(self.repo, self.branch(), "mod/net")["claims"][0]["text"], ODD)
        self.assertEqual(atlas_run.check_ids(self.repo), [])
        self.assertEqual(self.r("milestone")[0], 0)
        rc, _, err = self.ask(self.spec("mod/net2"))  # 台帳を読んで書き足す
        self.assertEqual(rc, 0, err)

    def test_records_with_the_separators_are_read_back(self):
        line = atlas_run.dumps_line({"id": "x", "note": ODD})
        self.assertEqual(atlas_run.parse_jsonl(line + "\n"), [{"id": "x", "note": ODD}])
        self.assertEqual(atlas_review.parse_lines(line, "x")[1], [])
        self.assertEqual(atlas_ops.parse(line), ([{"id": "x", "note": ODD}], []))
        meta, end = atlas_run.front_matter(f"---\ntitle: {json.dumps(ODD, ensure_ascii=False)}\n---\n本文\n")
        self.assertEqual((meta["title"], end), (ODD, 3))

    def test_tools_never_split_files_on_other_separators(self):
        # read_text().splitlines() は U+2028・改ページなどでも分ける。JSON Lines の記録が壊れて見える（#85・#199）
        for path in sorted(TOOLS.glob("atlas_*.py")):
            text = path.read_text(encoding="utf-8")
            found = re.findall(
                r"read_text\([^)]*\)\.splitlines|json\.loads\(\w+\) for \w+ in \w+\.splitlines"
                r"|for .*\.splitlines\(.*\):(?:\n.*){0,6}json\.loads",
                text,
            )
            self.assertEqual(found, [], path.name)


class FailedCallTest(UnitPipelineCase):
    def test_uncommitted_edits_survive_a_failed_unit(self):
        note = self.repo / "01-plan" / "memo.md"
        note.write_text("途中のメモ\n", encoding="utf-8")
        decisions = self.repo / atlas_run.DECISIONS_FILE
        decisions.write_text(decisions.read_text("utf-8") + "\n書きかけ\n", encoding="utf-8")
        del os.environ["FAKE_OUTPUT"]
        self.assertEqual(self.ask(self.spec())[0], atlas_run.EXIT_INVALID)
        self.assertEqual(note.read_text("utf-8"), "途中のメモ\n")
        self.assertIn("書きかけ", decisions.read_text("utf-8"))
        self.assertEqual(self.records()[-1]["status"], "invalid")
        # 止まった後に案内する resume でも、保留のコミットでも、人の編集は消えない・混ざらない
        sh(self.repo, "git", "add", atlas_run.DECISIONS_FILE)
        self.assertEqual(self.ask(self.spec())[0], atlas_run.EXIT_INVALID)
        self.assertEqual(self.records()[-1]["status"], "held")
        self.assertNotIn("書きかけ", sh(self.repo, "git", "show", f"HEAD:./{atlas_run.DECISIONS_FILE}"))
        rc, _, err = self.r("resume", "--now")
        self.assertEqual(rc, 0, err)
        self.assertIn("git stash pop", err)
        sh(self.repo, "git", "stash", "pop", "-q")
        self.assertEqual(note.read_text("utf-8"), "途中のメモ\n")
        self.assertIn("書きかけ", decisions.read_text("utf-8"))

    def test_structured_output_failure_belongs_to_the_unit(self):
        bad = {"is_error": True, "subtype": "error_max_structured_output_retries", "errors": ["claims: 必須"]}
        status, error, _ = atlas_run.classify(bad, [], 1)
        self.assertEqual(status, "invalid")
        self.assertIn("claims: 必須", error)
        # 途中で混雑から立ち直っていても、最後の結末で決める
        self.assertEqual(atlas_run.classify(bad, [{"error": "overloaded"}], 1)[0], "invalid")
        fake = self.tmp / "fake_claude.py"
        fake.write_text(
            f"import json\nprint(json.dumps({{'type': 'result', **{bad!r}}}))\nraise SystemExit(1)\n", "utf-8"
        )
        self.assertEqual(self.ask(self.spec())[0], atlas_run.EXIT_INVALID)
        self.assertEqual(self.ask(self.spec())[0], atlas_run.EXIT_INVALID)
        self.assertEqual(self.records()[-1]["status"], "held")  # 同じ誤りが続いたら保留。走行は止めない
        self.assertEqual(atlas_run.load_state(self.repo)["runs"][self.branch()]["status"], "active")

    def test_a_verifier_without_a_verdict_does_not_stop_the_run_forever(self):
        spec = self.spec()
        self.assertEqual(self.ask(spec)[0], 0)
        bad = {"is_error": True, "subtype": "error_max_structured_output_retries", "errors": ["x"]}
        fake = self.tmp / "fake_claude.py"
        fake.write_text(
            f"import json\nprint(json.dumps({{'type': 'result', **{bad!r}}}))\nraise SystemExit(1)\n", "utf-8"
        )
        for _ in range(2):
            self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], atlas_run.EXIT_PAUSED)
            self.assertEqual(self.r("resume", "--now")[0], 0)
        rc, _, err = self.r("verify", "--unit-file", str(spec))
        self.assertEqual((rc, self.records()[-1]["status"]), (atlas_run.EXIT_INVALID, "held"), err)
        self.assertEqual(atlas_run.load_state(self.repo)["runs"][self.branch()]["status"], "active")

    def test_other_failures_keep_their_reason(self):
        for name in ("error_max_turns", "error_max_budget_usd", "error_during_execution"):
            self.assertEqual(atlas_run.classify({"is_error": True, "subtype": name}, [], 1), ("failed", name, None))
        self.assertEqual(
            atlas_run.classify({"is_error": True, "subtype": "success"}, [], 1)[:2], ("failed", "is_error")
        )

    def test_usage_limit_without_a_time_is_a_pause(self):
        retry = [{"error": "rate_limit", "usage_limit": {"resets_at": None}}]
        self.assertEqual(atlas_run.classify({"is_error": True}, retry, 1), ("paused", "usage_limit", None))


class ReviewStatesTest(UnitPipelineCase):
    def test_new_items_do_not_break_the_gate_after_a_review(self):
        self.assertTrue((self.repo / atlas_run.REVIEW_STATES_JSON).is_file())  # 入口が案内する場所に最初からある
        self.assertEqual(self.ask(self.spec())[0], 0)
        args = ("--unit", "UNIT-net-review", "--status", "confirmed", "--reviewer", "user:me")
        rc, _, err = run("review", "record", "--repo", str(self.repo), *args)
        self.assertEqual(rc, 0, err)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "review")
        self.assertEqual(self.ask(self.spec("mod/net2"))[0], 0)
        self.assertEqual(run("review", "check", "--repo", str(self.repo))[:2], (0, "ok 確認の台帳\n"))
        # 単位の一覧を手で直した後も、節目が表示を作り直して通す
        path = self.repo / atlas_run.UNITS_FILE
        self.commit(atlas_run.UNITS_FILE, path.read_text("utf-8") + json.dumps({"id": "UNIT-more"}) + "\n")
        rc, _, err = self.r("milestone")
        self.assertEqual(rc, 0, err)
        states = json.loads((self.repo / atlas_run.REVIEW_STATES_JSON).read_text("utf-8"))
        self.assertEqual(states["units"]["UNIT-more"], "unreviewed")

    def test_a_review_on_the_mainline_does_not_conflict_with_the_run(self):
        self.assertEqual(self.ask(self.spec())[0], 0)
        self.assertEqual(self.r("milestone")[0], 0)
        run_branch = self.branch()
        sh(self.repo, "git", "switch", "-q", "atlas/legacy")
        args = ("--unit", "UNIT-net-review", "--status", "confirmed", "--reviewer", "user:me")
        self.assertEqual(run("review", "record", "--repo", str(self.repo), *args)[0], 0)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "review")
        sh(self.repo, "git", "switch", "-q", run_branch)
        self.assertEqual(self.ask(self.spec("mod/net2"))[0], 0)
        path = self.repo / atlas_run.UNITS_FILE
        self.commit(atlas_run.UNITS_FILE, path.read_text("utf-8") + json.dumps({"id": "UNIT-more"}) + "\n")
        rc, _, err = self.r("milestone")
        self.assertEqual(rc, 0, err)
        sh(self.repo, "git", "switch", "-q", "atlas/legacy")
        states = json.loads((self.repo / atlas_run.REVIEW_STATES_JSON).read_text("utf-8"))["units"]
        self.assertEqual((states["UNIT-net-review"], states["UNIT-more"]), ("confirmed", "unreviewed"))
        self.assertEqual(self.r("check-mainline")[0], 0)
        self.assertEqual(run("review", "check", "--repo", str(self.repo))[0], 0)


class IgnoredTest(UnitPipelineCase):
    def init(self) -> None:
        # 解析対象でよく見る指定。調査の置き場の成果・ツールの写しに当たる
        self.ignore = "runs/\n*.jsonl\nfacts/\noutputs/\ntool/\nreview/\n"
        (self.source / ".gitignore").write_text(self.ignore, encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "ignore")
        self.sha7 = sh(self.source, "git", "rev-parse", "--short=7", "HEAD")
        super().init()

    def tracked(self) -> set[str]:
        return set(sh(self.repo, "git", "ls-files").split("\n"))

    def test_results_are_committed_whatever_the_target_ignores(self):
        self.assertEqual(self.ask(self.spec())[0], 0)
        run_dir = f"runs/{self.branch().rsplit('/', 1)[-1]}"
        want = {"facts/ledger.jsonl", f"{run_dir}/units.jsonl", f"{run_dir}/outputs/mod__net.json"}
        self.assertLessEqual(want | {"tool/tools/atlas_run.py", "review/units.jsonl"}, self.tracked())
        (self.repo / ".DS_Store").write_text("x", encoding="utf-8")
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")

    def old_install(self) -> None:
        self.commit(".gitignore", "/.atlas-shards/\n/queue/README.md\n__pycache__/\n")
        sh(self.repo, "git", "rm", "-r", "-q", "--cached", "tool")
        sh(self.repo, "git", "commit", "-q", "-m", "前の版では、無視されてツールの写しが入らなかった")
        shutil.copytree(self.repo / "tool", self.tmp / "tool")
        self.assertEqual(self.r("finish")[0], 0)
        shutil.copytree(self.tmp / "tool", self.repo / "tool")  # 前の版の導入と同じく、手元にはある
        (self.repo / "facts" / "ledger.jsonl").write_text("", encoding="utf-8")  # 無視されて、コミットから漏れていた
        (self.source / ".git" / "info" / "exclude").write_text(".env\nmy notes/\n", encoding="utf-8")
        (self.repo / ".env").write_text("X=1\n", encoding="utf-8")
        (self.repo / "my notes").mkdir()
        (self.repo / "my notes" / "a.txt").write_text("x\n", encoding="utf-8")
        (self.repo / "00-setup" / "aws.env").write_text("DB=hunter2hunter2\n", encoding="utf-8")
        with (self.source / ".git" / "info" / "exclude").open("a", encoding="utf-8") as f:
            f.write("*.env\n")

    def repaired(self) -> None:
        self.assertLessEqual({"facts/ledger.jsonl", "tool/tools/atlas_run.py"}, self.tracked())
        self.assertFalse({".env", "my notes/a.txt", "00-setup/aws.env"} & self.tracked())
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertEqual(self.r("check-mainline")[0], 0)

    def test_upgrade_tool_repairs_an_old_install(self):
        self.old_install()
        rc, out, err = run("upgrade-tool", str(self.source))
        self.assertEqual(rc, 0, err)
        self.assertIn(".env", out)  # 入れなかったものは名前を挙げる
        self.repaired()

    def test_a_failed_repair_can_be_tried_again(self):
        self.old_install()
        before = (self.repo / ".gitignore").read_bytes()
        with mock.patch.object(atlas_run, "written_by_tool", side_effect=atlas_run.InputError("検査器が無い")):
            self.assertEqual(run("upgrade-tool", str(self.source))[0], 2)
        self.assertEqual((self.repo / ".gitignore").read_bytes(), before)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertEqual(run("upgrade-tool", str(self.source))[0], 0)
        self.repaired()

    def test_upgrade_tool_leaves_an_open_run_alone(self):
        self.commit(".gitignore", "!runs/\n/.atlas-shards/\n/queue/README.md\n__pycache__/\n")
        self.assertEqual(self.r("finish")[0], 0)
        half = self.repo / "facts" / "half.jsonl"
        with mock.patch.object(atlas_run, "repair_ignore"):  # 前の版で始めた走行
            self.assertEqual(self.r("start", "plan")[0], 0)
        half.write_text("{}\n", encoding="utf-8")
        sh(self.repo, "git", "switch", "-q", "atlas/legacy")
        rc, out, err = run("upgrade-tool", str(self.source))
        self.assertEqual(rc, 0, err)
        self.assertIn("もう一度 upgrade-tool", out)
        self.assertNotIn("facts/half.jsonl", self.tracked())
        self.assertTrue(half.is_file())

    def test_an_old_install_is_repaired_by_the_next_run(self):
        self.old_install()
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.repaired()
        self.assertEqual(self.r("abandon", "--reason", "x")[0], 0)  # 本線に戻っても、手元の写しは消えない
        self.assertTrue((self.repo / "tool" / "tools" / "atlas_run.py").is_file())
        self.repaired()
        lines = (self.repo / ".gitignore").read_text("utf-8").split("\n")
        self.assertEqual((lines[0], lines.count("__pycache__/")), ("!*", 1))
        self.assertIn("/.atlas-shards/", lines)


class IgnoredRootTest(RunnerCase):
    def test_init_stops_when_the_whole_folder_is_ignored(self):
        self.commit(".gitignore", "codebase-*/\n", where=self.source)
        rc, _, err = run("init", str(self.source), "legacy")
        self.assertEqual(rc, 2)
        self.assertIn("無視しています", err)
        self.assertEqual(sh(self.source, "git", "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertFalse(self.repo.exists())


class LanguageCoverageTest(UnitPipelineCase):
    plan_coverage = "on"

    def test_hand_written_plans_count_the_languages_they_read(self):
        for rel in ("app/A.java", "app/B.java", "web/x.ts", "README.md", "NOTES.md"):
            self.commit(rel, "x\n", where=self.source)
        commit = sh(self.source, "git", "rev-parse", "HEAD")
        sources = [{"path": p, "start": 1, "end": 1} for p in ("app/A.java", "README.md", "src/main.c", "src/net.c")]
        self.commit("01-plan/units/mod__a.json", json.dumps({"unit": "mod/a", "type": "module", "sources": sources}))
        cfg = atlas_run.load_config(self.repo)
        found = atlas_run.coverage_problems(self.repo, cfg, commit)
        self.assertEqual(len(found), 1, found)  # 文書は数えない。単位の読まない言語（TypeScript）も数えない
        self.assertIn("app/B.java", found[0])

    def test_language_groups(self):
        self.assertEqual(atlas_units.language_exts(["a/b.tsx", "x.md"]), {".ts", ".tsx", ".mts", ".cts"})
        # 同梱の Playbook が扱うソースは、同じ言語として数える（C・C++ は DEFAULT_GLOBS）
        shipped = {
            "angular-typescript": [".ts"],
            "aspnet-webforms": [".aspx", ".ascx", ".asmx"],
            "c-cpp": [],
            "cobol-cics-batch": [".CBL", ".cob", ".cobol", ".cpy"],
            "csharp-winforms-adonet": [".cs"],
            "java-jaxrs-jpa": [".java"],
            "java-struts-ormxml": [".java"],
            "java-struts1-ejb2": [".java"],
            "oracle-plsql": [".pls", ".prc", ".fnc", ".trg", ".pks", ".pkb", ".sql"],
            "php-procedural-mysql": [".php", ".phtml"],
            "vb6": [".bas", ".cls", ".frm", ".ctl"],
            "vbnet-winforms-adonet": [".vb"],
        }
        there = {p.name for p in (TOOLS.parent / "playbooks").iterdir() if p.is_dir() and p.name != "_template"}
        self.assertEqual(there, set(shipped))  # Playbook を足したら、ここと LANGUAGES に拡張子を足す
        for name, exts in shipped.items():
            for ext in exts:
                self.assertLessEqual({e.lower() for e in exts}, atlas_units.language_exts([f"x{ext}"]), name)

    def test_upper_case_extensions(self):
        for rel in ("src/A.CBL", "src/B.CBL"):
            self.commit(rel, "x\n", where=self.source)
        commit = sh(self.source, "git", "rev-parse", "HEAD")
        sources = [{"path": p, "start": 1, "end": 1} for p in ("src/A.CBL", "src/main.c", "src/net.c")]
        self.commit("01-plan/units/mod__a.json", json.dumps({"unit": "mod/a", "type": "module", "sources": sources}))
        [found] = atlas_run.coverage_problems(self.repo, atlas_run.load_config(self.repo), commit)
        self.assertIn("src/B.CBL", found)


class AssembleTest(UnitPipelineCase):
    def test_a_conflict_leaves_nothing_half_written(self):
        fact = {"id": "F-x-0000000001", "unit": "mod/x", "claim": "c", "refs": []}
        self.commit("facts/ledger.jsonl", "")
        for shard in ("a", "b"):
            self.commit(f"shards/{shard}/facts/x.jsonl", json.dumps({**fact, "id": f"F-x-000000000{shard}"}) + "\n")
            self.commit(f"shards/{shard}/ai-knowledge/items/p/same.md", shard)
        with self.assertRaises(atlas_run.InputError):
            atlas_run.assemble(self.repo, self.branch())
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")


del UnitPipelineCase, RunnerCase

if __name__ == "__main__":
    unittest.main()
