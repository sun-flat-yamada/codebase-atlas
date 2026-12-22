"""文字コードと改行の決まり（#205）の検査。

OS の文字コード（日本語の Windows の cp932 など）に頼ると、機械によって読めたり読めなかったり、中身が変わったりする。
- 構文木で: 子プロセスの文字の出力・ファイルの読み書きに文字コードを、書き出しに改行（LF）を必ず書いている。
- 動かして: 標準出力の文字コードが UTF-8 でない環境でも、各スクリプトが UTF-8 で出す
  （文書の手順が、標準出力をファイルへリダイレクトするため）。
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted(p for d in ("tools", "scripts", "bench") for p in (ROOT / d).rglob("*.py"))


def calls_without_encoding(tree: ast.AST) -> list[tuple[int, str]]:
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        owner = getattr(getattr(node.func, "value", None), "id", "")
        keys = {k.arg: k.value for k in node.keywords}
        if name in ("run", "Popen", "check_output", "check_call") and owner == "subprocess":
            if ("text" in keys or "universal_newlines" in keys) and "encoding" not in keys:
                out.append((node.lineno, f"subprocess.{name}: encoding が無い"))
        elif name == "read_text" and not node.args and "encoding" not in keys:
            out.append((node.lineno, "read_text: encoding が無い"))
        elif name == "write_text":
            if len(node.args) < 2 and "encoding" not in keys:
                out.append((node.lineno, "write_text: encoding が無い"))
            if "newline" not in keys:
                out.append((node.lineno, "write_text: newline が無い"))
        elif name in ("open", "fdopen") and owner in ("", "os", "io") or name == "open":
            at = (
                1 if isinstance(node.func, ast.Name) or owner in ("os", "io") else 0
            )  # open(path, mode) と path.open(mode)
            mode = keys.get("mode") or (node.args[at] if len(node.args) > at else None)
            text = mode.value if isinstance(mode, ast.Constant) and isinstance(mode.value, str) else "r"
            if "b" in text:
                continue
            if "encoding" not in keys:
                out.append((node.lineno, "open: encoding が無い"))
            if set(text) & set("wax+") and "newline" not in keys:
                out.append((node.lineno, "open: newline が無い"))
    return out


def reads_stdin_as_text(source: str) -> bool:
    """標準入力を OS の文字コードで読むか（バイト列で読むか、入口で utf8_stdio() を呼べばよい）。"""
    return bool(re.search(r"sys\.stdin\b(?!\.buffer)", source)) and "utf8_stdio()" not in source


class ExplicitEncodingTest(unittest.TestCase):
    def test_the_check_itself(self):
        bad = 'import subprocess\nsubprocess.run(["x"], text=True)\np.write_text("a", encoding="utf-8")\n'
        bad += 'p.open("a")\np.read_text()\n'
        good = 'p.open("rb")\np.open("a", encoding="utf-8", newline="")\nopen(p, "wb")\np.read_text("utf-8")\n'
        self.assertEqual([n for n, _ in calls_without_encoding(ast.parse(bad))], [2, 3, 4, 4, 5])
        self.assertEqual(calls_without_encoding(ast.parse(good)), [])

    def test_encoding_and_newline_are_written(self):
        for path in FILES:
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertEqual(calls_without_encoding(ast.parse(path.read_text(encoding="utf-8"))), [])


class StdinTest(unittest.TestCase):
    def test_standard_input_is_utf8_whatever_the_console_uses(self):
        self.assertTrue(reads_stdin_as_text("json.load(sys.stdin)"))
        self.assertFalse(reads_stdin_as_text("sys.stdin.buffer.read()"))
        for path in FILES:
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertFalse(reads_stdin_as_text(path.read_text(encoding="utf-8")))
        code = "import sys, atlas_unit; atlas_unit.utf8_stdio(); print(ascii(sys.stdin.read()))"
        env = {**os.environ, "PYTHONIOENCODING": "cp932", "PYTHONUTF8": "0"}
        out = subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT / "tools", env=env, input="接続？".encode(), capture_output=True
        )
        self.assertEqual(out.stdout.decode().strip(), ascii("接続？"), out.stderr)


class StdoutTest(unittest.TestCase):
    def test_help_is_utf8_whatever_the_console_uses(self):
        scripts = [p for p in FILES if p.parent.name == "tools" and "argparse" in p.read_text("utf-8")]
        scripts = [p for p in scripts if '__name__ == "__main__"' in p.read_text("utf-8")]
        self.assertGreater(len(scripts), 5)
        env = {**os.environ, "PYTHONIOENCODING": "cp932", "PYTHONUTF8": "0"}

        def show(path: Path) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, str(path), "--help"], capture_output=True, env=env, timeout=60)

        with ThreadPoolExecutor() as pool:
            for path, proc in zip(scripts, pool.map(show, scripts), strict=True):
                with self.subTest(script=path.name):
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertRegex(proc.stdout.decode("utf-8"), "[ぁ-ん]")


if __name__ == "__main__":
    unittest.main()
