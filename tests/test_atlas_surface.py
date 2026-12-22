"""名前の分母（公開 API・設定項目。#151）の単体テスト。

一覧の読み取り、単位の分け方と抜粋、1 段目の検査（省略した名前・根拠の無い名前・並べただけの主張）、
完了のゲート（G-SURFACE）と ADR での除外、計画の正本との突き合わせ、plan surface の一連の動きを確かめる。
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_plan  # noqa: E402
import atlas_run  # noqa: E402
import atlas_surface  # noqa: E402
import atlas_unit  # noqa: E402
from test_atlas_run import RunnerCase, run, sh  # noqa: E402

HEADER = """#pragma once
// 確保する
void* lib_alloc(size_t n);
void* lib_alloc_at(size_t n,
                   int node);

void  lib_free(void* p);
#ifdef WIN
void  lib_win(void);
#endif
"""
SOURCE = """#include "lib.h"

void* lib_alloc(size_t n) {
  if (n == 0) { return 0; }
  return get(n);
}
static int other(void) { return 1; }
"""
LISTING = (
    "api\tlib_alloc\t./include/lib.h:3\tdecl\n"
    "api\tlib_alloc_at\t./include/lib.h:4\tdecl\n"
    "api\tlib_free\t./include/lib.h:7\tdecl\n"
    "api\tlib_win\t./include/lib.h:9\tdecl\n"
    "api\tlib_alloc\t./src/lib.c:3\tdef\n"
    "api\tother\t./src/lib.c:7\tdef\n"
)
FILES = {"include/lib.h": HEADER.splitlines(), "src/lib.c": SOURCE.splitlines()}


def build(per_unit: int = 20, dead=lambda rel, line: line == 9 and rel == "include/lib.h", tag: str = ""):
    rows = atlas_surface.parse(LISTING)["api"]
    return atlas_surface.build_units("api", rows, FILES.get, dead, lambda rel: "core", "linux", [], per_unit, tag)


def claim(text: str, *refs: tuple[str, int, int]) -> dict:
    return {"text": text, "source_refs": [{"path": p, "start": a, "end": b} for p, a, b in refs]}


class ParseTest(unittest.TestCase):
    def test_only_declared_names_are_counted(self):
        rows = atlas_surface.parse(LISTING + LISTING)["api"]  # 同じ行の重なりは除く
        self.assertEqual(atlas_surface.names(rows), ["lib_alloc", "lib_alloc_at", "lib_free", "lib_win"])
        self.assertEqual([r["role"] for r in rows if r["name"] == "lib_alloc"], ["decl", "def"])
        self.assertEqual(atlas_surface.parse(atlas_surface.to_tsv("api", rows)), {"api": rows})

    def test_bad_rows_stop(self):
        for bad in (
            "api\tx\tinclude/lib.h\tdecl",
            "api\tx\ta.h:1\tuse",
            "a.h:1\tx\tdecl",
            "API\tx\ta.h:1\tdecl",
            "api\tx\t/a.h:1\tdecl",
            "api\tx\t../a.h:1\tdecl",
        ):
            with self.assertRaises(atlas_surface.SurfaceError, msg=bad):
                atlas_surface.parse(bad)


class WordTest(unittest.TestCase):
    def test_boundaries(self):
        cases = [
            ("lib_alloc", "lib_allocはメモリを確保する。", True),  # 仮名・漢字は語の続きではない
            ("lib_alloc", "関数lib_allocと", True),
            ("lib_alloc", "**lib_alloc** は", True),
            ("lib_alloc", "lib_alloc_at", False),
            ("lib_alloc", "mylib_alloc", False),
            ("lib_alloc", "lib_alloc* 系の関数", False),
            ("operatornew", "void* operator new(std::size_t n);", True),
            ("operatornew", "void* operator new[](std::size_t n);", False),
            ("operatornew[]", "void* operator new [] (std::size_t n);", True),
            ("operator==", "bool operator ==(A, B);", True),
            ("operator=", "bool operator==(A, B);", False),
            ("operator()", "int operator()(int);", True),
        ]
        for name, text, want in cases:
            self.assertEqual(bool(atlas_surface.word_re(name).search(text)), want, (name, text))


class UnitTest(unittest.TestCase):
    def test_units_carry_declarations_comments_and_definitions(self):
        [unit], hidden = build()
        self.assertEqual(hidden, ["lib_win"])
        self.assertEqual(unit["must_name"], ["lib_alloc", "lib_alloc_at", "lib_free"])
        self.assertEqual(
            unit["sources"],
            [{"path": "include/lib.h", "start": 2, "end": 7}, {"path": "src/lib.c", "start": 3, "end": 6}],
        )
        self.assertEqual((unit["view"], unit["presence"], unit["configs"]), ("linux", "linux", ["linux"]))

    def test_names_are_split_and_none_is_lost(self):
        units, _ = build(per_unit=2)
        self.assertEqual([u["must_name"] for u in units], [["lib_alloc"], ["lib_alloc_at", "lib_free"]])
        self.assertEqual([u["unit"] for u in units], ["api/include/lib.h/001", "api/include/lib.h/002"])
        self.assertEqual(build(tag="win-")[0][0]["unit"], "api/include/lib.h/win-001")

    def test_the_name_is_always_in_its_excerpt(self):
        """宣言の始まりより後ろに名前があるとき、名前の行を渡す。見つからない名前は hidden に出す。"""
        lines = ["LIB_BEGIN_DECLS", *["// 注釈"] * 9, "void* lib_first(int a,", "                int b,", "  int c);"]
        rows = atlas_surface.parse("api\tlib_first\ta.h:1\tdecl\napi\tlib_gone\ta.h:1\tdecl\n")["api"]
        [unit], hidden = atlas_surface.build_units(
            "api", rows, lambda rel: lines, lambda rel, n: False, lambda rel: "core", "linux", []
        )
        self.assertEqual(hidden, ["lib_gone"])
        [source] = unit["sources"]
        self.assertLessEqual(source["start"], 11)
        self.assertEqual(source["end"], 13)  # 引数の途中の , では切らない

    def test_ranges(self):
        lines = ["/* a", " * b */", "#define F(x) \\", "  g(x)", "int y;"]
        self.assertEqual(atlas_surface.decl_range(lines, 3), (1, 4))
        self.assertEqual(atlas_surface.def_range(["int f(void) { return 1; }", "int z;"], 1), (1, 1))

    def test_inline_bodies_are_part_of_the_declaration(self):
        """クラスの中に本体を書いた関数は、本体まで渡す。型の宣言は { で止める。"""
        body = ["  bool Full() const {", "    if (n_ > 7) {", '      Log("}");', "    }", "    return n_ > 7;", "  }"]
        self.assertEqual(atlas_surface.decl_range([*body, "  int g();"], 1), (1, 6))
        self.assertEqual(
            atlas_surface.decl_range(["  Q(int n)", "      : n_(n) {", "    Init();", "  }", "  int g;"], 1), (1, 4)
        )
        for text, end in (
            ("class Q {|  int f();|};", 1),
            ("class alignas(64) Q {|  int f();|};", 1),
            ("class API(x) Q final : public B {|  int f();|};", 1),
            ("public record P(int x) {|  int f() {}|}", 1),
            ("struct foo f(int a) {|  return a;|}|int b;", 3),
            ("int f() {|  /* a|  } b */|  g();|}|int z;", 5),
            ("int f() {|#if A|  if (x) {|#else|  if (y) {|#endif|  }|}|int z;", 8),
            ("  Q(int a)|      : a_(a),|        b_(0) {|    x();|  }|  int z;", 5),
            ("  Q(int a)|      : a_(a) {}|  int z;", 2),
        ):
            with self.subTest(text):
                self.assertEqual(atlas_surface.decl_range(text.split("|"), 1), (1, end))

    def test_class_members_are_found_by_their_last_name(self):
        """クラス::名前 の名前は、クラスの中の宣言には最後の名前だけがある。長い注釈は宣言に付けて渡す（#34）。"""
        lines = ["struct Opt {", *["  // 注釈"] * 12, "  bool sync = false;", "", "  int other;", "};"]
        rows = atlas_surface.parse("option\tOpt::sync\t./a.h:14\tdecl\noption\tOpt::gone\t./a.h:14\tdecl\n")["option"]
        [unit], hidden = atlas_surface.build_units(
            "option", rows, lambda rel: lines, lambda rel, n: False, lambda rel: "core", "linux", []
        )
        self.assertEqual((unit["must_name"], hidden), (["Opt::sync"], ["Opt::gone"]))
        self.assertEqual(unit["sources"], [{"path": "a.h", "start": 2, "end": 14}])


class StageOneTest(unittest.TestCase):
    MUST = ["lib_alloc", "lib_alloc_at", "lib_free"]
    INCLUDED = [{"path": "include/lib.h", "start": 2, "end": 7}]

    def check(self, *claims: dict, must: list[str] | None = None) -> list[str]:
        return atlas_surface.missing_names(
            {"claims": list(claims)}, must or self.MUST, self.INCLUDED, FILES.__getitem__
        )

    def test_all_names_with_their_lines_pass(self):
        self.assertEqual(
            self.check(
                claim("lib_alloc は確保し、lib_alloc_at はノードを選ぶ。", ("include/lib.h", 3, 5)),
                claim("`lib_free` は返す。", ("./include/lib.h", 7, 7)),
            ),
            [],
        )

    def test_abbreviated_and_lumped_names_fail(self):
        for text in ("lib_alloc(_at)・lib_free は…", "lib_alloc、lib_free など。"):
            [problem] = self.check(claim(text, ("include/lib.h", 2, 7)))
            self.assertTrue(problem.endswith(": lib_alloc_at"), problem)

    def test_a_name_must_be_cited(self):
        [problem] = self.check(claim("lib_alloc・lib_alloc_at・lib_free がある。", ("include/lib.h", 3, 5)))
        self.assertIn("根拠にしていません: lib_free", problem)

    def test_a_member_must_be_written_with_its_class(self):
        files = {"a.h": ["struct Opt {", "  bool sync = false;", "};"]}
        given = [{"path": "a.h", "start": 1, "end": 3}]

        def check(text: str, line: int) -> list[str]:
            output = {"claims": [claim(text, ("a.h", line, line))]}
            return atlas_surface.missing_names(output, ["Opt::sync"], given, files.__getitem__)

        self.assertEqual(check("Opt::sync は同期する", 2), [])
        self.assertIn("Opt::sync", check("sync は同期する", 2)[0])  # どのクラスの sync か分からない
        self.assertIn("根拠にしていません", check("Opt::sync は同期する", 3)[0])

    def test_a_list_of_names_is_not_a_claim(self):
        must = [f"f{i}" for i in range(7)]
        lines = {"a.h": [f"void f{i}(void);" for i in range(7)]}
        out = {"claims": [claim("・".join(must), ("a.h", 1, 7))]}
        [problem] = atlas_surface.missing_names(
            out, must, [{"path": "a.h", "start": 1, "end": 7}], lambda rel: lines[rel]
        )
        self.assertIn("名前を 7 個並べています", problem)

    def test_unit_stage1_uses_the_check(self):
        spec = {"unit": "api/x", "must_name": ["lib_missing"]}
        body, _ = atlas_unit.build_body(
            {**spec, "part": "core", "type": "surface", "key": "surface:x", "sources": []}, Path("."), {}
        )
        self.assertIn("## 必ず述べる名前", body)
        self.assertIn("- lib_missing", body)


class DropTest(unittest.TestCase):
    def test_drops_by_name_and_by_declaring_file(self):
        drops = {"surface:api/lib_attr_*", "surface:api@include/old.h", "surface:api@include/older.h"}
        cases = [
            ("api", "lib_attr_size", {"a.h"}, True),
            ("api", "lib_alloc", {"a.h"}, False),
            ("api", "old", {"include/old.h"}, True),
            ("api", "old", {"include/old.h", "include/older.h"}, True),
            ("api", "both", {"include/old.h", "a.h"}, False),
            ("option", "lib_attr_size", {"a.h"}, False),
        ]
        for kind, name, paths, want in cases:
            self.assertEqual(atlas_surface.dropped(kind, name, paths, drops), want, (kind, name, paths))

    def test_the_suggested_text_drops_only_that_name(self):
        for name, other in (("operator*", "operator=="), ("operator,", "operator"), ("operatornew[]", "operatornewx")):
            found = atlas_run.ADR_DROP_RE.findall(atlas_surface.drop_text("api", name))
            drops = {f"{k}:{v}" for k, v in found}
            self.assertTrue(atlas_surface.dropped("api", name, {"a.h"}, drops), name)
            self.assertFalse(atlas_surface.dropped("api", other, {"a.h"}, drops), name)


class PlanSurfaceTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        for rel, text in (("include/lib.h", HEADER), ("src/lib.c", SOURCE)):
            path = self.source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "lib")
        self.init()
        self.commit(atlas_run.LOCK_FILE, "{}")
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.assertEqual(run("plan", "init", "--repo", str(self.repo), "--force")[0], 0)
        self.view("linux", {"include/lib.h": [[9, 9]]})
        self.view("win", {})
        self.listing = self.tmp / "surface.tsv"
        self.listing.write_text(LISTING, encoding="utf-8")

    def view(self, name: str, skipped: dict[str, list[list[int]]]) -> None:
        root = atlas_run.view_dir(self.repo, name)
        for rel, text in (("include/lib.h", HEADER), ("src/lib.c", SOURCE)):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        rows = [{"path": p, "start": a, "end": b} for p, rs in skipped.items() for a, b in rs]
        self.skipped_file(root, rows)

    def skipped_file(self, root: Path, rows: list[dict]) -> None:
        (root.parent / "skipped.json").write_text(json.dumps(rows), encoding="utf-8")

    def surface(self, *extra: str) -> tuple[int, str, str]:
        return run("plan", "surface", "--repo", str(self.repo), "--list", str(self.listing), *extra)

    def units(self) -> dict[str, dict]:
        specs = [json.loads(p.read_text("utf-8")) for p in (self.repo / atlas_plan.UNITS_DIR).glob("*.json")]
        return {s["unit"]: s for s in specs}

    def test_units_and_denominator_are_fixed_and_rebuilt(self):
        hand = {
            "unit": "mod/lib",
            "part": "lib",
            "type": "module",
            "key": "module:lib",
            "sources": [{"path": "src/lib.c", "start": 1, "end": 7}],
        }
        self.commit(f"{atlas_plan.UNITS_DIR}/mod__lib.json", json.dumps(hand))
        rc, out, err = self.surface("--view", "linux", "--per-unit", "1")
        self.assertEqual(rc, 0, err)
        self.assertIn("名前 4・単位 3・構成 linux で見えない名前 1", out)
        rc, out, err = self.surface("--view", "linux", "--view", "win")  # 作り直すと、前の単位は残らない
        self.assertEqual(rc, 0, err)
        self.assertIn("見えない名前 0", out)
        units = self.units()
        self.assertEqual(sorted(units), ["api/include/lib.h/001", "api/include/lib.h/win-001", "mod/lib"])
        self.assertEqual(units["api/include/lib.h/win-001"]["must_name"], ["lib_win"])
        model = atlas_plan.load_model(self.repo)
        self.assertEqual(model["surface"]["api"]["names"], 4)
        self.assertTrue((self.repo / atlas_surface.PROMPT_FILE).is_file())

    def test_gate_names_every_unsaid_name_until_said_or_dropped(self):
        self.assertEqual(atlas_run.surface_problems(self.repo, []), [])  # 分母の無い計画では調べない
        sh(self.repo, "git", "add", "-A")
        self.assertEqual(run("plan", "render", "--repo", str(self.repo))[0], 0)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "plan")
        self.assertIn("名前の分母", self.r("approve-plan", "--by", "reviewer")[2])  # 数えていないことを黙らない
        self.assertEqual(self.surface("--view", "linux")[0], 0)
        facts = [{"claim": "lib_alloc と lib_free がある", "refs": [{"path": "include/lib.h", "start": 3, "end": 7}]}]
        problems = atlas_run.surface_problems(self.repo, facts)
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("api/lib_alloc_at include/lib.h:4", problems[0])
        self.assertIn("api/lib_win include/lib.h:9", problems[1])
        self.assertEqual(len(atlas_run.surface_problems(self.repo, [{**facts[0], "refs": []}])), 4)
        decisions = self.repo / atlas_run.DECISIONS_FILE
        decisions.write_text(
            decisions.read_text("utf-8") + "\n## ADR-1: 外す\n\n- **決定**: S0 の分母から外す\n"
            "- **分母から外す**: surface:api/lib_win surface:api/*_at\n",
            encoding="utf-8",
        )
        self.assertEqual(atlas_run.surface_problems(self.repo, facts), [])
        self.assertEqual(atlas_run.adr_drops(decisions.read_text("utf-8"))[1], [])  # 文の中の語は項目の行ではない
        tsv = self.repo / atlas_surface.SURFACE_DIR / "api.tsv"
        tsv.write_text(tsv.read_text("utf-8").replace("lib_free", "lib_gone"), encoding="utf-8")
        [problem] = atlas_run.surface_problems(self.repo, facts)  # 承認の後で分母を書き換えた
        self.assertIn("承認した計画と違います", problem)

    def finish_plan(self) -> tuple[int, str, str]:
        self.assertEqual(run("plan", "render", "--repo", str(self.repo))[0], 0)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "plan")
        self.assertEqual(self.r("approve-plan", "--by", "reviewer")[0], 0)
        return self.r("finish")

    def test_the_denominator_changes_only_in_an_approved_plan(self):
        self.assertEqual(self.surface("--view", "linux", "--per-unit", "1")[0], 0)
        rc, _, err = self.finish_plan()
        self.assertEqual(rc, 0, err)
        # 知識を作る走行の中で小さい分母に作り直しても、本線の承認した分母と違うのでゲートが止める
        self.assertEqual(self.r("start", "explore")[0], 0)
        self.listing.write_text("api\tlib_alloc\tinclude/lib.h:3\tdecl\n", encoding="utf-8")
        self.assertEqual(self.surface("--view", "linux")[0], 0)
        facts = [{"claim": "lib_alloc がある", "refs": [{"path": "include/lib.h", "start": 3, "end": 3}]}]
        [problem] = atlas_run.surface_problems(self.repo, facts)
        self.assertIn("本線の承認した計画と違います", problem)
        sh(self.repo, "git", "checkout", "-q", "--", ".")
        sh(self.repo, "git", "clean", "-fdq", "01-plan")
        self.assertEqual(self.r("abandon", "--reason", "test")[0], 0)
        sh(self.repo, "git", "switch", "-q", "atlas/legacy")
        later = mock.patch.object(atlas_run, "today", return_value="20990101")  # 同じ日の plan は同じ名前になる
        later.start()
        self.addCleanup(later.stop)
        # plan の走行でも、減った名前には ADR が要る。分け方だけの変更（単位の名前）には要らない
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.listing.write_text(LISTING.replace("api\tlib_win\t./include/lib.h:9\tdecl\n", ""), encoding="utf-8")
        self.assertEqual(self.surface("--view", "linux", "--per-unit", "20")[0], 0)
        rc, _, err = self.finish_plan()
        self.assertEqual(rc, 2)
        self.assertIn("分母から surface:api/lib_win が減りました", err)
        self.assertNotIn("unit:", err)

    def test_runs_started_in_the_same_second_keep_their_order(self):
        """started_at は秒までなので、同じ秒の走行は本線に入った順で新旧を決める（名前の順では setup が最後になる）。"""
        setup = next((self.repo / "runs").glob("setup-*"))
        self.assertEqual(self.surface("--view", "linux")[0], 0)
        rc, _, err = self.finish_plan()
        self.assertEqual(rc, 0, err)
        plan = next((self.repo / "runs").glob("plan-*"))
        for run_dir in (setup, plan):
            path = run_dir / "run.json"
            data = json.loads(path.read_text("utf-8")) | {"started_at": "2026-01-01T00:00:00Z"}
            path.write_text(json.dumps(data), encoding="utf-8")
        rid, record = atlas_run.previous_denominator(self.repo, "run/legacy/explore-20990101-0000000")
        self.assertEqual(rid, plan.name)
        self.assertIn("api/lib_win", record["surface"])

    def test_a_grown_name_list_changes_the_inputs_of_the_unit(self):
        """隣り合う宣言の名前が増えて、抜粋が同じでも、作り直しの対象になる。"""
        spec = {"unit": "api/a.h/001", "type": "surface", "sources": [{"path": "include/lib.h", "start": 1, "end": 7}]}
        root = atlas_run.view_dir(self.repo, "linux")
        digests = {
            atlas_unit.build_body(spec | {"must_name": names}, root, {})[1]["sources_sha256"]
            for names in (["lib_alloc", "lib_free"], ["lib_alloc", "lib_alloc_at", "lib_free"])
        }
        self.assertEqual(len(digests), 2)

    def test_a_view_of_another_snapshot_is_refused(self):
        path = atlas_run.view_dir(self.repo, "linux") / "include/lib.h"
        path.write_text("\n\n" + HEADER, encoding="utf-8")
        rc, _, err = self.surface("--view", "linux")
        self.assertEqual(rc, 2)
        self.assertIn("合いません", err)
        self.assertEqual(self.units(), {})

    def test_rebuilding_keeps_the_model_of_a_unit(self):
        self.assertEqual(self.surface("--view", "linux")[0], 0)
        path = next((self.repo / atlas_plan.UNITS_DIR).glob("*.json"))
        path.write_text(json.dumps(json.loads(path.read_text("utf-8")) | {"model": "big"}), encoding="utf-8")
        self.assertEqual(self.surface("--view", "linux")[0], 0)
        self.assertEqual([s.get("model") for s in self.units().values()], ["big"])

    def test_paths_that_cannot_name_a_unit_stop_before_writing(self):
        with mock.patch.object(atlas_run, "UNIT_RE", re.compile(r"^mod/")):
            rc, _, err = self.surface("--view", "linux")
        self.assertEqual(rc, 2)
        self.assertIn("単位の名前に使えない文字", err)
        self.assertEqual(self.units(), {})

    def test_names_gone_with_their_header_can_be_dropped_by_path(self):
        self.assertEqual(self.surface("--view", "linux")[0], 0)
        self.assertEqual(self.finish_plan()[0], 0)
        cfg = atlas_run.load_config(self.repo)
        paths = atlas_run.approved_places(self.repo, cfg, "api", "lib_free")
        self.assertEqual(paths, {"include/lib.h"})
        self.assertTrue(atlas_surface.dropped("api", "lib_free", paths, {"surface:api@include/lib.h"}))
        self.assertEqual(atlas_run.approved_places(self.repo, cfg, "option", "x"), set())

    def test_playbook_warnings_are_shown(self):
        done = subprocess.CompletedProcess([], 0, stdout=LISTING, stderr="公開ヘッダを決められません: gen.h\n")
        script = self.tmp / "gate-snippets.sh"
        script.write_text("", encoding="utf-8")
        err = io.StringIO()
        cfg = atlas_run.load_config(self.repo)
        with (
            mock.patch.object(atlas_run, "playbook_dir", return_value=self.tmp),
            mock.patch.object(atlas_run, "source_dir", return_value=self.source),
            mock.patch.object(atlas_run.subprocess, "run", return_value=done),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(atlas_run.playbook_surface(cfg), LISTING)
        self.assertIn("gen.h", err.getvalue())

    def test_drop_lines_without_a_colon_are_still_read(self):
        for line, want in (
            ("- **分母から外す** config:x", {"config:x"}),
            ("- **分母から外す**（理由）: config:x", {"config:x"}),
            ("- **分母から外す**: config:x", {"config:x"}),
            ("この名前は分母から外す config:x", set()),
        ):
            self.assertEqual(atlas_run.adr_drops(f"## ADR-1: a\n\n{line}\n"), (want, []), line)

    def test_drift_from_the_playbook_listing_stops_the_next_run(self):
        self.assertEqual(self.surface("--view", "linux")[0], 0)
        cfg = atlas_run.load_config(self.repo)
        with mock.patch.object(atlas_run, "playbook_surface", return_value=LISTING) as listed:
            atlas_run.check_surface_drift(self.repo, cfg)  # --list の分母は Playbook と比べない
            listed.assert_not_called()
            self.assertEqual(run("plan", "surface", "--repo", str(self.repo), "--view", "linux")[0], 0)
            atlas_run.check_surface_drift(self.repo, cfg)
            for changed in (LISTING + "api\tlib_new\tinclude/lib.h:8\tdecl\n", LISTING.replace("lib.h:7", "lib.h:6")):
                listed.return_value = changed
                with self.assertRaisesRegex(atlas_run.InputError, "いまの断面の一覧と違います"):
                    atlas_run.check_surface_drift(self.repo, cfg)

    def test_bad_input_leaves_the_plan_alone(self):
        self.assertEqual(self.surface("--view", "linux")[0], 0)
        before = self.units()
        self.listing.write_text("api\tx\t/etc/hosts:1\tdecl\n", encoding="utf-8")
        self.assertEqual(self.surface("--view", "linux")[0], 2)
        self.listing.write_text(LISTING, encoding="utf-8")
        for argv in (("--view", "linux", "--per-unit", "0"), ("--view", "missing")):
            self.assertEqual(self.surface(*argv)[0], 2, argv)
        self.listing.write_text("api\tother\tsrc/lib.c:7\tdef\n", encoding="utf-8")
        self.assertEqual(self.surface("--view", "linux")[0], 2)
        rc, _, err = run("plan", "surface", "--repo", str(self.repo), "--view", "linux")  # Playbook が無い
        self.assertEqual(rc, 2)
        self.assertIn("--list", err)
        self.assertEqual(self.units(), before)


class ListSurfaceTest(unittest.TestCase):
    """c-cpp の Playbook の list-surface（関数・関数形式のマクロ・設定項目の列挙子）。"""

    def test_macros_options_and_definitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "include").mkdir()
            (root / "src").mkdir()
            (root / "include" / "lib.h").write_text(
                "#define lib_new(tp)  ((tp*)lib_alloc(sizeof(tp)))\n#define LIB_MAX 3\n#define _lib_in(x) x\n"
                "void* lib_alloc(size_t n);\n"
                "typedef enum lib_option_e {\n  lib_option_a,  // lib_option_no\n"
                "  /* lib_option_old, */ lib_option_b = F(1, 2),\n"
                "  lib_option_c = lib_option_a,\n  _lib_option_last\n} lib_option_t;\n"
                "enum other_e { other_x };\n"
                "static inline enum lib_option_e get(int a) {\n  int b = a, c;\n}\n",
                encoding="utf-8",
            )
            (root / "src" / "a.c").write_text("void* lib_alloc(size_t n) { return 0; }\nint in(void) { return 1; }\n")
            script = Path(__file__).resolve().parents[1] / "playbooks" / "c-cpp" / "gate-snippets.sh"
            proc = subprocess.run(
                ["bash", str(script), "list-surface", str(root)],
                capture_output=True,
                text=True,
                check=True,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "OPTION_ENUM": "lib_option_e"},
            )
        self.assertEqual(proc.stderr, "")
        self.assertEqual(
            sorted(proc.stdout.splitlines()),
            [
                "api\tget\t./include/lib.h:12\tdecl",
                "api\tlib_alloc\t./include/lib.h:4\tdecl",
                "api\tlib_alloc\t./src/a.c:1\tdef",
                "api\tlib_new\t./include/lib.h:1\tdecl",
                "option\tlib_option_a\t./include/lib.h:6\tdecl",
                "option\tlib_option_b\t./include/lib.h:7\tdecl",
                "option\tlib_option_c\t./include/lib.h:8\tdecl",
            ],
        )

    MEMBERS = """#include <memory>
namespace lib {
class Fwd;
class LIB_API Db final : public Base<int>, private Other {
 public:
  Db() : a_{1}, b_(2) {}
  explicit Db(const Opt& o);
  virtual ~Db() {}
  Db& operator=(const Db&) = delete;
  virtual Status Put(const std::string& key,  // key; {
                     const Slice& v = {}) = 0;
  Status Put(int a) { if (a) { return x; } return y; }
  static Status Open(const Opt& o);
  void Each(void* arg, bool (*fn)(void* a, int n));
  void Gone() = delete;
  template <typename T, int N = (1 > 0)>
  T Get() const;
  struct Iter {
    void Next();
    int pos = 0;
  };
  enum class Mode : char { kA = 1, kB };
  using X = int;
#if 1
  int tail;
#endif

 protected:
  void Hidden();

 private:
  int a_;
  struct Secret { int no; };
};
struct Opt : public Base {
  // first; comment {
  bool sync = false;
  uint64_t big = 1'000;
  std::vector<std::pair<int, int>> pairs{{1, 2}, {3, 4}};
  std::shared_ptr<Db> db = nullptr;
  std::function<void(int)> cb = [](int) { return; };
  void (*hook)(int) = nullptr;
  int lo, hi;
  int bits : 3;
  char buf[8];
  static constexpr int kMax = 3;
  Opt() {}
  Opt* Tune(int n);
};
inline void free_fn(Opt* o) { o->sync = true; }
}  // namespace lib
"""

    header = MEMBERS
    SHAPES = r"""namespace mylib { int init(int); }
NAMESPACE_BEGIN(foo)
class A {
 public:
  A(int x) : a_{x} {}
  int f1;
  int a = 1, b = 2;
  int c{1}, d{2};
  unsigned x : 1, y : 1;
  enum K { P, Q } kind;
  enum K k2;
  enum class Z : int { U };
  class Foo* fp();
  union { int u1; float u2; };
  struct { int hid; } named;
  DEPRECATED("x") void old();
  Q_PROPERTY(int z READ z)
  int next;
  int size_ GUARDED_BY(mu_);
  void FOO_BAR(int);
  static const char* NAME_OF(int);
  const char* text = R"x(
  { "
  )x";
  int m = f(1, 2), n;
  class Fwd;
 private:
  union { int priv; };
};
class B API_FINAL { public: void b(); };
class API_X(1) C2 { public: void c(); };
template <typename T, bool Y = (sizeof(T) > 1)> struct T2 { int t; };
#ifdef W
class D : W {
#else
class D {
#endif
 public:
  void dd();
};
typedef struct opts_s { int o1; union { int o2; }; enum { X1 } o3; } opts_t;
struct Last final : public B { int l; };
template <class T>
class R {
 public:
  template <class U>
    requires(std::is_same_v<T, U> || (sizeof(U) > 1))
  void r1(U u);
  int r2() const requires (sizeof(T) > 1);
  template <class U>
    requires requires(U u) { u.go(); }
  void r3(U u);
  void r4();
  template <class U>
    requires (sizeof(U)>1) && (sizeof(T)>1)
  void r5(U u);
  template <class U>
    requires (!std::is_void_v<U>) || std::is_same<T, U>::value
  void r6(U u);
  template <class U>
    requires std::is_same_v<T, U> && (sizeof(U) > 1)
  T* r7(U u);
  int my_requires;
};
struct Pkg { int requires, provides; };
"""

    def members(self, sub: str, **env: str) -> tuple[list[str], str]:
        script = Path(__file__).resolve().parents[1] / "playbooks" / "c-cpp" / "gate-snippets.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "include").mkdir()
            (root / "include" / "db.h").write_text(self.header, encoding="utf-8")
            (root / "db.cc").write_text(
                "namespace lib {\nStatus Db::Open(const Opt& o) {\n  return x;\n}\n"
                "Opt* lib::Opt::Tune(int n) { return this; }\nvoid Other::Put(int a) {}\n}\n"
                "int mylib::init(int a) { return a; }\nint A::init(int a) { return a; }\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                ["bash", str(script), sub, str(root)],
                capture_output=True,
                text=True,
                check=True,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", **env},
            )
        return proc.stdout.splitlines(), proc.stderr

    def test_public_members_of_classes_and_structs(self):
        """クラスの公開メンバ関数と、構造体のデータメンバ（#34 S0 の 2 つ目。C++ の API は関数の一覧に出ない）。"""
        rows, _ = self.members("list-members")
        got = [tuple(r.split("\t")[1:]) for r in rows]
        self.assertEqual(
            [n for n, k in got if k == "func"],
            ["Db::Put", "Db::Put", "Db::Open", "Db::Each", "Db::Get", "Db::Iter::Next", "Opt::Tune"],
        )
        self.assertEqual(
            [n for n, k in got if k == "field"],
            ["Db::Iter::pos", "Db::tail"] + [f"Opt::{n}" for n in "sync big pairs db cb hook lo hi bits buf".split()],
        )
        self.assertIn("./include/db.h:10\tDb::Put\tfunc", rows)

    def test_shapes_that_used_to_lose_or_invent_members(self):
        self.header = self.SHAPES
        got: dict[str, list[str]] = {}
        for row in self.members("list-members")[0]:
            cls, name = row.split("\t")[1].rsplit("::", 1)
            got.setdefault(cls, []).append(name + ("()" if row.endswith("func") else ""))
        self.assertEqual(
            " ".join(got.pop("A")),
            "f1 a b c d x y kind k2 fp() u1 u2 named old() next size_ FOO_BAR() NAME_OF() text m n",
        )
        want = {"B": ["b()"], "C2": ["c()"], "T2": ["t"], "D": ["dd()"], "opts_t": ["o1", "o2", "o3"], "Last": ["l"]}
        want["Pkg"] = ["requires", "provides"]  # C の名前
        want["R"] = [f"r{i}()" for i in range(1, 8)] + ["my_requires"]  # C++20 の requires 節（#34 S1）
        self.assertEqual(got, want)
        defs = [r for r in self.members("list-surface")[0] if r.endswith("def")]
        self.assertEqual(defs, ["api\tinit\t./db.cc:8\tdef"])  # 名前空間つきの定義は数え、同じ名前のメンバは数えない

    def test_surface_counts_only_the_chosen_classes_and_says_what_is_left(self):
        rows, err = self.members("list-surface")
        self.assertEqual([r.split("\t")[1] for r in rows], ["free_fn"])
        self.assertIn("公開メンバ関数 7 個（クラス 3 個）", err)
        rows, err = self.members("list-surface", API_CLASSES="Db Opt Nope", OPTION_STRUCTS="Opt")
        self.assertIn("API_CLASSES の Nope の公開メンバが、公開ヘッダに見つかりません", err)
        self.assertIn("api\tDb::Open\t./db.cc:2\tdef", rows)
        self.assertIn("api\tOpt::Tune\t./db.cc:5\tdef", rows)
        self.assertNotIn("Db::Iter::Next", "\n".join(rows))
        self.assertFalse([r for r in rows if r.endswith("def") and "::Put" in r])  # ほかのクラスの Put の定義
        self.assertEqual(sum(r.startswith("option\tOpt::") for r in rows), 10)
        self.assertIn("Db::Iter::Next", "\n".join(self.members("list-surface", API_CLASSES="*")[0]))


if __name__ == "__main__":
    unittest.main()
