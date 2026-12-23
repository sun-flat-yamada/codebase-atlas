"""tools/atlas_run.py（コードベース調査ワークフローの入口）の単体テスト（#49）。

合成の題材（一時ディレクトリに作る小さな git リポジトリ）で、初期化の 2 段・走行の開始・節目の取り込み・
本線への直接コミットの検出・解析対象に .claude/ があるときの拒否・区画の統合を確かめる。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import atlas_run  # noqa: E402

GIT_ENV = {
    "GIT_AUTHOR_NAME": "atlas-test",
    "GIT_AUTHOR_EMAIL": "atlas-test@example.invalid",
    "GIT_COMMITTER_NAME": "atlas-test",
    "GIT_COMMITTER_EMAIL": "atlas-test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "ATLAS_TODAY": "20261219",
    # 秘密情報の検査は、テストでは組み込みの型を使う（本番の既定は gitleaks。無ければ止まる）
    "ATLAS_SECRET_SCANNER": "builtin",
}


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(args, cwd=str(cwd), check=True, capture_output=True, text=True).stdout.strip()


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = atlas_run.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def definition(unit: str, **extra) -> dict:
    """中身を見ないテストのための、形の合った単位の定義。"""
    return {"unit": unit, "part": "p", "type": "module", "key": f"module:{unit}", "sources": [], **extra}


class RunnerCase(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.dict(os.environ, GIT_ENV)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.source = self.tmp / "legacy"
        (self.source / "src").mkdir(parents=True)
        (self.source / "src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
        sh(self.source, "git", "init", "-q", "-b", "main")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "initial")
        self.sha7 = sh(self.source, "git", "rev-parse", "--short=7", "HEAD")
        self.repo = self.source / atlas_run.ATLAS_DIR

    # ---- 手順の部品 ----
    plan_coverage = "off"  # 多くのテストの単位は 1 ファイルだけなので切る。test_atlas_progress.py が on で確かめる

    def init(self) -> None:
        template = atlas_run.CONFIG_TEMPLATE
        off = template.replace("ATLAS_PLAN_COVERAGE=on", f"ATLAS_PLAN_COVERAGE={self.plan_coverage}")
        # 分析（analyze）は test_atlas_analysis.py が確かめる。ほかのテストの完了のゲートでは求めない（#240）
        off, changed = re.subn(r"(?m)^ATLAS_ANALYSIS=.*$", "ATLAS_ANALYSIS=", off)
        self.assertEqual(changed, 1)
        with mock.patch.object(atlas_run, "CONFIG_TEMPLATE", off):
            rc, _, err = run("init", str(self.source), "legacy")
        self.assertEqual(rc, 0, err)

    def r(self, *argv: str) -> tuple[int, str, str]:
        return run(*argv[:1], "--repo", str(self.repo), *argv[1:]) if argv[0] != "shard" else run(*argv)

    def commit(self, path: str, text: str, where: Path | None = None) -> None:
        base = where or self.repo
        f = base / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        sh(base, "git", "add", "-A")
        sh(base, "git", "commit", "-q", "-m", f"add {path}")

    def branch(self) -> str:
        return sh(self.repo, "git", "rev-parse", "--abbrev-ref", "HEAD")

    def team_commit(self, rel: str, text: str) -> None:
        """チームの既定のブランチ（main）にコミットして、本線に取り込む（本線の上で解析対象は直さない）。"""
        back = self.branch()
        sh(self.source, "git", "switch", "-q", "main")
        self.commit(rel, text, where=self.source)
        sh(self.source, "git", "switch", "-q", back)
        rc, _, err = run("sync", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)

    def write_plan(self) -> None:
        """計画の正本を既定の形で作り、生成物をそろえてコミットする（plan の走行で）。"""
        for argv in (
            ("plan", "init", "--repo", str(self.repo), "--force"),
            ("plan", "render", "--repo", str(self.repo)),
        ):
            rc, _, err = run(*argv)
            self.assertEqual(rc, 0, err)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "plan")

    def finish_setup_and_plan(self) -> None:
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": ["default"]}))
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.write_plan()
        rc, _, err = self.r("approve-plan", "--by", "reviewer")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.r("finish")[0], 0)


class InitTest(RunnerCase):
    def test_target_hooks_do_not_run(self):
        # 解析対象のフック（husky などの core.hooksPath）は、調査ランナーのコミットで走らせない（#65）
        hook = self.source / "hooks" / "pre-commit"
        hook.parent.mkdir()
        marker = self.tmp / "hook-ran"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
        hook.chmod(0o755)
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "-c", "core.hooksPath=/nonexistent", "commit", "-q", "-m", "hooks")
        sh(self.source, "git", "config", "core.hooksPath", "hooks")
        self.sha7 = sh(self.source, "git", "rev-parse", "--short=7", "HEAD")
        self.init()
        self.assertFalse(marker.exists())

    def test_init_creates_repository_and_setup_branch(self):
        self.init()
        self.assertEqual(self.branch(), f"run/legacy/setup-20261219-{self.sha7}")
        record = json.loads((self.repo / "runs" / f"setup-20261219-{self.sha7}" / "run.json").read_text("utf-8"))
        self.assertEqual(record["kind"], "setup")
        self.assertEqual(len(record["source_commit"]), 40)
        self.assertEqual(record["auth"], "subscription")
        self.assertIn("atlas_run", record["tools"])
        self.assertTrue((self.repo / "atlas.config.env").is_file())
        mainline_log = sh(self.repo, "git", "log", "--format=%s", "atlas/legacy")
        self.assertEqual(mainline_log.splitlines(), ["atlas: init legacy", "initial"])
        # 導入は codebase-atlas/ の中だけ。解析対象のコードは変えない
        changed = sh(self.source, "git", "diff", "--name-only", "main", "atlas/legacy").splitlines()
        self.assertTrue(changed and all(f.startswith("codebase-atlas/") for f in changed))
        self.assertEqual(sh(self.source, "git", "status", "--porcelain"), "")
        # ツールの写し（版と中身のハッシュつき）から動かせる
        tool = self.repo / "tool"
        self.assertTrue((tool / "tools" / "atlas_run.py").is_file())
        self.assertIn("codebase-atlas", (tool / "VERSION").read_text("utf-8"))
        self.assertEqual(atlas_run.tool_problems(self.repo), [])
        # 機械ごとのパスは残さない
        config = (self.repo / "atlas.config.env").read_text("utf-8")
        self.assertNotIn(str(self.tmp), config)
        self.assertNotIn(str(self.tmp), json.dumps(record))
        self.assertIn("ATLAS_SOURCE_BRANCH=main", config)

    def test_init_refuses_dirty_source(self):
        (self.source / "src" / "main.c").write_text("int main(void) { return 1; }\n", encoding="utf-8")
        rc, _, err = run("init", str(self.source), "legacy")
        self.assertEqual(rc, 2)
        self.assertIn("未コミットの変更", err)
        self.assertFalse(self.repo.exists())

    def test_init_refuses_the_framework_checkout(self):
        # codebase-atlas のリポジトリには解析対象の情報を残さない（#65）
        rc, _, err = run("init", str(ROOT), "self")
        self.assertEqual(rc, 2)
        self.assertIn("入れ子", err)
        self.assertFalse((ROOT / atlas_run.ATLAS_DIR).exists())

    def test_init_refuses_twice_and_edited_tool_is_caught(self):
        self.init()
        rc, _, err = run("init", str(self.source), "legacy")
        self.assertEqual(rc, 2)
        self.assertIn("もう導入されています", err)
        tool = self.repo / "tool" / "tools" / "atlas_unit.py"
        tool.write_text(tool.read_text("utf-8") + "# edited\n", encoding="utf-8")
        self.assertIn("ツールの写しが手で直されています", "".join(atlas_run.tool_problems(self.repo)))

    def test_run_branch_must_not_change_the_source(self):
        self.init()
        self.commit("src/main.c", "int main(void) { return 2; }\n", where=self.source)
        problems = atlas_run.gate_problems(self.repo, atlas_run.load_config(self.repo), "milestone")
        self.assertIn(
            "走行のブランチが解析対象のファイルを変えています: src/main.c（codebase-atlas/ の外は変えない）", problems
        )


class SyncAndToolTest(RunnerCase):
    """解析対象の新しいコードの取り込みと、ツールの写しの入れ替え（#65）。"""

    def to_mainline(self) -> None:
        self.init()
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)
        self.assertEqual(self.branch(), "atlas/legacy")

    def test_sync_merges_the_team_branch_into_the_mainline(self):
        self.to_mainline()
        self.team_commit("src/main.c", "int main(void) { return 3; }\n")
        self.assertEqual(sh(self.repo, "git", "log", "-1", "--format=%s"), "atlas: sync main")
        self.assertEqual(self.r("check-mainline")[0], 0)
        head = sh(self.source, "git", "rev-parse", "main")
        self.assertEqual(atlas_run.source_snapshot(self.source), head)  # 断面は解析対象の最後のコミット
        with mock.patch.dict(os.environ, {"ATLAS_TODAY": "20261220"}):
            self.assertEqual(self.r("start", "setup")[0], 0)
        self.assertTrue(self.branch().endswith(f"setup-20261220-{head[:7]}"))

    def test_sync_only_on_the_mainline(self):
        self.init()
        rc, _, err = self.r("sync")
        self.assertEqual(rc, 2)
        self.assertIn("本線", err)

    def test_direct_source_change_on_the_mainline_is_flagged(self):
        self.to_mainline()
        self.commit("src/main.c", "int main(void) { return 4; }\n", where=self.source)
        rc, out, _ = self.r("check-mainline")
        self.assertEqual(rc, 1, out)

    def test_upgrade_tool_restores_the_copy_and_commits_only_tool(self):
        self.to_mainline()
        tool = self.repo / "tool" / "tools" / "atlas_unit.py"
        tool.write_text(tool.read_text("utf-8") + "# edited\n", encoding="utf-8")
        sh(self.repo, "git", "commit", "-q", "-am", "edit")
        rc, _, err = run("upgrade-tool", str(self.source))
        self.assertEqual(rc, 0, err)
        self.assertEqual(atlas_run.tool_problems(self.repo), [])
        changed = sh(self.repo, "git", "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertEqual(changed, ["codebase-atlas/tool/tools/atlas_unit.py"])
        self.assertIn("同じ版", run("upgrade-tool", str(self.source))[1])

    def test_the_copied_tool_runs_from_the_target(self):
        self.init()
        copy = self.repo / "tool" / "tools" / "atlas_run.py"
        proc = subprocess.run(
            [sys.executable, str(copy), "status", "--repo", str(self.repo)], capture_output=True, text=True
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("active", proc.stdout)


class SourceExportTest(RunnerCase):
    """断面の写しは blob そのもので、解析対象の .gitattributes・.git/config に従わない（#84）。"""

    def test_export_ignores_attributes_filters_and_outside_links(self) -> None:
        src = self.source
        (src / "tests").mkdir()
        (src / "tests" / "a_test.c").write_text("x\n", encoding="utf-8")
        (src / "src" / "v.c").write_text("int v; /* $Format:%H$ */\n", encoding="utf-8")
        (src / "src" / "f.c").write_text("int f;\n", encoding="utf-8")
        (src / ".gitattributes").write_text(
            "tests/ export-ignore\nsrc/v.c export-subst\nsrc/f.c filter=evil\n", encoding="utf-8"
        )
        marker = self.tmp / "smudge-ran"
        sh(src, "git", "config", "filter.evil.smudge", f"touch {marker}; cat")
        os.symlink("/etc/hostname", src / "abs")
        os.symlink("../src/main.c", src / "tests" / "ok")
        (src / "deep").mkdir()
        os.symlink("..", src / "deep" / "up")
        os.symlink("up/../../x", src / "deep" / "esc")
        sh(src, "git", "add", "-A")
        sh(src, "git", "commit", "-q", "-m", "attributes")
        os.symlink(os.fsdecode(b"../\xff-outside"), src / os.fsdecode(b"bad-\xfe"))  # 名前が UTF-8 でない
        sh(src, "git", "add", "-A")
        sh(src, "git", "commit", "-q", "-m", "odd link")
        self.init()
        commit = sh(src, "git", "rev-parse", "HEAD")  # 導入のコミット: 木に codebase-atlas/ がある
        out = atlas_run.source_export(self.repo, commit)
        self.assertTrue((out / "tests" / "a_test.c").is_file())  # export-ignore でも消えない
        self.assertEqual((out / "src" / "v.c").read_text(encoding="utf-8"), "int v; /* $Format:%H$ */\n")
        self.assertEqual((out / "src" / "f.c").read_text(encoding="utf-8"), "int f;\n")
        self.assertFalse(marker.exists())  # 解析対象の smudge のコマンドは走らない
        self.assertFalse((out / atlas_run.ATLAS_DIR).exists())
        self.assertTrue((out / "tests" / "ok").is_symlink())
        self.assertFalse((out / "abs").exists() or (out / "abs").is_symlink())
        self.assertFalse((out / "deep" / "esc").is_symlink())  # リンクを重ねて外へ出るものも書かない
        skipped = json.loads((out.parent / f"{out.name}.skipped-links.json").read_text(encoding="utf-8"))
        self.assertEqual([x["path"] for x in skipped][:1], ["abs"])
        self.assertIn("deep/esc", [x["path"] for x in skipped])
        self.assertEqual(len(skipped), 3)
        self.assertEqual((out / "src" / "main.c").stat().st_mode & 0o777, 0o444)


class TwoStageInitTest(RunnerCase):
    def test_setup_cannot_finish_without_lock(self):
        self.init()
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 2)
        self.assertIn("configurations.lock.json", err)

    def test_stages_in_order(self):
        self.init()
        self.commit(atlas_run.LOCK_FILE, "{}")
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.branch(), "atlas/legacy")
        # 計画の承認が無いうちは走行を始めない
        rc, _, err = self.r("start", "explore")
        self.assertEqual(rc, 2)
        self.assertIn("承認されていません", err)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.write_plan()
        self.assertEqual(self.r("approve-plan", "--by", "reviewer")[0], 0)
        self.assertEqual(self.r("finish")[0], 0)
        rc, out, err = self.r("start", "explore")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.branch(), f"run/legacy/explore-20261219-{self.sha7}")

    def test_start_exports_the_snapshot(self):
        # 構成ビューやコードグラフは、走行の最初に断面の写しから作る。sync の直後にも無ければならない
        self.init()
        self.finish_setup_and_plan()
        shutil.rmtree(atlas_run.state_path(self.repo).parent / "atlas-work", ignore_errors=True)
        self.assertEqual(self.r("start", "explore")[0], 0)
        commit = atlas_run.run_snapshot(self.repo, self.branch())
        self.assertTrue((atlas_run.state_path(self.repo).parent / "atlas-work" / "source" / commit[:12]).is_dir())

    def test_plan_changed_after_approval_is_not_approved(self):
        self.init()
        self.finish_setup_and_plan()
        self.commit("review/plan-note.md", "x")  # 本線に許しているパス
        self.assertEqual(self.r("start", "explore")[0], 0)
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)
        # 本線で計画を書き換えると、承認と合わなくなる（しかも本線への直接のコミットになる）
        self.commit(atlas_run.PLAN_FILE, "# 書き換えた計画\n")
        rc, _, err = self.r("start", "explore")
        self.assertEqual(rc, 2)
        self.assertIn("本線に許していないコミット", err)


