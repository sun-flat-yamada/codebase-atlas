"""Markdown の表に入れる値の直し方（#209）と、構成ごとの条件の数え方（#219）の単体テスト。

元の値に \\| があっても列が割れず、std::vector<T> の <T> が HTML のタグとして消えないことを、表の読み方の決まり
（GitHub Flavored Markdown: \\ の付かない | だけが区切り）で読み直して確かめる。
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_deliver  # noqa: E402
import atlas_graph  # noqa: E402
import atlas_human  # noqa: E402
import atlas_run  # noqa: E402
import atlas_survey  # noqa: E402
import atlas_unit  # noqa: E402

VALUES = (
    "a|b",
    "a\\|b",
    "a\\\\|b",
    "std::vector<T> f(A | B)",
    "`x|y` は `std::map<K, V>`",
    "行 1\n行 2 \\",
    "C:\\x\\d",
)


def columns(row: str) -> int:
    """GFM の表の 1 行の列の数（\\ とその次の 1 文字は組で読み、組にならない | だけを区切りにする）。"""
    return len(re.findall(r"(?:\\.|[^|\\])+", row.strip().strip("|")))


class CellTest(unittest.TestCase):
    def test_every_table_keeps_its_columns(self):
        cells = {
            "table_cell": atlas_unit.table_cell,
            "code_cell": atlas_unit.code_cell,
            "deliver": lambda v: atlas_deliver.cell(v, "claim"),
            "graph": atlas_graph.code_cell,
            "queue": atlas_run.md_cell,
            "survey": atlas_survey.cell,
            "survey code": atlas_survey.code,
        }
        for name, cell in cells.items():
            for value in VALUES:
                with self.subTest(cell=name, value=value):
                    row = f"| x | {cell(value)} | y |"
                    self.assertNotIn("\n", row)
                    self.assertEqual(columns(row), 3, row)

    def test_text_outside_code_does_not_become_a_tag(self):
        self.assertEqual(atlas_unit.table_cell("std::vector<T> を返す"), "std::vector&lt;T> を返す")
        self.assertEqual(atlas_unit.table_cell("`std::vector<T>` と <b>"), "`std::vector<T>` と &lt;b>")
        self.assertEqual(atlas_unit.table_cell("&lt; と & と a\\<b"), "&amp;lt; と & と a\\\\&lt;b")
        self.assertEqual(atlas_unit.table_cell("C:\\x"), "C:\\x")

    def test_feedback_table(self):
        event = {"id": "F-1", "event": "add", "text": "a\\|b <T>", "where": "x", "baseline": "b1", "at": "t", "by": "p"}
        row = [x for x in atlas_deliver.render_feedback([event]).split("\n") if x.startswith("| F-1")][0]
        self.assertEqual(columns(row), 6)
        self.assertIn("&lt;T>", row)


class AppliesInTest(unittest.TestCase):
    """人間用の束の「構成ごとに、条件つきで効く事実の数」。"""

    def test_conditions(self):
        cases = {
            "cfg-a": ("cfg-a",),
            "cfg-a || cfg-b": ("cfg-a", "cfg-b"),
            "!cfg-a": ("cfg-b", "cfg-c"),
            "!(cfg-a || cfg-b)": ("cfg-c",),
            "! cfg-a && !cfg-b": ("cfg-c",),
            "cfg-a2": (),
            "defined(X) && cfg-a": ("cfg-a",),  # 読めない書き方: 否定なしで名前が出てくる構成
            "defined(X) && !cfg-a": (),
            "": (),
        }
        for text, expected in cases.items():
            with self.subTest(presence=text):
                got = tuple(c for c in ("cfg-a", "cfg-b", "cfg-c") if atlas_human.applies_in(text, c))
                self.assertEqual(got, expected)


if __name__ == "__main__":
    unittest.main()
