"""構成で変わる範囲のゲート（G-PRESENCE・G-NEVER-BUILT。#140）の単体テスト。

presence.json（atlas_view.py presence の出力）の、構成で変わる範囲を根拠に持つ事実に presence が無いと落ち、
どの構成でも通らない範囲は、それを根拠に持つ事実か ADR（分母から外す never-built:<パス>）で扱えば通ること、
UNKNOWN の構成があるファイルは言い切らないこと、presence.json が無ければ調べないことを確かめる。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_run  # noqa: E402
import atlas_view  # noqa: E402
from test_atlas_review import ReviewCase  # noqa: E402

TABLE = {
    "files": {
        "src/net.c": [
            {"lines": [4, 4], "configs": ["cfg-a"]},
            {"lines": [8, 8], "configs": []},
        ],
        "src/old.c": [{"lines": [1, 9], "configs": []}],
        "src/maybe.c": [{"lines": [2, 3], "configs": []}],
    },
    "unknown": {"src/maybe.c": ["cfg-b"]},
}


class PureTest(unittest.TestCase):
    def test_overlap_and_never_built(self):
        self.assertEqual(atlas_view.overlapping(TABLE, "src/net.c", 3, 5), [TABLE["files"]["src/net.c"][0]])
        self.assertEqual(atlas_view.overlapping(TABLE, "src/net.c", 5, 7), [])
        self.assertEqual(atlas_view.never_built(TABLE), [("src/net.c", 8, 8), ("src/old.c", 1, 9)])


class SameCodeTest(unittest.TestCase):
    """#228: 1 つの構成で確かめた根拠が、どの構成でも同じに通るか。"""

    TABLE = {
        "files": {"a.c": [{"lines": [4, 5], "configs": ["x", "y"]}, {"lines": [8, 8], "configs": []}]},
        "unknown": {"u.c": ["y"]},
        "unbuilt": {"w.c": ["z"]},
        "kinds": {"x": "c", "y": "c", "z": "c", "web": "ts"},
    }

    def same(self, view: str, *refs: tuple, table: dict | None = None) -> str:
        found = [{"path": p, "start": a, "end": b} for p, a, b in refs]
        return atlas_view.same_code_in(table or self.TABLE, view, found, ["x", "y", "z"])

    def test_lines_that_do_not_vary_hold_everywhere(self):
        self.assertEqual(self.same("x", ("a.c", 1, 3)), "all")
        self.assertEqual(self.same("x", ("a.c", 6, 9)), "all")  # どの構成でも通らない行は、構成の違いではない

    def test_lines_that_vary_name_the_configurations(self):
        self.assertEqual(self.same("x", ("a.c", 1, 6)), "x || y")
        self.assertEqual(self.same("z", ("a.c", 1, 6)), "z")
        self.assertEqual(self.same("x", ("b.c", 1, 2), ("a.c", 5, 5)), "x || y")

    def test_undecided_and_absent_files_are_not_claimed(self):
        self.assertEqual(self.same("x", ("u.c", 1, 2)), "x || z")
        self.assertEqual(self.same("y", ("u.c", 1, 2)), "")
        self.assertEqual(self.same("x", ("w.c", 1, 2)), "x || y")
        self.assertEqual(self.same("x", ("b.c", 1, 2), table={**self.TABLE, "scope": ["a.c"]}), "")
        self.assertEqual(self.same("other", ("a.c", 1, 2)), "")

    def test_a_table_without_kinds_uses_the_confirmed_configurations(self):
        table = {k: v for k, v in self.TABLE.items() if k != "kinds"}
        self.assertEqual(self.same("x", ("a.c", 1, 3), table=table), "all")
        del table["unbuilt"]  # z を調べた跡が無い
        self.assertEqual(self.same("x", ("a.c", 1, 3), table=table), "x || y")

    def test_a_configuration_without_a_view_is_not_claimed(self):
        table = {**self.TABLE, "kinds": {"x": "c", "y": "c"}}
        self.assertEqual(self.same("x", ("a.c", 1, 3), table=table), "x || y")


class ProjectionTest(ReviewCase):
    """#228・#229: 人と AI に見せる構成の条件と、一覧から探すための欄。"""

    def test_index_and_chapters_show_where_the_lines_hold(self):
        ledger = self.repo / "facts" / "ledger.jsonl"
        fact = {**atlas_run.read_ledger(self.repo)[0], "presence": "cfg-a"}
        ledger.write_text(json.dumps(fact, ensure_ascii=False) + "\n", encoding="utf-8")
        [item] = (self.repo / "ai-knowledge" / "items").glob("*/*.md")
        item.write_text(item.read_text("utf-8").replace("cfg-a || cfg-b", "cfg-a"), encoding="utf-8")
        table = {"files": {}, "unknown": {}, "kinds": {"cfg-a": "c", "cfg-b": "c"}}
        path = self.repo / atlas_run.PRESENCE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)

        def rebuilt(table: dict) -> tuple[dict, str]:
            path.write_text(json.dumps(table), encoding="utf-8")
            atlas_run.rebuild_index(self.repo)
            [entry] = json.loads((self.repo / "ai-knowledge" / "index.json").read_text("utf-8"))
            return entry, atlas_run.rendered_human(self.repo)["human-knowledge/02-partitions/net.md"]

        entry, chapter = rebuilt(table)
        self.assertEqual((entry["presence"], entry["applies"]), ("cfg-a", "all"))
        self.assertEqual(entry["source_files"], ["src/net.c"])
        self.assertTrue(entry["title"])
        self.assertNotIn("〔cfg-a〕", chapter)
        ref = fact["refs"][0]
        table["files"] = {"src/net.c": [{"lines": [ref["start"], ref["start"]], "configs": ["cfg-a"]}]}
        entry, chapter = rebuilt(table)
        self.assertEqual(entry["applies"], "cfg-a")
        self.assertIn("〔cfg-a〕", chapter)


