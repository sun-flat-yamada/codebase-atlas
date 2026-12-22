"""構成ビューの再点検で見つけた誤り（#200・#201・#202・#203・#215）の戻り防止。

- ファイルごと構成で分かれる条件（posix.c・win.c）が presence.json に出て、G-PRESENCE が止めること。
- Angular の、差し替えの無い構成・複数プロジェクト・targets の書き方でも、定数の表が空にならないこと。
- 後ろのスプレッドが上書きしうるキーを、決まった値と扱わないこと。
- src/build/ のような普通のソースを読み、読まなかった出力の置き場を結果に残すこと。
- clangd-indexer が一部の翻訳単位に失敗したことを知らせ、失敗しても前の索引を残すこと。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_clangd  # noqa: E402
import atlas_run  # noqa: E402
import atlas_tsconst  # noqa: E402
import atlas_unit  # noqa: E402
import atlas_view  # noqa: E402
from test_atlas_review import ReviewCase  # noqa: E402


class TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def put(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class UnbuiltPresenceTest(TmpCase):
    """#200: 構成ごとのビルドに入らないファイル。"""

    def results(self, cfg: str, built: list[str], unbuilt: list[str], skipped=(), failed=(), **more) -> None:
        self.put(f"src/{cfg}", "")
        atlas_view.write(
            self.root / "views" / cfg,
            {
                "skipped": [{"path": p, "start": a, "end": b} for p, a, b in skipped],
                "variance": {},
                "unknown": {"tus": more.get("tus", []), "files": list(failed)},
                "built": built,
                "unbuilt": unbuilt,
                "kind": more.get("kind", "c"),
            },
            self.root / "src",
            False,
        )

    def presence(self) -> dict:
        return atlas_view.presence(self.root / "views", ["a", "b"])

    def test_files_that_only_some_configurations_build(self):
        self.results("a", ["main.c", "posix.c", "posix.h"], ["win.c", "old.c"], [("posix.c", 3, 4)])
        self.results("b", ["main.c", "win.c"], ["posix.c", "old.c"])
        table = self.presence()
        self.assertEqual(table["unbuilt"], {"old.c": ["a", "b"], "posix.c": ["b"], "posix.h": ["b"], "win.c": ["a"]})
        # a で通らない行を「b では通る」と言わない（b はこのファイルをビルドしない）
        self.assertEqual(table["files"]["posix.c"], [{"lines": [3, 4], "configs": []}])
        self.assertTrue(atlas_view.partly_built(table, "win.c", ["a", "b"]))
        self.assertFalse(atlas_view.partly_built(table, "old.c", ["a", "b"]))

    def test_an_undecided_configuration_is_not_called_absent(self):
        self.results("a", ["x.h"], [])
        self.results("b", [], [], failed=["x.h"])
        self.assertNotIn("unbuilt", self.presence())

    def test_c_and_typescript_configurations_in_one_table(self):
        self.results("linux", ["main.c"], ["old.c", "win.c"])
        self.results("win", ["main.c", "win.c"], ["old.c"])
        self.results("web", ["app.ts"], ["dist/x.js"], kind="ts")
        table = atlas_view.presence(self.root / "views", ["linux", "win", "web"])
        partly = [f for f in table["unbuilt"] if atlas_view.partly_built(table, f, [])]
        self.assertEqual(partly, ["win.c"])  # main.c を web が読まないのは、構成の違いではない
        self.assertEqual(table["unbuilt"]["main.c"], ["web"])
        self.assertEqual(table["unbuilt"]["old.c"], ["linux", "win", "web"])  # web でも成り立たない
        self.assertEqual(table["unbuilt"]["dist/x.js"], ["linux", "win", "web"])

    def test_only_the_compared_configurations_count(self):
        self.results("a", ["main.c"], ["old.c"])
        self.results("b", ["main.c"], ["old.c"])
        self.assertFalse(atlas_view.partly_built(self.presence(), "old.c", ["a", "b", "c"]))

    def test_a_failed_unit_leaves_unread_headers_undecided(self):
        self.results("a", ["x.c", "cfg.h"], [])
        self.results("b", ["y.c"], ["x.c"], tus=[{"tu": "z.c", "exit": 1, "reason": "x"}])
        table = self.presence()
        self.assertEqual(table["unknown"], {"cfg.h": ["b"]})
        self.assertEqual(table["unbuilt"], {"x.c": ["b"], "y.c": ["a"]})

    def test_results_of_an_older_version_can_be_read(self):
        self.results("a", ["x.h"], ["win.c"])
        self.results("b", ["win.c"], [])
        for cfg in "ab":
            (self.root / "views" / cfg / "built.txt").unlink()
        self.assertEqual(self.presence()["unbuilt"], {"win.c": ["a"]})

    def test_a_unit_that_failed_before_reading_anything_is_not_unbuilt(self):
        src = self.put("src/a.c", "int a;\n").parent
        self.put("src/b.c", "int b;\n")
        failed = {"tu": str(src / "a.c"), "exit": 1, "reason": "x", "entered": {}, "skipped": []}
        with mock.patch.object(atlas_view, "run_tu", return_value=failed):
            out = atlas_view.build([{"directory": str(src), "file": "a.c", "arguments": ["cc", "a.c"]}], src)
        self.assertEqual((out["unknown"]["files"], out["unbuilt"]), (["a.c"], ["b.c"]))


