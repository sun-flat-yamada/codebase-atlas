"""tools/ と scripts/ の Python が標準ライブラリだけを使うことを確かめる（CLAUDE.md の依存ゼロの原則。#49）。

import 文を構文木で読み、標準ライブラリにも、同じ tools/・scripts/ のスクリプトにも無い
モジュールを見つけたら失敗にする。
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("tools", "scripts")


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


class StdlibOnlyTest(unittest.TestCase):
    def test_tools_and_scripts_use_only_the_standard_library(self) -> None:
        local = {p.stem for folder in FOLDERS for p in (ROOT / folder).glob("*.py")}
        allowed = set(sys.stdlib_module_names) | local | {"__future__"}
        files = sorted(p for folder in FOLDERS for p in (ROOT / folder).glob("*.py"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertEqual(sorted(imported_modules(path) - allowed), [])


if __name__ == "__main__":
    unittest.main()
