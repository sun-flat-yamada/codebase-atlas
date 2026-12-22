"""TypeScript のビルド時定数の構成ビュー（tools/atlas_tsconst.py・atlas_view.py ts-build。#145）の単体テスト。

合成の題材（2 つの構成で値の違う定数を持つ TypeScript）で、次を確かめる:
- ビルドの設定（Vite の define・webpack の DefinePlugin・Bun の --define・Angular の fileReplacements）から
  定数の表を作れること。式で書かれた値は unknown に入ること。
- 枝ごとの通らない行が skipped.json に出て、atlas_view.py presence がそのまま重ねられること。
- 決められない条件（unknown の定数・同じ名前のローカル変数・波括弧の無い枝）は、そのファイルを UNKNOWN にすること。
- G-PRESENCE・G-NEVER-BUILT が、TypeScript から作った presence.json でもそのまま効くこと。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import atlas_run  # noqa: E402
import atlas_tsconst  # noqa: E402
import atlas_view  # noqa: E402

MAIN_TS = """\
declare const __FEATURE_X__: boolean;
declare const __MODE__: string;
export function run(user: { admin: boolean }) {
  if (__FEATURE_X__) {
    console.log("x on");
    const re = /}{/g;
  } else {
    console.log("x off");
  }
  if (__MODE__ === "pro" && user.admin) {
    console.log("pro admin");
  } else if (__MODE__ === "lite") {
    console.log(`lite ${user.admin ? "a" : "b"}`);
  } else {
    console.log("other");
  }
  if (user.admin) {
    console.log("runtime");
  }
  if (typeof __MODE__ !== "string") {
    console.log("never");
  }
}
"""

VITE = """\
import { defineConfig } from 'vite';
export default defineConfig({
  define: {
    __FEATURE_X__: JSON.stringify(true),
    __MODE__: '"pro"',
    __API__: 'process.env.API',
  },
});
"""

WEBPACK = """\
const webpack = require('webpack');
module.exports = {
  plugins: [new webpack.DefinePlugin({ __FEATURE_X__: 'false', "__MODE__": JSON.stringify("lite"), N: 3 })],
};
"""

PACKAGE = {"scripts": {"build:lite": "bun build src/main.ts --define __FEATURE_X__=false --define '__MODE__=\"lite\"'"}}

ANGULAR = {
    "projects": {
        "app": {
            "architect": {
                "build": {
                    "configurations": {
                        "production": {
                            "fileReplacements": [
                                {
                                    "replace": "src/environments/environment.ts",
                                    "with": "src/environments/environment.prod.ts",
                                }
                            ]
                        },
                        "development": {},
                    }
                }
            }
        }
    }
}

ENV_DEV = "export const environment = {\n  production: false,\n  api: { retries: 1 },\n  url: location.href,\n};\n"
ENV_PROD = "export const environment = {\n  production: true,\n  api: { retries: 3 },\n  url: 'https://x',\n};\n"

COMPONENT = """\
import { Component } from '@angular/core';
import { environment } from '../environments/environment';

