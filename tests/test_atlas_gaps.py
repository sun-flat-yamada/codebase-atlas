"""結果の見直し（RocksDB の S0・mojo の S1）で直したことの戻り防止（#227・#230〜#235・#237・#238）。

述べていないコードを数えて単位を足すこと、作り直しで前の事実を黙って消さないこと、コメントだけの根拠に断りを付けること、
#include の関係を機械で足すこと、仕組みの単位・ヘッダと実装の組・GN の候補・採点の集計を、合成の題材で確かめる。
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_gaps  # noqa: E402
import atlas_run  # noqa: E402
import atlas_survey  # noqa: E402
import atlas_unit  # noqa: E402
import atlas_units  # noqa: E402
from test_atlas_gate import GateCase  # noqa: E402
from test_atlas_run import RunnerCase, run, sh  # noqa: E402
from test_atlas_unit import UnitPipelineCase, output  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def function(name: str, lines: int) -> str:
    return f"int {name}(int a) {{\n" + "".join(f"  a += {i};\n" for i in range(lines)) + "  return a;\n}\n\n"


class PureTest(unittest.TestCase):
    def test_comment_lines_are_told_from_strings_and_code(self):
        text = (
            '/* a\n b */ int x;\n// c\nconst char* s = "// no";  // yes\nauto r = R"(\n// inside\n)";\n'
            "int n = 1'000; // q\n/* z */\n\n/* open\n\n */\nchar c = '\"'; /*\nstill */\n"
        )
        lines = text.split("\n")
        self.assertEqual(atlas_gaps.comment_lines(lines), {1, 3, 9, 11, 12, 13, 15})
        self.assertEqual(atlas_gaps.code_lines("a.cc", ["#if A \\", " && B", "x();", "}", "", "// c"]), [3])
        self.assertEqual(atlas_gaps.code_lines("a.py", ["# c", "x()", ""]), [1, 2])  # 注釈の書き方を知らない言語

    def test_languages_with_other_strings_are_not_judged(self):
        lines = ["const all = `${root}/*.ts`;", "f();", "g();"]
        self.assertEqual(atlas_gaps.code_lines("a.ts", lines), [1, 2, 3])
        given = {"claims": [{"text": "x", "source_refs": [{"path": "a.ts", "start": 2, "end": 2}]}]}
        self.assertEqual(atlas_gaps.mark_comment_claims(given, lambda _p: lines)[1], 0)

    def test_runs_ignore_blank_lines_and_stop_at_evidence(self):
        code = [1, 2, 5, 6, 9, 10, 11]
        self.assertEqual(atlas_gaps.uncited_runs(code, {6}, 3), [(1, 5, 3), (9, 11, 3)])
        self.assertEqual(atlas_gaps.uncited_runs(code, {6}, 4), [])

    def test_ranges_grow_to_whole_declarations(self):
        lines = (function("a", 3) + function("b", 3)).split("\n")
        self.assertEqual(atlas_gaps.widen(lines, 9, 11), (8, 13))
        self.assertEqual(atlas_gaps.merged([(5, 9), (1, 3), (4, 5), (20, 21)]), [(1, 9), (20, 21)])

    def test_packs_stay_under_the_limit(self):
        lines = "".join(function(f"f{i}", 40) for i in range(12)).split("\n")
        packs = atlas_gaps.pack(lines, [(1, 200), (230, 300), (310, len(lines) - 1)], 1500)
        self.assertTrue(all(sum(atlas_gaps.tokens(lines, a, b) for a, b in p) <= 1500 for p in packs))
        covered = [n for p in packs for a, b in p for n in range(a, b + 1)]
        self.assertEqual(covered, [*range(1, 201), *range(230, 301), *range(310, len(lines))])

    def test_moved_ranges_are_found_again(self):
        old = function("a", 3).split("\n")
        spec = {"sources": [atlas_gaps.source_range("a.c", old, 1, 6)]}
        moved, lost = atlas_gaps.relocate(spec, lambda _p: ["// new", "", *old])
        self.assertEqual((moved["sources"][0]["start"], moved["sources"][0]["end"], lost), (3, 8, []))
        self.assertEqual(atlas_gaps.relocate(spec, lambda _p: ["int z;"]), (spec, ["a.c:1-6"]))
        self.assertEqual(atlas_gaps.relocate(spec, lambda _p: None)[1], ["a.c:1-6"])

    def test_claims_resting_on_comments_say_so(self):
        lines = ["// 上限は 8", "int f(void);", "/* 古い", "", "説明 */"]

        def claim(text: str, *refs: tuple[int, int]) -> dict:
            return {
                "text": text,
                "kind": "note",
                "source_refs": [{"path": "a.h", "start": a, "end": b} for a, b in refs],
            }

        given = {
            "claims": [
                claim("上限は 8", (1, 1), (3, 5)),
                claim("コメントでは、上限は 8", (1, 1)),
                claim("上限は 8", (1, 2)),
                claim("上限は 8", (1, 1), (2, 2)),
            ]
        }
        marked, count = atlas_gaps.mark_comment_claims(given, lambda _p: lines)
        self.assertEqual(count, 1)
        self.assertEqual(
            [c["text"][:5] for c in marked["claims"]], ["コメントで", "コメントで", "上限は 8", "上限は 8"]
        )
        self.assertEqual(atlas_gaps.mark_comment_claims(marked, lambda _p: lines)[1], 0)

    def test_includes_are_added_once(self):
        given = {"relations": [{"target": "./a.h", "kind": "Includes"}, {"target": "b.h", "kind": "calls"}]}
        got = atlas_unit.with_includes(given, {"includes": ["a.h", "b.h"]})
        self.assertEqual(got["relations"][2:], [{"target": "b.h", "kind": "includes"}])
        self.assertIs(atlas_unit.with_includes(given, {}), given)

    def test_header_and_source_of_the_same_name_can_share_a_unit(self):
        texts = {
            "s/a.h": ["int a();"] * 5,
            "s/a.cc": ['#include "a.h"', '#include "b.h"'],
            "s/b.h": ['#include "a.h"'],
            "s/big.h": ["x"] * 90,
            "s/big.cc": ["y"] * 90,
        }
        with tempfile.TemporaryDirectory() as tmp:
            for rel, lines in texts.items():
                (Path(tmp) / rel).parent.mkdir(exist_ok=True)
                (Path(tmp) / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")

            def make(group: int) -> tuple[dict, dict]:
                files = sorted(texts)
                specs, report = atlas_units.make_specs(files, Path(tmp), [], lambda _f: "s", None, 24000, files, group)
                return {s["unit"]: s for s in specs}, report

            alone, _ = make(0)
            specs, report = make(100)
        self.assertEqual(len(alone), 5)
        self.assertEqual(alone["mod/s/a.cc"]["includes"], ["s/a.h", "s/b.h"])
        self.assertEqual(sorted(specs), ["mod/s/a.cc", "mod/s/b.h", "mod/s/big.cc", "mod/s/big.h"])
        self.assertEqual([s["path"] for s in specs["mod/s/a.cc"]["sources"]], ["s/a.h", "s/a.cc"])
        self.assertEqual(specs["mod/s/a.cc"]["includes"], ["s/b.h"])
        self.assertEqual(report["grouped_files"], {"s/a.cc": ["s/a.h", "s/a.cc"]})
        graph = {u: s["depends_on"] for u, s in specs.items()}
        self.assertEqual(atlas_run.dependency_cycles(graph), [])  # まとめると a と b が互いに読む形になる
        self.assertEqual(len(report["cut_dependencies"]), 1)


class AskTest(UnitPipelineCase):
    """生成のときの機械の仕事（#230・#231・#232）。"""

    def test_a_redo_shows_the_earlier_output_and_tells_what_was_lost(self):
        spec = self.spec(includes=["src/other.h"])
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertNotIn("## 前の出力", self.calls()[-1]["stdin"])
        [item] = (self.repo / "ai-knowledge" / "items").glob("*/*.md")
        self.assertIn("- includes: src/other.h", item.read_text("utf-8"))
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=5, end=6))
        rc, _, err = self.ask(spec, "--redo")
        self.assertEqual(rc, 0, err)
        self.assertIn("## 前の出力", self.calls()[-1]["stdin"])
        self.assertIn("接続を張る", self.calls()[-1]["stdin"])
        self.assertIn("src/net.c:3-4", err)
        self.assertEqual(self.records()[-1]["no_longer_cited"], ["src/net.c:3-4"])