class MainlineTest(RunnerCase):
    def test_milestone_merges_with_merge_commit(self):
        self.init()
        self.finish_setup_and_plan()
        self.assertEqual(self.r("start", "explore")[0], 0)
        explore = self.branch()
        self.commit("human-knowledge/overview.md", "# 全体像\n")
        rc, _, err = self.r("milestone", "--note", "first unit")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.branch(), explore)  # 走行は続く
        self.assertTrue(sh(self.repo, "git", "show", "atlas/legacy:./human-knowledge/overview.md"))
        subject = sh(self.repo, "git", "log", "-1", "--format=%s", "atlas/legacy")
        self.assertEqual(subject, f"atlas: milestone {explore}")
        self.assertEqual(self.r("check-mainline")[0], 0)

    def test_the_message_says_where_to_change_the_settings(self):
        self.init()
        self.commit(atlas_run.LOCK_FILE, "{}")
        self.assertEqual(self.r("finish")[0], 0)
        self.commit(atlas_run.CONFIG_FILE, (self.repo / atlas_run.CONFIG_FILE).read_text("utf-8") + "\n# x\n")
        rc, out, _ = self.r("check-mainline")
        self.assertEqual(rc, 1)
        self.assertIn("設定は解析用ブランチで変えて", out)

    def test_direct_commit_on_mainline_is_detected(self):
        self.init()
        self.commit(atlas_run.LOCK_FILE, "{}")
        self.assertEqual(self.r("finish")[0], 0)
        self.commit("review/ledger.md", "ok\n")
        self.assertEqual(self.r("check-mainline")[0], 0)
        self.commit("facts/sneaky.jsonl", "{}\n")
        rc, out, _ = self.r("check-mainline")
        self.assertEqual(rc, 1)
        self.assertIn("facts/sneaky.jsonl", out)
        rc, _, err = self.r("start", "plan")
        self.assertEqual(rc, 2)

    def test_runner_does_not_work_on_mainline(self):
        self.init()
        self.commit(atlas_run.LOCK_FILE, "{}")
        self.assertEqual(self.r("finish")[0], 0)
        rc, _, err = self.r("milestone")
        self.assertEqual(rc, 2)
        self.assertIn("本線では作業しません", err)

    def test_only_one_open_run(self):
        self.init()
        sh(self.repo, "git", "switch", "-q", "atlas/legacy")
        rc, _, err = self.r("start", "setup")
        self.assertEqual(rc, 2)
        self.assertIn("進行中の走行", err)

    def test_gate_failure_blocks_merge(self):
        self.init()
        cfg = self.repo / "atlas.config.env"
        gate = f"ATLAS_GATE_CMD='{sys.executable} -c \"raise SystemExit(3)\"'"
        cfg.write_text(cfg.read_text("utf-8").replace("ATLAS_GATE_CMD=", gate), encoding="utf-8")
        self.commit(atlas_run.LOCK_FILE, "{}")
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 2)
        self.assertIn("ゲートに合格しませんでした", err)
        self.assertEqual(sh(self.repo, "git", "log", "-1", "--format=%s", "atlas/legacy"), "atlas: init legacy")


class ShardTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        self.init()
        self.finish_setup_and_plan()
        self.assertEqual(self.r("start", "explore")[0], 0)
        self.run_branch = self.branch()

    def add(self, *names: str) -> None:
        rc, _, err = run("shard", "add", "--repo", str(self.repo), *names)
        self.assertEqual(rc, 0, err)

    def wt(self, name: str) -> Path:
        return self.repo / atlas_run.SHARD_DIR / name / atlas_run.ATLAS_DIR

    def test_merge_assembles_deterministically(self):
        self.add("b-core", "a-net")
        root = self.repo / atlas_run.SHARD_DIR / "a-net"
        self.assertTrue((root / atlas_run.ATLAS_DIR).is_dir())
        self.assertFalse((root / "src").exists())  # 区画の作業ツリーには解析対象のコードを出さない（#65）
        self.assertTrue((self.source / "src" / "main.c").is_file())  # 元の作業ツリーはそのまま
        self.commit("shards/b-core/facts/f.jsonl", '{"id":"F-2","v":1}\n', self.wt("b-core"))
        self.commit("shards/b-core/ai-knowledge/core.md", "core\n", self.wt("b-core"))
        self.commit("shards/a-net/facts/f.jsonl", '{"id":"F-1","v":1}\n', self.wt("a-net"))
        self.commit("shards/a-net/ai-knowledge/net.md", "net\n", self.wt("a-net"))
        rc, _, err = run("shard", "merge", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        ledger = (self.repo / "facts" / "ledger.jsonl").read_text("utf-8").splitlines()
        self.assertEqual([json.loads(x)["id"] for x in ledger], ["F-1", "F-2"])
        index = json.loads((self.repo / "ai-knowledge" / "index.json").read_text("utf-8"))
        self.assertEqual([e["path"] for e in index], ["core.md", "net.md"])
        self.assertFalse((self.repo / "shards").exists())
        self.assertEqual(self.branch(), self.run_branch)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertEqual(sh(self.repo, "git", "branch", "--list", "shard/*"), "")

    def test_shard_writing_outside_its_folder_is_refused(self):
        self.add("a-net")
        self.commit("facts/ledger.jsonl", '{"id":"X"}\n', self.wt("a-net"))
        rc, _, err = run("shard", "merge", "--repo", str(self.repo))
        self.assertEqual(rc, 2)
        self.assertIn("shards/a-net/ の外", err)
        self.assertFalse((self.repo / "facts" / "ledger.jsonl").exists())

    def test_duplicate_fact_ids_across_shards_are_refused(self):
        self.add("a", "b")
        self.commit("shards/a/facts/f.jsonl", '{"id":"F-1"}\n', self.wt("a"))
        self.commit("shards/b/facts/f.jsonl", '{"id":"F-1"}\n', self.wt("b"))
        rc, _, err = run("shard", "merge", "--repo", str(self.repo))
        self.assertEqual(rc, 2)
        self.assertIn("ぶつかりました: F-1", err)


FAKE_CLAUDE = """
import json, os, sys
mode = os.environ.get("FAKE_MODE", "ok")
info = {"argv": sys.argv[1:], "cwd": os.getcwd(), "key": "ANTHROPIC_API_KEY" in os.environ,
        "stdin": sys.stdin.read(), "watchdog": os.environ.get("CLAUDE_CODE_RETRY_WATCHDOG")}
def emit(obj):
    print(json.dumps(obj))
emit({"type": "system", "subtype": "init", "session_id": "s1"})
usage = {"input_tokens": 100, "output_tokens": 20, "cache_creation_input_tokens": 300, "cache_read_input_tokens": 600}
if mode == "ok":
    emit({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(info),
          "total_cost_usd": 0.01, "usage": usage, "num_turns": 2, "duration_ms": 5, "duration_api_ms": 4,
          "session_id": "s1"})
    sys.exit(0)
if mode == "usage_limit":
    emit({"type": "system", "subtype": "api_retry", "attempt": 1, "max_retries": 10, "retry_delay_ms": 1000,
          "error_status": 429, "error": "rate_limit", "usage_limit": {"resets_at": 1800000000}})
    emit({"type": "result", "subtype": "success", "is_error": True, "result": "limit", "session_id": "s1"})
elif mode == "session_limit_text":
    emit({"type": "result", "subtype": "success", "is_error": True,
          "result": "You've hit your session limit · resets 3:45pm", "session_id": "s1"})
elif mode == "auth":
    emit({"type": "system", "subtype": "api_retry", "attempt": 1, "max_retries": 10, "retry_delay_ms": 1000,
          "error_status": 401, "error": "authentication_failed"})
    emit({"type": "result", "subtype": "success", "is_error": True, "result": "auth", "session_id": "s1"})
sys.exit(1)
"""


class AskCase(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        self.init()
        self.prompt = self.tmp / "prompt.txt"
        self.prompt.write_text("要約して", encoding="utf-8")
        fake = self.tmp / "fake_claude.py"
        fake.write_text(FAKE_CLAUDE, encoding="utf-8")
        os.environ["ATLAS_CLAUDE_CMD"] = f'"{sys.executable}" "{fake}"'
        os.environ["ANTHROPIC_API_KEY"] = "sk-test"
        os.environ.pop("CLAUDE_CODE_RETRY_WATCHDOG", None)
        os.environ["FAKE_MODE"] = "ok"

    def ask(self, *extra: str) -> tuple[int, dict, str]:
        rc, out, err = self.r("ask", "--prompt-file", str(self.prompt), *extra)
        return rc, (json.loads(json.loads(out)["result"]) if rc == 0 else {}), err

    def units(self) -> list[dict]:
        path = self.repo / "runs" / f"setup-20261219-{self.sha7}" / "units.jsonl"
        return [json.loads(x) for x in path.read_text("utf-8").splitlines()] if path.is_file() else []

    def state(self) -> dict:
        return json.loads((self.source / ".git" / atlas_run.STATE_FILE).read_text("utf-8"))


class AskTest(AskCase):
    def test_subscription_call(self):
        rc, got, err = self.ask()
        self.assertEqual(rc, 0, err)
        self.assertNotIn("--bare", got["argv"])
        self.assertFalse(got["key"])
        self.assertEqual(got["watchdog"], "1")
        self.assertEqual(got["stdin"], "要約して")
        self.assertIn("--permission-mode", got["argv"])
        self.assertIn("stream-json", got["argv"])
        # 読めるのは渡した場所の下だけ（道具の名前だけを許すと、ほかの場所も読める。#153）
        source = self.source.resolve() / ".git" / "atlas-work" / "source"
        [allowed] = [got["argv"][i + 1] for i, a in enumerate(got["argv"]) if a == "--allowedTools"]
        rules = allowed.split(",")
        self.assertEqual(len(rules), 2)
        self.assertTrue(rules[0].startswith(f"Read(/{source.as_posix()}/") and rules[0].endswith("/**)"), rules)
        self.assertEqual(rules[1], f"Read(/{self.repo.resolve().as_posix()}/**)")
        self.assertEqual(got["argv"][got["argv"].index("--tools") + 1], "Read,Grep,Glob")
        # 呼ぶ機械の設定と MCP を混ぜない（#154）
        self.assertEqual(got["argv"][got["argv"].index("--setting-sources") + 1], "")
        self.assertIn("--strict-mcp-config", got["argv"])
        # 作業ディレクトリは解析対象でも調査リポジトリでもない
        cwd = Path(got["cwd"]).resolve()
        self.assertNotEqual(cwd, self.source.resolve())
        self.assertNotEqual(cwd, self.repo.resolve())
        # 毎回同じ空のディレクトリ（パスが前置きに入るので、変わるとキャッシュが効かない。#17）
        self.assertEqual(cwd, (self.source / ".git" / "atlas-work" / "cwd").resolve())
        self.assertEqual(Path(self.ask()[1]["cwd"]).resolve(), cwd)
        self.assertIn("--exclude-dynamic-system-prompt-sections", got["argv"])

    def test_files_read_by_the_tools_have_secrets_hidden(self):
        """自分で Read するファイルは送る前の伏せ字を通らないので、伏せた写しを読ませる（#153・#27）。"""
        key = "AKIA" + "Q" * 16
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)
        self.team_commit(".env", f"A=1\nKEY={key}\nB=2\n")
        with mock.patch.dict(os.environ, {"ATLAS_TODAY": "20261220"}):
            self.assertEqual(self.r("start", "setup")[0], 0)
        rc, got, err = self.ask()
        self.assertEqual(rc, 0, err)
        root = Path(got["argv"][got["argv"].index("--add-dir") + 1])
        self.assertEqual((root / ".env").read_text("utf-8"), "A=1\nKEY=[REDACTED:aws-access-key]\nB=2\n")
        self.assertTrue((root / "src" / "main.c").is_file())
        original = next((self.source / ".git" / "atlas-work" / "source").glob("*/.env"))
        self.assertIn(key, original.read_text("utf-8"))  # 根拠の検査に使う写しは変えない
        again = self.ask()[1]["argv"]
        self.assertEqual(Path(again[again.index("--add-dir") + 1]), root)  # 同じ断面なら使い回す

    def test_paths_that_break_permission_rules_get_no_rule(self):
        """規則に書けないパスは --add-dir だけで読ませる（裸の Read は許さない。どこでも読めてしまう）。"""
        self.assertEqual(atlas_run.read_rules([Path("/tmp/a (1)"), Path("/tmp/b")]), ["Read(//tmp/b/**)"])

    def test_shards_do_not_share_the_working_directory(self):
        """並べて走る区画が、互いの作業ディレクトリを消さない（#154）。"""
        here = atlas_run.session_dir(self.repo)
        (here / "CLAUDE.md").write_text("x", encoding="utf-8")
        inode = here.stat().st_ino
        with mock.patch.object(atlas_run, "own_dir", lambda repo: repo / "shards" / "a"):
            shard = atlas_run.session_dir(self.repo)
        self.assertNotEqual(shard, here)
        self.assertTrue((here / "CLAUDE.md").exists())
        self.assertEqual(atlas_run.session_dir(self.repo).stat().st_ino, inode)  # 置き場は消さずに中身だけ片付ける
        self.assertEqual(list(here.iterdir()), [])

    def test_api_call_uses_bare(self):
        cfg = self.repo / "atlas.config.env"
        cfg.write_text(cfg.read_text("utf-8").replace("ATLAS_AUTH=subscription", "ATLAS_AUTH=api"), encoding="utf-8")
        sh(self.repo, "git", "commit", "-q", "-am", "use api")
        rc, got, err = self.ask()
        self.assertEqual(rc, 0, err)
        self.assertIn("--bare", got["argv"])
        self.assertTrue(got["key"])

    def test_target_agent_config_is_left_out_of_the_snapshot(self):
        # 解析対象の .claude/・.mcp.json は断面の写しに入れない。止まらずに読め、確認なしに走ることもない（#65）
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)
        self.team_commit(".claude/settings.json", "{}")
        self.team_commit("sub/.mcp.json", "{}")
        with mock.patch.dict(os.environ, {"ATLAS_TODAY": "20261220"}):
            self.assertEqual(self.r("start", "setup")[0], 0)
        rc, got, err = self.ask()
        self.assertEqual(rc, 0, err)
        export = Path(got["argv"][got["argv"].index("--add-dir") + 1])
        self.assertTrue((export / "src" / "main.c").is_file())
        self.assertFalse((export / ".claude").exists())
        self.assertFalse((export / "sub" / ".mcp.json").exists())

    def test_refuses_an_extra_folder_with_agent_config(self):
        extra = self.tmp / "extra"
        (extra / ".claude").mkdir(parents=True)
        rc, _, err = self.ask("--add-dir", str(extra))
        self.assertEqual(rc, 2)
        self.assertIn(".claude", err)

    def test_generator_reads_a_snapshot_without_the_atlas_folder(self):
        rc, got, err = self.ask()
        self.assertEqual(rc, 0, err)
        dirs = [Path(got["argv"][i + 1]) for i, a in enumerate(got["argv"]) if a == "--add-dir"]
        export = dirs[0]
        self.assertTrue((export / "src" / "main.c").is_file())
        self.assertFalse((export / atlas_run.ATLAS_DIR).exists())  # 以前の走行の成果は読めない
        self.assertNotEqual(export.resolve(), self.source.resolve())

    def test_not_on_mainline(self):
        sh(self.repo, "git", "switch", "-q", "atlas/legacy")
        rc, _, err = self.ask()
        self.assertEqual(rc, 2)
        self.assertIn("本線では作業しません", err)