class UnbuiltGateTest(ReviewCase):
    """#200: G-PRESENCE。題材の事実は src/net.c を引き、構成は cfg-a・cfg-b。"""

    def problems(self, table: dict, presence: str) -> list[str]:
        path = self.repo / atlas_run.PRESENCE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"files": {}, "unknown": {}, **table}), encoding="utf-8")
        facts = [{**f, "presence": presence} for f in atlas_run.read_ledger(self.repo)]
        return atlas_run.presence_problems(self.repo, facts)

    def test_file_level_condition(self):
        table = {"unbuilt": {"src/net.c": ["cfg-b"]}}
        for wrong in ("", "all", "cfg-b"):
            [problem] = self.problems(table, wrong)
            self.assertIn("G-PRESENCE", problem)
            self.assertIn("src/net.c", problem)
        self.assertEqual(self.problems(table, "cfg-a"), [])
        self.assertEqual(self.problems({}, "cfg-b"), [])  # 欄の無い前の版の表
        self.assertEqual(self.problems({"unbuilt": {"src/net.c": ["cfg-a", "cfg-b"]}}, "all"), [])

    def test_view_is_not_rebuilt_for_an_unbuilt_file(self):
        self.problems({"unbuilt": {"src/net.c": ["cfg-b"]}}, "")
        table = atlas_run.load_presence(self.repo)
        source = atlas_unit.SourceText(["int a;"], "utf-8", ())
        self.assertIsNone(atlas_run.view_text(self.repo, "cfg-b", "src/net.c", source, table))
        self.assertIsNotNone(atlas_run.view_text(self.repo, "cfg-a", "src/net.c", source, table))


