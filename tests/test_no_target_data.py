"""codebase-atlas のリポジトリに、解析対象に固有の情報（調査の成果・設定・状態）を入れない（#65）。

調査の正本は解析対象のリポジトリの codebase-atlas/ に置く。ここに同じ形のファイルが入ったら、
解析対象の情報が紛れ込んだとみなして止める。
"""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 調査の置き場にだけできるファイル（tools/atlas_run.py が作る）
TARGET_ONLY_NAMES = {
    "atlas.config.env",
    "atlas-state.json",
    "configurations.lock.json",
    "status.review.jsonl",
    "states.json",
    "ledger.jsonl",
    "run.json",
    "units.jsonl",
}
TARGET_ONLY_DIRS = ("codebase-atlas/", "ai-knowledge/", "human-knowledge/", "facts/", "runs/", "shards/")


class NoTargetDataTest(unittest.TestCase):
    def tracked(self) -> list[str]:
        proc = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True)
        if proc.returncode != 0:
            self.skipTest("git の作業ツリーではない")
        return proc.stdout.splitlines()

    def test_no_investigation_outputs_are_committed(self):
        found = [
            p
            for p in self.tracked()
            if Path(p).name in TARGET_ONLY_NAMES or any(p.startswith(d) or f"/{d}" in p for d in TARGET_ONLY_DIRS)
        ]
        self.assertEqual(found, [], "調査の成果・設定は解析対象のリポジトリの codebase-atlas/ に置く")

    def test_in_target_folder_is_ignored_here(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("/codebase-atlas/", ignore)


if __name__ == "__main__":
    unittest.main()