class UsageTest(AskCase):
    def test_unit_usage_is_recorded_and_not_redone(self):
        rc, _, err = self.ask("--unit", "mod/net", "--context-sha256", "abc", "--input-fingerprint", "fp1")
        self.assertEqual(rc, 0, err)
        [rec] = self.units()
        self.assertEqual((rec["unit"], rec["status"], rec["cost_usd"]), ("mod/net", "done", 0.01))
        self.assertEqual(rec["usage"]["input_tokens"], 100)
        self.assertEqual((rec["context_sha256"], rec["input_fingerprint"]), ("abc", "fp1"))
        rc, _, err = self.ask("--unit", "mod/net")
        self.assertEqual(rc, 2)
        self.assertIn("もう終わっています", err)
        self.assertEqual(self.ask("--unit", "mod/net", "--redo")[0], 0)
        rc, out, _ = run("units", "report", "--repo", str(self.repo))
        report = json.loads(out)
        self.assertEqual(report["calls"], 2)
        self.assertEqual(report["tokens"]["input_tokens"], 200)

    def test_usage_metrics_are_recorded_in_a_fixed_shape(self):
        self.assertEqual(self.ask("--unit", "mod/net")[0], 0)
        [rec] = self.units()
        self.assertEqual(
            rec["metrics"],
            {
                "input_tokens": 100,
                "cache_creation_input_tokens": 300,
                "cache_read_input_tokens": 600,
                "output_tokens": 20,
                "duration_ms": 5,
                "duration_api_ms": 4,
                "num_turns": 2,
                "usage_reported": True,
            },
        )
        rc, out, _ = run("units", "report", "--repo", str(self.repo))
        report = json.loads(out)
        gen = report["metrics"]["generate"]
        self.assertEqual((gen["calls"], gen["cache_read_input_tokens"], gen["duration_ms"]), (1, 600, 5))
        self.assertEqual(gen["cache_hit_ratio"], 0.6)  # 600 / (100 + 300 + 600)
        self.assertEqual(report["metrics"]["verify"]["calls"], 0)
        self.assertIsNone(report["metrics"]["verify"]["cache_hit_ratio"])
        self.assertEqual(report["per_generated_unit"]["units"], 1)
        self.assertEqual(report["per_generated_unit"]["output_tokens"], 20)

    def test_averages_count_only_the_units_they_divide_by(self):
        """ほかの単位の検証や、終わらなかった単位の失敗を、1 単位あたりの平均に混ぜない（#157）。"""
        self.assertEqual(self.ask("--unit", "mod/net")[0], 0)
        [rec] = self.units()
        branch = atlas_run.current_branch(self.repo)
        for extra in (
            {"phase": "generate", "status": "failed"},  # 同じ単位のやり直しは数える
            {"phase": "verify", "status": "verified"},
            {"unit": "other", "phase": "verify", "status": "verified"},
            {"unit": "gave-up", "phase": "generate", "status": "failed"},
        ):
            atlas_run.append_unit(self.repo, branch, {**rec, "cost_usd": 0.5, **extra})
        rc, out, err = run("units", "report", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        avg, first = json.loads(out)["per_generated_unit"], float(rec.get("cost_usd") or 0)
        self.assertEqual((avg["units"], avg["calls"], avg["output_tokens"]), (1, 3, 60))
        self.assertAlmostEqual(avg["cost_usd_estimate"], first + 1.0, places=5)
        self.assertEqual(avg["cache_hit_ratio"], 0.6)

    def test_usage_missing_is_counted_not_guessed(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "usage_limit"}):
            self.ask("--unit", "mod/net")
        [rec] = self.units()
        self.assertFalse(rec["metrics"]["usage_reported"])
        self.assertIsNone(rec["metrics"]["duration_ms"])
        self.assertEqual(rec["metrics"]["cache_read_input_tokens"], 0)
        # metrics の無い古い記録も、残っている usage から集計できる
        old = {"unit": "x", "status": "done", "usage": {"input_tokens": 7}, "duration_ms": 3}
        self.assertEqual(atlas_run.record_metrics(old)["input_tokens"], 7)
        self.assertEqual(atlas_run.summarize_metrics([old])["duration_ms"], 3)

    def test_pending_units_from_plan(self):
        self.assertEqual(self.ask("--unit", "a")[0], 0)
        plan = self.tmp / "units.txt"
        plan.write_text("# 単位\na\nb\nc\nb\n", encoding="utf-8")
        rc, out, _ = run("units", "pending", "--repo", str(self.repo), "--plan", str(plan))
        self.assertEqual((rc, out.splitlines()), (0, ["a\tverify", "b\tgenerate", "c\tgenerate"]))


