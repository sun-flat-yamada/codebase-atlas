"""tools/atlas_run.py（コードベース調査ワークフローの入口）の単体テスト（#49）。

合成の題材（一時ディレクトリに作る小さな git リポジトリ）で、初期化の 2 段・走行の開始・節目の取り込み・
本線への直接コミットの検出・解析対象に .claude/ があるときの拒否・区画の統合を確かめる。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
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
}


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(args, cwd=str(cwd), check=True, capture_output=True, text=True).stdout.strip()


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = atlas_run.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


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
        self.repo = self.tmp / "legacy-atlas"

    # ---- 手順の部品 ----
    def init(self) -> None:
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

    def finish_setup_and_plan(self) -> None:
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": ["default"]}))
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.commit(atlas_run.PLAN_FILE, "# 調査計画\n")
        rc, _, err = self.r("approve-plan", "--by", "reviewer")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.r("finish")[0], 0)


class InitTest(RunnerCase):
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
        self.assertEqual(mainline_log, "atlas: init legacy")
        # 解析対象は変えない
        self.assertEqual(sh(self.source, "git", "status", "--porcelain"), "")

    def test_init_refuses_dirty_source(self):
        (self.source / "src" / "main.c").write_text("int main(void) { return 1; }\n", encoding="utf-8")
        rc, _, err = run("init", str(self.source), "legacy")
        self.assertEqual(rc, 2)
        self.assertIn("未コミットの変更", err)
        self.assertFalse(self.repo.exists())

    def test_init_refuses_nested_repository(self):
        rc, _, err = run("init", str(self.source), "legacy", "--repo", str(self.source / "atlas"))
        self.assertEqual(rc, 2)
        self.assertIn("入れ子", err)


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
        self.commit(atlas_run.PLAN_FILE, "# 調査計画\n")
        self.assertEqual(self.r("approve-plan", "--by", "reviewer")[0], 0)
        self.assertEqual(self.r("finish")[0], 0)
        rc, out, err = self.r("start", "explore")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.branch(), f"run/legacy/explore-20261219-{self.sha7}")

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
        self.commit("facts/ledger.jsonl", '{"id":"F-1"}\n')
        rc, _, err = self.r("milestone", "--note", "first unit")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.branch(), explore)  # 走行は続く
        self.assertTrue(sh(self.repo, "git", "show", "atlas/legacy:facts/ledger.jsonl"))
        subject = sh(self.repo, "git", "log", "-1", "--format=%s", "atlas/legacy")
        self.assertEqual(subject, f"atlas: milestone {explore}")
        self.assertEqual(self.r("check-mainline")[0], 0)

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
        self.assertEqual(sh(self.repo, "git", "log", "--format=%s", "atlas/legacy"), "atlas: init legacy")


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
        return self.repo / atlas_run.SHARD_DIR / name

    def test_merge_assembles_deterministically(self):
        self.add("b-core", "a-net")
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


class AskTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        self.init()
        self.prompt = self.tmp / "prompt.txt"
        self.prompt.write_text("要約して", encoding="utf-8")
        # claude の代わり: 受け取った引数・作業ディレクトリ・API キーの有無を JSON で返す
        fake = self.tmp / "fake_claude.py"
        fake.write_text(
            "import json, os, sys\n"
            "print(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(), "
            "'key': 'ANTHROPIC_API_KEY' in os.environ, 'stdin': sys.stdin.read()}))\n",
            encoding="utf-8",
        )
        os.environ["ATLAS_CLAUDE_CMD"] = f'"{sys.executable}" "{fake}"'
        os.environ["ANTHROPIC_API_KEY"] = "sk-test"

    def ask(self) -> tuple[int, dict, str]:
        rc, out, err = self.r("ask", "--prompt-file", str(self.prompt))
        return rc, (json.loads(out) if rc == 0 else {}), err

    def test_subscription_call(self):
        rc, got, err = self.ask()
        self.assertEqual(rc, 0, err)
        self.assertNotIn("--bare", got["argv"])
        self.assertFalse(got["key"])
        self.assertEqual(got["stdin"], "要約して")
        self.assertIn("--permission-mode", got["argv"])
        self.assertEqual(got["argv"][-2:], ["--allowedTools", "Read,Grep,Glob"])
        # 作業ディレクトリは解析対象でも調査リポジトリでもない
        cwd = Path(got["cwd"]).resolve()
        self.assertNotEqual(cwd, self.source.resolve())
        self.assertNotEqual(cwd, self.repo.resolve())
        self.assertTrue(cwd.name.startswith("atlas-session-"))

    def test_api_call_uses_bare(self):
        cfg = self.repo / "atlas.config.env"
        cfg.write_text(cfg.read_text("utf-8").replace("ATLAS_AUTH=subscription", "ATLAS_AUTH=api"), encoding="utf-8")
        sh(self.repo, "git", "commit", "-q", "-am", "use api")
        rc, got, err = self.ask()
        self.assertEqual(rc, 0, err)
        self.assertIn("--bare", got["argv"])
        self.assertTrue(got["key"])

    def test_refuses_target_with_claude_settings(self):
        (self.source / ".claude").mkdir()
        rc, _, err = self.ask()
        self.assertEqual(rc, 2)
        self.assertIn(".claude", err)

    def test_refuses_target_with_mcp_config(self):
        (self.source / ".mcp.json").write_text("{}", encoding="utf-8")
        rc, _, err = self.ask()
        self.assertEqual(rc, 2)
        self.assertIn(".mcp.json", err)

    def test_not_on_mainline(self):
        sh(self.repo, "git", "switch", "-q", "atlas/legacy")
        rc, _, err = self.ask()
        self.assertEqual(rc, 2)
        self.assertIn("本線では作業しません", err)


if __name__ == "__main__":
    unittest.main()