class CommentClaimTest(UnitPipelineCase):
    net_bytes = b"// connects\n" + UnitPipelineCase.net_bytes

    def test_a_claim_from_a_comment_is_marked_without_a_retry(self):
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=1, end=1))
        self.assertEqual(self.ask(self.spec())[0], 0)
        self.assertEqual(self.records()[-1]["comment_only_marked"], 1)
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(atlas_run.read_ledger(self.repo)[0]["claim"].startswith("コメントでは、"))


class GapUnitsTest(RunnerCase):
    """#227・#238・#233: 述べていないコードと、仕組みの単位。"""

    def setUp(self) -> None:
        super().setUp()
        self.text = function("told", 40) + "#ifdef DBG\nint check(void);\n#endif\n" + function("silent", 40)
        (self.source / "src/a.c").write_text(self.text, encoding="utf-8")
        (self.source / "src/b.c").write_text(function("other", 5), encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "files")
        self.init()
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": {"rel": {}, "dbg": {}}}))
        lines = self.text.split("\n")
        self.guard = lines.index("int check(void);") + 1
        table = {"files": {"src/a.c": [{"lines": [self.guard] * 2, "configs": ["dbg"]}]}, "unknown": {}}
        self.commit(atlas_run.PRESENCE_FILE, json.dumps(table))
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.write_plan()
        for name in ("rel", "dbg"):
            view = atlas_run.view_dir(self.repo, name) / "src"
            view.mkdir(parents=True)
            shown = [("" if name == "rel" and n == self.guard else x) for n, x in enumerate(lines, 1)]
            (view / "a.c").write_text("\n".join(shown), encoding="utf-8")
            (view / "b.c").write_text(function("other", 5), encoding="utf-8")
        rc, self.out, err = self.plan("units", "--view", "rel", "--view", "dbg", "--include", "src/[ab].c")
        self.assertEqual(rc, 0, err)
        self.cite(1, 42)

    def plan(self, *argv: str) -> tuple[int, str, str]:
        return run("plan", argv[0], "--repo", str(self.repo), *argv[1:])

    def cite(self, start: int, end: int, view: str = "rel") -> None:
        old = atlas_run.read_ledger(self.repo)
        ref = {"path": "src/a.c", "start": start, "end": end}
        fact = {"id": f"F-src-{len(old):010x}", "unit": "mod/src/a.c", "kind": "flow", "claim": "x", "refs": [ref]}
        path = self.repo / "facts" / "ledger.jsonl"
        path.parent.mkdir(exist_ok=True)
        rows = [*old, {**fact, "presence": view, "view": view}]
        path.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")

    def gaps(self) -> dict:
        rc, out, err = run("units", "gaps", "--repo", str(self.repo), "--json")
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def specs(self) -> dict[str, dict]:
        return {s["unit"]: s for _, s in atlas_run.unit_specs(self.repo)}

    def test_untold_code_is_counted_and_gets_its_own_unit(self):
        table = self.gaps()
        [gap] = table["gaps"]
        self.assertEqual((gap["path"], gap["view"], gap["code_lines"]), ("src/a.c", "rel", 42))
        [other] = table["other_configs"]
        self.assertEqual((other["start"], other["configs"]), (self.guard, ["dbg"]))
        self.assertIn("ほかの構成で通る所が 1 か所", self.out)
        before = atlas_run.read_ledger(self.repo)
        rc, out, err = self.plan("gaps")
        self.assertEqual(rc, 0, err)
        made = {u: s for u, s in self.specs().items() if u.startswith("gap/")}
        self.assertEqual({s["view"] for s in made.values()}, {"rel", "dbg"})
        silent = next(s for s in made.values() if s["view"] == "rel")
        self.assertEqual((silent["depends_on"], silent["presence"]), (["mod/src/a.c"], "rel"))
        [src] = silent["sources"]
        self.assertTrue(self.text.split("\n")[src["start"] - 1].startswith("int silent"))
        self.assertEqual(atlas_run.read_ledger(self.repo), before)
        self.assertIn("足した単位 0", self.plan("gaps")[1])  # 同じ所を 2 度は聞かない
        self.assertEqual(self.plan("units", "--view", "rel", "--view", "dbg", "--include", "src/[ab].c")[0], 0)
        self.assertLessEqual(set(made), set(self.specs()))  # 作り直しても消えない
        self.cite(src["start"], src["end"])
        self.cite(self.guard, self.guard, "dbg")
        table = self.gaps()
        self.assertEqual((table["gaps"], table["other_configs"]), ([], []))

    def test_the_wrong_view_does_not_settle_lines_of_another_configuration(self):
        self.cite(1, len(self.text.split("\n")))
        self.assertEqual(len(self.gaps()["other_configs"]), 1)

    def test_the_entry_tells_readers_what_was_not_told(self):
        atlas_run.write_json(self.repo / atlas_gaps.GAPS_FILE, self.gaps())
        self.assertIn("根拠にしていないコードが 2 か所", atlas_run.render_ai_entry(self.repo))

    def test_replanning_moves_the_dependencies_to_the_new_units(self):
        units = ("units", "--view", "rel", "--view", "dbg", "--include", "src/[ab].c")
        base = ("--view", "rel", "--source", "src/a.c", "--source", "src/b.c")
        self.assertEqual(self.plan("mechanism", "m", "--question", "q", *base)[0], 0)
        self.assertEqual(self.plan("gaps")[0], 0)
        whole = self.specs()["mech/m"]["depends_on"]
        self.assertEqual(whole, ["mod/src/a.c", "mod/src/b.c"])
        with mock.patch.object(atlas_units, "HEAD_ROOM_TOKENS", 1900):
            rc, _, err = self.plan(*units, "--budget-tokens", "2000")
        self.assertEqual(rc, 0, err)
        specs = self.specs()
        self.assertIn("mod/src/a.c:2", specs)  # 分かれた
        self.assertIn("mod/src/a.c:2", specs["mech/m"]["depends_on"])
        self.assertEqual(self.plan(*units)[0], 0)  # 戻しても壊れない
        self.assertEqual(self.specs()["mech/m"]["depends_on"], whole)

    def test_a_mechanism_unit_carries_the_question_and_never_truncates(self):
        base = ("mechanism", "retry", "--question", "失敗したら\n誰がやり直すか", "--view", "rel")
        rc, _, err = self.plan(*base, "--source", "src/b.c", "--source", "src/a.c:1-10")
        self.assertEqual(rc, 0, err)
        spec = self.specs()["mech/retry"]
        self.assertEqual(spec["depends_on"], ["mod/src/a.c", "mod/src/b.c"])
        body, meta = atlas_unit.build_body(spec, atlas_run.view_dir(self.repo, "rel"), {})
        self.assertIn("## この単位の問い\n\n失敗したら 誰がやり直すか", body)
        self.assertFalse(meta["truncated"])
        for more, why in (
            (("--source", "src/b.c"), "もうあります"),
            (("--force", "--source", "src/none.c"), "ファイルがありません"),
            (("--force", "--source", "../x.c"), "ファイルがありません"),
            (("--force", "--source", "src/b.c:3-99"), "範囲が正しくありません"),
            (("--force", "--source", "src/a.c", "--budget-tokens", "1500"), "収まりません"),
        ):
            with self.subTest(why):
                rc, _, err = self.plan(*base, *more)
                self.assertEqual(rc, 2)
                self.assertIn(why, err)
        self.assertEqual(self.specs()["mech/retry"], spec)
        rc, _, err = run("gate", "milestone", "--repo", str(self.repo))
        self.assertNotIn("mech/", err)


