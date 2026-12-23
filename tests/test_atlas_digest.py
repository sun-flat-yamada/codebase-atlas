"""tools/atlas_digest.py（全体を見るための短い一覧。#253）の単体テスト。

どの事実も 1 回だけ載ること、否認した項目の事実を載せないこと、大きさの上限で分かれること、確認を記録すると一覧が
作り直され、台帳と合わない一覧をゲートが止めることを確かめる。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_digest as ad  # noqa: E402
import atlas_run  # noqa: E402


def fact(n: int, kind: str = "invariant", path: str = "db/a.cc", **more: object) -> dict:
    refs = [{"path": path, "start": n, "end": n + 1}]
    return {"id": f"F-{n}", "kind": kind, "claim": f"約束 {n}", "refs": refs, "source_commit": "c1", **more}


def item(name: str, part: str, ids: list[str]) -> dict:
    return {"id": name, "part": part, "path": f"ai-knowledge/items/{part}/{name}.md", "derived_from": ids}


FACTS = [fact(3), fact(1), fact(2, "flow", "db/b.cc"), fact(4, path="util/c.cc")]
ITEMS = [item("A", "db", ["F-1", "F-2", "F-3"]), item("B", "util", ["F-4"])]


class RenderTest(unittest.TestCase):
    def test_every_fact_once_in_line_order(self) -> None:
        pages = ad.render(FACTS, ITEMS, set())
        self.assertEqual(sorted(pages), [f"{ad.DIGEST_DIR}/flow.md", f"{ad.DIGEST_DIR}/invariant.md"])
        text = pages[f"{ad.DIGEST_DIR}/invariant.md"]
        self.assertLess(text.index("- L1: 約束 1"), text.index("- L3: 約束 3"))
        self.assertIn("## db/a.cc\n\n項目: items/db/A.md\n", text)
        self.assertEqual(sum(t.count("約束 ") for t in pages.values()), 4)

    def test_withheld_items_and_loose_facts_are_left_out(self) -> None:
        text = "".join(ad.render([*FACTS, fact(9)], ITEMS, {"B"}).values())
        self.assertNotIn("約束 4", text)
        self.assertNotIn("約束 9", text)

    def test_shared_fact_stays_until_every_item_is_withheld(self) -> None:
        items = [*ITEMS, item("C", "db", ["F-1"])]
        self.assertIn("約束 1", "".join(ad.render(FACTS, items, {"A"}).values()))
        self.assertNotIn("約束 1", "".join(ad.render(FACTS, items, {"A", "C"}).values()))

    def test_unverified_items_are_marked(self) -> None:
        text = "".join(ad.render(FACTS, [ITEMS[0], {**ITEMS[1], "verified": False}], set()).values())
        self.assertIn("items/util/B.md（独立検証の前）", text)
        self.assertNotIn("items/db/A.md（", text)

    def test_marks_and_line_breaks(self) -> None:
        f = fact(1, applies="cfg-a", claim="一行目\n## 二行目")
        self.assertIn("- L1: 一行目 ## 二行目〔cfg-a〕", "".join(ad.render([f], ITEMS, set()).values()))

    def test_split_by_part_then_by_size(self) -> None:
        facts = [fact(n) for n in range(100, 160)] + [fact(4, path="util/c.cc")]
        items = [item("A", "db", [f"F-{n}" for n in range(100, 160)]), ITEMS[1]]
        pages = ad.render(facts, items, set(), limit=600)
        self.assertIn(f"{ad.DIGEST_DIR}/invariant-util.md", pages)
        self.assertIn(f"{ad.DIGEST_DIR}/invariant-db-2.md", pages)
        text = "".join(pages.values())
        self.assertEqual(sum(text.count(f"約束 {n}\n") for n in [*range(100, 160), 4]), 61)
        self.assertIn("## db/a.cc（続き）", text)
        self.assertLess(max(len(t.encode()) for t in pages.values()), 600 + 700)  # 見出しの分だけ超えてよい

    def test_parts_with_the_same_file_name(self) -> None:
        items = [item("A", "a/b", ["F-1"]), item("B", "a b", ["F-3"])]
        self.assertEqual(len(ad.render([fact(1), fact(3)], items, set(), limit=10)), 2)

    def test_entry_names_the_kinds(self) -> None:
        self.assertEqual(ad.entry_lines({}, 0), [])
        text = "\n".join(ad.entry_lines(ad.render(FACTS, ITEMS, set()), 5000))
        self.assertIn("invariant*.md", text)
        self.assertIn("項目を全部読むと 6 KB", text)


class GateTest(unittest.TestCase):
    def test_stale_digest_is_reported_and_missing_is_not(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            repo, want = Path(tmp), ad.render(FACTS, ITEMS, set())
            with mock.patch.object(atlas_run, "rendered_digest", return_value=want):
                self.assertEqual(atlas_run.digest_problems(repo), [])  # 古い版の束には無い
                atlas_run.write_digest(repo)
                self.assertEqual(atlas_run.digest_problems(repo), [])
            with mock.patch.object(atlas_run, "rendered_digest", return_value=ad.render(FACTS, ITEMS, {"B"})):
                self.assertIn("G-DIGEST", atlas_run.digest_problems(repo)[0])


if __name__ == "__main__":
    unittest.main()
