"""単位の進み具合と台帳の一貫性（#152・#155・#162・#163・#165・#172・#175・#178）の回帰テスト。

前の走行で終わった単位でも、根拠が変わっていれば残りとして出て、作り直すまで完了しないこと、計画に入らないファイルと
構成に合わない presence を完了のゲートが見つけること、台帳の開き直し・取り下げ・表が壊れないことを確かめる。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_ops  # noqa: E402
import atlas_review  # noqa: E402
import atlas_run  # noqa: E402
import atlas_unit  # noqa: E402
import atlas_view  # noqa: E402
from test_atlas_gate import GateCase, LegacySourceTest  # noqa: E402
from test_atlas_ops import BASE  # noqa: E402
from test_atlas_presence_gates import TABLE  # noqa: E402
from test_atlas_review import ReviewCase  # noqa: E402
from test_atlas_run import run, sh  # noqa: E402


class ProgressTest(GateCase):
    """explore → コードの変更 → sync → update → 作業リスト → 残り → 作り直し → 完了（#172）。"""

    def done(self, spec: Path) -> None:
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        self.commit_all("unit")

    def pending(self) -> list[str]:
        rc, out, err = run("units", "pending", "--repo", str(self.repo), "--plan", str(self.repo / "01-plan" / "units"))
        self.assertEqual(rc, 0, err)
        return out.splitlines()

    def test_changed_evidence_reopens_a_unit_that_an_earlier_run_finished(self):
        spec = self.plan_with_unit()
        self.done(spec)
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.r("finish")[0], 0)
        text = (self.source / "src" / "net.c").read_text("utf-8").replace("return fd > 0;", "return fd >= 0;")
        self.team_commit("src/net.c", text)
        os.environ["ATLAS_TODAY"] = "20261220"
        self.assertEqual(self.r("start", "update")[0], 0)
        self.assertEqual([x.split("\t")[0] for x in self.pending()], ["mod/net"])
        rc, out, _ = self.r("gate", "finish")
        self.assertEqual(rc, 1)
        self.assertIn("未消化の単位: mod/net", out)
        self.assertNotIn("skip", self.ask(spec)[1])
        self.assertEqual([x.split("\t")[0] for x in self.pending()], ["mod/net"])  # 検証がまだ
        self.done(spec)
        self.assertEqual(self.pending(), [])
        rc, out, _ = self.r("gate", "finish")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.r("finish")[0], 0)

    def test_dependency_errors_after_the_approval_are_found(self):
        spec = self.plan_with_unit()
        data = json.loads(spec.read_text("utf-8"))
        self.commit("01-plan/units/mod__net.json", json.dumps({**data, "depends_on": ["mod/net"]}))
        self.assertIn("依存が輪になっています", self.r("gate", "milestone")[1])
        self.commit("01-plan/units/mod__net.json", json.dumps({**data, "depends_on": ["mod/none"]}))
        self.assertIn("mod/none は、どの単位の定義にもありません", self.r("gate", "milestone")[1])

    def test_a_change_under_redaction_does_not_loop(self):
        """伏せ字の中だけが変わると、指紋は同じでも残りに出る。ask はそれを作り直す（残りが消えなくならない）。"""
        key = "AKIA" + "ABCDEFGHIJKLMNOP"
        text = (
            (self.source / "src" / "net.c").read_text("utf-8").replace("return fd > 0;", f"return fd > 0; /* {key} */")
        )
        spec = self.plan_with_unit()
        self.team_commit_in_run(text)
        self.done(spec)
        self.assertEqual(self.r("finish")[0], 0)
        self.team_commit("src/net.c", text.replace("MNOP", "ZZZZ"))
        os.environ["ATLAS_TODAY"] = "20261221"
        self.assertEqual(self.r("start", "update")[0], 0)
        self.assertEqual([x.split("\t")[0] for x in self.pending()], ["mod/net"])
        self.assertNotIn("skip", self.ask(spec)[1])
        self.done(spec)
        self.assertEqual(self.pending(), [])

    def team_commit_in_run(self, text: str) -> None:
        """いまの走行をやめて、コードを変えてから explore を始め直す。"""
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)
        self.team_commit("src/net.c", text)
        os.environ["ATLAS_TODAY"] = "20261220"
        self.assertEqual(self.r("start", "explore")[0], 0)

    def test_dead_line_changes_do_not_reopen_a_unit_without_the_view(self):
        """構成ビューの無い機械でも、その構成で通らない行だけの変更では残りに出さない。"""
        spec = self.plan_with_unit()
        table = {"files": {"src/net.c": [{"lines": [8, 8], "configs": ["cfg-b"]}]}, "unknown": {}}
        (self.repo / atlas_run.PRESENCE_FILE).write_text(json.dumps(table), encoding="utf-8")
        data = json.loads(spec.read_text("utf-8")) | {"view": "cfg-a", "presence": "cfg-a"}
        spec.write_text(json.dumps(data), encoding="utf-8")
        view = atlas_run.view_dir(self.repo, "cfg-a") / "src" / "net.c"
        view.parent.mkdir(parents=True)
        text = (self.source / "src" / "net.c").read_text("utf-8")
        view.write_bytes(atlas_view.blank_lines(text.encode(), {8}))
        self.commit_all("view")
        self.done(spec)
        self.assertEqual(self.r("finish")[0], 0)
        self.team_commit("src/net.c", text.replace("    return 0;", "    return 1;"))
        os.environ["ATLAS_TODAY"] = "20261220"
        self.assertEqual(self.r("start", "update")[0], 0)
        self.assertEqual(self.pending(), [])
        shutil.rmtree(atlas_run.view_dir(self.repo, "cfg-a"))
        self.assertEqual(self.pending(), [])
        self.team_commit_check(text)

    def team_commit_check(self, text: str) -> None:
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)
        self.team_commit("src/net.c", text.replace("fd > 0", "fd >= 0"))
        os.environ["ATLAS_TODAY"] = "20261221"
        self.assertEqual(self.r("start", "update")[0], 0)
        self.assertEqual([x.split("\t")[0] for x in self.pending()], ["mod/net"])

    def test_a_view_of_another_snapshot_is_not_read(self):
        spec = self.plan_with_unit()
        view = atlas_run.view_dir(self.repo, "cfg-a") / "src" / "net.c"
        view.parent.mkdir(parents=True)
        text = (self.source / "src" / "net.c").read_text("utf-8")
        view.write_text(text.replace("fd > 0", "fd >= 0"), encoding="utf-8")
        data = json.loads(spec.read_text("utf-8")) | {"view": "cfg-a", "presence": "cfg-a"}
        spec.write_text(json.dumps(data), encoding="utf-8")
        self.commit_all("view")
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, 2)
        self.assertIn("と合いません", err)
        view.write_text(text.replace("    return fd > 0;\n", "\n"), encoding="utf-8")  # 通らない行を空白にしただけ
        self.assertEqual(self.ask(spec)[0], 0)
        self.commit_all("unit")
        # 作った後に取り違えたビューでも、ゲートが見つける
        view.write_text(text.replace("fd > 0", "fd >= 0"), encoding="utf-8")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 1, out)


