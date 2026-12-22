"""構成ビューの生成器（tools/atlas_view.py。#35）の単体テスト。

pp-trace の代わりに、決まった出力と終了コードを返す偽物（FAKE）で、重ね方・ディレクティブの行の扱い・
確定できない翻訳単位の扱い（fail-closed）を確かめる。本物の pp-trace がある（解析用コンテナ）ときは、
合成の題材で、通らない行と残す行が期待どおりになることも確かめる。
"""

from __future__ import annotations

import codecs
import json
import os
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import atlas_run  # noqa: E402
import atlas_view  # noqa: E402

# 引数のファイル名で、出力と終了コードを決める偽の pp-trace（環境変数 FAKE_PP に JSON で渡す）。
FAKE = """
import json, os, re, sys
plan = json.loads(os.environ["FAKE_PP"])
src = sys.argv[2]
if os.path.basename(src) not in plan:  # 構文木を作らせない包み
    src = re.search('#include "(.+)"', open(src, encoding="utf-8").read()).group(1)
if os.environ.get("FAKE_LOG"):
    with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
        f.write(os.path.basename(src) + chr(10))
case = plan[os.path.basename(src)]
print("---")
for path in [src] + case.get("enter", []):
    print("- Callback: FileChanged")
    print(f'  Loc: "{path}:1:1"')
    print("  Reason: EnterFile")
for path, a, b in case.get("ranges", []):
    print("- Callback: SourceRangeSkipped")
    print(f'  Range: ["{path}:{a}:1", "{path}:{b}:2"]')
print("...")
if case.get("exit"):
    print(f"{src}:1:10: fatal error: 'gen.h' file not found", file=sys.stderr)
sys.exit(case.get("exit", 0))
"""


class FakeCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.fake = self.root / "fake_pp.py"
        self.fake.write_text(FAKE, encoding="utf-8")
        src = self.root / "src"
        src.mkdir()
        (src / "a.c").write_text(
            '#include "h.h"\n#ifdef A\nint a;\n#else\nint not_a;\n#endif\nint all;\n', encoding="utf-8"
        )
        (src / "b.c").write_text('#include "h.h"\nint b;\n', encoding="utf-8")
        (src / "bad.c").write_text('#include "gen.h"\nint bad;\n', encoding="utf-8")
        (src / "lone.c").write_text("int lone;\n", encoding="utf-8")
        (src / "h.h").write_text(
            "#ifdef A\nint ha;\n#endif\n#if defined(B) \\\n  && 1\nint hb;\n#endif\n", encoding="utf-8"
        )
        self.src = src

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def entries(self) -> list[dict]:
        return [
            {"directory": str(self.src), "file": name, "arguments": ["clang", "-DA", "-c", name, "-o", name + ".o"]}
            for name in ("a.c", "b.c", "bad.c")
        ]

    def run_build(self, plan: dict) -> dict:
        s = str(self.src)
        env = {atlas_view.PP_TRACE_ENV: f"{shlex.quote(sys.executable)} {shlex.quote(str(self.fake))}"}
        with mock.patch.dict(os.environ, {**env, "FAKE_PP": json.dumps(plan).replace("$S", s)}):
            return atlas_view.build(self.entries(), self.src, jobs=2)

    PLAN = {
        # a.c: A が定義されているので #else の側（5 行目）が通らない。範囲は #else・#endif の行を両端に含む
        "a.c": {"enter": ["$S/h.h"], "ranges": [["$S/a.c", 4, 6], ["$S/h.h", 4, 7]]},
        # b.c: h.h の A の側も通らない（A が無い翻訳単位）
        "b.c": {"enter": ["$S/h.h"], "ranges": [["$S/h.h", 1, 3], ["$S/h.h", 4, 7]]},
        "bad.c": {"exit": 1, "ranges": [["$S/bad.c", 2, 2]]},
    }

    def test_directive_lines_are_kept_and_headers_need_every_unit(self):
        result = self.run_build(self.PLAN)
        self.assertEqual(
            result["skipped"],
            [{"path": "a.c", "start": 5, "end": 5}, {"path": "h.h", "start": 6, "end": 6}],
        )
        # h.h の 2 行目は b.c でだけ通らない: 空白にせず、食い違いとして残す
        self.assertEqual(result["variance"], {"h.h": [[2, 2]]})
        self.assertEqual(result, self.run_build(self.PLAN))  # 決定的

    def test_failed_unit_is_unknown_not_blanked(self):
        result = self.run_build(self.PLAN)
        self.assertEqual([u["tu"] for u in result["unknown"]["tus"]], ["bad.c"])
        self.assertIn("gen.h", result["unknown"]["tus"][0]["reason"])
        self.assertEqual(result["unknown"]["files"], ["bad.c"])
        self.assertNotIn("bad.c", {r["path"] for r in result["skipped"]})
        self.assertEqual(result["unbuilt"], ["lone.c"])  # 失敗した翻訳単位のファイルは「ビルドに入らない」とも言わない

    def test_header_shared_with_a_failed_unit_is_unknown(self):
        """失敗した翻訳単位も読んだヘッダは、成功した翻訳単位だけの結果で「通らない」と言わない（#168）。"""
        plan = dict(self.PLAN, **{"bad.c": {"exit": 1, "enter": ["$S/h.h"], "ranges": []}})
        result = self.run_build(plan)
        self.assertEqual(result["unknown"]["files"], ["bad.c", "h.h"])
        self.assertNotIn("h.h", {r["path"] for r in result["skipped"]})
        self.assertNotIn("h.h", result["variance"])
        out = self.root / "views"
        atlas_view.write(out / "cfg", result, self.src, materialize=True)
        self.assertEqual((out / "cfg" / "view" / "h.h").read_bytes(), (self.src / "h.h").read_bytes())
        self.assertEqual(atlas_view.never_built(atlas_view.presence(out, ["cfg"])), [("a.c", 5, 5)])

    def test_headers_a_failed_unit_did_not_reach_are_unknown(self):
        """途中で止まった翻訳単位が読むはずだったヘッダも、#include をたどって UNKNOWN にする（#168）。"""
        (self.src / "bad.c").write_text('#include "gen.h"\n#ifdef USE\n#include "mid.h"\n#endif\n', encoding="utf-8")
        (self.src / "mid.h").write_text('#include "h.h"\n', encoding="utf-8")
        result = self.run_build(dict(self.PLAN))
        self.assertEqual(result["unknown"]["files"], ["bad.c", "h.h", "mid.h"])
        self.assertNotIn("h.h", {r["path"] for r in result["skipped"]})

    def test_header_read_twice_in_one_unit(self):
        plan = dict(self.PLAN)
        # h.h を 2 回読み、2 回目だけ 2 行目が通らない: この翻訳単位でも 2 行目は通る
        plan["a.c"] = {"enter": ["$S/h.h", "$S/h.h"], "ranges": [["$S/h.h", 1, 3]]}
        plan["b.c"] = {"enter": ["$S/h.h"], "ranges": [["$S/h.h", 1, 3]]}
        result = self.run_build(plan)
        self.assertEqual(result["variance"], {"h.h": [[2, 2]]})
        self.assertNotIn("h.h", {r["path"] for r in result["skipped"]})

    def test_write_presence_and_materialize(self):
        out = self.root / "views"
        atlas_view.write(out / "cfg-a", self.run_build(self.PLAN), self.src, materialize=True)
        view = (out / "cfg-a" / "view" / "a.c").read_text(encoding="utf-8").splitlines()
        # 通らない行の無いファイル（b.c）も写す。UNKNOWN（bad.c）は空白にせず写す（#34）
        self.assertEqual((out / "cfg-a" / "view" / "b.c").read_text(encoding="utf-8"), '#include "h.h"\nint b;\n')
        self.assertEqual((out / "cfg-a" / "view" / "bad.c").read_text(encoding="utf-8"), '#include "gen.h"\nint bad;\n')
        self.assertFalse((out / "cfg-a" / "view" / "lone.c").exists())
        # 調査ランナーが読む置き場と同じ（atlas_run.view_dir。#34 S0 で食い違っていた）
        with mock.patch.object(atlas_run, "views_root", return_value=out):
            self.assertTrue((atlas_run.view_dir(self.root, "cfg-a") / "a.c").is_file())
        self.assertEqual(view, ['#include "h.h"', "#ifdef A", "int a;", "#else", "", "#endif", "int all;"])
        plan_b = {"a.c": {"enter": ["$S/h.h"], "ranges": [["$S/a.c", 2, 4]]}, "b.c": {"enter": ["$S/h.h"]}, "bad.c": {}}
        atlas_view.write(out / "cfg-b", self.run_build(plan_b), self.src, materialize=False)
        self.assertFalse((out / "cfg-b" / "view").exists())
        table = atlas_view.presence(out, ["cfg-a", "cfg-b"])
        self.assertEqual(
            table["files"]["a.c"], [{"lines": [3, 3], "configs": ["cfg-a"]}, {"lines": [5, 5], "configs": ["cfg-b"]}]
        )
        self.assertEqual(table["files"]["h.h"], [{"lines": [6, 6], "configs": ["cfg-b"]}])
        self.assertEqual(table["unknown"], {"bad.c": ["cfg-a"]})
        self.assertEqual(table, atlas_view.presence(out, ["cfg-a", "cfg-b"]))

    def test_main_exit_codes(self):
        s = str(self.src)
        (self.root / "cc.json").write_text(json.dumps(self.entries()), encoding="utf-8")
        env = {
            atlas_view.PP_TRACE_ENV: f"{shlex.quote(sys.executable)} {shlex.quote(str(self.fake))}",
            "FAKE_PP": json.dumps(self.PLAN).replace("$S", s),
        }
        argv = ["build", "--compile-commands", str(self.root / "cc.json"), "--source", s, "--config", "x"]
        with mock.patch.dict(os.environ, env):
            self.assertEqual(atlas_view.main([*argv, "--out", str(self.root / "o")]), 1)  # 確定できない翻訳単位がある
        self.assertTrue((self.root / "o" / "x" / "unknown.json").is_file())
        self.assertEqual(
            atlas_view.main(["build", "--compile-commands", str(self.root / "none.json"), *argv[3:], "--out", "o"]), 2
        )


