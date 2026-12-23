"""codebase-atlas のリポジトリに、解析対象に固有の情報（調査の成果・設定・状態）を入れない（#65）。

調査の正本は解析対象のリポジトリの codebase-atlas/ に置く。ここに同じ形のファイルが入ったら、
解析対象の情報が紛れ込んだとみなして止める。例外は、公開された OSS の評価から選んだ見本（docs/samples/）だけ。
"""

from __future__ import annotations

import re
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
# 道具が書いた項目・章の front-matter。名前や置き場を変えて入れても見つかるように
GENERATED = re.compile(r"\A---\n(?:(?!---\n).*\n)*?generated-by: atlas_")
# front-matter を外した抜粋も見つける。根拠の path:行 と事実の ID で終わる文が並ぶもの（文書の中の 1〜2 行の例は許す）
FACT_LINE = re.compile(r"^- .*:\d+-\d+.*\[\[F-[^\]]+-[0-9a-f]{10}\]\]$", re.M)
MAX_EXAMPLE_FACTS = 2
SAMPLES_DIR = "docs/samples/"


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

    def is_generated(self, text: str) -> bool:
        return bool(GENERATED.match(text)) or len(FACT_LINE.findall(text)) > MAX_EXAMPLE_FACTS

    def test_generated_knowledge_is_recognised(self):
        fact = "- 文。（a/b.cc:1-2）[[F-part-0123456789]]\n"
        self.assertTrue(self.is_generated("---\nid: X\ngenerated-by: atlas_unit/3\n---\n"))
        self.assertTrue(self.is_generated("# 抜粋\n" + fact * 3))
        self.assertFalse(self.is_generated("# 説明\n" + fact))
        self.assertFalse(self.is_generated("---\nid: X\n---\n```\ngenerated-by: atlas_unit/3\n```\n"))

    def test_generated_knowledge_is_only_in_samples(self):
        found = [
            p
            for p in self.tracked()
            if p.endswith(".md")
            and not p.startswith(SAMPLES_DIR)
            and (ROOT / p).is_file()
            and self.is_generated((ROOT / p).read_text(encoding="utf-8"))
        ]
        self.assertEqual(found, [], f"見本は {SAMPLES_DIR} に、その README の条件を満たして置く")

    def test_in_target_folder_is_ignored_here(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("/codebase-atlas/", ignore)


if __name__ == "__main__":
    unittest.main()
