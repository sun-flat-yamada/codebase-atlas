"""tools/atlas_usage.py と atlas_run.py usage（使われている所の一覧。#251）の単体テスト。

合成のグラフと断面で、呼び出し・継承・保持の行が出ること、注釈・include・前方宣言・同名の別定義で誤った行を出さないこと、
並べきれないときに継承が残ること、断面と合わない一覧を完了のゲートが止めることを確かめる。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_graph  # noqa: E402
import atlas_run  # noqa: E402
import atlas_usage as au  # noqa: E402
from test_atlas_run import RunnerCase, run, sh  # noqa: E402

FILES = {
    "db/helper.h": ["class Helper {", "  void MergeAll();", "  void Next();", "  void Unused();", "};"],
    "db/helper.cc": ["void Helper::MergeAll() {}", "void Helper::Next() {}"],
    "db/caller.cc": [
        "// Helper を使う",
        '#include "helper.h"',
        "class Helper;",
        "void Run() {",
        "  Helper* h = new Helper();",
        "  h->MergeAll();",
        "  h->Next();",
        "}",
    ],
    "db/sub.h": ["class Sub : public Helper {", "};"],
    "db/iter.h": ["class Iter {", "  void Next();", "};"],
    "db/helper_test.cc": ["Helper h;"],
}


def node(i: str, label: str, path: str, line: int, **more: str) -> dict:
    return {"id": i, "label": label, "file_type": "code", "source_file": path, "source_location": f"L{line}", **more}


def edge(a: str, b: str, path: str, line: int, conf: str = "EXTRACTED", rel: str = "calls") -> dict:
    return {
        "source": a,
        "target": b,
        "relation": rel,
        "confidence": conf,
        "source_file": path,
        "source_location": f"L{line}",
    }


NODES = [
    node("f", "helper.h", "db/helper.h", 1),
    node("c", "Helper", "db/helper.h", 1, _cpp_class_kind="definition"),
    node("fwd", "Helper", "db/caller.cc", 3, _cpp_class_kind="forward"),
    node("m", ".MergeAll()", "db/helper.h", 2),
    node("n", "Helper::Next()", "db/helper.h", 3),
    node("u", ".Unused()", "db/helper.h", 4),
    node("n2", ".Next()", "db/iter.h", 2),
    node("run", "Run()", "db/caller.cc", 4),
]
LINKS = [
    edge("run", "n", "db/caller.cc", 7),
    edge("run", "n", "db/caller.cc", 5),  # その行に名前が無い（古いグラフ）
    edge("run", "n", "db/sub.h", 1, "INFERRED"),
]


def graph(nodes: list[dict] = NODES) -> atlas_graph.Graph:
    return atlas_graph.Graph(nodes={n["id"]: n for n in nodes}, edges=LINKS, meta={})


def rows() -> dict[str, dict]:
    table = au.collect(graph(), ["db/helper.h", "db/helper.cc"], FILES, FILES.get)
    assert list(table) == ["db/helper"]
    return {r["name"]: r for r in table["db/helper"]}


class CollectTest(unittest.TestCase):
    def test_a_name_with_one_definition_is_found_by_its_word(self):
        got = rows()
        self.assertEqual(set(got), {"Helper", "MergeAll", "Next", "Unused"})  # ファイルの名前は入れない
        self.assertEqual({p: [n for n, _ in r] for p, r in got["Helper"]["users"].items()},
                         {"db/caller.cc": [5], "db/sub.h": [1], "db/helper_test.cc": [1]})  # fmt: skip
        self.assertEqual(got["MergeAll"]["users"], {"db/caller.cc": [(6, "h->MergeAll();")]})
        self.assertEqual(got["Unused"]["users"], {})

    def test_an_ambiguous_name_uses_only_certain_edges_that_the_line_confirms(self):
        got = rows()["Next"]
        self.assertFalse(got["sure"])
        self.assertEqual(got["users"], {"db/caller.cc": [(7, "h->Next();")]})

    def test_the_page_counts_tests_apart_and_keeps_silent_names(self):
        table = au.collect(graph(), ["db/helper.h"], FILES, FILES.get)
        page = au.render_page("db/helper", ["db/helper.h"], table["db/helper"], "abc")
        self.assertIn("- `Helper`（db/helper.h:1）: 2 ファイル・ほかにテスト 1 ファイル", page)
        self.assertIn("  - db/sub.h:1 ", page)
        self.assertNotIn("helper_test", page)
        self.assertIn("同じ名前の定義がほかにもある", page)
        self.assertIn("## ほかのファイルに出てこない名前\n\n`Unused`", page)
        self.assertEqual(atlas_run.front_matter(page)[0]["source-commit"], "abc")

    def test_inheritance_survives_the_file_limit(self):
        users = {f"a/{n:03}.cc": [(1, "void f(Helper* h);")] for n in range(au.FILES_MAX + 5)}
        users["z/last.h"] = [(9, "class Last : public Helper {")]
        got = au.usage_lines({"name": "Helper", "defined": ("h.h", 1), "sure": True, "users": users})
        self.assertTrue(any("z/last.h:9" in x for x in got))
        self.assertIn("ほか 6 ファイル", got[-1])

    def collect_one(self, path: str, text: str, name: str = "Helper") -> list[tuple[int, str]]:
        files = {**FILES, path: text.split("\n")}
        table = au.collect(graph(), ["db/helper.h"], files, files.get)
        return next(r for r in table["db/helper"] if r["name"] == name)["users"].get(path, [])

    def test_comments_and_strings_are_not_uses(self):
        text = 'f("Helper"); // Helper\n/* Helper\nHelper */ Helper h;\nchar c = \'"\'; Helper k;'
        self.assertEqual([n for n, _ in self.collect_one("x.cc", text)], [3, 4])
        self.assertEqual([n for n, _ in self.collect_one("x.py", "# Helper\nHelper()")], [2])

    def test_a_definition_in_a_test_does_not_make_a_name_ambiguous(self):
        extra = node("t", ".MergeAll()", "db/helper_test.cc", 1)
        table = au.collect(graph([*NODES, extra]), ["db/helper.h"], FILES, FILES.get)
        [row] = [r for r in table["db/helper"] if r["name"] == "MergeAll"]
        self.assertTrue(row["sure"])
        self.assertIn("db/caller.cc", row["users"])

    def test_a_long_line_is_cut_around_the_name(self):
        [(_, text)] = self.collect_one("min.cc", "a;" * 300000 + "Helper h;" + "b;" * 300000)
        self.assertIn("Helper h;", text)
        self.assertLess(len(text), au.LINE_CHARS + 3)

    def test_quoted_code_and_file_names_do_not_break_the_page(self):
        row = {"name": "x_yz", "defined": ("a.c", 1), "sure": True, "users": {"b.c": [(1, "x_yz(); a[[F-net-0]]")]}}
        page = au.render_page('a/x,"y', ['a/x,"y.c'], [row], "abc")
        self.assertEqual(atlas_run.REF_RE.findall(page), [])
        meta = atlas_run.front_matter(page)[0]
        self.assertEqual(meta["source-paths"], ['a/x,"y.c:1'])
        self.assertEqual(meta["title"], '使われている所: a/x,"y')
        self.assertNotEqual(au.page_path("a/we ird"), au.page_path("a/we_ird"))

    def test_labels_and_test_paths(self):
        self.assertEqual([au.bare(x) for x in (".Next()", "A::B::Run()", "Foo", "a b", "operator==()")],
                         ["Next", "Run", "Foo", "", ""])  # fmt: skip
        for p in ("a/tests/x.py", "db/x_test.cc", "src/FooTest.java", "a/x.spec.ts"):
            self.assertTrue(au.TEST_RE.search(p), p)
        for p in ("a/latest/x.py", "db/contest.cc", "src/attestation.cc"):
            self.assertFalse(au.TEST_RE.search(p), p)


class CommandTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        for rel, lines in FILES.items():
            (self.source / rel).parent.mkdir(exist_ok=True)
            (self.source / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "files")
        self.init()
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": {"release": {}}}))
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.graph = self.tmp / "graph.json"
        self.graph.write_text(json.dumps({"nodes": NODES, "links": LINKS}), encoding="utf-8")

    def cite(self) -> None:
        ref = {"path": "db/helper.h", "start": 1, "end": 2}
        fact = {"id": "F-db-0000000001", "unit": "mod/db/helper.h", "kind": "flow", "claim": "x", "refs": [ref]}
        self.commit("facts/ledger.jsonl", json.dumps(fact) + "\n")

    def test_pages_are_committed_listed_and_checked_against_the_snapshot(self):
        self.assertNotEqual(self.r("usage", "--graph", str(self.graph))[0], 0)  # まだ事実が無い
        self.cite()
        rc, out, err = self.r("usage", "--graph", str(self.graph))
        self.assertEqual(rc, 0, err)
        self.assertIn("名前 4", out)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        page = self.repo / au.page_path("db/helper")
        self.assertIn("db/caller.cc:6", page.read_text("utf-8"))
        self.assertIn("usage/<", (self.repo / "ai-knowledge/AGENTS.md").read_text("utf-8"))
        index = json.loads((self.repo / "ai-knowledge/index.json").read_text("utf-8"))
        self.assertEqual([x["source_files"] for x in index if x.get("type") == "usage"], [["db/helper.h"]])
        snap = atlas_run.source_snapshot(self.source)
        self.assertEqual(atlas_run.usage_problems(self.repo, snap), [])
        [problem] = atlas_run.usage_problems(self.repo, "0" * 40)
        self.assertIn("G-USAGE", problem)
        extra = {"id": "F-db-0000000002", "kind": "flow", "claim": "x", "refs": [{"path": "db/iter.h"}]}
        ledger = self.repo / "facts/ledger.jsonl"
        before = ledger.read_text("utf-8")
        ledger.write_text(before + json.dumps(extra) + "\n", encoding="utf-8")
        self.assertIn("過不足 1 件", atlas_run.usage_problems(self.repo, snap)[0])  # 後から調べたファイル
        ledger.write_text(before, encoding="utf-8")
        self.assertEqual(self.r("usage", "--graph", str(self.graph))[0], 0)  # 何度でも同じ
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")

    def test_a_secret_in_a_quoted_line_is_hidden_and_does_not_stop_the_list(self):
        self.cite()
        key = "AKIA" + "Q3EGR7PNZ5XK2WTY"
        found = [{"line": 0, "rule": "aws", "secret": key}]

        def scan(_cfg: dict, text: str) -> list[dict]:
            at = [n for n, x in enumerate(text.split("\n"), 1) if key in x]
            return [{**found[0], "line": n} for n in at]

        lines = {"src/main.c": [], **FILES, "db/caller.cc": ["Helper h(" + key + ");"]}
        read = lambda _src, rel: lines[rel]  # noqa: E731
        with (
            mock.patch.object(atlas_run, "scan_text", scan),
            mock.patch.object(atlas_run.atlas_unit, "read_lines", read),
        ):
            rc, _, err = self.r("usage", "--graph", str(self.graph))
        self.assertEqual(rc, 0, err)
        self.assertIn("伏せました", err)
        page = (self.repo / au.page_path("db/helper")).read_text("utf-8")
        self.assertNotIn(key, page)
        self.assertIn("[REDACTED:aws]", page)

    def test_a_graph_of_something_else_is_refused(self):
        self.cite()
        self.graph.write_text(json.dumps({"nodes": [], "links": []}), encoding="utf-8")
        rc, _, err = run("usage", "--repo", str(self.repo), "--graph", str(self.graph))
        self.assertNotEqual(rc, 0)
        self.assertIn("コードグラフにありません", err)


if __name__ == "__main__":
    unittest.main()