class ScopeTest(unittest.TestCase):
    """--include で範囲を絞る（#34）。読まない翻訳単位は動かさず、範囲の中の結果は全部を動かしたときと同じ。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.src, self.out = self.root / "src", self.root / "out"
        self.src.mkdir()
        self.out.mkdir()
        self.log = self.root / "log"
        (self.root / "fake.py").write_text(FAKE, encoding="utf-8")
        self.plan: dict[str, dict] = {}
        self.entries: list[dict] = []

    def add(self, name: str, text: str, flags: tuple = (), **case) -> None:
        (self.src / name).parent.mkdir(parents=True, exist_ok=True)
        (self.src / name).write_text(text, encoding="utf-8")
        if name.endswith(".c"):
            path = str(self.src / name)
            self.entries.append({"directory": str(self.out), "file": path, "arguments": ["cc", *flags, "-c", path]})
            self.plan[name] = {
                "enter": [str(self.src / x) for x in case.get("enter", [])],
                "ranges": [[str(self.src / f), a, b] for f, a, b in case.get("ranges", [])],
                "exit": case.get("exit", 0),
            }

    def build(self, *include: str) -> tuple[dict, set[str]]:
        self.log.write_text("", encoding="utf-8")
        env = {
            atlas_view.PP_TRACE_ENV: f"{shlex.quote(sys.executable)} {shlex.quote(str(self.root / 'fake.py'))}",
            "FAKE_PP": json.dumps(self.plan),
            "FAKE_LOG": str(self.log),
        }
        with mock.patch.dict(os.environ, env):
            result = atlas_view.build(self.entries, self.src, jobs=4, include=list(include))
        return result, set(self.log.read_text("utf-8").split())

    def test_only_the_units_that_can_read_the_scope_run(self):
        self.add("in/v.h", "#pragma once\n#ifdef A\nint a;\n#endif\n")
        self.add("mid.h", '#include "in/v.h"\n')
        self.add("u1.c", '#include "mid.h"\n', enter=["mid.h", "in/v.h"], ranges=[("in/v.h", 2, 4)])
        self.add("u2.c", "#include <in/v.h>\n", enter=["in/v.h"])  # A がある翻訳単位。動かさないと「通らない」と誤る
        self.add("far.c", "#ifdef B\nint b;\n#endif\n", ranges=[("far.c", 1, 3)])
        full, _ = self.build()
        part, ran = self.build("in/*")
        self.assertEqual(ran, {"u1.c", "u2.c"})
        self.assertEqual(part["variance"], {"in/v.h": [[3, 3]]})
        self.assertEqual(part["variance"], full["variance"])
        self.assertEqual((part["skipped"], part["built"], part["unbuilt"]), ([], ["in/v.h"], []))
        self.assertEqual(part["scope"]["translation_units"], {"run": 2, "all": 3})
        self.assertNotIn("scope", full)

    def test_a_header_without_branches_stops_at_the_first_reader(self):
        self.add("in/p.h", "#ifndef P_H\n#define P_H\nint p;\n#endif\n")
        for i in range(30):
            self.add(f"r{i:02d}.c", '#include "in/p.h"\n', enter=["in/p.h"] if i == 20 else [])
        part, ran = self.build("in/p.h")
        self.assertEqual((part["built"], len(ran)), (["in/p.h"], 24))  # 8 件、次の 16 件で見つかる
        self.plan["r20.c"]["enter"] = []
        part, ran = self.build("in/p.h")
        self.assertEqual((part["unbuilt"], len(ran)), (["in/p.h"], 30))  # ビルドに入らないと言うのは全部を見てから

    def test_a_failed_reader_makes_the_file_unknown(self):
        self.add("in/v.h", "#ifdef A\nint a;\n#endif\n")
        self.add("ok.c", '#include "in/v.h"\n', enter=["in/v.h"], ranges=[("in/v.h", 1, 3)])
        self.add("ng.c", '#include "in/v.h"\n', exit=1)
        part, _ = self.build("in/*")
        self.assertEqual((part["unknown"]["files"], part["skipped"]), (["in/v.h"], []))

    def test_includes_that_cannot_be_read_from_the_text_are_kept(self):
        self.add("in/v.h", "#ifdef A\n#endif\n")
        self.add("macro.c", "#define H <in/v.h>\n#include H\n")
        self.add("forced.c", "int x;\n", flags=("-include", "in/v.h"))
        self.add("generated.c", '#include "gen.h"\n')
        self.add("joined.c", '#include \\\n  "in/v.h"\n')
        self.add("response.c", "int y;\n", flags=("@args.rsp",))
        self.add("none.c", "#include <stdio.h>\n")
        (self.out / "gen.h").write_text("#include <IN/V.h>\n", encoding="utf-8")
        _, ran = self.build("in/v.h")
        self.assertEqual(ran, {"macro.c", "forced.c", "generated.c", "joined.c", "response.c"})

    def test_unusual_spellings_of_an_include_are_followed(self):
        cond = "#ifdef A\n#endif\n"
        self.add("in/v.h", cond)
        self.add("in/config-linux.h", cond)
        self.add("in/asm-x86/foo.h", cond)
        self.add("other/asm/foo.h", "int decoy;\n")
        self.add("in/pch.h", cond)
        gen = self.root / "gen"  # ビルドの置き場（directory）の外の -I
        gen.mkdir()
        (gen / "VFwd").write_text('#include "../src/in/v.h"\n', encoding="utf-8")
        (gen / "config.h").symlink_to(self.src / "in/config-linux.h")
        (self.src / "asm").symlink_to(self.src / "in/asm-x86")
        self.add("bom.c", '\ufeff#include "in/v.h"\n')
        self.add("comment.c", '/* a\n b */ #include "in/v.h"\n')
        self.add("split.c", '#inc\\\nlude "in/v.h"\n')
        self.add("trigraph.c", '??=include "in/v.h"\n')
        self.add("forward.c", "#include <VFwd>\n", flags=(f"-I{gen}",))
        self.add("wp.c", "int a;\n", flags=("-Wp,-include,in/v.h",))
        self.add("xpp.c", "int a;\n", flags=("-Xpreprocessor", "-include", "-Xpreprocessor", "in/v.h"))
        self.add("link.c", "#include <config.h>\n", flags=("-isystem", str(gen)))
        self.add("dirlink.c", "#include <asm/foo.h>\n")
        self.add("pch.c", "int a;\n", flags=("--include=in/pch.h",))
        self.add("none.c", "#include <stdio.h>\n", flags=(f"-I{gen}",))
        for scope, expected in (
            ("in/v.h", {"bom.c", "comment.c", "split.c", "trigraph.c", "forward.c", "wp.c", "xpp.c"}),
            ("in/config-linux.h", {"link.c"}),
            ("in/asm-x86/*", {"dirlink.c"}),
            ("in/pch.h", {"pch.c"}),
        ):
            with self.subTest(scope):
                self.assertEqual(self.build(scope)[1], expected)

    def test_included_files_of_other_kinds_belong_to_the_scope(self):
        self.add("t.inc", "#ifdef A\nint a;\n#endif\n")
        self.add("a.c", '#include "t.inc"\n', enter=["t.inc"], ranges=[("t.inc", 1, 3)])
        part, _ = self.build("t.*")
        self.assertEqual((part["skipped"], part["built"]), ([{"path": "t.inc", "start": 2, "end": 2}], ["t.inc"]))
        self.assertTrue(atlas_view.beyond_scope(["a.c"], "t.inc"))

    def test_a_view_of_another_scope_is_not_left_behind(self):
        self.add("a.c", "int a;\n")
        self.add("b.c", "int b;\n")
        out = self.root / "views/x"
        full, part = self.build()[0], self.build("a.c")[0]
        atlas_view.write(out, part, self.src, materialize=True)
        atlas_view.write(out, part, self.src, materialize=False)
        self.assertTrue((out / "view/a.c").is_file())
        atlas_view.write(out, full, self.src, materialize=False)
        self.assertFalse((out / "view").exists())

    def test_the_wrapper_is_not_used_where_it_would_change_the_result(self):
        self.add("a.c", "int a;\n")
        self.add("level.c", "#if __INCLUDE_LEVEL__\n#endif\n")
        entry, src = self.entries[0], str(self.src / "a.c")
        self.assertIsNotNone(atlas_view.scan_wrapper(entry, src, self.root))
        self.assertIsNone(atlas_view.scan_wrapper(self.entries[1], str(self.src / "level.c"), self.root))
        for flag in ("-fmodules", "-fmodule-file=x.pcm", "-fcxx-modules", "@x.rsp", "-DL=__INCLUDE_LEVEL__"):
            with self.subTest(flag):
                e = {**entry, "arguments": ["cc", flag, "-c", src]}
                self.assertIsNone(atlas_view.scan_wrapper(e, src, self.root))

    def test_a_wrapped_run_that_hangs_or_meets_the_macro_is_done_again_plainly(self):
        self.add("lv.h", "#if __INCLUDE_LEVEL__ == 1\nint a;\n#endif\n")
        self.add("a.c", '#include "lv.h"\n')
        entry, src, runs = self.entries[0], str(self.src / "a.c"), []
        ok = {"tu": src, "exit": 0, "reason": "", "skipped": [], "entered": {src: 1, str(self.src / "lv.h"): 1}}

        def fake(_entry, _src, main_file, _extra, _timeout=None):
            runs.append(main_file == src)
            return ok

        with mock.patch.object(atlas_view, "trace", fake):
            atlas_view.run_tu(entry, self.root)
        self.assertEqual(runs, [False, True])
        slow = self.root / "slow.py"
        slow.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {atlas_view.PP_TRACE_ENV: f"{sys.executable} {slow}"}):
            self.assertNotEqual(atlas_view.trace(entry, src, src, [], 1)["exit"], 0)

    def test_conditions_other_than_the_guard(self):
        for text, expected in (
            ("int a;\n", False),
            ("#ifndef X_H\n#define X_H\nint a;\n#endif\n", False),
            ("#if !defined(X_H_)\n#define X_H_ 1\nint a;\n#endif  // X_H_\n", False),
            ("#ifndef BUF\n#define BUF 1\nint a;\n#endif\n", True),  # 既定値。先に決める翻訳単位では通らない
            ("#ifndef X_H\n#define X_H\nint a;\n#else\nint b;\n#endif\n", True),
            ("#ifndef X_H\nint a;\n#endif\n", True),
            ("#ifndef X_H\n#define X_H 1\n#endif\nint a;\n#define Y\n", True),
            ("#if !defined(X_H) && defined(Y)\n#define X_H\nint a;\n#endif\n", True),
            ("/* a\n b */ #ifdef Y\nint a;\n#endif\n", True),
            ("#pragma once\n#ifdef Y\nint a;\n#endif\n", True),
        ):
            with self.subTest(text):
                self.assertEqual(atlas_view.has_conditions(text), expected)

    def test_the_scope_is_recorded_and_must_agree(self):
        self.add("in/a.c", "int a;\n")
        self.add("b.c", "int b;\n")
        views = self.root / "views"
        full, part = self.build()[0], self.build("in/*")[0]
        atlas_view.write(views / "x", full, self.src, materialize=True)
        atlas_view.write(views / "x", part, self.src, materialize=True)
        self.assertFalse((views / "x" / "view" / "b.c").exists())  # 広い範囲で作った写しを残さない
        table = atlas_view.presence(views, ["x"])
        self.assertEqual(table["scope"], ["in/*"])
        self.assertTrue(atlas_view.beyond_scope(table["scope"], "b.c"))
        self.assertFalse(atlas_view.beyond_scope(table["scope"], "in/a.c"))
        self.assertFalse(atlas_view.beyond_scope(table["scope"], "README.txt"))
        self.assertFalse(atlas_view.beyond_scope([], "b.c"))
        atlas_view.write(views / "y", full, self.src, materialize=False)
        with self.assertRaises(atlas_view.ViewError):
            atlas_view.presence(views, ["x", "y"])
        with self.assertRaises(atlas_view.ViewError):
            self.build("no/*")


class PureTest(unittest.TestCase):
    def test_entry_argv_drops_outputs_and_the_source(self):
        e = {"directory": "/w", "file": "x.c", "command": "cc -DX=1 -Iinc -c x.c -o x.o -MD -MF x.d -MTx.o -ofoo"}
        self.assertEqual(atlas_view.entry_argv(e), ["-DX=1", "-Iinc"])

    def test_directive_lines_with_continuation(self):
        lines = ["#define A \\", "  1", "int x;", "  #  if B", "#endif"]
        self.assertEqual(atlas_view.directive_lines(lines), {1, 2, 4, 5})

    def test_blank_lines_keep_the_bytes_and_split_only_on_newlines(self):
        data = "a\x0cb\r\n接続\nc".encode("cp932")
        self.assertEqual(atlas_view.blank_lines(data, {1}), "\n接続\nc".encode("cp932"))
        self.assertEqual(atlas_view.blank_lines(data, {2, 3}), b"a\x0cb\r\n\n")
        for codec, bom in (("utf-16-le", codecs.BOM_UTF16_LE), ("utf-16-be", codecs.BOM_UTF16_BE)):
            wide = bom + "a\n\u0a0d\u0d0a\nb\n".encode(codec)
            got = atlas_view.blank_lines(wide, {2})
            self.assertEqual(got, bom + "a\n\nb\n".encode(codec))

    def test_to_ranges(self):
        self.assertEqual(atlas_view.to_ranges({5, 1, 2, 3, 7}), [[1, 3], [5, 5], [7, 7]])


@unittest.skipUnless(
    shutil.which(os.environ.get(atlas_view.PP_TRACE_ENV, "pp-trace")), "pp-trace が無い（解析用コンテナで走る）"
)
class RealPpTraceTest(unittest.TestCase):
    def test_real_pp_trace_on_a_small_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "m.c").write_text(
                "#ifdef FEATURE_A\nint only_a(void) { return 1; }\n#elif defined(FEATURE_B)\n"
                "int only_b(void) { return 2; }\n#else\nint neither(void) { return 3; }\n#endif\n",
                encoding="utf-8",
            )
            (root / "g.c").write_text('#include "generated.h"\nint g;\n', encoding="utf-8")
            entries = [
                {"directory": str(root), "file": "m.c", "arguments": ["clang", "-DFEATURE_A", "-c", "m.c"]},
                {"directory": str(root), "file": "g.c", "arguments": ["clang", "-c", "g.c"]},
            ]
            result = atlas_view.build(entries, root)
        self.assertEqual(
            result["skipped"], [{"path": "m.c", "start": 4, "end": 4}, {"path": "m.c", "start": 6, "end": 6}]
        )
        self.assertEqual([u["tu"] for u in result["unknown"]["tus"]], ["g.c"])

    def test_the_wrapped_run_reports_the_same_as_the_plain_one(self):
        """構文木を作らせない包みは、失敗せずに、包まないときと同じ範囲・同じファイルを返す。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "h.h").write_text(
                '#ifndef H\n#define H\n#ifdef __cplusplus\nextern "C" {\n#endif\nint h(int);\n'
                "#ifdef __cplusplus\n}\n#endif\n#endif\n",
                encoding="utf-8",
            )
            body = (
                '#include <stddef.h>\n#include "h.h"\n#include "h.h"\n'
                "#if X > 1\nint big;\n#else\nint f(void) { return h(1); }\n#endif\n"
            )
            (root / "work").mkdir()
            for name, flags in (
                ("c.c", ["-std=c99", "-Werror", "-pedantic"]),
                ("p.cc", ["-std=c++17"]),
                ("q.cc", ["-DX=2"]),
            ):
                (root / name).write_text(body, encoding="utf-8")
                entry = {"directory": str(root), "file": name, "arguments": ["clang", *flags, "-c", name]}
                src = str(root / name)
                wrapper = atlas_view.scan_wrapper(entry, src, root / "work")
                with self.subTest(name):
                    quick = atlas_view.trace(entry, src, str(wrapper), ["-w"])
                    plain = atlas_view.trace(entry, src, src, [])
                    quick["entered"].pop(str(wrapper))
                    self.assertEqual((quick["exit"], plain["exit"]), (0, 0))
                    self.assertEqual((quick["skipped"], quick["entered"]), (plain["skipped"], plain["entered"]))


if __name__ == "__main__":
    unittest.main()
