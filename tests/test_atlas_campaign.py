"""確認キャンペーン（tools/atlas_campaign.py と atlas_run.py review campaign。#116）の単体テスト。

対象の単位を決定的に選んで順番に振ること（重要な単位は 2 人）、表の一括の記録が 1 行でも合わなければ何も書かないこと、
2 人の判断の食い違いを出し、担当でない人の記録で決着すること、
進み具合が台帳から作られゲートが手直しを見つけることを確かめる。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_campaign  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_review import ReviewCase  # noqa: E402
from test_atlas_run import run, sh  # noqa: E402

UNITS = [
    {"id": "UNIT-a", "kind": "term"},
    {"id": "UNIT-b", "kind": "interface", "important": True},
    {"id": "UNIT-c", "kind": "term"},
    {"id": "UNIT-net-review", "kind": "context"},
]


class CampaignTest(ReviewCase):
    def setUp(self) -> None:
        super().setUp()
        path = self.repo / atlas_run.UNITS_FILE
        path.write_text("".join(json.dumps(u) + "\n" for u in UNITS), encoding="utf-8")

    def rc(self, *argv: str) -> tuple[int, str, str]:
        return run("review", "campaign", argv[0], "--repo", str(self.repo), *argv[1:])

    def plan(self, *extra: str) -> dict:
        rc, _, err = self.rc(
            "plan", "--name", "q1", "--reviewer", "github:alice", "--reviewer", "github:bob", "--kind", "term",
            "--kind", "interface", "--start", "2026-12-20", "--end", "2026-12-31", *extra,
        )  # fmt: skip
        self.assertEqual(rc, 0, err)
        return json.loads((self.repo / atlas_campaign.CAMPAIGNS_DIR / "q1.json").read_text("utf-8"))

    def csv(self, *rows: str) -> str:
        path = self.tmp / "rows.csv"
        path.write_text("unit,status,notes,action,justification\n" + "".join(r + "\n" for r in rows), encoding="utf-8")
        return str(path)

    def progress(self) -> str:
        return (self.repo / atlas_campaign.CAMPAIGNS_DIR / "q1.md").read_text("utf-8")

    def test_plan_assigns_in_turn_and_is_fixed(self):
        plan = self.plan()
        got = [(t["unit"], t["assignees"]) for t in plan["targets"]]
        self.assertEqual(
            got,
            [
                ("UNIT-a", ["github:alice"]),
                ("UNIT-b", ["github:bob", "github:alice"]),  # 重要な単位は 2 人
                ("UNIT-c", ["github:bob"]),
            ],
        )
        self.assertTrue(all(t["evidence_hash"] for t in plan["targets"]))  # 計画時の版を止める
        self.assertEqual(self.rc("plan", "--name", "q1", "--reviewer", "github:alice")[0], 2)
        self.assertEqual(self.rc("plan", "--name", "q2", "--reviewer", "bot:x")[0], 2)
        rc, out, _ = self.rc("assignments", "--name", "q1", "--reviewer", "github:bob")
        self.assertEqual(rc, 0)
        self.assertIn("## github:bob（2 件）", out)
        self.assertIn("未着手 3", self.progress())
        self.assertEqual(atlas_run.review_problems(self.repo, atlas_run.load_config(self.repo)), [])

    def test_batch_record_is_all_or_nothing(self):
        self.plan()
        bad = self.csv("UNIT-c,confirmed,,,", "UNIT-c,guess,,,")
        self.assertEqual(self.rc("record", "--name", "q1", "--reviewer", "github:bob", "--file", bad)[0], 2)
        self.assertEqual(atlas_run.review_statements(self.repo), [])
        outside = self.csv("UNIT-net-review,confirmed,,,")
        self.assertEqual(self.rc("record", "--name", "q1", "--reviewer", "github:bob", "--file", outside)[0], 2)
        rc, _, err = self.rc(
            "record", "--name", "q1", "--reviewer", "github:alice", "--file", self.csv("UNIT-a,confirmed,,,")
        )
        self.assertEqual(rc, 0, err)
        [st] = atlas_run.review_statements(self.repo)
        self.assertEqual((st["campaign"], st["via"]), ("q1", {"kind": "campaign", "ref": "q1"}))
        self.assertIn("| UNIT-a |  | github:alice | 確認済み |", self.progress())

    def test_code_changed_after_the_plan_needs_a_second_look(self):
        """計画の後にコードが変わった単位は、確かめ直したと言わない限り記録しない（#171）。"""
        path = self.repo / atlas_run.UNITS_FILE
        path.write_text("".join(json.dumps(dict(u, kind="term")) + "\n" for u in UNITS), encoding="utf-8")
        self.plan()
        net = self.source / "src" / "net.c"
        net.write_text(net.read_text("utf-8").replace("return", "return 1 +"), encoding="utf-8")
        sh(self.source, "git", "commit", "-qam", "change")
        head = sh(self.source, "git", "rev-parse", "HEAD")
        file = self.csv("UNIT-net-review,confirmed,,,", "UNIT-a,confirmed,,,")
        argv = ["record", "--name", "q1", "--reviewer", "github:alice", "--file", file]
        rc, _, err = self.rc(*argv, "--basis", head)
        self.assertEqual(rc, 2)
        self.assertIn("変わった単位があります: UNIT-net-review（", err)
        self.assertEqual(atlas_run.review_statements(self.repo), [])
        rc, _, err = self.rc(*argv, "--basis", head, "--rechecked")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(atlas_run.review_statements(self.repo)), 2)

    def test_text_changed_after_the_plan_and_votes_on_older_versions(self):
        path = self.repo / atlas_run.UNITS_FILE
        units = [dict(u, kind="term", important=True) for u in UNITS if u["id"] == "UNIT-net-review"]
        path.write_text("".join(json.dumps(u) + "\n" for u in units), encoding="utf-8")
        self.plan()
        file = self.csv("UNIT-net-review,confirmed,,,")
        self.assertEqual(self.rc("record", "--name", "q1", "--reviewer", "github:alice", "--file", file)[0], 0)
        [item] = (self.repo / "ai-knowledge" / "items").glob("*/*.md")
        item.write_text(item.read_text("utf-8") + "\n作り直した本文。\n", encoding="utf-8")
        argv = ["record", "--name", "q1", "--reviewer", "github:bob", "--file", file]
        self.assertEqual(self.rc(*argv)[0], 2)
        self.assertEqual(self.rc(*argv, "--rechecked")[0], 0)
        self.assertIn("途中（2 人目待ち）", self.progress())  # alice は前の本文を見た
        out = self.rc("assignments", "--name", "q1")[1]
        self.assertIn("## github:alice（1 件）", out)
        self.assertIn("## github:bob（0 件）", out)
        argv[4] = "github:alice"
        self.assertEqual(self.rc(*argv, "--rechecked")[0], 0)
        self.assertIn("| 確認済み |", self.progress())

    def test_two_reviewers_disagree_until_someone_else_decides(self):
        self.plan()
        self.rc("record", "--name", "q1", "--reviewer", "github:bob", "--file", self.csv("UNIT-b,confirmed,,,"))
        self.assertIn("途中（2 人目待ち）", self.progress())
        disputed = self.csv("UNIT-b,disputed,境界が違う,fix,")
        self.assertEqual(self.rc("record", "--name", "q1", "--reviewer", "github:alice", "--file", disputed)[0], 0)
        self.assertIn("## 食い違い", self.progress())
        self.assertIn("- UNIT-b: github:bob: 確認済み / github:alice: 否認", self.progress())
        rc, _, err = run(
            "review", "record", "--repo", str(self.repo), "--unit", "UNIT-b", "--status", "confirmed",
            "--reviewer", "github:carol", "--campaign", "q1",
        )  # fmt: skip
        self.assertEqual(rc, 0, err)
        self.assertNotIn("## 食い違い", self.progress())
        self.assertIn("重要な単位の判断済みの割合: 100%（目標 100%・達成）", self.progress())
        cfg = atlas_run.load_config(self.repo)
        self.assertEqual(atlas_run.review_problems(self.repo, cfg), [])
        md = self.repo / atlas_campaign.CAMPAIGNS_DIR / "q1.md"
        md.write_text(md.read_text("utf-8").replace("達成", "未達"), encoding="utf-8")
        self.assertTrue(any("進み具合が台帳と合いません" in p for p in atlas_run.review_problems(self.repo, cfg)))