class FinishTest(GateCase):
    def test_finish_records_the_gaps(self):
        spec = self.plan_with_unit()
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 0, err)
        table = json.loads((self.repo / atlas_gaps.GAPS_FILE).read_text("utf-8"))
        self.assertGreater(table["cited_lines"], 0)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")


class GnTargetsTest(unittest.TestCase):
    def test_code_split_by_os_offers_target_os(self):
        def candidates(files: dict[str, str]) -> dict[str, dict]:
            with tempfile.TemporaryDirectory() as tmp:
                for rel, text in files.items():
                    (Path(tmp) / rel).write_text(text, encoding="utf-8")
                return {c["id"]: c for c in atlas_survey.survey(Path(tmp), "0" * 40)["candidates"]}

        conds = ("#if BUILDFLAG(IS_WIN)", "#if BUILDFLAG(IS_WIN) || BUILDFLAG(IS_LINUX)", "#ifdef OS_MAC")
        code = "".join(f"{c}\n#endif\n" for c in conds)
        got = candidates({".gn": "", "a.cc": code})
        self.assertEqual(sorted(c for c in got if c.startswith("gn-target:")), ["gn-target:mac", "gn-target:win"])
        win = got["gn-target:win"]
        self.assertEqual((win["options"], win["evidence"]), (['--args=target_os="win"'], "a.cc:1"))
        self.assertFalse(win["recommended"])
        self.assertIn("2 か所", win["why"])
        self.assertFalse([c for c in candidates({"a.cc": code}) if c.startswith("gn")])  # GN でなければ出さない