class GateTest(ReviewCase):
    def write_table(self) -> None:
        path = self.repo / atlas_run.PRESENCE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(TABLE), encoding="utf-8")

    def facts(self, **change) -> list[dict]:
        return [{**f, **change} for f in atlas_run.read_ledger(self.repo)]

    def test_no_table_no_check(self):
        self.assertEqual(atlas_run.presence_problems(self.repo, self.facts(presence="")), [])
        self.assertEqual(atlas_run.never_built_problems(self.repo, self.facts()), [])

    def test_presence_is_required_on_varying_evidence(self):
        self.write_table()
        self.assertEqual(atlas_run.presence_problems(self.repo, self.facts()), [])  # cfg-a || cfg-b がある
        for missing in ("", "all"):
            [problem] = atlas_run.presence_problems(self.repo, self.facts(presence=missing))
            self.assertIn("G-PRESENCE", problem)
            self.assertIn("src/net.c:3-5（通る構成: cfg-a）", problem)
        cfg = atlas_run.load_config(self.repo)
        # 台帳の事実に presence が無ければ、節目のゲートが止める
        ledger = self.repo / "facts" / "ledger.jsonl"
        rows = [json.loads(x) for x in ledger.read_text("utf-8").splitlines() if x.strip()]
        ledger.write_text("".join(json.dumps({**r, "presence": ""}) + "\n" for r in rows), encoding="utf-8")
        self.assertTrue(any("G-PRESENCE" in p for p in atlas_run.gate_problems(self.repo, cfg, "milestone")))

    def test_evidence_beyond_the_scope_of_the_views_is_refused(self):
        """範囲を絞って作った表に無いファイルは、「どの構成でも通る」のではなく、調べていない（#34）。"""
        path = self.repo / atlas_run.PRESENCE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"files": {}, "unknown": {}, "scope": ["src/other.c"]}), encoding="utf-8")
        for presence in ("", "cfg-a"):
            [problem] = atlas_run.presence_problems(self.repo, self.facts(presence=presence))
            self.assertIn("src/net.c", problem)
            self.assertIn("--include", problem)
        source = atlas_run.atlas_unit.SourceText(["int a;"], "utf-8", ())
        table = atlas_run.load_presence(self.repo)
        self.assertIsNone(atlas_run.view_text(self.repo, "cfg-a", "src/net.c", source, table))
        self.assertIsNotNone(atlas_run.view_text(self.repo, "cfg-a", "src/other.c", source, table))

    def test_never_built_needs_knowledge_or_an_adr(self):
        self.write_table()
        problems = atlas_run.never_built_problems(self.repo, self.facts())
        self.assertEqual([p.split(": ", 1)[1].split("（")[0] for p in problems], ["src/net.c:8-8", "src/old.c:1-9"])
        cited = self.facts()
        cited[0] = {**cited[0], "refs": [*cited[0]["refs"], {"path": "src/net.c", "start": 7, "end": 9}]}
        self.assertEqual(len(atlas_run.never_built_problems(self.repo, cited)), 1)
        decisions = self.repo / atlas_run.DECISIONS_FILE
        decisions.write_text(
            decisions.read_text("utf-8")
            + "\n## ADR-1: 使っていない古い実装を外す\n\n- **分母から外す**: never-built:src/old.c\n",
            encoding="utf-8",
        )
        self.assertEqual(atlas_run.never_built_problems(self.repo, cited), [])
        decisions.write_text(
            decisions.read_text("utf-8") + "\n## ADR-2: 残りも外す\n\n- **分母から外す**: never-built:src/*\n",
            encoding="utf-8",
        )
        self.assertEqual(atlas_run.never_built_problems(self.repo, self.facts()), [])

    def test_never_built_waits_for_a_knowledge_run(self):
        """setup・plan の走行の finish では G-NEVER-BUILT を求めない。事実を作る走行（explore など）で求める（#34）。"""
        self.write_table()
        cfg = atlas_run.load_config(self.repo)
        branch = atlas_run.current_branch(self.repo)
        state = atlas_run.load_state(self.repo)
        for kind, expected in (("setup", False), ("plan", False), ("explore", True), ("audit", True)):
            state["runs"][branch]["kind"] = kind
            atlas_run.save_state(self.repo, state)
            problems = atlas_run.gate_problems(self.repo, cfg, "finish")
            self.assertEqual(any("G-NEVER-BUILT" in p for p in problems), expected, kind)

    def test_many_problems_are_capped(self):
        many = {"files": {f"src/f{n:03}.c": [{"lines": [1, 1], "configs": []}] for n in range(30)}, "unknown": {}}
        path = self.repo / atlas_run.PRESENCE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(many), encoding="utf-8")
        problems = atlas_run.never_built_problems(self.repo, [])
        self.assertEqual(len(problems), atlas_run.GATE_LIST_MAX + 1)
        self.assertIn("ほか 10 件", problems[-1])


if __name__ == "__main__":
    unittest.main()