class ResumeTest(AskCase):
    def test_resume_lists_unfinished_planned_units_only(self):
        # 検証まで終わった単位は続けない。計画にあって一度も始めていない単位は続ける（#51）
        runs = self.repo / "runs" / f"setup-20261219-{self.sha7}" / "units.jsonl"
        rows = [
            {"unit": "u-verified", "phase": "generate", "status": "done", "input_fingerprint": "f"},
            {"unit": "u-verified", "phase": "verify", "status": "verified"},
            {"unit": "u-done", "phase": "generate", "status": "done", "input_fingerprint": "f"},
        ]
        runs.parent.mkdir(parents=True, exist_ok=True)
        runs.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        planned = self.repo / "01-plan" / "units"
        planned.mkdir(parents=True, exist_ok=True)
        for u in ("u-verified", "u-new"):
            (planned / f"{u}.json").write_text(json.dumps(definition(u)), encoding="utf-8")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "records")
        state = self.state()
        state["runs"][self.branch()].update(status="paused", paused_at="2026-01-01T00:00:00+00:00")
        (self.source / ".git" / atlas_run.STATE_FILE).write_text(json.dumps(state), encoding="utf-8")
        rc, out, err = self.r("resume", "--now")
        self.assertEqual(rc, 0, err)
        self.assertEqual(
            [x for x in out.splitlines() if x.startswith("pending")],
            ["pending u-done\tverify", "pending u-new\tgenerate"],
        )

    def test_usage_limit_pauses_discards_partial_and_resumes(self):
        os.environ["FAKE_MODE"] = "usage_limit"
        (self.repo / "facts" / "partial.jsonl").write_text('{"id":"half"}\n', encoding="utf-8")
        rc, _, err = self.ask("--unit", "u1")
        self.assertEqual(rc, atlas_run.EXIT_PAUSED, err)
        self.assertFalse((self.repo / "facts" / "partial.jsonl").exists())  # 書きかけは捨てる
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertEqual(self.units()[-1]["status"], "paused")
        run_state = self.state()["runs"][self.branch()]
        self.assertEqual((run_state["status"], run_state["resets_at"]), ("paused", 1800000000))
        # 戻る時刻の前は再開しない
        os.environ["ATLAS_NOW"] = "2027-01-15T00:00:00+00:00"
        rc, _, err = self.r("resume")
        self.assertEqual(rc, atlas_run.EXIT_PAUSED)
        self.assertIn("以降に続けます", err)
        os.environ["ATLAS_NOW"] = "2027-01-15T08:00:01+00:00"
        rc, out, err = self.r("resume")
        self.assertEqual(rc, 0, err)
        self.assertIn("pending u1", out)
        self.assertEqual(self.state()["runs"][self.branch()]["status"], "active")
        os.environ["FAKE_MODE"] = "ok"
        self.assertEqual(self.ask("--unit", "u1")[0], 0)
        self.assertEqual([u["status"] for u in self.units()], ["paused", "done"])

    def test_limit_without_reset_time_uses_fixed_interval(self):
        os.environ["FAKE_MODE"] = "session_limit_text"
        self.assertEqual(self.ask("--unit", "u1")[0], atlas_run.EXIT_PAUSED)
        paused_at = self.state()["runs"][self.branch()]["paused_at"]
        later = atlas_run._dt.datetime.fromisoformat(paused_at) + atlas_run._dt.timedelta(seconds=1799)
        os.environ["ATLAS_NOW"] = later.isoformat()
        self.assertEqual(self.r("resume")[0], atlas_run.EXIT_PAUSED)
        self.assertEqual(self.r("resume", "--now")[0], 0)

    def test_authentication_failure_is_not_resumable(self):
        os.environ["FAKE_MODE"] = "auth"
        rc, _, err = self.ask("--unit", "u1")
        self.assertEqual(rc, atlas_run.EXIT_REFUSED)
        self.assertIn("authentication_failed", err)
        self.assertEqual(self.state()["runs"][self.branch()]["status"], "active")
        self.assertEqual(self.units()[-1]["status"], "failed")

    def test_resume_skips_merged_and_abandoned_runs(self):
        self.commit(atlas_run.LOCK_FILE, "{}")
        self.assertEqual(self.r("finish")[0], 0)
        rc, _, err = self.r("resume")
        self.assertEqual(rc, 2)
        self.assertIn("続きから走らせる走行がありません", err)

    def test_resume_returns_to_paused_branch_from_mainline(self):
        os.environ["FAKE_MODE"] = "usage_limit"
        branch = self.branch()
        self.assertEqual(self.ask("--unit", "u1")[0], atlas_run.EXIT_PAUSED)
        sh(self.repo, "git", "switch", "-q", "atlas/legacy")
        self.assertEqual(self.r("resume", "--now")[0], 0)
        self.assertEqual(self.branch(), branch)

    def test_resume_never_discards_the_users_edits(self):
        """人のブランチの未コミットの変更と、解析対象のファイルの変更は捨てない（SB-5。#164）。"""
        os.environ["FAKE_MODE"] = "usage_limit"
        branch = self.branch()
        self.assertEqual(self.ask("--unit", "u1")[0], atlas_run.EXIT_PAUSED)
        sh(self.source, "git", "switch", "-q", "main")
        main_c = self.source / "src" / "main.c"
        note = self.source / "note.txt"
        main_c.write_text("edited\n", encoding="utf-8")
        note.write_text("memo\n", encoding="utf-8")
        shutil.copytree(self.tool_copy(), self.repo, dirs_exist_ok=True)  # main には置き場が無い
        rc, _, err = self.r("resume", "--now")
        self.assertEqual(rc, 2, err)
        self.assertEqual((main_c.read_text("utf-8"), note.read_text("utf-8")), ("edited\n", "memo\n"))
        self.assertEqual(self.branch(), "main")
        shutil.rmtree(self.repo)
        sh(self.source, "git", "stash", "-q")
        sh(self.source, "git", "switch", "-q", branch)
        sh(self.source, "git", "stash", "pop", "-q")
        half = self.repo / "facts" / "half.jsonl"
        half.write_text("{}\n", encoding="utf-8")
        rc, _, err = self.r("resume", "--now")
        self.assertEqual(rc, 2)
        self.assertIn("解析対象に未コミットの変更", err)
        self.assertEqual((main_c.read_text("utf-8"), half.exists()), ("edited\n", True))
        sh(self.source, "git", "restore", "src/main.c")
        self.assertEqual(self.r("resume", "--now")[0], 0)
        self.assertFalse(half.exists())  # 置き場の書きかけは、これまでどおり捨てて続ける
        self.assertEqual(note.read_text("utf-8"), "memo\n")

    def tool_copy(self) -> Path:
        out = self.tmp / "copy"
        for rel in (atlas_run.CONFIG_FILE,):
            text = sh(self.source, "git", "show", f"atlas/legacy:codebase-atlas/{rel}")
            out.mkdir(exist_ok=True)
            (out / rel).write_text(text + "\n", encoding="utf-8")
        return out