class ScoreTest(unittest.TestCase):
    def setUp(self) -> None:
        spec = importlib.util.spec_from_file_location("s0_score", ROOT / "bench/s0-rocksdb/score.py")
        self.score = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.score)

    def test_grades_are_counted_only_when_complete_and_real(self):
        good = {"a": {"grade": "full", "facts": ["F-1"]}, "b": {"grade": "none"}, "c": {"grade": "partial"}}
        got, problems = self.score.tally(good, ["a", "b", "c"], {"F-1"})
        self.assertEqual(problems, [])
        self.assertEqual((got["full"], got["partial"], got["none"], got["without_facts"]), (1, 1, 1, ["c"]))
        bad = {"a": {"grade": "full", "facts": ["F-9"]}, "x": {"grade": "ok"}}
        self.assertEqual(len(self.score.tally(bad, ["a", "b"], {"F-1"})[1]), 4)

    def test_samples_repeat(self):
        ids = [f"F-{i}" for i in range(50)]
        first = self.score.sample(ids, 5, "1")
        self.assertEqual(first, self.score.sample(ids[::-1], 5, "1"))
        self.assertNotEqual(first, self.score.sample(ids, 5, "2"))

    def test_recorded_grades_match_the_reports(self):
        for bench, report in (("s0-rocksdb", "2026-12-22-s0-rocksdb.md"), ("s1-mojo", "2026-12-22-s1-mojo.md")):
            with self.subTest(bench):
                props = [p[0] for p in json.loads((ROOT / "bench" / bench / "propositions.json").read_text("utf-8"))]
                grades = json.loads((ROOT / "bench" / bench / "grades.json").read_text("utf-8"))["grades"]
                got, problems = self.score.tally(grades, props, set())
                self.assertEqual(problems, [])
                text = (ROOT / "docs/evaluations" / report).read_text("utf-8")
                full, partial, none = map(int, re.search(r"完全 (\d+)・一部 (\d+)・無し (\d+)", text).groups())
                self.assertEqual((got["full"], got["partial"], got["none"]), (full, partial, none))


if __name__ == "__main__":
    unittest.main()
