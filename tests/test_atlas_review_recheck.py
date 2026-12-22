"""確認・監査・文脈の再点検で直した動きの単体テスト（#196・#197・#207・#210・#217）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_campaign  # noqa: E402
import atlas_ops  # noqa: E402
import atlas_review  # noqa: E402
import atlas_run  # noqa: E402
import atlas_unit  # noqa: E402
from test_atlas_ops import BASE  # noqa: E402
from test_atlas_review import UNIT, ReviewCase  # noqa: E402
from test_atlas_run import sh  # noqa: E402
from test_atlas_unit import NET_C, UnitPipelineCase  # noqa: E402


class TruncationTest(UnitPipelineCase):
    def body(self, lines: list[str], budget: int) -> int:
        (self.source / "src" / "net.c").write_text("\n".join(lines) + "\n", encoding="utf-8")
        ref = {"path": "src/net.c", "start": 1, "end": len(lines)}
        spec = atlas_unit.load_spec(self.spec(budget_tokens=budget, sources=[ref]))
        _, meta = atlas_unit.build_body(spec, self.source, {})
        self.assertTrue(meta["truncated"])
        return meta["sources"][0]["end"]

    def test_the_context_ends_between_declarations(self):
        func = ["int f(int a) {", *["    a += 1;"] * 6, "    return a;", "}", ""]  # 10 行ずつ
        for budget in range(300, 900, 50):  # 上限がどこに来ても、関数の途中で切らない
            self.assertIn(self.body(func * 30, budget) % 10, (0, 9), budget)

    def test_a_long_function_is_not_thrown_away(self):
        lines = ["#include <a.h>", "", "int f(int a) {", *["    a += 1;"] * 300, "}"]
        self.assertGreater(self.body(lines, 1000), 20)


class WholeFileChangeTest(ReviewCase):
    def test_known_evidence_without_line_diffs_is_listed(self):
        facts, items = atlas_run.read_ledger(self.repo), atlas_run.read_items(self.repo)
        specs = [{"unit": "mod/net", "sources": [{"path": "src/net.c", "start": 1, "end": 9}]}]
        for text in (
            "diff --git a/src/net.c b/src/net.c\nBinary files a/src/net.c and b/src/net.c differ\n",
            "diff --git a/src/net.c b/src/net.c\nBinary files a/src/net.c and /dev/null differ\n",
            "diff --git a/src/net.c b/src/net.c\nindex 1..2 100644\nGIT binary patch\nliteral 3\nKc${\n",
        ):
            with self.subTest(text=text):
                changed, added, renames = atlas_review.parse_diff_full(text)
                got = atlas_review.map_changes(changed, added, facts, items, {}, None, renames)
                self.assertEqual([u["unit"] for u in got["units"]], [UNIT])
                self.assertEqual(got["not_in_bundle"], [])
                work = atlas_review.update_worklist(changed, added, renames, facts, specs)
                self.assertEqual([u["unit"] for u in work["units"]], ["mod/net"])

    def test_an_unknown_binary_file_is_still_new(self):
        changed, added, _ = atlas_review.parse_diff_full("Binary files a/x.bin and b/x.bin differ\n")
        self.assertEqual(atlas_review.map_changes(changed, added, [], [], {})["not_in_bundle"], ["x.bin"])


class AuditTest(ReviewCase):
    def head(self) -> str:
        return sh(self.source, "git", "rev-parse", "HEAD")

    def test_the_second_audit_of_a_day_keeps_the_first_report(self):
        self.record()
        self.audit(self.source_commit(NET_C.replace("fd > 0", "fd >= 0") + "\n"))
        folder = self.repo / "review" / "audit"
        first = (folder / "2026-12-19.md").read_text("utf-8")
        self.assertIn(UNIT, first)
        self.audit(self.head())  # 新しく分かったことは無い
        self.assertEqual([p.name for p in folder.iterdir()], ["2026-12-19.md"])
        self.assertEqual((folder / "2026-12-19.md").read_text("utf-8"), first)
        self.record("confirmed", "--basis", self.head())
        self.audit(self.source_commit(NET_C.replace("fd > 0", "fd != 0") + "\n"))
        self.assertEqual((folder / "2026-12-19.md").read_text("utf-8"), first)
        self.assertIn(UNIT, (folder / "2026-12-19-2.md").read_text("utf-8"))

    def test_a_confirmation_after_the_dispute_stands(self):
        self.commit(atlas_run.UNITS_FILE, f'{{"id": "{UNIT}"}}\n{{"id": "UNIT-top", "inputs": ["{UNIT}"]}}\n')

        def top(at: str) -> None:
            args = ("--unit", "UNIT-top", "--status", "confirmed", "--reviewer", "github:r", "--at", at)
            rc, _, err = self.rv("record", *args)
            self.assertEqual(rc, 0, err)

        def dispute(at: str) -> None:
            self.record("disputed", "--notes", "前提が違う", "--action", "fix", "--at", at)

        top("2026-12-01T00:00:00Z")
        dispute("2026-12-02T00:00:00+09:00")
        self.audit(self.head())
        self.assertEqual(self.states()["units"]["UNIT-top"], "stale")
        top("2026-12-03T00:00:00Z")  # 否認を知ったうえで確かめ直した
        self.audit(self.head())
        self.assertEqual(self.states()["units"]["UNIT-top"], "confirmed")
        dispute("2026-12-04T00:00:00Z")
        self.audit(self.head())
        self.assertEqual(self.states()["units"]["UNIT-top"], "stale")


class DateTest(UnitPipelineCase):
    def test_dates_must_exist(self):
        f = atlas_ops.make_fact(**BASE)
        for bad in ({"verified_on": "2026-02-31"}, {"expires_days": 10**9}):
            self.assertIn("暦の日付になりません", "".join(atlas_ops.fact_problems({**f, **bad}, "x")))
        self.assertIn("start", atlas_campaign.plan_problems({"name": "a", "start": "2026-02-31"}, set())[0])

    def test_a_bad_record_stops_with_its_name(self):
        f = {**atlas_ops.make_fact(**BASE), "verified_on": "2026-02-31"}
        self.commit(atlas_ops.OPS_FILE, atlas_run.dumps_line(f) + "\n")
        with self.assertRaisesRegex(atlas_run.InputError, f["id"]):
            atlas_run.ops_facts(self.repo)
        self.assertEqual(self.r("gate", "milestone")[0], 2)


del ReviewCase, UnitPipelineCase

if __name__ == "__main__":
    unittest.main()
