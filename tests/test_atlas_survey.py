"""セットアップ時の調査と確定（tools/atlas_survey.py と atlas_run.py survey。#12）の単体テスト。

CMake のプリセット・プリセットの無い CMake・defconfig・CI の行列・Make・GN・tsconfig・独自のビルドの題材で、
候補と根拠の行が出ること（ビルドは走らない）、人の回答がそろうまで確定しないこと、確定で一覧・lock・ADR ができること、
確定した構成を黙って減らせないことを確かめる。
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_run  # noqa: E402
import atlas_survey  # noqa: E402
from test_atlas_run import RunnerCase, run, sh  # noqa: E402

PRESETS = """{
  "version": 6,
  "include": ["cmake/more.json"],
  "configurePresets": [
    {"name": "base", "hidden": true,
     "cacheVariables": {"SHOP_TLS": true, "SHOP_LOG": {"type": "STRING", "value": "info"}}},
    {
      "name": "product",
      "inherits": ["base"],
      "cacheVariables": {"CMAKE_BUILD_TYPE": "Release", "SHOP_LOG": "warn"}
    }
  ],
  "buildPresets": [{"name": "product", "configurePreset": "product"}]
}
"""
WORKFLOW = """name: ci
on: push
jobs:
  build:
    runs-on: ${{ matrix.os }}
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-24.04, "windows-2025"]  # 2 つ
        tls:
          - "on"
          - "off"
        include:
          - os: macos-15
            flags: -DSHOP_TLS=OFF
          - { os: ubuntu-24.04, flags: "-DA=1,-DB=2" }
        exclude:
          - os: windows-2025
            tls: "off"
    steps:
      - run: cmake -B build