export class AppComponent {
  init() {
    if (environment.production) {
      enableProdMode();
    } else {
      console.log("dev tools");
    }
    if (environment.api.retries > 2) {
      this.retry = true;
    }
  }
}
"""


def extract(*argv: str) -> dict:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = atlas_tsconst.main(["extract", *argv])
    if code:
        raise AssertionError(f"extract の終了コード {code}")
    return json.loads(out.getvalue())


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.src = self.root / "src"
        (self.src / "src" / "environments").mkdir(parents=True)
        (self.src / "src" / "app").mkdir()
        files = {
            "vite.config.ts": VITE,
            "webpack.config.js": WEBPACK,
            "package.json": json.dumps(PACKAGE),
            "angular.json": json.dumps(ANGULAR),
            "src/main.ts": MAIN_TS,
            "src/environments/environment.ts": ENV_DEV,
            "src/environments/environment.prod.ts": ENV_PROD,
            "src/app/app.component.ts": COMPONENT,
            # 定数の名前が出てこないファイルは字句にしない（JSX の地の文の ' で止まらない）
            "src/app/view.tsx": "export const V = () => <p>Don't stop</p>;\n",
            "node_modules/lib/index.ts": "if (__FEATURE_X__) {\n  x();\n}\n",
        }
        for rel, text in files.items():
            (self.src / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.src / rel).write_text(text, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def table(self, name: str) -> dict:
        s = str(self.src)
        if name == "pro":
            return extract("--source", s, "--vite", s + "/vite.config.ts")
        if name == "lite":
            return extract("--source", s, "--bun", s + "/package.json", "--script", "build:lite")
        if name == "lite-webpack":
            return extract("--source", s, "--webpack", s + "/webpack.config.js")
        return extract("--source", s, "--angular", s + "/angular.json", "--project", "app", "--configuration", name)


class ExtractTest(Case):
    def test_vite_values_and_unknown(self):
        t = self.table("pro")
        self.assertEqual(t["values"], {"__FEATURE_X__": True, "__MODE__": "pro"})
        self.assertEqual(t["unknown"], ["__API__"])  # 式で書かれた値は決めない
        self.assertEqual(
            [(e["key"], e["path"], e["line"]) for e in t["evidence"]][0], ("__FEATURE_X__", "vite.config.ts", 4)
        )

    def test_bun_and_webpack_agree(self):
        self.assertEqual(self.table("lite")["values"], {"__FEATURE_X__": False, "__MODE__": "lite"})
        self.assertEqual(self.table("lite-webpack")["values"], {"N": 3, "__FEATURE_X__": False, "__MODE__": "lite"})

    def test_define_argument(self):
        t = extract("--source", str(self.src), "--define", "A=1", "--define", "B=window.x", "--define", 'C="c"')
        self.assertEqual(t["values"], {"A": 1, "C": "c"})
        self.assertEqual(t["unknown"], ["B"])

    def test_angular_file_replacements(self):
        [prod] = self.table("production")["imports"]
        self.assertEqual(prod["name"], "environment")
        self.assertEqual(prod["from"], "src/environments/environment")
        self.assertEqual(prod["values"], {"production": True, "api.retries": 3, "url": "https://x"})
        [dev] = self.table("development")["imports"]
        self.assertEqual(dev["values"], {"production": False, "api.retries": 1})
        self.assertEqual(dev["unknown"], ["url"])

    def test_missing_define_object_is_an_error(self):
        (self.src / "empty.config.ts").write_text("export default {};\n", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = atlas_tsconst.main(
                ["extract", "--source", str(self.src), "--vite", str(self.src / "empty.config.ts")]
            )
        self.assertEqual(code, 2)
        self.assertIn("--define", err.getvalue())


class BuildTest(Case):
    def build(self, name: str) -> dict:
        return atlas_tsconst.build(self.src, self.table(name))

    def test_branches_per_configuration(self):
        pro, lite = self.build("pro"), self.build("lite")
        lines = {r["path"]: [] for r in pro["skipped"]}
        for r in pro["skipped"]:
            lines[r["path"]].append([r["start"], r["end"]])
        # pro: else の側（8 行目）・else if lite（13 行目）・typeof の枝（21 行目）が通らない。15 行目は実行時に決まる
        self.assertEqual(lines, {"src/main.ts": [[8, 8], [13, 13], [21, 21]]})
        self.assertEqual([(r["start"], r["end"]) for r in lite["skipped"]], [(5, 6), (11, 11), (15, 15), (21, 21)])
        self.assertEqual(pro["unknown"]["files"], [])
        self.assertNotIn("node_modules/lib/index.ts", {r["path"] for r in pro["skipped"]})
        self.assertEqual(pro, self.build("pro"))  # 決定的

    def test_angular_environment_import(self):
        prod, dev = self.build("production"), self.build("development")
        comp = "src/app/app.component.ts"
        self.assertEqual([(r["start"], r["end"]) for r in prod["skipped"] if r["path"] == comp], [(9, 9)])
        self.assertEqual([(r["start"], r["end"]) for r in dev["skipped"] if r["path"] == comp], [(7, 7), (12, 12)])

    def test_presence_and_materialize(self):
        out = self.root / "views"
        for name in ("pro", "lite"):
            atlas_view.write(out / name, self.build(name), self.src, materialize=(name == "pro"))
        view = (out / "pro" / "view" / "src" / "main.ts").read_text(encoding="utf-8").splitlines()
        self.assertEqual(view[6:9], ["  } else {", "", "  }"])  # 行番号は変えない
        copied = {
            p.relative_to(out / "pro" / "view").as_posix() for p in (out / "pro" / "view").rglob("*") if p.is_file()
        }
        self.assertEqual(copied, set(self.build("pro")["built"]))  # 通らない行の無いファイルも写す（#179）
        self.assertGreater(len(copied), 1)
        table = atlas_view.presence(out, ["pro", "lite"])
        self.assertEqual(
            table["files"]["src/main.ts"],
            [
                {"lines": [5, 6], "configs": ["pro"]},
                {"lines": [8, 8], "configs": ["lite"]},
                {"lines": [11, 11], "configs": ["pro"]},
                {"lines": [13, 13], "configs": ["lite"]},
                {"lines": [15, 15], "configs": ["pro"]},
                {"lines": [21, 21], "configs": []},
            ],
        )
        self.assertEqual(atlas_view.never_built(table), [("src/main.ts", 21, 21)])

    def test_main_ts_build(self):
        defines = self.root / "pro.json"
        defines.write_text(json.dumps(self.table("pro")), encoding="utf-8")
        argv = ["ts-build", "--defines", str(defines), "--source", str(self.src), "--config", "pro"]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(atlas_view.main([*argv, "--out", str(self.root / "o")]), 0)
        self.assertTrue((self.root / "o" / "pro" / "skipped.json").is_file())
        # 決められない条件があれば終了コード 1
        (self.src / "src" / "api.ts").write_text("if (__API__) {\n  call();\n}\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(atlas_view.main([*argv, "--out", str(self.root / "o2")]), 1)


class UndecidedTest(unittest.TestCase):
    DEFINES = {"values": {"FLAG": False, "MODE": "a"}, "unknown": ["API"], "imports": []}

    def run_one(self, text: str) -> tuple[set[int], list[dict]]:
        return atlas_tsconst.analyse_file("x.ts", text, self.DEFINES)

    def test_unknown_value(self):
        lines, undecided = self.run_one("if (API) {\n  a();\n}\n")
        self.assertEqual(lines, set())
        self.assertIn("リテラルではない", undecided[0]["reason"])

    def test_shadowed_name(self):
        _, undecided = self.run_one("const FLAG = load();\nif (FLAG) {\n  a();\n}\n")
        self.assertIn("ローカルの宣言", undecided[0]["reason"])

    def test_unbraced_branch(self):
        _, undecided = self.run_one("if (FLAG)\n  a();\n")
        self.assertEqual(undecided[0]["reason"], "波括弧の無い枝")
        self.assertEqual(self.run_one("if (FLAG) a();\n"), (set(), []))  # 1 行の枝: 空白にする行が無い
        _, undecided = self.run_one("if (FLAG) a(\n  1,\n);\n")  # if の行から始まって次の行へ続く枝（#179）
        self.assertEqual(undecided[0]["reason"], "波括弧の無い枝")

    def test_one_line_branches_without_semicolons(self):
        """; を書かないコードでも、1 行の枝でファイルごと UNKNOWN にしない（#179）。"""
        for line in ("if (FLAG) go()", "if (FLAG) return", "if (FLAG) x = `a`"):
            with self.subTest(line=line):
                got = self.run_one(f"{line}\nif (FLAG) {{\n  dead()\n}}\n")
                self.assertEqual(got, ({3}, []))
        for body in ("a\n    .b()", "x =\n  1", "go(\n  1)", "`a\nb`", "if (y)\n  z()"):
            with self.subTest(body=body):
                self.assertEqual(len(self.run_one(f"if (FLAG) {body}\nnext()\n")[1]), 1)

    def test_generics_in_tsx_are_not_elements(self):
        for line in (
            "type F = <T>(x: T) => T;",
            "interface P { on: <T>(v: T) => void }",
            "const f = <const T,>(x: T) => x;",
            "const g = <T = any,>(x: T) => x;",
            "const h = <b>(hello)</b>;",
            "const k = <A // it's a note\n  b />;",
        ):
            with self.subTest(line=line):
                n = line.count("\n")
                got = atlas_tsconst.analyse_file("x.tsx", f"{line}\nif (FLAG) {{\n  f(1);\n}}\n", self.DEFINES)
                self.assertEqual(got, ({3 + n}, []))

    def test_jsx_text_is_not_code(self):
        """JSX の閉じタグ・地の文のアポストロフィ・属性で字句が壊れない（#179）。"""
        for body in (
            "return <div>hi</div>;",
            "return <div>Don't click // now</div>;",
            'return <A b="it\'s" c={x > 1 ? "a" : `${y}`} {...p}><br/>{/* } */ z}</A>;',
            "return <><X.Y a-b='1'>{list.map((i) => <li key={i}>{i}'s</li>)}</X.Y></>;",
        ):
            with self.subTest(body=body):
                text = f"if (FLAG) {{\n  {body}\n}} else {{\n  b();\n}}\n"
                self.assertEqual(atlas_tsconst.analyse_file("x.tsx", text, self.DEFINES), ({2}, []))
        inner = "const a = <div>{(() => {\n  if (FLAG) {\n    x();\n  }\n})()}</div>;\n"
        self.assertEqual(atlas_tsconst.analyse_file("x.tsx", inner, self.DEFINES), ({3}, []))
        compare = "if (FLAG) {\n  a < b; c = d / e / f;\n}\n"
        self.assertEqual(atlas_tsconst.analyse_file("x.jsx", compare, self.DEFINES), ({2}, []))
        generic = "const f = <T,>(x: T) => x;\nif (FLAG) {\n  f(1);\n}\n"
        self.assertEqual(atlas_tsconst.analyse_file("x.tsx", generic, self.DEFINES), ({3}, []))
        with self.assertRaises(atlas_tsconst.TsError):
            atlas_tsconst.analyse_file("x.tsx", "const a = <div>;\n", self.DEFINES)

    def test_renamed_and_namespace_imports(self):
        entry = {"name": "environment", "from": "src/env/environment", "values": {"production": True}, "unknown": []}
        table = {"values": {}, "unknown": [], "imports": [entry]}
        body = "if (!env.production) {\n  a();\n}\n"
        text = "import { environment as env } from '../env/environment';\n" + body
        self.assertEqual(atlas_tsconst.analyse_file("src/app/x.ts", text, table), ({3}, []))
        for shadow in (
            "function boot(env: Env) {}",
            "const f = (env) => env;",
            "const g = env => env;",
            "const env = load();",
            "let a = 1, env = 2;",
            "const { env } = this;",
            "class A { boot({ env }: B): void {} }",
            "try { x(); } catch (env) { y(); }",
        ):
            with self.subTest(shadow=shadow):
                got = atlas_tsconst.analyse_file("src/app/x.ts", text + shadow + "\n", table)
                self.assertEqual((got[0], len(got[1])), (set(), 1))
        used = text + "const u = http(env.url, a ? env.x : 1); if (ok) { z(); }\n"
        self.assertEqual(atlas_tsconst.analyse_file("src/app/x.ts", used, table), ({3}, []))
        text = "import * as env from '../env/environment';\nif (env.environment.production) {\n  a();\n}\n"
        self.assertEqual(len(atlas_tsconst.analyse_file("src/app/x.ts", text, table)[1]), 1)  # 追わない: UNKNOWN
        for broken in ("import { environment", "import environment", "import { environment as", "import * as"):
            atlas_tsconst.analyse_file("x.ts", broken.replace("{", ""), table)  # 途中で終わっても落ちない

    def test_unsupported_expression_with_a_define(self):
        _, undecided = self.run_one("if (MODE.startsWith('a')) {\n  a();\n}\n")
        self.assertEqual(len(undecided), 1)
        self.assertEqual(self.run_one("if (user.name.startsWith('a')) {\n  a();\n}\n"), (set(), []))

    def test_runtime_and_false_is_false(self):
        lines, undecided = self.run_one("if (user.ok && FLAG) {\n  a();\n} else {\n  b();\n}\n")
        self.assertEqual((lines, undecided), ({2}, []))

    def test_nested_if_in_dead_branch_is_not_checked(self):
        lines, undecided = self.run_one("if (FLAG) {\n  if (API) {\n    a();\n  }\n}\n")
        self.assertEqual((lines, undecided), ({2, 3, 4}, []))

    def test_loose_equality_with_conversion_is_undecided(self):
        _, undecided = self.run_one("if (MODE == 0) {\n  a();\n}\n")
        self.assertIn("型の変換", undecided[0]["reason"])

    def test_untokenizable_file_is_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "bad.ts").write_text("if (FLAG) {\n  a('x);\n}\n", encoding="utf-8")
            result = atlas_tsconst.build(Path(d), self.DEFINES)
        self.assertEqual(result["unknown"]["files"], ["bad.ts"])
        self.assertEqual(result["skipped"], [])


class GateTest(Case):
    """TypeScript から作った presence.json で、#140 のゲートがそのまま効く。"""

    def test_gates(self):
        out = self.root / "views"
        for name in ("pro", "lite"):
            atlas_view.write(out / name, atlas_tsconst.build(self.src, self.table(name)), self.src, False)
        repo = self.root / "repo"
        path = repo / atlas_run.PRESENCE_FILE
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(atlas_view.presence(out, ["pro", "lite"])), encoding="utf-8")
        fact = {"id": "F-1", "refs": [{"path": "src/main.ts", "start": 4, "end": 6}], "presence": ""}
        [problem] = atlas_run.presence_problems(repo, [fact])
        self.assertIn("src/main.ts:4-6（通る構成: pro）", problem)
        self.assertEqual(atlas_run.presence_problems(repo, [{**fact, "presence": "pro"}]), [])
        [never] = atlas_run.never_built_problems(repo, [fact])
        self.assertIn("src/main.ts:21-21", never)
        cited = {**fact, "refs": [{"path": "src/main.ts", "start": 20, "end": 22}], "presence": "none"}
        self.assertEqual(atlas_run.never_built_problems(repo, [cited]), [])


if __name__ == "__main__":
    unittest.main()