class LegacyViewTest(LegacySourceTest):
    """Shift_JIS のソースから作った構成ビューを、断面と合うものとして読む（#163・#168）。"""

    test_unknown_encoding_stops = None
    test_body_and_evidence_use_newline_lines = None

    def test_view_keeps_the_bytes(self):
        spec = self.plan_with_unit()
        data = json.loads(spec.read_text("utf-8")) | {"view": "cfg-a", "presence": "cfg-a"}
        spec.write_text(json.dumps(data), encoding="utf-8")
        self.commit_all("view")
        result = {"skipped": [{"path": "src/net.c", "start": 8, "end": 8}], "variance": {}, "unbuilt": []}
        result |= {"unknown": {"files": []}, "built": ["src/net.c"]}
        atlas_view.write(atlas_run.views_root(self.repo) / "cfg-a", result, self.source, materialize=True)
        self.assertIn("接続を張る".encode("cp932"), (atlas_run.view_dir(self.repo, "cfg-a") / "src/net.c").read_bytes())
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, 0, err)


class CoverageTest(GateCase):
    plan_coverage = "on"

    def test_files_outside_the_plan_are_reported(self):
        self.commit(atlas_run.PRESENCE_FILE, json.dumps({"files": {}, "unknown": {}}))
        self.assertEqual(self.r("finish")[0], 0)  # setup では調べない
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.commit("01-plan/units/mod__net.json", self.spec().read_text("utf-8"))
        self.write_plan()
        self.assertEqual(self.r("approve-plan", "--by", "reviewer")[0], 0)
        rc, out, _ = self.r("gate", "finish")
        self.assertEqual(rc, 1)
        self.assertIn("どの単位にも入らないファイルがあります（G-COVER）: src/main.c", out)
        self.assertNotIn("src/net.c（", out)
        names = self.repo / "01-plan/units/surface__api.json"  # 名前の単位が読むのは抜粋だけ（#151）
        ref = {"path": "src/main.c", "start": 1, "end": 1}
        names.write_text(json.dumps({"unit": "api/x", "type": "surface", "sources": [ref]}), encoding="utf-8")
        cfg = atlas_run.load_config(self.repo)
        commit = json.loads(next((self.repo / "runs").glob("plan-*/run.json")).read_text("utf-8"))["source_commit"]
        self.assertIn("src/main.c", "".join(atlas_run.coverage_problems(self.repo, cfg, commit)))
        (self.repo / "01-plan/units/mod__net.json").rename(self.tmp / "net.json")  # 名前の単位だけでも調べる
        self.assertIn("src/net.c", "".join(atlas_run.coverage_problems(self.repo, cfg, commit)))
        (self.tmp / "net.json").rename(self.repo / "01-plan/units/mod__net.json")
        names.unlink()
        path = self.repo / atlas_run.DECISIONS_FILE
        adr = "\n## ADR-1: 入口は外す\n\n- **分母から外す**: file:src/main.c\n"
        self.commit(atlas_run.DECISIONS_FILE, path.read_text("utf-8") + adr)
        self.assertNotIn("G-COVER", self.r("gate", "finish")[1])


