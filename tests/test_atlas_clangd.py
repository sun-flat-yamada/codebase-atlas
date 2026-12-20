"""clangd の静的索引（tools/atlas_clangd.py。#36）の単体テスト。

YAML の索引の読み方は、いつも走る。clangd-indexer と clangd が PATH にある（または ATLAS_CLANGD_INDEXER・
ATLAS_CLANGD で指定した）ときは、合成の題材で索引を作り、--index-file で読ませて引けることも確かめる
（解析用コンテナの CI の「Analysis container」ジョブで走る）。
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import atlas_clangd  # noqa: E402

YAML = """--- !Symbol
ID:              2EF5F49D6D91B48C
Name:            helper
Scope:           ''
SymInfo:
  Kind:            Function
  Lang:            C
CanonicalDeclaration:
  FileURI:         'file:///src/a.c'
  Start:
    Line:            1
    Column:          11
  End:
    Line:            1
    Column:          17
Definition:
  FileURI:         'file:///src/a.c'
  Start:
    Line:            1
    Column:          11
  End:
    Line:            1
    Column:          17
References:      1
Signature:       '(int a, int b)'
...
--- !Symbol
ID:              BC5A527D6B09FECA
Name:            helper
Scope:           'ns::'
SymInfo:
  Kind:            Function
  Lang:            Cpp
CanonicalDeclaration:
  FileURI:         'file:///src/sub%20dir/b.cpp'
  Start:
    Line:            4
    Column:          11
  End:
    Line:            4
    Column:          17
...
--- !Refs
ID:              2EF5F49D6D91B48C
References:
  - Ref:
      Kind:            12
...
"""


def which(env: str, name: str) -> bool:
    cmd = os.environ.get(env, name)
    return shutil.which(shlex.split(cmd)[0]) is not None


class YamlIndexTest(unittest.TestCase):
    def test_symbols_keep_static_functions_apart_and_use_one_based_lines(self):
        syms = atlas_clangd.symbols(YAML, Path("/src"))
        self.assertEqual([s["id"] for s in syms], ["2EF5F49D6D91B48C", "BC5A527D6B09FECA"])
        a, b = syms
        self.assertEqual((a["name"], a["kind"], a["refs"]), ("helper", "Function", 1))
        self.assertEqual(a["def"], {"path": "a.c", "line": 2, "column": 12, "end_line": 2})
        self.assertIsNone(b["def"])
        self.assertEqual(b["decl"]["path"], "sub dir/b.cpp")  # URI の %20 を戻す
        self.assertEqual(b["scope"], "ns::")
        self.assertEqual(syms, atlas_clangd.symbols(YAML, Path("/src")))  # 決定的

    def test_quoted_scalars(self):
        docs = atlas_clangd.yaml_documents("--- !Symbol\nName: 'it''s'\nType: \"a\\tb\"\n")
        self.assertEqual(docs, [("!Symbol", {"Name": "it's", "Type": "a\tb"})])

    def test_load_symbols_reads_json_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "symbols.jsonl"
            path.write_text("".join(json.dumps(s) + "\n" for s in atlas_clangd.symbols(YAML)), encoding="utf-8")
            table = atlas_clangd.load_symbols(path)
        self.assertEqual(sorted(table), ["2EF5F49D6D91B48C", "BC5A527D6B09FECA"])

    def test_missing_indexer_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "compile_commands.json").write_text("[]", encoding="utf-8")
            os.environ[atlas_clangd.INDEXER_ENV] = "/nonexistent/clangd-indexer"
            try:
                with self.assertRaises(atlas_clangd.ClangdError):
                    atlas_clangd.build_index(Path(tmp), Path(tmp) / "idx")
            finally:
                del os.environ[atlas_clangd.INDEXER_ENV]


@unittest.skipUnless(
    which(atlas_clangd.INDEXER_ENV, "clangd-indexer") and which(atlas_clangd.CLANGD_ENV, "clangd"),
    "clangd-indexer と clangd が無い（解析用コンテナで走る）",
)
class RealIndexTest(unittest.TestCase):
    """合成の題材: 同じ名前の static 関数が 2 つ、オーバーロードが 2 つ。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        files = {
            "a.h": "int add(int a, int b);\ndouble add(double a, double b);\n",
            "a.cc": '#include "a.h"\nstatic int helper() { return 1; }\n'
            "int add(int a, int b) { return a + b + helper(); }\n",
            "b.cc": '#include "a.h"\nstatic int helper() { return 2; }\n'
            "double add(double a, double b) { return a + b; }\nint main() { return add(1, 2) + helper(); }\n",
        }
        for rel, text in files.items():
            (self.root / rel).write_text(text, encoding="utf-8")
        cdb = [
            {"directory": str(self.root), "file": str(self.root / f), "arguments": ["clang++", "-c", f]}
            for f in ("a.cc", "b.cc")
        ]
        (self.root / "compile_commands.json").write_text(json.dumps(cdb), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_build_read_and_query_without_a_server(self):
        yaml_index = self.root / "out" / "index.yaml"
        atlas_clangd.build_index(self.root, yaml_index, "yaml")
        syms = atlas_clangd.symbols(yaml_index.read_text(encoding="utf-8"), self.root)
        helpers = [s for s in syms if s["name"] == "helper"]
        adds = [s for s in syms if s["name"] == "add"]
        self.assertEqual(sorted(s["def"]["path"] for s in helpers), ["a.cc", "b.cc"])
        self.assertEqual(len({s["id"] for s in helpers}), 2)  # static は別の記号
        self.assertEqual(len({s["id"] for s in adds}), 2)  # オーバーロードも別の記号
        self.assertEqual({s["def"]["line"] for s in helpers}, {2})

        index = self.root / "out" / "index.dex"
        atlas_clangd.build_index(self.root, index)
        hits = atlas_clangd.query(index, self.root, ["add", "main"], self.root)
        self.assertEqual(
            sorted((h["name"], h["path"], h["line"]) for h in hits),
            [("add", "a.cc", 3), ("add", "b.cc", 3), ("main", "b.cc", 4)],
        )


if __name__ == "__main__":
    unittest.main()