class MainlineBoundaryTest(RunnerCase):
    """本線の検査は、導入のコミットを件名ではなく木の中身で見分ける（#159）。"""

    def setUp(self) -> None:
        super().setUp()
        self.init()
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)

    def check(self) -> tuple[int, str]:
        rc, out, _ = self.r("check-mainline")
        return rc, out

    def test_a_forged_init_subject_does_not_hide_earlier_commits(self):
        self.assertEqual(self.check()[0], 0)
        self.commit("facts/evil.jsonl", "{}\n")
        sh(self.repo, "git", "commit", "-q", "--allow-empty", "-m", "atlas: init legacy")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("facts/evil.jsonl", out)

    def test_removing_and_reinstalling_does_not_hide_earlier_commits(self):
        self.commit("facts/evil.jsonl", "{}\n")
        sh(self.source, "git", "rm", "-q", "-r", atlas_run.ATLAS_DIR)
        sh(self.source, "git", "commit", "-q", "-m", "remove")
        sh(self.source, "git", "checkout", "HEAD~1", "--", atlas_run.ATLAS_DIR)
        sh(self.source, "git", "commit", "-q", "-m", "atlas: init legacy")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("facts/evil.jsonl", out)

    def test_renaming_before_the_removal_does_not_hide_earlier_commits(self):
        self.commit("facts/evil.jsonl", "{}\n")
        config = self.repo / atlas_run.CONFIG_FILE
        kept = config.read_text("utf-8")
        self.commit(atlas_run.CONFIG_FILE, kept.replace("ATLAS_NAME=legacy", "ATLAS_NAME=zz"))
        sh(self.source, "git", "rm", "-q", "-r", atlas_run.ATLAS_DIR)
        sh(self.source, "git", "commit", "-q", "-m", "remove")
        sh(self.source, "git", "checkout", "HEAD~1", "--", atlas_run.ATLAS_DIR)
        self.commit(atlas_run.CONFIG_FILE, kept)
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("facts/evil.jsonl", out)

    def test_a_removed_investigation_can_be_installed_again_under_its_name(self):
        """元のブランチに取り込んだ後で消した調査を、同じ名前で導入し直せる。"""
        sh(self.source, "git", "switch", "-q", "main")
        sh(self.source, "git", "merge", "-q", "atlas/legacy")
        sh(self.source, "git", "rm", "-q", "-r", atlas_run.ATLAS_DIR)
        sh(self.source, "git", "commit", "-q", "-m", "remove")
        sh(self.source, "git", "branch", "-q", "-D", "atlas/legacy")
        self.init()
        self.assertEqual(self.check(), (0, self.check()[1]))

    def test_an_unreadable_unit_list_is_a_problem_not_a_crash(self):
        self.commit(atlas_run.UNITS_FILE, "<<<<<<< ours\n")
        self.commit(atlas_run.atlas_review.STATUS_FILE, "{}\n")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn(f"{atlas_run.UNITS_FILE} が読めません", out)