class AngularTest(TmpCase):
    """#201"""

    def tables(self, key: str, project: dict) -> dict:
        env = "projects/x/src/environments/environment"
        self.put(f"{env}.ts", "export const environment = { production: false };\n")
        self.put(f"{env}.prod.ts", "export const environment = { production: true };\n")
        swap = {"fileReplacements": [{"replace": f"{env}.ts", "with": f"{env}.prod.ts"}]}
        build = {"configurations": {"production": swap, "development": {}}}
        self.put("angular.json", json.dumps({"projects": {"x": {**project, key: {"build": build}}}}))
        out = {}
        for conf in ("production", "development", None):
            table = atlas_tsconst.Table(self.root)
            table.angular(self.root / "angular.json", "x", conf)
            out[conf] = [(i["from"], i["values"]) for i in table.dump()["imports"]]
        return out

    def test_configuration_without_replacements(self):
        for key in ("architect", "targets"):
            tables = self.tables(key, {})
            env = "projects/x/src/environments/environment"
            self.assertEqual(tables["production"], [(env, {"production": True})], key)
            self.assertEqual(tables["development"], [(env, {"production": False})], key)
            self.assertEqual(tables[None], [(env, {"production": False})], key)

    def test_replacements_that_are_not_typescript(self):
        self.put("a.json", "{]")
        swap = {"fileReplacements": [{"replace": "a.json", "with": "a.json"}]}
        build = {"configurations": {"production": swap}}
        self.put("angular.json", json.dumps({"projects": {"x": {"architect": {"build": build}}}}))
        table = atlas_tsconst.Table(self.root)
        table.angular(self.root / "angular.json", "x", "production")
        self.assertEqual(table.imports, [])

    def one(self, build: dict, conf: str) -> dict:
        self.put("angular.json", json.dumps({"projects": {"x": {"architect": {"build": build}}, "y": "projects/y"}}))
        table = atlas_tsconst.Table(self.root)
        table.angular(self.root / "angular.json", "x", conf)
        return {i["name"]: (i["values"], i["unknown"]) for i in table.dump()["imports"]}

    def test_a_configuration_replaces_the_whole_list(self):
        self.put("src/a.ts", "export const flag = { on: true };\n")
        self.put("src/a.x.ts", "export const flag = { on: false };\n")
        self.put("src/b.ts", "export const b = { on: true };\n")
        base = {"fileReplacements": [{"replace": "src/a.ts", "with": "src/a.x.ts"}]}
        prod = {"fileReplacements": [{"replace": "src/b.ts", "with": "src/b.ts"}]}
        build = {"options": base, "configurations": {"prod": prod, "dev": {}}}
        self.assertEqual(self.one(build, "prod")["flag"], ({"on": True}, []))
        self.assertEqual(self.one(build, "dev")["flag"], ({"on": False}, []))

    def test_an_unreadable_original_is_undecided(self):
        self.put("src/log.ts", "export const log = { on: true, info(m: string) { return m; } };\n")
        self.put("src/log.prod.ts", "export const log = { on: false };\n")
        swap = {"fileReplacements": [{"replace": "src/log.ts", "with": "src/log.prod.ts"}]}
        build = {"configurations": {"prod": swap, "dev": {}}}
        self.assertEqual(self.one(build, "dev")["log"], ({}, ["..."]))
        self.assertEqual(self.one(build, "prod")["log"], ({"on": False}, []))

    def test_a_project_given_as_a_path(self):
        self.one({}, None)
        with self.assertRaises(atlas_tsconst.TsError):
            atlas_tsconst.Table(self.root).angular(self.root / "angular.json", "y", None)


class SpreadTest(TmpCase):
    """#202"""

    def test_a_later_spread_makes_earlier_keys_undecided(self):
        path = self.put(
            "vite.config.ts",
            "export default { define: { __A__: 'true', 'x.y': 'true', ...over, __B__: 'false' } };\n",
        )
        table = atlas_tsconst.Table(self.root)
        table.vite(path)
        out = table.dump()
        self.assertEqual(out["values"], {"__B__": False})
        self.assertLessEqual({"__A__", "x.y"}, set(out["unknown"]))

    def test_environment_objects(self):
        env = "src/environments/environment.ts"
        self.put(env, "export const environment = { a: 1, n: { b: 1, ...m, c: 1 }, ...base, a: 2, d: 3 };\n")
        self.put("angular.json", json.dumps({"projects": {"x": {"architect": {"build": {}}}}}))
        table = atlas_tsconst.Table(self.root)
        table.angular(self.root / "angular.json", "x", None)
        [entry] = table.dump()["imports"]
        self.assertEqual(entry["values"], {"a": 2, "d": 3})
        self.assertNotIn("a", entry["unknown"])
        self.assertLessEqual({"n.b", "n.c"}, set(entry["unknown"]))


