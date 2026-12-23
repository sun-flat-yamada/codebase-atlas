"""評価で作ったナレッジの見本（docs/samples/）が、見本と分かる形で、出どころと一緒に置かれているか。"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "docs" / "samples"
MAX_BYTES = 200_000
LINK = re.compile(r"\]\(([^)\s]+)\)")
FACT = re.compile(r"\[\[(F-[^\]]+)\]\]")
DEFINED = re.compile(r"^- .*（[^（）]+:\d+-\d+[^（）]*）.*\[\[(F-[^\]]+)\]\]$", re.M)


def samples() -> list[Path]:
    return sorted(p for p in SAMPLES.glob("*/*.md"))


class SamplesTest(unittest.TestCase):
    def test_only_samples_and_licenses_are_here(self):
        """台帳・索引や、説明の無いファイルが混ざらないように、置いてよい形を決めておく。"""
        allowed = {SAMPLES / "README.md", *samples(), *SAMPLES.glob("*/LICENSE*")}
        self.assertEqual({p for p in SAMPLES.rglob("*") if p.is_file()} - allowed, set())

    def test_every_sample_says_what_it_is(self):
        self.assertTrue(samples())
        for p in samples():
            with self.subTest(p.name):
                head = p.read_text(encoding="utf-8")[:6000]
                self.assertIn("> **これは見本です。**", head)
                self.assertIn("人の確認は受けていません", head)
                self.assertIn("(../README.md)", head)

    def test_every_target_has_its_license(self):
        for d in {p.parent for p in samples()}:
            with self.subTest(d.name):
                licenses = [p.name for p in d.glob("LICENSE*")]
                self.assertTrue(licenses, "題材のライセンスの写しを置く")
                for p in d.glob("*.md"):
                    self.assertIn(f"({licenses[0]})", p.read_text(encoding="utf-8"), p.name)

    def test_every_sample_is_listed_and_links_resolve(self):
        index = (SAMPLES / "README.md").read_text(encoding="utf-8")
        for p in samples():
            self.assertIn(f"({p.relative_to(SAMPLES).as_posix()})", index)
        for p in [SAMPLES / "README.md", *samples()]:
            for target in LINK.findall(p.read_text(encoding="utf-8")):
                if not target.startswith(("http://", "https://", "#")):
                    self.assertTrue((p.parent / target.split("#")[0]).exists(), f"{p.name}: {target}")

    def test_every_cited_fact_is_stated_with_its_source(self):
        """引用した事実の文と根拠の path:行 が、同じファイルにある（抜粋で落とすと、たどれない）。"""
        for p in samples():
            with self.subTest(p.name):
                text = p.read_text(encoding="utf-8")
                self.assertEqual(set(FACT.findall(text)) - set(DEFINED.findall(text)), set())

    def test_samples_stay_small(self):
        self.assertLess(sum(p.stat().st_size for p in SAMPLES.rglob("*") if p.is_file()), MAX_BYTES)

    def test_readmes_point_to_the_samples(self):
        for name in ("README.md", "README_ja.md"):
            self.assertIn("(docs/samples/README.md)", (ROOT / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