class PresenceTest(ReviewCase):
    """presence の中身が、定義した構成と presence.json に合うか（#178）。"""

    def setUp(self) -> None:
        super().setUp()
        path = self.repo / atlas_run.PRESENCE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(TABLE), encoding="utf-8")

    def problems(self, presence: str, start: int, end: int) -> list[str]:
        [fact, *_] = atlas_run.read_ledger(self.repo)
        ref = {"path": "src/net.c", "start": start, "end": end}
        return atlas_run.presence_problems(self.repo, [{**fact, "presence": presence, "refs": [ref]}])

    def test_names_must_exist_and_reach_the_evidence(self):
        self.assertEqual(self.problems("cfg-a", 4, 4), [])
        self.assertEqual(self.problems("cfg-b", 3, 5), [])  # 3 行目と 5 行目は cfg-b でも通る
        self.assertIn("1 行も通りません", self.problems("cfg-b", 4, 4)[0])
        self.assertIn("1 行も通りません", self.problems("cfg-a || cfg-b", 4, 4)[0])
        self.assertIn("一覧に無い名前があります: cfg-z", self.problems("cfg-z", 4, 4)[0])
        [fact, *_] = atlas_run.read_ledger(self.repo)
        both = [{"path": "src/net.c", "start": n, "end": n} for n in (4, 6)]  # 枝を並べて引く主張
        self.assertEqual(atlas_run.presence_problems(self.repo, [{**fact, "presence": "cfg-b", "refs": both}]), [])
        for everywhere in ("", "all", "All", "ALL"):
            self.assertIn("presence がありません", self.problems(everywhere, 4, 4)[0])

    def test_a_wide_citation_does_not_account_for_a_dead_range(self):
        [fact, *_] = atlas_run.read_ledger(self.repo)
        for (start, end), handled in (((7, 9), True), ((8, 8), True), ((3, 9), False)):
            refs = [{"path": "src/net.c", "start": start, "end": end}]
            found = atlas_run.never_built_problems(self.repo, [{**fact, "refs": refs}])
            self.assertEqual(any("src/net.c" in p for p in found), not handled, (start, end))

    def test_a_dead_block_with_directives_is_one_citation(self):
        table = {"files": {"src/net.c": [{"lines": [n, n], "configs": []} for n in (3, 5)]}, "unknown": {}}
        (self.repo / atlas_run.PRESENCE_FILE).write_text(json.dumps(table), encoding="utf-8")
        [fact, *_] = atlas_run.read_ledger(self.repo)
        facts = [{**fact, "refs": [{"path": "src/net.c", "start": 2, "end": 6}]}]
        self.assertEqual(len(atlas_run.never_built_problems(self.repo, facts)), 2)
        lines = ["", "#if 0", "int x;", "#define Y 1", "int z;", "#endif"]
        with mock.patch.object(atlas_run, "source_lines_at", lambda *_: lines):
            self.assertEqual(atlas_run.never_built_problems(self.repo, facts), [])

    def test_missing_table_is_reported_at_the_finish_of_a_knowledge_run(self):
        (self.repo / atlas_run.PRESENCE_FILE).unlink()
        cfg = atlas_run.load_config(self.repo)
        state = atlas_run.load_state(self.repo)
        state["runs"][atlas_run.current_branch(self.repo)]["kind"] = "explore"
        atlas_run.save_state(self.repo, state)
        for layer, expected in (("milestone", False), ("finish", True)):
            problems = atlas_run.gate_problems(self.repo, cfg, layer)
            self.assertEqual(any(atlas_run.PRESENCE_FILE in p for p in problems), expected, layer)