class OutputDirTest(TmpCase):
    """#203"""

    def setUp(self) -> None:
        super().setUp()
        for rel in (
            "package.json",
            "src/tsconfig.json",
            "src/build/x.ts",
            "src/build/types.d.ts",
            "dist/x.js",
            "packages/p/package.json",
            "src/web/package.json",
            "src/web/dist/b.js",
            "packages/p/out/y.js",
            "packages/p/lib/out/z.ts",
            "src/node_modules/n.js",
            "build/webpack.js",
            "build/scripts/s.ts",
        ):
            self.put(rel, "export const a = 1;\n")

    def test_only_output_directories_are_left_out_and_reported(self):
        out = atlas_tsconst.build(self.root, {})
        self.assertEqual(out["built"], ["packages/p/lib/out/z.ts", "src/build/types.d.ts", "src/build/x.ts"])
        self.assertEqual(out["excluded"], {"build": 2, "dist": 1, "packages/p/out": 1, "src/web/dist": 1})
        self.assertEqual(
            out["unbuilt"],
            ["build/scripts/s.ts", "build/webpack.js", "dist/x.js", "packages/p/out/y.js", "src/web/dist/b.js"],
        )
        self.assertIn("build/webpack.js", atlas_tsconst.build(self.root, {}, None, ["build/"])["built"])
        for inner in ("build/scripts", str(self.root / "build/scripts")):  # 置き場の中だけを足す
            out = atlas_tsconst.build(self.root, {}, None, [inner])
            self.assertIn("build/scripts/s.ts", out["built"])
            self.assertIn("build/webpack.js", out["unbuilt"])
        for wrong in ("nothing", ".."):
            with self.assertRaises(atlas_tsconst.TsError):
                atlas_tsconst.build(self.root, {}, None, [wrong])

    def test_the_command_names_them(self):
        defines = self.put("defines.json", "{}")
        argv = ["ts-build", "--defines", str(defines), "--source", str(self.root), "--config", "a"]
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(atlas_view.main([*argv, "--out", str(self.root / "views")]), 0)
        self.assertIn("dist（1）", err.getvalue())


class PartialIndexTest(TmpCase):
    """#215: 本物の clangd-indexer は、翻訳単位に失敗しても標準エラーに書くだけで 0 で終わる。"""

    def index(self, script: str) -> tuple[int, str]:
        self.put("compile_commands.json", "[]")
        fake = self.put("fake.py", script)
        err = io.StringIO()
        env = {atlas_clangd.INDEXER_ENV: f"{sys.executable} {fake}"}
        argv = ["index", "--compile-commands", str(self.root), "--out", str(self.root / "idx" / "i.dex")]
        with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(io.StringIO()):
                return atlas_clangd.main(argv), err.getvalue()

    def test_failed_units_are_reported(self):
        code, err = self.index(
            "import sys\nprint('IDX')\n"
            "print('Error while processing /s/a b.cc.', file=sys.stderr)\n"
            "print('[2/3] Processing file /s/ok.cc', file=sys.stderr)\n"
            "print('E[10:00] Failed to run action on /s/c.cc', file=sys.stderr)\n"
        )
        self.assertEqual(code, 1)
        self.assertIn("2 件", err)
        self.assertIn("/s/a b.cc、/s/c.cc", err)
        self.assertEqual((self.root / "idx" / "i.dex").read_text("utf-8").strip(), "IDX")

    def test_a_failure_keeps_the_previous_index(self):
        self.assertEqual(self.index("print('OLD')\n"), (0, ""))
        for script in ("print('HALF'); raise SystemExit(3)\n", "pass\n"):
            self.assertEqual(self.index(script)[0], 2)
            self.assertEqual((self.root / "idx" / "i.dex").read_text("utf-8").strip(), "OLD")
            self.assertEqual([p.name for p in (self.root / "idx").iterdir()], ["i.dex"])


if __name__ == "__main__":
    unittest.main()