"""


def survey_of(files: dict[str, str]) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        for rel, text in files.items():
            path = Path(tmp) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        with mock.patch("subprocess.Popen", side_effect=AssertionError("調査は何も走らせない")):
            return atlas_survey.survey(Path(tmp), "0" * 40)


def by_id(result: dict) -> dict[str, dict]:
    return {c["id"]: c for c in result["candidates"]}


class SurveyTest(unittest.TestCase):
    def test_cmake_presets_with_inheritance_and_include(self):
        result = survey_of(
            {
                "CMakeLists.txt": "cmake_minimum_required(VERSION 3.25)\nproject(shop C)\n"
                '# option(OLD "消した" ON)\noption(SHOP_TLS "TLS (ON で有効)" OFF)\n'
                'set(SHOP_LOG "info" CACHE STRING "")\n',
                "CMakePresets.json": PRESETS,
                "cmake/more.json": '{"version": 6, "configurePresets": [\n  {"name": "asan", "inherits": "base"}]}',
                "src/CMakeLists.txt": "add_library(a a.c)\n",
                "src/a.c": "int a;\n",
            }
        )
        cands = by_id(result)
        self.assertEqual(set(cands), {"cmake-preset:product", "cmake-preset:asan"})  # hidden と buildPresets は出さない
        product = cands["cmake-preset:product"]
        self.assertEqual(product["evidence"], "CMakePresets.json:8")
        self.assertEqual(product["options"], ["--preset", "product"])
        self.assertEqual(product["note"], "CMAKE_BUILD_TYPE=Release SHOP_LOG=warn SHOP_TLS=ON")
        self.assertEqual(cands["cmake-preset:asan"]["evidence"], "cmake/more.json:2")
        self.assertEqual(cands["cmake-preset:asan"]["note"], "SHOP_LOG=info SHOP_TLS=ON")
        self.assertEqual([s["evidence"] for s in result["systems"]], ["CMakeLists.txt:2"])  # 根だけ
        switches = [(s["name"], s["value"], s["evidence"]) for s in result["switches"]]
        self.assertEqual(switches, [("SHOP_TLS", "OFF", "CMakeLists.txt:4"), ("SHOP_LOG", "info", "CMakeLists.txt:5")])

    def test_preset_inherits_earlier_parent_first(self):
        presets = {
            "a": {"cacheVariables": {"X": "a", "Y": "a"}},
            "b": {"cacheVariables": {"X": "b", "Z": "b"}},
            "c": {"inherits": ["a", "b"], "cacheVariables": {"Y": None}},
            "loop": {"inherits": ["loop"], "cacheVariables": {"L": "1"}},
        }
        self.assertEqual(atlas_survey.preset_resolved(presets, "c")["cache"], {"X": "a", "Z": "b"})
        self.assertEqual(atlas_survey.preset_resolved(presets, "loop")["cache"], {"L": "1"})

    def test_broken_presets_are_reported_not_fatal(self):
        result = survey_of({"CMakeLists.txt": "project(x)\n", "CMakePresets.json": "{ // comment\n}"})
        self.assertTrue(any("JSON として読めません" in n for n in result["notes"]))
        self.assertEqual(set(by_id(result)), {"cmake:.:Debug", "cmake:.:Release"})  # プリセットが無いときの既定

    def test_kconfig(self):
        result = survey_of(
            {
                "Kconfig": 'mainmenu "x"\nconfig NET\n\tbool "net"\n',
                "Makefile": "ifeq ($(CONFIG_NET),y)\nobj-y += net.o\nendif\nifdef DEBUG\nendif\n",
                "configs/board_a_defconfig": "# note\nCONFIG_NET=y\nCONFIG_LOG=3\n",
                "configs/board_b_defconfig": "CONFIG_LOG=1\n",
                "net.c": "#ifdef CONFIG_NET\n#endif\n#if defined(CONFIG_NET) && !CONFIG_LOG\n#endif\n",
                "net.h": "#ifndef NET_H\n#define NET_H\n#endif\n",
            }
        )
        cands = by_id(result)
        self.assertEqual(set(cands), {"defconfig:configs/board_a_defconfig", "defconfig:configs/board_b_defconfig"})
        a = cands["defconfig:configs/board_a_defconfig"]
        self.assertEqual((a["evidence"], a["options"]), ("configs/board_a_defconfig:2", ["board_a_defconfig"]))
        self.assertIn("2 件", a["note"])
        self.assertEqual(
            [(s["name"], s["evidence"]) for s in result["switches"]],
            [("CONFIG_NET", "Makefile:1"), ("DEBUG", "Makefile:4")],
        )
        self.assertEqual(
            [(m["name"], m["count"], m["evidence"], m["decided"]) for m in result["macros"]],
            [
                ("CONFIG_NET", 2, "net.c:1", "Makefile:1"),
                ("CONFIG_LOG", 1, "net.c:3", "configs/board_a_defconfig:3"),
            ],
        )

    def test_ci_matrix(self):
        result = survey_of({".github/workflows/ci.yml": WORKFLOW})
        got = [(c["id"].split(":", 2)[2], c["options"], c["evidence"].rsplit(":", 1)[1]) for c in result["candidates"]]
        self.assertEqual(
            got,
            [
                ("build:os=ubuntu-24.04", ["os=ubuntu-24.04"], "9"),
                ("build:os=windows-2025", ["os=windows-2025"], "9"),
                ("build:tls=on", ["tls=on"], "11"),
                ("build:tls=off", ["tls=off"], "12"),
                ("build:include=1", ["os=macos-15 flags=-DSHOP_TLS=OFF"], "14"),
                ("build:include=2", ["os=ubuntu-24.04 flags=-DA=1,-DB=2"], "16"),
            ],
        )

    def test_gitlab_matrix_and_same_indent_lists(self):
        text = "build:\n  parallel:\n    matrix:\n      - BOARD: [a, b]\n"
        text += "        MODE: rel\n      - BOARD: c\n  script: make\n"
        lines = text.splitlines()
        self.assertEqual(
            atlas_survey.matrix_entries(lines, 2)[0],
            [("BOARD", "a", 4), ("BOARD", "b", 4), ("MODE", "rel", 5), ("BOARD", "c", 6)],
        )
        lines = "matrix:\n  os:\n  - x\n  - y\n  include:\n  - os: z\n    f: 1\n  - os: w\nsteps:\n".splitlines()
        self.assertEqual(
            atlas_survey.matrix_entries(lines, 0)[0],
            [("os", "x", 3), ("os", "y", 4), ("include", "os=z f=1", 6), ("include", "os=w", 8)],
        )
        lines = "matrix:\n  os: [a,\n    b]\n  v: ${{ fromJSON(x) }}\n".splitlines()
        self.assertEqual(atlas_survey.matrix_entries(lines, 0)[0], [("os", "a", 2), ("os", "b", 2)])

    def test_other_builds(self):
        result = survey_of(
            {
                "tool/configure.ac": "AC_INIT([x],[1])\ndnl AC_ARG_ENABLE([old])\nAC_ARG_ENABLE([tls],\n",
                "gn/.gn": "",
                "gn/BUILD.gn": "declare_args() {\n  use_tls = true\n}\nx = 1\n",
                "gn/args/rel.gn": "is_debug = false\nuse_tls = true\n",
                "web/tsconfig.json": "{}",
                "web/tsconfig.app.json": "{}",
                "web/a.ts": "",
                "web/package.json": '{\n "scripts": {\n  "build:prod": "vite build",\n  "test": "x"\n }\n}',
                "mk/Makefile": "ifneq ($(filter dbg, $(MAKECMDGOALS)),)\nelse ifeq ($(LEVEL),0)\nendif\n",
                "both/Makefile": "all:\n",
                "both/CMakeLists.txt": "# CMAKE_BUILD_TYPE\nproject(b)\n",
                "own/build.sh": "gcc x.c\n",
                "w/a.vcxproj": '<ProjectConfiguration Include="Debug|Win32">\n',
                "third_party/z/CMakeLists.txt": "project(z)\n",
            }
        )
        cands = by_id(result)
        self.assertEqual(
            set(cands),
            {
                "configure:tool",
                "gn:gn",
                "gn-args:gn/args/rel.gn",
                "tsconfig:web/tsconfig.json",
                "tsconfig:web/tsconfig.app.json",
                "make:mk",
                "make:both",
                "cmake:both:Debug",
                "cmake:both:Release",
                "msbuild:w/a.vcxproj:Debug-Win32",
            },
        )
        self.assertTrue(cands["tsconfig:web/tsconfig.app.json"]["recommended"])
        self.assertFalse(cands["make:both"]["recommended"])  # CMake と並ぶときは人が選ぶ
        self.assertEqual(cands["cmake:both:Debug"]["evidence"], "both/CMakeLists.txt:2")
        self.assertFalse(cands["tsconfig:web/tsconfig.json"]["recommended"])
        self.assertEqual(
            sorted((s["name"], s["evidence"]) for s in result["switches"]),
            [
                ("--enable-tls", "tool/configure.ac:3"),
                ("LEVEL", "mk/Makefile:2"),
                ("build:prod", "web/package.json:3"),
                ("use_tls", "gn/BUILD.gn:2"),
            ],
        )
        self.assertIn("独自のスクリプト", [s["system"] for s in result["systems"]])
        self.assertEqual(result["bundled"], {"third_party": 1})

    def test_render_is_stable_and_escapes_target_text(self):
        files = {"CMakeLists.txt": 'project(x)\noption(A "a | b" ON)\n', "x_defconfig": "CONFIG_A=y\n"}
        text = atlas_survey.render(survey_of(files), "answers.json")
        self.assertEqual(text, atlas_survey.render(survey_of(files), "answers.json"))
        self.assertIn("## 決めること", text)
        self.assertEqual(atlas_survey.cell("a|b\n`c`<x"), "a\\|b 'c'&lt;x")
        nothing = atlas_survey.render(survey_of({"a.txt": ""}), "answers.json")
        self.assertIn("見分けられなかった", nothing)


class HostileInputTest(unittest.TestCase):
    """形の崩れた・細工した入力でも、止まらず、見落としたことを注意に書く。"""

    def ci(self, text: str, path: str = ".github/workflows/x.yml") -> tuple[list[str], list[str]]:
        result = survey_of({path: text})
        return [c["options"][0] for c in result["candidates"]], result["notes"]

    def test_other_shapes_of_matrix(self):
        head = "jobs:\n  b:\n    strategy:\n"
        cases = {
            "      matrix: {os: [a, b]}\n": ["os=a", "os=b"],
            '      "matrix":\n        "os": [a]\n': ["os=a"],
            "      matrix: &m\n        os: &o\n          - a\n          - b\n": ["os=a", "os=b"],
            "      matrix:\n        os:\n          [\n            a,\n            b,\n          ]\n": ["os=a", "os=b"],
            "      matrix:\n        include:\n          -\n            os: a\n            f: 1\n          -\n"
            "            os: b\n": ["os=a f=1", "os=b"],
            # Azure Pipelines と CircleCI
            "      matrix:\n        linux:\n          image: u\n        mac:\n          image: m\n": [
                "linux: image=u",
                "mac: image=m",
            ],
            "      - test:\n          matrix:\n            parameters:\n              os: [a, b]\n": ["os=a", "os=b"],
        }
        for text, want in cases.items():
            with self.subTest(text):
                self.assertEqual(self.ci(head + text), (want, []))

    def test_unreadable_matrix_is_reported(self):
        head = "jobs:\n  b:\n    strategy:\n"
        for text in (
            "      matrix: ${{ fromJson(x) }}\n",
            "      matrix: *m\n",
            "      matrix:\n        os: ${{ fromJson(x) }}\n",
            "      matrix:\n        os: *o\n",
            "      matrix:\n",
            "      matrix:\n        os: [a,\n",
        ):
            with self.subTest(text):
                got, notes = self.ci(head + text)
                self.assertEqual(got, [])
                self.assertEqual(len(notes), 1, notes)
                self.assertRegex(notes[0], r"x\.yml:[45] の行列")
        got, notes = self.ci("jobs:\n  b:\n    strategy: {matrix: {os: [a]}}\n")
        self.assertEqual((got, len(notes)), ([], 1))
        got, notes = self.ci("steps:\n  - run: |\n      matrix:\n        os: [bogus]\n")
        self.assertEqual((got, notes), ([], []))

    def test_jenkins_values_on_several_lines(self):
        got, _ = self.ci("axis {\n name 'OS'\n values 'a',\n  'b'\n}\nx 'c'\n", "Jenkinsfile")
        self.assertEqual(got, ["OS=a", "OS=b"])

    def test_inherited_condition_and_included_presets(self):
        text = json.dumps(
            {
                "include": ["cmake/CMakePresets.json"],
                "configurePresets": [
                    {"name": "win", "hidden": True, "condition": {"type": "equals"}},
                    {"name": "x64", "inherits": "win"},
                    {"name": "any", "inherits": "win", "condition": None},
                ],
            }
        )
        inner = '\ufeff{"configurePresets": [{"name": "\\u00e9a"}]}'.replace("[{", "[\n{")
        cands = by_id(survey_of({"CMakePresets.json": text, "cmake/CMakePresets.json": inner}))
        self.assertEqual(set(cands), {"cmake-preset:x64", "cmake-preset:any", "cmake-preset:éa"})
        self.assertFalse(cands["cmake-preset:x64"]["recommended"])
        self.assertIn("condition", cands["cmake-preset:x64"]["note"])
        self.assertTrue(cands["cmake-preset:any"]["recommended"])
        self.assertEqual(cands["cmake-preset:éa"]["evidence"], "cmake/CMakePresets.json:2")  # BOM と \\u の名前

    def test_malformed_files_do_not_stop_the_survey(self):
        deep = "[" * 200_000
        result = survey_of(
            {
                "CMakePresets.json": '{"configurePresets": [{"name": "a", "inherits": 5, "cacheVariables": ["x"]}, 3]}',
                "x/CMakePresets.json": '{"configurePresets": 3}',
                "y/CMakePresets.json": deep,
                "angular.json": '{"projects": {"p": {"architect": {"build": {"configurations": null}}}}}',
                "z/angular.json": "[]",
                "package.json": deep,
                "w/package.json": '{"scripts": []}',
                "tsconfig.json": deep,
                "b/Makefile": "all:",
            }
        )
        self.assertIn("make:b", by_id(result))
        self.assertIn("cmake-preset:a", by_id(result))
        self.assertGreaterEqual(len(result["notes"]), 3)

    def test_line_numbers_follow_git(self):
        files = {"a.c": "int a;\n\f\nint b;\r\n#ifdef FOO\n#endif\n", "Makefile": "\f\nx = a\u2028b\nifdef BAR\n"}
        result = survey_of(files)
        self.assertEqual(result["macros"][0]["evidence"], "a.c:4")
        self.assertEqual(result["switches"][0]["evidence"], "Makefile:3")

    def test_buildflag_wrapper_is_not_a_condition(self):
        result = survey_of({"a.c": "#if BUILDFLAG(IS_WIN) && !defined(FOO)\n#endif\n"})
        self.assertEqual({m["name"] for m in result["macros"]}, {"IS_WIN", "FOO"})

    def test_pathological_input_is_fast(self):
        levels = [{"name": "p0"}] + [{"name": f"p{i}", "inherits": [f"p{i - 1}"] * 2} for i in range(1, 60)]
        files = {
            "CMakeLists.txt": "set(X" + " " * 50_000 + "y)\noption(X " + "1 " * 100_000 + '")\n',
            "p/CMakePresets.json": json.dumps({"configurePresets": levels}),
            ".github/workflows/x.yml": "jobs:\n  b:\n    matrix:\n      os: [\n" + "        a,\n" * 60_000,
        }
        start = time.monotonic()
        survey_of(files)
        self.assertLess(time.monotonic() - start, 10)

    def test_small_readings(self):
        result = survey_of(
            {
                "CMakeLists.txt": "project(x)\nset(CMAKE_CONFIGURATION_TYPES ${T} Asan)\n#[[\noption(OLD 1)\n]]\n",
                "g/BUILD.gn": "declare_args() { q = 1 }\nfoo = 3\n",
                "g/args.gn": 'target_cpu = "a b"\nx = [1]\n',
            }
        )
        self.assertEqual([s["name"] for s in result["switches"]], ["q"])
        cands = by_id(result)
        self.assertIn("cmake:.:Asan", cands)
        self.assertNotIn("cmake:.:T", cands)
        self.assertEqual(cands["gn-args:g/args.gn"]["note"], 'target_cpu="a b" x=[1]')
        self.assertEqual(atlas_survey.cell("![x](https://e)"), "!\\[x](https://e)")


class DecideTest(unittest.TestCase):
    def setUp(self) -> None:
        self.result = survey_of(
            {
                "CMakeLists.txt": "project(x)\n",
                ".github/workflows/c.yml": "jobs:\n  b:\n    matrix:\n      os: [u, w]\n",
            }
        )
        self.answers = {
            "adopt": [{"candidate": "cmake:.:Release", "name": "rel", "meaning": "製品"}],
            "exclude": [
                {"match": "cmake:*", "reason": "開発用"},
                {"match": "ci:*", "reason": "OS の違いだけ"},
            ],
        }

    def fails(self, message: str, before: tuple[str, ...] = (), **changes: object) -> None:
        with self.assertRaises(atlas_survey.SurveyError) as e:
            atlas_survey.decide(self.result, {**self.answers, **changes}, before)
        self.assertIn(message, str(e.exception))

    def test_every_candidate_is_adopted_or_excluded(self):
        out = atlas_survey.decide(self.result, self.answers)
        self.assertEqual(out["configurations"]["rel"]["options"], ["-DCMAKE_BUILD_TYPE=Release"])
        self.assertEqual(out["excluded"]["cmake:.:Debug"], "開発用")
        self.assertEqual(len(out["excluded"]), 3)
        self.assertEqual(out["build_system"], "CMake")
        self.fails("採否の決まっていない候補", exclude=self.answers["exclude"][:1])
        self.fails("合う候補がありません", exclude=[{"match": "cmkae:*", "reason": "x"}])
        self.fails("reason が空", exclude=[{"match": "*", "reason": " "}])

    def test_the_untouched_template_cannot_be_confirmed(self):
        with self.assertRaises(atlas_survey.SurveyError):
            atlas_survey.decide(self.result, atlas_survey.answers_template(self.result))

    def test_names_and_fields(self):
        row = {"candidate": "cmake:.:Release", "name": "rel", "meaning": "製品"}
        self.fails("使えません", adopt=[{**row, "name": "all"}])
        self.fails("英数字", adopt=[{**row, "name": "a b"}])
        self.fails("英数字", adopt=[{**row, "name": "rel\n"[:-1] + "|x"}])
        self.fails("meaning が空", adopt=[{**row, "meaning": ""}])
        self.fails("重なっています", adopt=[row, {**row, "name": "REL"}])
        self.fails("知らない欄", adopt=[{**row, "option": []}])
        self.fails("文字列で", adopt=[{**row, "candidate": ["x"]}])
        self.fails("候補にありません", adopt=[{**row, "candidate": "x"}])
        self.fails("文字列の並び", adopt=[{**row, "options": "-DX=1"}])
        self.fails("知らない欄", adpot=[])
        ci = next(c["id"] for c in self.result["candidates"] if c["build"] == "ci")
        self.fails("CI の行列の値からは", adopt=[{**row, "candidate": ci}])

    def test_added_and_dropped_configurations(self):
        add = [{"name": "field", "meaning": "現地", "build": "cmake", "options": ["-DF=ON"]}]
        out = atlas_survey.decide(self.result, {**self.answers, "add": add})
        self.assertEqual(list(out["configurations"]), ["rel", "field"])
        self.fails("前に確定した構成が減ります: old", before=("rel", "old"))
        self.fails("減っていない構成", drop=[{"name": "rel", "reason": "x"}])
        drop = [{"name": "old", "reason": "廃止"}]
        out = atlas_survey.decide(self.result, {**self.answers, "drop": drop}, ("rel", "old"))
        drops, problems = atlas_run.adr_drops("## ADR-1: x\n" + atlas_survey.dropped_adr(out, "a"))
        self.assertEqual((drops, problems), ({"config:old"}, []))


class SurveyFlowTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        self.commit("CMakeLists.txt", "project(shop C)\n", where=self.source)
        self.init()

    def answers(self, **changes: object) -> dict:
        base = {
            "adopt": [{"candidate": "cmake:.:Release", "name": "rel", "meaning": "製品"}],
            "exclude": [{"match": "cmake:*", "reason": "開発でだけ使う"}],
        }
        return {**base, **changes}

    def write_answers(self, answers: dict) -> None:
        path = self.repo / atlas_run.ANSWERS_FILE
        path.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")

    def survey(self, *argv: str) -> tuple[int, str, str]:
        return run("survey", argv[0], "--repo", str(self.repo), *argv[1:])

    def lock(self) -> dict:
        return json.loads((self.repo / atlas_run.LOCK_FILE).read_text("utf-8"))

    def test_scan_answer_confirm_finish(self):
        rc, out, err = self.survey("scan")
        self.assertEqual(rc, 0, err)
        self.assertIn("候補 2 件", out)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")  # 候補はコミットされている
        self.assertIn("CMakeLists.txt:1", (self.repo / atlas_run.CANDIDATES_FILE).read_text("utf-8"))
        # 回答を待つ間、候補はできていて、構成ごとの処理（plan 以降）だけが止まる
        self.assertEqual(self.r("finish")[0], 2)
        rc, _, err = self.survey("confirm", "--by", "yama")
        self.assertEqual(rc, 2)
        self.assertIn("name が空", err)
        self.assertFalse((self.repo / atlas_run.LOCK_FILE).exists())

        self.write_answers(self.answers())
        rc, _, err = self.survey("confirm", "--by", "yama")
        self.assertEqual(rc, 0, err)
        lock = self.lock()
        self.assertEqual(lock["source_commit"], atlas_run.source_snapshot(self.source))
        self.assertIn("git", lock["tools"])
        self.assertEqual(lock["survey"]["adr"], "ADR-1")
        self.assertIn("| `rel` | 製品 | cmake |", (self.repo / atlas_run.CONFIGS_FILE).read_text("utf-8"))
        decisions = (self.repo / atlas_run.DECISIONS_FILE).read_text("utf-8")
        self.assertIn("開発でだけ使う", decisions)
        self.assertIn("`cmake:.:Debug`", decisions)
        self.assertEqual(atlas_run.lock_configs(self.repo), ["rel"])
        # 同じ回答で確定し直しても ADR は増えない
        self.assertEqual(self.survey("confirm", "--by", "yama")[0], 0)
        self.assertEqual((self.repo / atlas_run.DECISIONS_FILE).read_text("utf-8"), decisions)
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.assertEqual(self.survey("scan")[0], 2)  # setup の走行だけ

    def test_finish_refuses_a_lock_that_skips_the_candidates(self):
        self.assertEqual(self.survey("scan")[0], 0)
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": ["rel"]}))
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 2)
        self.assertIn("survey confirm", err)
        self.write_answers(self.answers())
        self.assertEqual(self.survey("confirm", "--by", "yama")[0], 0)
        lock = self.lock()
        lock["survey"]["excluded"] = []
        self.commit(atlas_run.LOCK_FILE, json.dumps(lock))
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 2)
        self.assertIn("採否の記録が無い候補: cmake:.:Debug", err)
        # 壊れた lock でも、1 行の誤りで知らせる
        for broken in (["rel"], {"configurations": {}, "survey": "x"}):
            self.commit(atlas_run.LOCK_FILE, json.dumps(broken))
            self.assertEqual(self.r("finish")[0], 2)
            self.assertEqual(self.survey("confirm", "--by", "yama")[0], 0)

    def test_finish_needs_the_adr_even_though_the_template_shows_one(self):
        self.assertEqual(self.survey("scan")[0], 0)
        self.write_answers(self.answers())
        self.assertEqual(self.survey("confirm", "--by", "yama")[0], 0)
        self.commit(atlas_run.DECISIONS_FILE, atlas_run.DECISIONS_TEMPLATE)  # 記載例の ADR-1 はコメントの中にある
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 2)
        self.assertIn("外した候補の理由（ADR-1）", err)

    def test_a_new_snapshot_must_be_surveyed_again(self):
        self.assertEqual(self.survey("scan")[0], 0)
        self.write_answers(self.answers())
        self.assertEqual(self.survey("confirm", "--by", "yama")[0], 0)
        self.assertEqual(self.r("finish")[0], 0)
        self.team_commit("Makefile", "all:\n")
        self.assertEqual(self.r("start", "setup")[0], 0)
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 2)
        self.assertIn("走行の断面", err)
        self.assertEqual(self.survey("confirm", "--by", "yama")[0], 2)  # 先に scan
        self.assertEqual(self.survey("scan")[0], 0)
        both = [{"candidate": f"cmake:.:{k}", "name": k, "meaning": "x"} for k in ("Release", "Debug")]
        both.append({"candidate": "make:.", "name": "rel", "meaning": "x"})
        self.write_answers({"build_system": "CMake", "adopt": both})
        self.assertEqual(self.survey("confirm", "--by", "yama")[0], 0)
        # 外したままの候補が無くなったことも ADR に残り、前の ADR を覆す
        self.assertEqual(self.lock()["survey"]["adr"], "ADR-2")
        self.assertIn("**Supersedes**: ADR-1", (self.repo / atlas_run.DECISIONS_FILE).read_text("utf-8"))
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 0, err)

    def test_removing_a_confirmed_configuration_needs_a_reason(self):
        self.assertEqual(self.survey("scan")[0], 0)
        both = [
            {"candidate": f"cmake:.:{k}", "name": n, "meaning": "x"} for k, n in (("Release", "rel"), ("Debug", "dbg"))
        ]
        self.write_answers({"adopt": both})
        self.assertEqual(self.survey("confirm", "--by", "yama")[0], 0)
        self.assertEqual(self.lock()["survey"]["adr"], "")
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "setup")[0], 0)
        self.assertEqual(self.survey("scan")[0], 0)
        self.write_answers(self.answers())
        rc, _, err = self.survey("confirm", "--by", "yama")
        self.assertEqual(rc, 2)
        self.assertIn("HOLD-1", err)
        self.write_answers(self.answers(drop=[{"name": "dbg", "reason": "使わなくなった"}]))
        rc, _, err = self.survey("confirm", "--by", "yama")
        self.assertEqual(rc, 0, err)
        rc, _, err = self.r("finish")  # 減った構成の ADR（分母から外す）も書かれている
        self.assertEqual(rc, 0, err)


if __name__ == "__main__":
    unittest.main()
