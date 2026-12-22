"""納品用の設計書の投影（tools/atlas_deliver.py と atlas_run.py deliver。#120）の単体テスト。

様式の雛形 1 つ（formats/basic-design-ja）で、同じ台帳から同じ文書になること、根拠の無い欄が UNKNOWN になること、
未確認は確認状態の欄つきで載り、否認は載らずに数だけ残ること、固定した版の書き換えと指摘の台帳の不備をゲートが
見つけることを、合成の題材で確かめる。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_deliver  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_review import ReviewCase  # noqa: E402
from test_atlas_run import run  # noqa: E402

FORMAT = "basic-design-ja"


class FormatTest(unittest.TestCase):
    SPEC = {"name": "x", "chapters": [{"id": "a", "source": "items", "columns": [["名前", "title"]]}]}

    def test_template_and_chapters_must_match(self):
        atlas_deliver.load_format(self.SPEC, "{{chapter:a}}")
        for template in ("なし", "{{chapter:a}} {{chapter:b}}", "{{chapter:a}} {{oops}}"):
            with self.assertRaises(atlas_deliver.FormatError):
                atlas_deliver.load_format(self.SPEC, template)
        bad = {"name": "x", "chapters": [{"id": "a", "source": "items", "columns": [["名前", "secret"]]}]}
        with self.assertRaises(atlas_deliver.FormatError):
            atlas_deliver.load_format(bad, "{{chapter:a}}")

    def test_state_column_is_always_there_and_empty_is_unknown(self):
        table = atlas_deliver.render_table(
            self.SPEC["chapters"][0], [{"title": "", "type": "module", "state": "unreviewed"}]
        )
        self.assertIn("| 名前 | 確認状態 |", table)
        self.assertIn("| UNKNOWN | 未確認 |", table)
        self.assertEqual(atlas_deliver.cell("", "presence"), "—")

    def test_bundled_format_is_valid(self):
        fmt = atlas_run.FORMATS_ROOT / FORMAT
        spec = json.loads((fmt / "format.json").read_text("utf-8"))
        atlas_deliver.load_format(spec, (fmt / "template.md").read_text("utf-8"))


class DeliverCommandTest(ReviewCase):
    def dv(self, *argv: str) -> tuple[int, str, str]:
        return run("deliver", argv[0], "--repo", str(self.repo), *argv[1:])

    def current(self) -> Path:
        return self.repo / atlas_deliver.DELIVER_DIR / FORMAT / atlas_deliver.CURRENT

    def test_same_ledger_same_document(self):
        rc, _, err = self.dv("render", "--format", FORMAT)
        self.assertEqual(rc, 0, err)
        doc = (self.current() / "document.md").read_text("utf-8")
        item_id = atlas_run.make_id("aik", "net", "module:mod/net")
        self.assertIn(f"| {item_id} | ネットワーク層 | 相手との接続を扱う。 | net | cfg-a \\|\\| cfg-b | 未確認 |", doc)
        self.assertIn("| 接続を張る |", doc)  # 責務の事実が業務ルール・制約の章に載る
        self.assertIn("（該当なし）", doc)  # インターフェースの事実は無い
        self.assertIn("作り直し（To-Be）の判断はまだ書かれていない", doc)
        self.assertNotIn("{{", doc)
        first = {p.name: p.read_text("utf-8") for p in self.current().iterdir()}
        self.dv("render", "--format", FORMAT)
        self.assertEqual(first, {p.name: p.read_text("utf-8") for p in self.current().iterdir()})
        self.assertEqual(atlas_run.deliver_problems(self.repo), [])
        (self.current() / "document.md").write_text(doc + "手で足した\n", encoding="utf-8")
        self.assertTrue(any("台帳と合いません" in p for p in atlas_run.deliver_problems(self.repo)))

    def test_items_hash_covers_the_text(self):
        """ID が同じまま本文だけが変わっても、版の記録で分かる（#170）。"""

        def recorded() -> str:
            self.assertEqual(self.dv("render", "--format", FORMAT)[0], 0)
            return json.loads((self.current() / "baseline.json").read_text("utf-8"))["items_sha256"]

        before = recorded()
        self.assertEqual(before, recorded())
        [item] = (self.repo / "ai-knowledge" / "items").glob("*/*.md")
        item.write_text(item.read_text("utf-8") + "\n補足。\n", encoding="utf-8")
        self.assertNotEqual(before, recorded())

    def test_disputed_is_left_out_and_counted(self):
        self.record("disputed", "--notes", "前提が違う", "--action", "fix")
        self.assertEqual(self.dv("render", "--format", FORMAT)[0], 0)
        doc = (self.current() / "document.md").read_text("utf-8")
        self.assertNotIn("ネットワーク層", doc)
        self.assertNotIn("接続を張る", doc)
        base = json.loads((self.current() / "baseline.json").read_text("utf-8"))
        self.assertEqual(base["withheld"], {"items": 1, "facts": 1})
        self.assertEqual(base["listed"], {"items": 0, "facts": 0})

    def test_baseline_is_fixed_and_feedback_is_tracked(self):
        rc, _, err = self.dv("baseline", "--format", FORMAT, "--label", "v1.0")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.dv("baseline", "--format", FORMAT, "--label", "v1.0")[0], 2)  # 同じ名前は固定済み
        rc, out, err = self.dv(
            "feedback", "add", "--format", FORMAT, "--baseline", "v1.0", "--where", "1", "--text", "名称"
        )
        self.assertEqual(rc, 0, err)
        fid = out.strip()
        self.assertTrue(fid.startswith("DF-"))
        self.assertEqual(self.dv("feedback", "resolve", "--format", FORMAT, "--id", fid, "--status", "rejected")[0], 2)
        rc, _, err = self.dv(
            "feedback", "resolve", "--format", FORMAT, "--id", fid, "--status", "fixed", "--note", "直した"
        )
        self.assertEqual(rc, 0, err)
        listing = (self.repo / atlas_deliver.DELIVER_DIR / FORMAT / "feedback.md").read_text("utf-8")
        self.assertIn(f"| {fid} | v1.0 | 1 | 名称 | 対応済み | 直した |", listing)
        self.assertEqual(atlas_run.deliver_problems(self.repo), [])
        self.assertEqual(self.dv("feedback", "add", "--format", FORMAT, "--baseline", "v9", "--text", "x")[0], 2)
        fixed = self.repo / atlas_deliver.DELIVER_DIR / FORMAT / "v1.0" / "document.md"
        fixed.write_text(fixed.read_text("utf-8") + "x\n", encoding="utf-8")
        self.assertTrue(any("書き換えられています" in p for p in atlas_run.deliver_problems(self.repo)))

    def test_to_be_is_left_to_people(self):
        to_be = self.repo / atlas_deliver.DELIVER_DIR / FORMAT / "to-be.md"
        to_be.parent.mkdir(parents=True)
        to_be.write_text("人が書く\n", encoding="utf-8")
        self.dv("render", "--format", FORMAT)
        self.assertIn("[to-be.md](../to-be.md)", (self.current() / "document.md").read_text("utf-8"))
        self.assertEqual(to_be.read_text("utf-8"), "人が書く\n")


if __name__ == "__main__":
    unittest.main()
