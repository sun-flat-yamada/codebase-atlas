"""C4 のモデル（#118）の単体テスト。

同じ計画・台帳から同じモデルと DSL が出ること、人間用の図（全体像・外部境界）のノードがモデルの要素と一致すること、
根拠の事実が無い要素が unsupported に並ぶこと、確認の単位が `c4` で要素に結ばれること、
走行の中では human-knowledge/c4/ に書かれ、手で直すとゲートが止めることを確かめる。
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_c4  # noqa: E402
import atlas_human  # noqa: E402
import atlas_plan  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_unit import UnitPipelineCase  # noqa: E402

HASH = "0123456789"
MODEL = {
    "name": "注文システム",
    "partitions": [{"id": "net", "summary": "通信"}, {"id": "db", "summary": "保存"}, {"id": "ui", "summary": ""}],
    "boundaries": [
        {"id": "payment", "kind": "http", "evidence": "src/net.c:3"},
        {"id": "mail", "kind": "smtp", "evidence": ""},
    ],
}
FACTS = [
    {"id": f"F-net-{HASH}", "kind": "note", "claim": "送る", "refs": [{"path": "src/net.c", "start": 3, "end": 5}]},
    {"id": f"F-db-{HASH}", "kind": "note", "claim": "保存する", "refs": [{"path": "src/db.c", "start": 1, "end": 2}]},
]
ITEMS = [
    {
        "id": f"AIK-net-{HASH}",
        "part": "net",
        "title": "net",
        "summary": "",
        "type": "module",
        "presence": "",
        "path": "",
        "derived_from": [FACTS[0]["id"]],
    }
]
EDGES = Counter({("net", "db"): 4, ("db", "db"): 9})


def make_id(kind: str, part: str, key: str) -> str:
    return atlas_run.make_id(kind, part, key)


class BuildTest(unittest.TestCase):
    def test_model_is_deterministic_and_lists_unsupported_elements(self):
        a = atlas_c4.render_files(atlas_c4.build(MODEL, FACTS, ITEMS, EDGES))
        b = atlas_c4.render_files(atlas_c4.build(MODEL, list(reversed(FACTS)), ITEMS, Counter(dict(EDGES))))
        self.assertEqual(a, b)
        c4 = json.loads(a[atlas_c4.MODEL_FILE])
        self.assertEqual([c["id"] for c in c4["containers"]], ["container-db", "container-net", "container-ui"])
        self.assertEqual(c4["system"]["name"], "注文システム")
        pay = next(e for e in c4["externals"] if e["boundary"] == "payment")
        self.assertEqual(pay["facts"], [FACTS[0]["id"]])  # 根拠のファイルが事実の根拠と同じ
        self.assertEqual(c4["unsupported"], ["container-ui", "external-mail"])
        self.assertIn({"from": "container-net", "to": "container-db", "weight": 4}, c4["relations"])
        self.assertNotIn("container-db", [r["to"] for r in c4["relations"] if r["from"] == "container-db"])

    def test_dsl_declares_every_element_and_relation(self):
        c4 = atlas_c4.build(MODEL, FACTS, ITEMS, EDGES)
        dsl = atlas_c4.render_dsl(c4)
        for e in [*c4["containers"], *c4["externals"]]:
            self.assertRegex(dsl, rf"\n\s+{atlas_c4.dsl_id(e['id'])} = ")
        for r in c4["relations"]:
            self.assertIn(f"{atlas_c4.dsl_id(r['from'])} -> {atlas_c4.dsl_id(r['to'])}", dsl)
        self.assertEqual(dsl.count("{"), dsl.count("}"))

    def test_dsl_identifiers_do_not_collide(self):
        """記号・大文字小文字・日本語だけが違う要素も、別の識別子になる（#173）。"""
        ids = ["external-a.b", "external-a-b", "external-a_b", "external-A-b", "external-外部DB", "external-決済DB"]
        got = [atlas_c4.dsl_id(i) for i in ids]
        self.assertEqual(len({g.lower() for g in got}), len(ids))
        self.assertTrue(all(re.fullmatch(r"[A-Za-z0-9_]+", g) for g in got))
        self.assertEqual(got[1], "external_a_b")
        self.assertEqual(got, [atlas_c4.dsl_id(i) for i in ids])

    def test_dsl_escapes_quotes_and_newlines(self):
        model = {**MODEL, "name": 'a "b"\nc'}
        dsl = atlas_c4.render_dsl(atlas_c4.build(model, FACTS, ITEMS, EDGES))
        self.assertIn('workspace "a \\"b\\" c"', dsl)

    def test_review_units_are_linked_by_their_c4_field(self):
        units = [
            {"id": "UNIT-1", "c4": "container-net"},
            {"id": "UNIT-2", "c4": "external-payment"},
            {"id": "UNIT-3", "c4": "container-gone"},
            {"id": "UNIT-4"},
        ]
        c4 = atlas_c4.build(MODEL, FACTS, ITEMS, EDGES, units)
        self.assertEqual(next(c for c in c4["containers"] if c["partition"] == "net")["units"], ["UNIT-1"])
        self.assertEqual(next(e for e in c4["externals"] if e["boundary"] == "payment")["units"], ["UNIT-2"])
        self.assertEqual(c4["unlinked_units"], ["container-gone"])

    def test_human_diagrams_use_the_model_elements(self):
        out = atlas_human.render(FACTS, ITEMS, MODEL, [], EDGES, make_id)
        c4 = json.loads(out[atlas_c4.MODEL_FILE])
        overview = out[atlas_human.OVERVIEW].split("## 区画間の依存")[0]
        nodes = set(re.findall(r"sys --- (\w+)\[", overview))
        self.assertEqual(nodes, {atlas_plan.mermaid_id(p) for p in atlas_c4.partitions_of(c4)})
        bounds = set(re.findall(r"sys --- (\w+)\[", out[atlas_human.BOUNDARIES]))
        self.assertEqual(bounds, {atlas_plan.mermaid_id(e["boundary"]) for e in c4["externals"]})
        self.assertIn("external-mail", out[atlas_human.ENTRY])


class C4InRunTest(UnitPipelineCase):
    def setUp(self) -> None:
        super().setUp()
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)

    def test_model_is_written_and_hand_edits_stop_the_gate(self):
        model = self.repo / atlas_c4.MODEL_FILE
        dsl = self.repo / atlas_c4.DSL_FILE
        self.assertTrue(model.is_file())
        self.assertTrue(dsl.is_file())
        ids = [c["id"] for c in json.loads(model.read_text("utf-8"))["containers"]]
        self.assertIn("container-net", ids)
        self.assertEqual(atlas_run.human_problems(self.repo), [])
        dsl.write_text(dsl.read_text("utf-8") + "// 手で足した\n", encoding="utf-8")
        self.assertTrue(any(atlas_c4.DSL_FILE in p for p in atlas_run.human_problems(self.repo)))
        atlas_run.rebuild_human(self.repo)
        self.assertEqual(atlas_run.human_problems(self.repo), [])


if __name__ == "__main__":
    unittest.main()