class ExternalCommandTest(RunnerCase):
    """解析対象の設定の外部コマンドを、差分とコミットで動かさない（#160）。"""

    def test_diff_drivers_do_not_run(self):
        marker = self.tmp / "ran"
        script = self.tmp / "drv.sh"
        script.write_text(f"#!/bin/sh\ntouch '{marker}'\ncat\n", encoding="utf-8")
        script.chmod(0o755)
        (self.source / ".gitattributes").write_text("*.c diff=evil\n*.json filter=evil\n", encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "attrs")
        base = sh(self.source, "git", "rev-parse", "HEAD")
        for key in ("diff.external", "diff.evil.textconv", "filter.evil.clean", "filter.evil.smudge"):
            sh(self.source, "git", "config", key, str(script))
        self.sha7 = sh(self.source, "git", "rev-parse", "--short=7", "HEAD")
        self.init()
        self.commit("facts/x.json", "{}\n")
        self.assertFalse(marker.exists())  # 置き場のファイルにはフィルタを掛けない
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)
        sh(self.source, "git", "switch", "-q", "main")
        self.commit("src/main.c", "int main(void) { return 1; }\n", where=self.source)
        head = sh(self.source, "git", "rev-parse", "HEAD")
        sh(self.source, "git", "switch", "-q", "atlas/legacy")
        text = atlas_run.git(self.source, "diff", f"{base}...{head}")
        self.assertIn("+int main(void) { return 1; }", text)
        self.assertFalse(marker.exists())

    def test_a_claude_link_is_left_out_of_the_snapshot(self):
        for path in (".claude", "sub/.claude", ".claude/settings.json", "sub/.mcp.json"):
            self.assertTrue(atlas_run.excluded_ai_config(path), path)
        self.assertFalse(atlas_run.excluded_ai_config("src/claude.c"))


class RecordOrderTest(RunnerCase):
    def test_records_across_runs_are_read_in_time_order(self):
        self.init()
        for run_name, status, at in (
            ("update-20261220-aaaaaaa", "done", "2026-12-20T00:00:00+00:00"),
            ("explore-20261225-bbbbbbb", "invalid", "2026-12-25T00:00:00+00:00"),
        ):
            path = self.repo / "runs" / run_name / "units.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"unit": "mod/a", "status": status, "at": at}) + "\n", encoding="utf-8")
        records = atlas_run.all_unit_records(self.repo, "mod/a")
        self.assertEqual([r["status"] for r in records], ["done", "invalid"])  # 名前の順なら逆になる
        self.assertEqual(atlas_run.unit_state(records)["gen"], "invalid")


class QueueTest(AskCase):
    def add(self, *argv: str) -> str:
        rc, out, err = run("queue", "add", "--repo", str(self.repo), *argv)
        self.assertEqual(rc, 0, err)
        return out.strip()

    def test_add_resolve_and_list_are_deterministic(self):
        qid = self.add(
            "decision",
            "--subject",
            "ネットワーク層を分母に入れるか",
            "--candidate",
            "入れる",
            "--candidate",
            "外す",
            "--recommend",
            "入れる",
            "--evidence",
            "src/net.c:10",
            "--unit",
            "mod/net",
        )
        self.assertTrue(qid.startswith("DQ-"))
        self.assertEqual(
            self.add(
                "decision", "--subject", "ネットワーク層を分母に入れるか", "--candidate", "入れる", "--unit", "mod/net"
            ),
            f"exists {qid}",
        )
        vid = self.add("verification", "--subject", "F-1 の根拠が実在するか")
        self.assertTrue(vid.startswith("VQ-"))
        rc, _, err = run("queue", "resolve", "--repo", str(self.repo), qid, "--choice", "入れる", "--by", "reviewer")
        self.assertEqual(rc, 0, err)
        rc, _, err = run("queue", "resolve", "--repo", str(self.repo), qid, "--choice", "外す", "--by", "reviewer")
        self.assertEqual(rc, 2)
        self.assertEqual(run("queue", "list", "--repo", str(self.repo))[0], 0)
        first = (self.repo / "queue" / "README.md").read_text("utf-8")
        self.assertIn("判断待ち（Decision Queue）: 未決 0 件 / 決着 1 件", first)
        self.assertIn("未検証（Verification Queue）: 未決 1 件 / 決着 0 件", first)
        self.assertEqual(run("queue", "list", "--repo", str(self.repo))[0], 0)
        self.assertEqual((self.repo / "queue" / "README.md").read_text("utf-8"), first)

    def test_order_of_lines_does_not_change_the_list(self):
        qid = self.add("decision", "--subject", "s", "--candidate", "a")
        run("queue", "resolve", "--repo", str(self.repo), qid, "--choice", "a", "--by", "r")
        path = self.repo / atlas_run.QUEUE_FILES["decision"]
        events = atlas_run.queue_events(self.repo, "decision")
        before = atlas_run.queue_items(events)
        path.write_text("".join(atlas_run.dumps_line(e) + "\n" for e in reversed(events)), encoding="utf-8")
        self.assertEqual(atlas_run.queue_items(atlas_run.queue_events(self.repo, "decision")), before)

    def test_pipes_and_newlines_do_not_break_the_table(self):
        self.add("decision", "--subject", "戻り値は int | null か\n二行目", "--candidate", "A | B", "--candidate", "C")
        self.assertEqual(run("queue", "list", "--repo", str(self.repo))[0], 0)
        text = (self.repo / "queue" / "README.md").read_text("utf-8")
        row = next(line for line in text.splitlines() if line.startswith("| DQ-"))
        self.assertIn("int \\| null か<br>二行目", row)
        self.assertIn("A \\| B / C", row)
        self.assertEqual(len(re.findall(r"(?<!\\)\|", row)), 7)  # 6 列の区切りだけ

    def test_a_resolved_item_that_comes_back_is_reopened(self):
        qid = self.add("decision", "--subject", "s", "--candidate", "a", "--evidence", "src/a.c:1")
        rc, _, err = run("queue", "resolve", "--repo", str(self.repo), qid, "--choice", "a", "--by", "r")
        self.assertEqual(rc, 0, err)
        self.assertEqual(
            self.add("decision", "--subject", "s", "--candidate", "a", "--evidence", "src/a.c:9"), f"reopened {qid}"
        )
        item = atlas_run.queue_items(atlas_run.queue_events(self.repo, "decision"))[qid]
        self.assertIsNone(item["resolution"])
        self.assertEqual(item["evidence"], ["src/a.c:9"])
        self.assertEqual(self.add("decision", "--subject", "s", "--candidate", "a"), f"exists {qid}")
        rc, _, err = run("queue", "resolve", "--repo", str(self.repo), qid, "--choice", "b", "--by", "r")
        self.assertEqual(rc, 0, err)  # 開き直した問いは、もう一度決められる
        item = atlas_run.queue_items(atlas_run.queue_events(self.repo, "decision"))[qid]
        self.assertEqual(item["resolution"]["choice"], "b")

    def test_queue_events_are_committed_on_the_run_branch(self):
        self.finish_setup_and_plan()
        self.assertEqual(self.r("start", "explore")[0], 0)
        qid = self.add("decision", "--subject", "s", "--candidate", "a")
        rc, _, err = run("queue", "resolve", "--repo", str(self.repo), qid, "--choice", "a", "--by", "r")
        self.assertEqual(rc, 0, err)
        status = sh(self.repo, "git", "status", "--porcelain", "--", "queue")
        self.assertEqual(status, "")  # 次の単位が書きかけを捨てても、キューは残る
        log = sh(self.repo, "git", "log", "--format=%s", "-2").split()
        self.assertIn(f"{qid}", " ".join(log))

    def test_decision_needs_candidates(self):
        rc, _, err = run("queue", "add", "--repo", str(self.repo), "decision", "--subject", "s")
        self.assertEqual(rc, 2)
        self.assertIn("候補", err)