class EvidenceHashTest(unittest.TestCase):
    """事実の ID だけが変わっても、人の確認は古くならない（#152）。"""

    LINES = ["int f(void) {", "  return 1;", "}"]

    def digest(self, fid: str, legacy: bool = False, lines: list[str] | None = None) -> str:
        refs = [{"path": "a.c", "start": 1, "end": 3, "sha256": "x"}]
        facts = [{"id": fid, "claim": "c", "refs": refs}]
        return atlas_review.evidence_hash(facts, lambda c, p: lines or self.LINES, "c" * 40, legacy=legacy)[0]

    def test_ids_do_not_enter_the_hash_and_old_records_still_match(self):
        self.assertEqual(self.digest("F-a-1"), self.digest("F-a-2"))
        self.assertNotEqual(self.digest("F-a-1"), self.digest("F-a-1", lines=["int f(void) {", "  return 2;", "}"]))
        now = {"evidence_hash": self.digest("F-a-1"), "evidence_hash_legacy": [self.digest("F-a-1", legacy="ids")]}
        self.assertFalse(atlas_review.evidence_changed(self.digest("F-a-1", legacy="ids"), now))
        self.assertFalse(atlas_review.evidence_changed(now["evidence_hash"], now))
        self.assertTrue(atlas_review.evidence_changed("sha256:" + "0" * 64, now))


class FrontMatterTest(unittest.TestCase):
    def test_quoted_values_keep_hashes_and_commas(self):
        text = "\n".join(
            [
                "---",
                'title: "C # 入門 \\"a\\""',
                "plain: 値 # 注釈",
                "one: 'it''s # x'  # 注釈",
                'paths: ["src/a, b.c:1-2", src/c.c:3-4] # 注釈',
                "list:",
                '  - "x # y"',
                "---",
            ]
        )
        meta, _ = atlas_run.front_matter(text)
        self.assertEqual(meta["title"], 'C # 入門 "a"')
        self.assertEqual(meta["plain"], "値")
        self.assertEqual(meta["one"], "it's # x")
        self.assertEqual(meta["paths"], ["src/a, b.c:1-2", "src/c.c:3-4"])
        self.assertEqual(meta["list"], ["x # y"])

    def test_apostrophes_inside_plain_values_do_not_join(self):
        self.assertEqual(atlas_run.split_flow("don't.c, won't.c"), ["don't.c", "won't.c"])

    def test_rendered_lists_can_be_read_back(self):
        values = ["src/a, b.c:1-2", "src/c.c:3-4", "x #y", "[z]"]
        meta, _ = atlas_run.front_matter(f"---\nv: {atlas_unit.yaml_list(values)}\n---\n")
        self.assertEqual(meta["v"], values)