class ShardWorkTest(AskCase):
    def test_shard_records_stay_in_its_folder_and_are_assembled(self):
        self.finish_setup_and_plan()
        self.assertEqual(self.r("start", "explore")[0], 0)
        branch = self.branch()
        self.assertEqual(run("shard", "add", "--repo", str(self.repo), "net")[0], 0)
        wt = self.repo / atlas_run.SHARD_DIR / "net" / atlas_run.ATLAS_DIR
        rc, _, err = run("ask", "--repo", str(wt), "--prompt-file", str(self.prompt), "--unit", "mod/net")
        self.assertEqual(rc, 0, err)
        rc, qid, err = run("queue", "add", "--repo", str(wt), "decision", "--subject", "s", "--candidate", "a")
        self.assertEqual(rc, 0, err)
        self.assertTrue((wt / "shards" / "net" / "units.jsonl").is_file())
        self.assertTrue((wt / "shards" / "net" / "queue" / "decisions.jsonl").is_file())
        sh(wt, "git", "add", "-A")
        sh(wt, "git", "commit", "-q", "-m", "net unit")
        rc, _, err = run("shard", "merge", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        units = (self.repo / "runs" / branch.rsplit("/", 1)[-1] / "units.jsonl").read_text("utf-8")
        self.assertIn('"unit":"mod/net"', units)
        self.assertIn(qid.strip(), (self.repo / "queue" / "decisions.jsonl").read_text("utf-8"))


class IdTest(RunnerCase):
    def test_same_input_same_id(self):
        a = atlas_run.make_id("fact", "net", "fact:src/net.c:connect")
        self.assertEqual(a, atlas_run.make_id("fact", "net", "fact:src/net.c:connect"))
        self.assertEqual(a, atlas_run.make_id("fact", "net", "  fact:src/net.c:connect "))  # 空白の揺れ
        self.assertRegex(a, r"^F-net-[0-9a-f]{10}$")
        # 区画や種類が違えば、同じ鍵でもぶつからない
        self.assertNotEqual(a, atlas_run.make_id("fact", "core", "fact:src/net.c:connect"))
        self.assertNotEqual(a, atlas_run.make_id("aik", "net", "fact:src/net.c:connect"))
        rc, out, _ = run("id", "aik", "--part", "net", "--key", "module:src/net")
        self.assertEqual((rc, out.strip()), (0, atlas_run.make_id("aik", "net", "module:src/net")))

    def write_bundle(self, base: Path, part: str) -> tuple[str, str]:
        fid = atlas_run.make_id("fact", part, f"fact:src/{part}.c")
        aid = atlas_run.make_id("aik", part, f"module:src/{part}")
        facts = base / "shards" / part / "facts" / "f.jsonl"
        facts.parent.mkdir(parents=True, exist_ok=True)
        facts.write_text(json.dumps({"id": fid}) + "\n", encoding="utf-8")
        item = base / "shards" / part / "ai-knowledge" / "items" / f"{aid}.md"
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_text(
            f"---\nid: {aid}\ntype: module\nderived-from: [{fid}]\nunits:\n  - UNIT-all-review\n---\n本文\n",
            encoding="utf-8",
        )
        return fid, aid

    def test_ids_survive_parallel_merge_and_regeneration(self):
        self.init()
        self.finish_setup_and_plan()
        self.commit(atlas_run.UNITS_FILE, json.dumps({"id": "UNIT-all-review"}) + "\n")  # 本線の review/ に置ける
        self.assertEqual(self.r("start", "explore")[0], 0)
        self.assertEqual(run("shard", "add", "--repo", str(self.repo), "net", "core")[0], 0)
        ids = {}
        for part in ("net", "core"):
            wt = self.repo / atlas_run.SHARD_DIR / part / atlas_run.ATLAS_DIR
            ids[part] = self.write_bundle(wt, part)
            sh(wt, "git", "add", "-A")
            sh(wt, "git", "commit", "-q", "-m", part)
        self.assertEqual(run("shard", "merge", "--repo", str(self.repo))[0], 0)
        rc, out, _ = self.r("check-ids")
        self.assertEqual(rc, 0, out)
        index = json.loads((self.repo / "ai-knowledge" / "index.json").read_text("utf-8"))
        self.assertEqual(sorted(e["id"] for e in index), sorted(ids[p][1] for p in ids))
        # 同じ単位を作り直しても、ID は同じ
        self.assertEqual(self.write_bundle(self.tmp / "again", "net"), ids["net"])

    def test_check_finds_duplicates_and_unresolved_references(self):
        self.init()
        fid = atlas_run.make_id("fact", "all", "fact:a")
        self.commit("facts/ledger.jsonl", json.dumps({"id": fid}) + "\n" + json.dumps({"id": fid}) + "\n")
        self.commit(
            "ai-knowledge/items/a.md",
            "---\nid: AIK-all-x\nderived-from: [F-all-missing, " + fid + "]\nunits: [UNIT-all-none]\n---\n"
            "[[HK-all-nowhere]] を見る\n",
        )
        self.commit("human-knowledge/b.md", "---\nid: AIK-all-x\n---\n")
        self.commit("review/status.jsonl", json.dumps({"unit": "UNIT-all-none", "status": "confirmed"}) + "\n")
        rc, out, _ = self.r("check-ids")
        self.assertEqual(rc, 1)
        self.assertIn("重複しています: " + fid, out)
        self.assertIn("重複しています: AIK-all-x", out)
        self.assertIn("台帳にありません: F-all-missing", out)
        self.assertIn("[[HK-all-nowhere]]", out)
        self.assertIn("review/status.jsonl:1", out)
        self.assertNotIn("台帳にありません: " + fid, out)

    def test_bad_part_name_is_refused(self):
        rc, _, err = run("id", "fact", "--part", "Net_1", "--key", "k")
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