class QueueTest(ReviewCase):
    """判断待ちの台帳（#165）。"""

    def q(self, *argv: str) -> None:
        rc, _, err = run("queue", argv[0], "--repo", str(self.repo), *argv[1:])
        self.assertEqual(rc, 0, err)

    def test_reopening_brings_the_new_choices(self):
        self.q("add", "decision", "--subject", "s", "--candidate", "a", "--recommend", "a")
        qid = atlas_run.queue_id("decision", "s", "")
        self.q("resolve", qid, "--choice", "a", "--by", "reviewer")
        os.environ["ATLAS_NOW"] = "2026-12-20T00:00:00+00:00"
        self.addCleanup(os.environ.pop, "ATLAS_NOW", None)
        self.q("add", "decision", "--subject", "s", "--candidate", "b", "--candidate", "c", "--recommend", "c")
        item = atlas_run.queue_items(atlas_run.queue_events(self.repo, "decision"))[qid]
        self.assertIsNone(item["resolution"])
        self.assertEqual((item["candidates"], item["recommendation"]), (["b", "c"], "c"))

    def test_a_unit_held_again_after_a_decision_is_queued_again(self):
        branch = atlas_run.current_branch(self.repo)
        atlas_run.hold_unit(self.repo, branch, "mod/net", "3 回合わなかった")
        [(qid, item)] = atlas_run.queue_items(atlas_run.queue_events(self.repo, "verification")).items()
        self.assertIsNone(item["resolution"])
        self.q("resolve", qid, "--choice", "redo", "--by", "reviewer")
        atlas_run.hold_unit(self.repo, branch, "mod/net", "3 回合わなかった")
        item = atlas_run.queue_items(atlas_run.queue_events(self.repo, "verification"))[qid]
        self.assertIsNone(item["resolution"])

    def test_table_cells_survive_backslashes(self):
        self.assertEqual(atlas_run.md_cell("a|b"), "a\\|b")
        self.assertEqual(atlas_run.md_cell("a\\|b"), "a\\\\\\|b")
        self.assertEqual(atlas_run.md_cell("C:\\x\ny"), "C:\\x<br>y")

    def test_no_commit_outside_a_run(self):
        sh(self.source, "git", "switch", "-q", "main")
        sh(self.source, "git", "switch", "-q", "-c", "feature")
        head = sh(self.source, "git", "rev-parse", "HEAD")
        atlas_run.append_event(self.repo, "decision", {"op": "add", "id": "DQ-x"})
        atlas_run.commit_queue(self.repo, self.repo, "decision", "queue")
        self.assertEqual(sh(self.source, "git", "rev-parse", "HEAD"), head)


class OpsLedgerTest(ReviewCase):
    """人・運用由来の事実の台帳（#175・#152）。"""

    def write(self, *records: dict) -> None:
        path = self.repo / atlas_ops.OPS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")

    def test_old_versions_do_not_need_a_living_target(self):
        old = atlas_ops.make_fact(**{**BASE, "unit": "UNIT-gone"})
        self.write(old)
        self.assertTrue(any("UNIT-gone" in p for p in atlas_run.ops_problems(self.repo)))
        self.write(old, atlas_ops.make_fact(**BASE))
        self.assertFalse(any("UNIT-gone" in p for p in atlas_run.ops_problems(self.repo)))
        self.write(old, {"id": old["id"], "retired": True, "by": "user:a", "reason": "廃止", "recorded_at": "x"})
        self.assertFalse(any("UNIT-gone" in p for p in atlas_run.ops_problems(self.repo)))

    def test_ledger_is_not_written_on_the_mainline(self):
        fact = atlas_ops.make_fact(**BASE)
        self.write(fact)
        self.commit("facts/keep.txt", "x\n")
        sh(self.repo, "git", "switch", "-q", "-C", "atlas/legacy")
        before = (self.repo / atlas_ops.OPS_FILE).read_text("utf-8")
        for argv in (
            ("verify", "--id", fact["id"], "--by", "user:a", "--verified-on", "2026-12-18"),
            ("retire", "--id", fact["id"], "--by", "user:a", "--reason", "廃止"),
        ):
            rc, _, err = run("ops", argv[0], "--repo", str(self.repo), *argv[1:])
            self.assertEqual(rc, 2, argv)
            self.assertIn("本線では作業しません", err)
        self.assertEqual((self.repo / atlas_ops.OPS_FILE).read_text("utf-8"), before)

    def test_items_may_be_derived_from_human_facts(self):
        fact = atlas_ops.make_fact(**BASE)
        self.write(fact, {**fact, "verified_on": "2026-06-01"})
        body = f"---\nid: HK-net-x\nderived-from: [{fact['id']}]\n---\n"
        path = self.repo / "human-knowledge" / "notes" / "x.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        self.assertFalse([p for p in atlas_run.check_ids(self.repo) if fact["id"] in p])


if __name__ == "__main__":
    unittest.main()
