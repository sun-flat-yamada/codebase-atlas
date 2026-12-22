#!/usr/bin/env python3
"""TypeScript のビルド時定数の構成ビュー（#145。docs/designs/configuration-views.md）。Python の標準ライブラリだけ。

TypeScript には `#if` が無いが、ビルド時に値が決まる定数（Vite・webpack の `define`、Bun の `--define`、
Angular の `environment.*.ts` の差し替え）で、構成ごとに通らない枝ができる。ここでは:

1. `extract`: 構成ごとに、ビルドの設定から定数の値を取り出し、定数の表（JSON）を作る。
2. `build`: 定数の表で `if (...) { ... } else { ... }` の条件を決め、通らない枝の行を C・C++ と同じ形の
   `skipped.json` に書く（`atlas_view.py ts-build` から呼ぶ。`presence`・`G-PRESENCE`・`G-NEVER-BUILT` は
   そのまま効く）。

    python3 tools/atlas_tsconst.py extract --source <断面の写し> [--vite F] [--webpack F]
        [--bun package.json --script S] [--angular angular.json --project P [--configuration C]]
        [--define KEY=VALUE ...] > <構成名>.defines.json
    python3 tools/atlas_view.py ts-build --defines <構成名>.defines.json --source <断面の写し>
        --config <構成名> --out <dir>

決まり:
- **決めるのはリテラルの比較と真偽だけ。** 定数の値は真偽・数・文字列・null・undefined のリテラルに限る。
  式で書かれた値（`process.env.X`・関数の呼び出し）は表の `unknown` に入れ、その定数に左右される条件は決めない。
- **決められない条件は UNKNOWN（`GP-5`）。** 定数に左右されるのに決められない条件（`unknown` の定数・
  同じ名前のローカル変数・扱わない書き方）を含むファイルは、その構成では `unknown.json` の `files` に入る。
  定数に関係しない条件（実行時の値だけの条件）は、通る・通らないを言わない（どちらの枝も残す）。
- **空白にするのは波括弧の中の行だけ。** `if` の行・`} else {` の行・閉じ括弧の行は残す
  （C・C++ のディレクティブの行と同じ）。
  三項演算子・`&&` による JSX の出し分け・波括弧の無い枝は空白にしない（通らない枝が `if` と別の行にかかるときと、
  else を持つときは UNKNOWN。`if (X) f();` のように 1 行に収まる枝は、`if` の行として残すだけで UNKNOWN にしない）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from collections.abc import Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_unit  # noqa: E402

TS_EXTS = frozenset(".ts .tsx .mts .cts .js .jsx .mjs .cjs".split())
SKIP_DIRS = frozenset("node_modules .git .angular".split())  # どこにあってもソースではない
OUTPUT_DIRS = frozenset("dist build out coverage".split())  # パッケージの直下にあるときだけ、出力の置き場と見なす
PACKAGE_FILES = ("package.json", "angular.json", "tsconfig.json")
IDENT_RE = re.compile(r"[A-Za-z_$][\w$]*")
NUMBER_RE = re.compile(r"(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|(?:\d[\d_]*\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)n?")
PUNCTS = sorted(
    "=== !== **= ... <<= >>= >>> ?? ?. ?? => == != <= >= && || ++ -- += -= *= /= %= &= |= ^= ** << >> "
    "{ } ( ) [ ] ; , < > + - * / % & | ^ ! ~ ? : = . @ #".split(),
    key=len,
    reverse=True,
)
# この直後の `/` は割り算ではなく正規表現のリテラル
REGEX_AFTER_WORDS = frozenset("return typeof case do else in of new delete void throw instanceof yield await".split())
DECL_WORDS = frozenset("const let var function class enum".split())
LITERAL_WORDS = {"true": True, "false": False, "null": None}
UNDEFINED = object()  # JavaScript の undefined（None は null）


class TsError(Exception):
    pass


# ---- 字句 ----------------------------------------------------------------------------------------


JSX_EXTS = frozenset(".tsx .jsx .js .mjs .cjs".split())  # .ts では <T>x は型の変換で、JSX は書けない
# 総称の型の引数（<T,>・<T extends U>・<T = any>・<const T,>）は要素ではない。<T>( は下の is_generic で見分ける
JSX_START_RE = re.compile(r"<(?:>|(?!const\s)[A-Za-z_$][\w$.:-]*(?!\s*[,=]|\s+extends\b)(?=[\s/>]))")
GENERIC_RE = re.compile(r"<([A-Za-z_$][\w$]*)>\s*\(")
JSX_NAME_RE = re.compile(r"[A-Za-z_$][\w$.:-]*")
JSX_CLOSE_RE = re.compile(r"</\s*(?:[A-Za-z_$][\w$.:-]*)?\s*>")


def tokenize(text: str, jsx: bool = False) -> list[tuple[str, str, int]]:
    """(種類, 文字列, 行) の列。種類は id・num・str・tmpl・re・p（記号）。コメントは捨てる。

    テンプレートリテラルの `${ ... }` の中も字句にする（`${` は `{` として括弧の対応に入る）。
    閉じない文字列・コメントは TsError（決められないファイルとして UNKNOWN にする）。
    jsx: JSX の要素を読む。地の文と属性の文字列は捨て、`{ ... }` の中だけを字句にする（#179）。
    """
    out: list[tuple[str, str, int]] = []
    i, line, n = 0, 1, len(text)
    tmpl_depth: list[int] = []  # `${` を開いた時点の波括弧の深さ
    # JSX の入れ子: ("tag", 0)＝開始タグの中・("body", 0)＝要素の中身・("expr", 深さ)＝ { ... } の中（深さは開いた時点）
    elements: list[tuple[str, int]] = []
    depth = 0

    def prev_allows_regex() -> bool:
        if not out:
            return True
        kind, val, _ = out[-1]
        if kind in ("num", "str", "tmpl", "re"):
            return False
        if kind == "id":
            return val in REGEX_AFTER_WORDS
        return val not in (")", "]")

    def read_template(i: int, line: int) -> tuple[int, int, bool]:
        """i は ` の次か } の次。テンプレートの終わり（` の次）か `${` の次を返す。3 つ目は `${` で止まったか。"""
        while i < n:
            c = text[i]
            if c == "\\":
                line += text[i + 1 : i + 2] == "\n"
                i += 2
                continue
            if c == "`":
                return i + 1, line, False
            if c == "$" and text[i + 1 : i + 2] == "{":
                return i + 2, line, True
            line += c == "\n"
            i += 1
        raise TsError(f"{line} 行目: テンプレートリテラルが閉じていません")

    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        where = elements[-1][0] if elements else ""
        if where in ("tag", "body"):
            if c == "{":
                elements.append(("expr", depth))
                depth += 1
                out.append(("p", "{", line))
                i += 1
            elif where == "body":
                if m := JSX_CLOSE_RE.match(text, i):
                    line += m.group().count("\n")
                    i = m.end()
                    elements.pop()
                    out.append(("str", "</jsx>", line))
                elif c == "<":
                    fragment = text.startswith("<>", i)
                    m = JSX_NAME_RE.match(text, i + 1)
                    if not fragment and not m:
                        raise TsError(f"{line} 行目: JSX のタグが読めません")
                    elements.append(("body" if fragment else "tag", 0))
                    i = i + 2 if fragment else m.end()
                else:
                    i += 1  # 地の文（' や // も文字のまま）
            elif text.startswith("/>", i):
                elements.pop()
                out.append(("str", "</jsx>", line))
                i += 2
            elif c == ">":
                elements[-1] = ("body", 0)
                i += 1
            elif c in "'\"":
                j = text.find(c, i + 1)  # JSX の属性の文字列には \ のエスケープが無く、改行も書ける
                if j < 0:
                    raise TsError(f"{line} 行目: 文字列が閉じていません")
                line += text.count("\n", i, j)
                i = j + 1
            elif text.startswith("/*", i) and (j := text.find("*/", i + 2)) >= 0:
                line += text.count("\n", i, j)
                i = j + 2
            elif text.startswith("//", i):
                j = text.find("\n", i)
                i = n if j < 0 else j
            elif m := JSX_NAME_RE.match(text, i):
                i = m.end()
            elif c in " \t\r=":
                i += 1
            else:
                raise TsError(f"{line} 行目: JSX のタグが読めません")
            continue
        if where == "expr" and c == "}" and depth - 1 == elements[-1][1]:
            elements.pop()
            depth -= 1
            out.append(("p", "}", line))
            i += 1
            continue
        generic = GENERIC_RE.match(text, i) if jsx and c == "<" else None
        is_generic = generic and not re.search(rf"</\s*{re.escape(generic.group(1))}\s*>", text[i:])
        if jsx and c == "<" and not is_generic and prev_allows_regex() and (m := JSX_START_RE.match(text, i)):
            out.append(("str", "<jsx>", line))
            elements.append(("body" if m.group() == "<>" else "tag", 0))
            i = m.end()
            continue
        if c in " \t\r\f\v\ufeff":
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise TsError(f"{line} 行目: コメントが閉じていません")
            line += text.count("\n", i, j)
            i = j + 2
            continue
        if c in "'\"":
            j, start = i + 1, line
            while j < n and text[j] != c:
                if text[j] == "\n":
                    raise TsError(f"{start} 行目: 文字列が閉じていません")
                if text[j] == "\\":
                    line += text[j + 1 : j + 2] == "\n"
                    j += 1
                j += 1
            if j >= n:
                raise TsError(f"{start} 行目: 文字列が閉じていません")
            out.append(("str", text[i + 1 : j], start))
            i = j + 1
            continue
        if c == "`":
            start = line
            j, line, opened = read_template(i + 1, line)
            out.append(("tmpl", text[i:j], start))
            if opened:
                tmpl_depth.append(depth)
                out.append(("p", "{", line))
                depth += 1
            i = j
            continue
        if c == "}" and tmpl_depth and depth - 1 == tmpl_depth[-1]:
            tmpl_depth.pop()
            depth -= 1
            out.append(("p", "}", line))
            start = line
            j, line, opened = read_template(i + 1, line)
            out.append(("tmpl", text[i:j], start))
            if opened:
                tmpl_depth.append(depth)
                out.append(("p", "{", line))
                depth += 1
            i = j
            continue
        if c == "/" and prev_allows_regex():
            j, in_class = i + 1, False
            while j < n:
                ch = text[j]
                if ch == "\n":
                    raise TsError(f"{line} 行目: 正規表現のリテラルが閉じていません")
                if ch == "\\":
                    j += 2
                    continue
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "/" and not in_class:
                    break
                j += 1
            j += 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            out.append(("re", text[i:j], line))
            i = j
            continue
        m = IDENT_RE.match(text, i)
        if m:
            out.append(("id", m.group(), line))
            i = m.end()
            continue
        if c.isdigit() or (c == "." and text[i + 1 : i + 2].isdigit()):
            m = NUMBER_RE.match(text, i)
            if m and m.end() > i:
                out.append(("num", m.group(), line))
                i = m.end()
                continue
        for p in PUNCTS:
            if text.startswith(p, i):
                if p == "{":
                    depth += 1
                elif p == "}":
                    depth -= 1
                out.append(("p", p, line))
                i += len(p)
                break
        else:
            if ord(c) > 127:  # 識別子に使える非 ASCII の文字（日本語の識別子など）
                j = i
                while j < n and (ord(text[j]) > 127 or text[j].isalnum() or text[j] in "_$"):
                    j += 1
                out.append(("id", text[i:j], line))
                i = j
                continue
            raise TsError(f"{line} 行目: 字句にできない文字 {c!r}")
    if elements:
        raise TsError(f"{line} 行目: JSX の要素が閉じていません")
    return out


def match_brackets(tokens: list[tuple[str, str, int]]) -> dict[int, int]:
    """開き括弧の位置 → 閉じ括弧の位置。対応しなければ TsError。"""
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack: list[int] = []
    out: dict[int, int] = {}
    for k, (kind, val, line) in enumerate(tokens):
        if kind != "p":
            continue
        if val in pairs:
            stack.append(k)
        elif val in (")", "]", "}"):
            if not stack or pairs[tokens[stack[-1]][1]] != val:
                raise TsError(f"{line} 行目: 括弧が対応していません")
            out[stack.pop()] = k
    if stack:
        raise TsError(f"{tokens[stack[-1]][2]} 行目: 括弧が閉じていません")
    return out


# ---- リテラル --------------------------------------------------------------------------------------


def number_value(text: str) -> float | int:
    t = text.replace("_", "").rstrip("n")
    if t[:2].lower() in ("0x", "0b", "0o"):
        return int(t, 0)
    v = float(t)
    return int(v) if v.is_integer() and "." not in t and "e" not in t.lower() else v


def literal_of(tokens: list[tuple[str, str, int]]) -> tuple[bool, object]:
    """字句の列が 1 つのリテラルなら (True, 値)。`-1`・`JSON.stringify(リテラル)` も受ける。"""
    vals = [(k, v) for k, v, _ in tokens]
    if len(vals) == 1:
        kind, v = vals[0]
        if kind == "str":
            return True, decode_string(v)
        if kind == "tmpl" and "${" not in v:
            return True, v[1:-1]
        if kind == "num":
            return True, number_value(v)
        if kind == "id" and v in LITERAL_WORDS:
            return True, LITERAL_WORDS[v]
        if kind == "id" and v == "undefined":
            return True, UNDEFINED
    if len(vals) == 2 and vals[0] == ("p", "-") and vals[1][0] == "num":
        return True, -number_value(vals[1][1])
    if (
        len(vals) >= 6
        and vals[:4] == [("id", "JSON"), ("p", "."), ("id", "stringify"), ("p", "(")]
        and vals[-1] == ("p", ")")
    ):
        ok, v = literal_of(tokens[4:-1])
        if ok and v is not UNDEFINED:
            return True, v
    return False, None


def decode_string(body: str) -> str:
    simple = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "b": "\b", "f": "\f", "v": "\v"}
    out, i = [], 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt == "\n":
                i += 2
                continue
            if nxt == "u" and body[i + 2 : i + 3] == "{":
                j = body.index("}", i)
                out.append(chr(int(body[i + 3 : j], 16)))
                i = j + 1
                continue
            if nxt == "u":
                out.append(chr(int(body[i + 2 : i + 6], 16)))
                i += 6
                continue
            if nxt == "x":
                out.append(chr(int(body[i + 2 : i + 4], 16)))
                i += 4
                continue
            out.append(simple.get(nxt, nxt))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def code_literal(code: str) -> tuple[bool, object]:
    """置き換えの文字列（`'"production"'`・`'true'`）がリテラルのコードなら (True, 値)。"""
    try:
        return literal_of(tokenize(code))
    except TsError:
        return False, None


def to_json(v: object) -> object:
    return {"undefined": True} if v is UNDEFINED else v


def from_json(v: object) -> object:
    return UNDEFINED if v == {"undefined": True} else v


# ---- 定数の表を作る（extract） ------------------------------------------------------------------------


def object_entries(
    tokens: list[tuple[str, str, int]], pairs: dict[int, int], open_at: int, code_values: bool, prefix: str = ""
) -> list[tuple[str, bool, object, int]]:
    """`{ ... }` の項目を (キー, リテラルか, 値, 行) にする。入れ子のオブジェクトは `親.子` に平らにする。

    code_values: 値の文字列をコードとして読む（Vite・webpack の define）。偽ならそのまま文字列（environment.ts）。
    """
    out: list[tuple[str, bool, object, int]] = []
    k, end = open_at + 1, pairs[open_at]
    while k < end:
        kind, val, line = tokens[k]
        if (kind, val) == ("p", "..."):  # スプレッド: 中身を決められない
            j = k
            while j < end and tokens[j][1] != ",":
                j = pairs.get(j, j) + 1
            # スプレッドは前に書いた同じ名前のキーを上書きできるので、前のキーの値も決まらない（#202）
            out = [(key, False, None, at) for key, _, _, at in out]
            out.append((prefix + "...", False, None, line))
            k = j + 1
            continue
        if kind in ("id", "str", "num") and k + 1 < end and tokens[k + 1][1] == ":":
            key = prefix + (decode_string(val) if kind == "str" else val)
            j = k + 2
            start = j
            while j < end and tokens[j][1] != ",":
                j = pairs.get(j, j) + 1
            value = tokens[start:j]
            if value and value[0][1] == "{" and pairs.get(start) == j - 1:
                out += object_entries(tokens, pairs, start, code_values, key + ".")
            else:
                ok, v = literal_of(value)
                if ok and code_values and isinstance(v, str) and value[0][0] in ("str", "tmpl"):
                    ok, v = code_literal(v)
                out.append((key, ok, v, line))
            k = j + 1
            continue
        if kind == "id" and (k + 1 >= end or tokens[k + 1][1] == ","):  # 短縮の書き方 { FOO }
            out.append((prefix + val, False, None, line))
            k += 2
            continue
        raise TsError(f"{line} 行目: オブジェクトの項目を読めません")
    return out


def read_tokens(path: Path) -> tuple[list[tuple[str, str, int]], dict[int, int]]:
    tokens = tokenize(path.read_text(encoding="utf-8", errors="replace"))
    return tokens, match_brackets(tokens)


def find_object_after(tokens: list[tuple[str, str, int]], pattern: list[tuple[str, str]]) -> list[int]:
    """pattern の直後の `{` の位置（いくつでも）。"""
    out = []
    for k in range(len(tokens) - len(pattern)):
        if [(t[0], t[1]) for t in tokens[k : k + len(pattern)]] == pattern and tokens[k + len(pattern)][1] == "{":
            out.append(k + len(pattern))
    return out


class Table:
    def __init__(self, source: Path) -> None:
        self.source = source
        self.values: dict[str, object] = {}
        self.unknown: set[str] = set()
        self.imports: list[dict] = []
        self.evidence: list[dict] = []

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.source.resolve()).as_posix()
        except ValueError:
            return path.as_posix()

    def put(self, key: str, ok: bool, value: object, path: Path, line: int) -> None:
        if ok:
            self.values[key] = value
            self.unknown.discard(key)
        else:
            self.unknown.add(key)
            self.values.pop(key, None)
        self.evidence.append({"key": key, "path": self.rel(path), "line": line})

    def define_object(self, path: Path, pattern: list[tuple[str, str]], what: str) -> None:
        tokens, pairs = read_tokens(path)
        found = find_object_after(tokens, pattern)
        if not found:
            raise TsError(f"{path}: {what} のオブジェクトのリテラルが見つかりません（--define で直接渡す）")
        for at in found:
            for key, ok, v, line in object_entries(tokens, pairs, at, code_values=True):
                self.put(key, ok, v, path, line)

    def vite(self, path: Path) -> None:
        self.define_object(path, [("id", "define"), ("p", ":")], "define")

    def webpack(self, path: Path) -> None:
        self.define_object(path, [("id", "DefinePlugin"), ("p", "(")], "DefinePlugin")

    def define_arg(self, arg: str, path: Path | None = None, line: int = 0) -> None:
        key, sep, code = arg.partition("=")
        if not sep or not key:
            raise TsError(f"--define は KEY=VALUE の形にしてください: {arg}")
        ok, v = code_literal(code)
        self.put(key, ok, v, path or Path("--define"), line)

    def bun(self, package_json: Path, script: str) -> None:
        data = json.loads(package_json.read_text(encoding="utf-8"))
        cmd = data.get("scripts", {}).get(script)
        if not isinstance(cmd, str):
            raise TsError(f"{package_json}: scripts.{script} がありません")
        text = package_json.read_text(encoding="utf-8")
        line = next((n for n, s in enumerate(text.splitlines(), 1) if f'"{script}"' in s), 0)
        args = shlex.split(cmd)
        for k, a in enumerate(args):
            if a == "--define" and k + 1 < len(args):
                self.define_arg(args[k + 1], package_json, line)
            elif a.startswith("--define="):
                self.define_arg(a[len("--define=") :], package_json, line)

    def angular(self, angular_json: Path, project: str, configuration: str | None) -> None:
        data = json.loads(angular_json.read_text(encoding="utf-8"))
        spec = data.get("projects", {}).get(project, {})
        if not isinstance(spec, dict):  # Nx の、プロジェクトのディレクトリだけを書く形
            raise TsError(f"{angular_json}: projects.{project} がオブジェクトではありません（{spec}）")
        # architect は、新しいワークスペースでは targets と書ける
        build = (spec.get("targets") or spec.get("architect") or {}).get("build")
        if not isinstance(build, dict):
            raise TsError(f"{angular_json}: projects.{project} に architect.build（targets.build）がありません")
        root = angular_json.parent
        configurations = build.get("configurations", {})
        if configuration and configuration not in configurations:
            raise TsError(f"{angular_json}: 構成 {configuration} がありません")
        base = replacements(build.get("options", {}))
        chosen = configurations.get(configuration, {}) if configuration else {}
        # 構成の fileReplacements は options の一覧を丸ごと置き換える（Angular CLI は項目ごとに混ぜない）
        files = replacements(chosen) if "fileReplacements" in chosen else base
        # ほかの構成と options の差し替え元は、差し替えの無いこの構成ではそのまま使う（#201）
        originals = {*base, *(r for c in configurations.values() for r in replacements(c))}
        source_root = str(spec.get("sourceRoot") or Path(spec.get("root") or "") / "src")
        originals |= {f"{d}/environments/environment.ts" for d in ("src", Path(source_root).as_posix())}
        originals = {r for r in originals if (root / r).is_file()}
        for replace in sorted(x for x in {*files, *originals} if Path(x).suffix.lower() in TS_EXTS):
            actual = root / files.get(replace, replace)
            try:
                tokens, pairs = read_tokens(actual)
            except TsError:
                if replace in files:
                    raise
                continue  # この構成では差し替えないファイル。読めなければ、定数の表には何も載せない
            for k in range(len(tokens) - 4):
                if [(t[0], t[1]) for t in tokens[k : k + 2]] == [("id", "export"), ("id", "const")]:
                    name = tokens[k + 2][1]
                    j = k + 3
                    if tokens[j][1] == ":":  # 型の注釈
                        while j < len(tokens) and tokens[j][1] != "=":
                            j += 1
                    if j + 1 < len(tokens) and tokens[j][1] == "=" and tokens[j + 1][1] == "{":
                        try:
                            entries = object_entries(tokens, pairs, j + 1, code_values=False)
                        except TsError:
                            if replace in files:
                                raise
                            entries = [("...", False, None, tokens[k][2])]  # メソッドなど。値はどれも決まらない
                        last = {key: (ok, v) for key, ok, v, _ in entries}  # 同じキーは後ろが勝つ
                        values = {key: to_json(v) for key, (ok, v) in last.items() if ok}
                        unknown = sorted(key for key, (ok, _) in last.items() if not ok)
                        self.imports.append(
                            {
                                "name": name,
                                "from": strip_ext(self.rel(root / replace)),
                                "values": values,
                                "unknown": unknown,
                            }
                        )
                        self.evidence.append({"key": name, "path": self.rel(actual), "line": tokens[k][2]})

    def dump(self) -> dict:
        return {
            "values": {k: to_json(v) for k, v in sorted(self.values.items())},
            "unknown": sorted(self.unknown),
            "imports": sorted(self.imports, key=lambda x: (x["from"], x["name"])),
            "evidence": self.evidence,
        }


def replacements(conf: dict) -> dict[str, str]:
    """angular.json の 1 つの構成の fileReplacements（元のファイル → 差し替え先）。

    古い書き方の src・replaceWith も読む。
    """
    out = {}
    for r in conf.get("fileReplacements", []):
        before, after = r.get("replace", r.get("src")), r.get("with", r.get("replaceWith"))
        if before and after:
            out[Path(before).as_posix()] = after
    return out


def strip_ext(path: str) -> str:
    p = Path(path)
    return p.with_suffix("").as_posix() if p.suffix in TS_EXTS else p.as_posix()


# ---- 条件を決める ----------------------------------------------------------------------------------

# 評価の結果: ("v", 値)・("r", None) = 実行時に決まる・("u", 理由) = 定数に左右されるのに決められない
Val = tuple[str, object]


class FileScope:
    """1 つのファイルでの、定数の名前の見え方（import と、同じ名前のローカルの宣言）。"""

    def __init__(self, rel: str, tokens: list[tuple[str, str, int]], defines: dict) -> None:
        self.values = {k: from_json(v) for k, v in defines.get("values", {}).items()}
        self.unknown = set(defines.get("unknown", []))
        self.roots = {k.split(".")[0] for k in [*self.values, *self.unknown]}
        self.bound: dict[str, dict] = {}  # import の名前 → 表の imports の項目
        self.near_miss: set[str] = set()  # 同じ名前を別の場所から import している
        self.local: set[str] = set()
        self.shadowed = shadowing_names(tokens)  # import した名前や定数と同じ名前を、ファイルのどこかで宣言し直している
        imports = defines.get("imports", [])
        here = Path(rel).parent
        for k, (kind, val, _) in enumerate(tokens):
            if kind == "id" and val in DECL_WORDS and k + 1 < len(tokens) and tokens[k + 1][0] == "id":
                if not (k > 0 and tokens[k - 1][1] == "declare"):
                    self.local.add(tokens[k + 1][1])
            if (kind, val) == ("id", "import") and k + 1 < len(tokens) and tokens[k + 1][1] not in (".", "("):
                names, j = [], k + 1  # (元の名前, このファイルでの名前)
                while j < len(tokens) and tokens[j][1] != "from" and tokens[j][1] != ";":
                    t = tokens[j]
                    if t[1] == "*" and [x[1] for x in tokens[j + 1 : j + 2]] == ["as"] and j + 2 < len(tokens):
                        names.append(("*", tokens[j + 2][1]))  # import * as ns
                        j += 2
                    elif t[0] == "id" and [x[1] for x in tokens[j + 1 : j + 2]] == ["as"] and j + 2 < len(tokens):
                        names.append((t[1], tokens[j + 2][1]))
                        j += 2
                    elif t[0] == "id" and t[1] not in ("type", "import"):
                        names.append((t[1], t[1]))
                    j += 1
                if j + 1 < len(tokens) and tokens[j][1] == "from" and tokens[j + 1][0] == "str":
                    spec = tokens[j + 1][1]
                    target = strip_ext(normalize(here / spec)) if spec.startswith(".") else None
                    for origin, name in names:
                        self.local.add(name)
                        for entry in imports:
                            if origin not in (entry["name"], "*"):
                                continue
                            exact = target == entry["from"] or (target and target + "/index" == entry["from"])
                            if exact and origin != "*":
                                self.bound[name] = entry
                            elif exact or spec.rsplit("/", 1)[-1] == entry["from"].rsplit("/", 1)[-1]:
                                self.near_miss.add(name)  # import * は、どの名前を使うかまでは追わない

    def lookup(self, path: list[str]) -> Val:
        root, key = path[0], ".".join(path)
        if root in self.shadowed and (root in self.bound or root in self.roots):
            return ("u", f"{root} と同じ名前のローカルの宣言がある")
        if root in self.bound:
            entry = self.bound[root]
            rest = ".".join(path[1:])
            if not rest:
                return ("u", f"{key} をまるごと使っている")
            if rest in entry.get("values", {}):
                return ("v", from_json(entry["values"][rest]))
            if rest in entry.get("unknown", []):
                return ("u", f"{key} の値がリテラルではない")
            return ("u", f"{key} が {entry['from']} の表に無い")
        if root in self.near_miss:
            return ("u", f"{root} の import 先を表と結び付けられない（パスの別名など）")
        if key in self.values or key in self.unknown:
            if root in self.local:
                return ("u", f"{root} と同じ名前のローカルの宣言がある")
            if key in self.unknown:
                return ("u", f"{key} の値がリテラルではない")
            return ("v", self.values[key])
        for n in range(1, len(path)):
            prefix = ".".join(path[:n])
            if prefix in self.values or prefix in self.unknown:
                return ("u", f"{prefix} の中身を参照している")
        return ("r", None)  # 定数ではない名前: 実行時に決まる

    def mentions(self, tokens: list[tuple[str, str, int]]) -> bool:
        """条件の字句に、定数（またはその一部）を指す名前の並びがあるか。"""
        k = 0
        while k < len(tokens):
            if tokens[k][0] != "id":
                k += 1
                continue
            path = [tokens[k][1]]
            k += 1
            while k + 1 < len(tokens) and tokens[k][1] == "." and tokens[k + 1][0] == "id":
                path.append(tokens[k + 1][1])
                k += 2
            if path[0] in self.bound or path[0] in self.near_miss:
                return True
            prefixes = {".".join(path[:n]) for n in range(1, len(path) + 1)}
            if prefixes & (set(self.values) | self.unknown):
                return True
        return False


def shadowing_names(tokens: list[tuple[str, str, int]]) -> set[str]:
    """変数・関数・クラスの宣言と、関数の引数の名前（分割代入を含む）。範囲は見ず、ファイルのどこかにあれば数える。

    引数の一覧は、`=>`・`{`・`:`（戻り値の型）の前の ( ) とみる。確かでないものは多めに数える（UNKNOWN に倒す）。
    """
    pairs = match_brackets(tokens)
    out: set[str] = set()

    def bound_in(a: int, b: int) -> None:
        """a〜b の字句のうち、名前を付ける位置にある名前。"""
        for k in range(a, b):
            kind, val, _ = tokens[k]
            after = tokens[k + 1][1] if k + 1 < len(tokens) else ""
            if kind == "id" and after in (",", ")", ":", "=", "?", "}", "]") and tokens[k - 1][1] not in (".", "?."):
                out.add(val)

    for k, (kind, val, _) in enumerate(tokens):
        after = tokens[k + 1][1] if k + 1 < len(tokens) else ""
        if kind == "id" and after == "=>":
            out.add(val)
        if kind == "id" and val in DECL_WORDS and k + 1 < len(tokens) and (k == 0 or tokens[k - 1][1] != "declare"):
            if tokens[k + 1][0] == "id":
                out.add(after)
            if val not in ("const", "let", "var"):
                continue
            j = k + 1
            if after in ("{", "["):
                bound_in(j, pairs[j] + 1)
            while j < len(tokens):  # const a = 1, b = 2 の 2 つ目以降
                here = tokens[j]
                if here[0] == "p" and here[1] in (";", ")", "]", "}") or (here[0] == "id" and here[1] in DECL_WORDS):
                    break
                if here[1] == "," and j + 1 < len(tokens):
                    if tokens[j + 1][0] == "id":
                        out.add(tokens[j + 1][1])
                    elif tokens[j + 1][1] in ("{", "["):
                        bound_in(j + 1, pairs[j + 1] + 1)
                j = pairs.get(j, j) + 1
        if (kind, val) == ("p", "("):
            follow = tokens[pairs[k] + 1][1] if pairs[k] + 1 < len(tokens) else ""
            before = tokens[k - 1][1] if k else ""
            if follow in ("=>", ":") or (follow == "{" and before not in ("if", "while", "for", "switch", "with")):
                bound_in(k + 1, pairs[k])
    return out


def normalize(p: Path) -> str:
    parts: list[str] = []
    for part in p.as_posix().split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def truthy(v: object) -> bool:
    if v is UNDEFINED or v is None or v is False:
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v == v and v != 0
    if isinstance(v, str):
        return v != ""
    return True


def js_type(v: object) -> str:
    if v is UNDEFINED:
        return "undefined"
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    return "string"


def strict_eq(a: object, b: object) -> bool:
    return js_type(a) == js_type(b) and (a is b or (js_type(a) not in ("undefined", "null") and a == b))


def loose_eq(a: object, b: object) -> bool | None:
    ta, tb = js_type(a), js_type(b)
    if ta == tb:
        return strict_eq(a, b)
    if {ta, tb} == {"undefined", "null"}:
        return True
    if "undefined" in (ta, tb) or "null" in (ta, tb):
        return False
    return None  # 型の変換を伴う比較は決めない


class Parser:
    """条件の式を評価する（|| ?? && == != === !== < <= > >= ! と括弧・リテラル・名前の参照）。"""

    def __init__(self, tokens: list[tuple[str, str, int]], scope: FileScope) -> None:
        self.t = tokens
        self.k = 0
        self.scope = scope

    def peek(self) -> str | None:
        return self.t[self.k][1] if self.k < len(self.t) else None

    def take(self) -> tuple[str, str, int]:
        tok = self.t[self.k]
        self.k += 1
        return tok

    def parse(self) -> Val:
        v = self.or_expr()
        if self.k != len(self.t):
            raise TsError("扱わない書き方")
        return v

    def or_expr(self) -> Val:
        left = self.and_expr()
        while self.peek() in ("||", "??"):
            op = self.take()[1]
            right = self.and_expr()
            left = self.combine_or(op, left, right)
        return left

    @staticmethod
    def combine_or(op: str, a: Val, b: Val) -> Val:
        if a[0] == "v":
            decided = (a[1] is not None and a[1] is not UNDEFINED) if op == "??" else truthy(a[1])
            return a if decided else b
        if a[0] == "u" or b[0] == "u":
            return a if a[0] == "u" else b
        return ("r", None)

    def and_expr(self) -> Val:
        left = self.eq_expr()
        while self.peek() == "&&":
            self.take()
            right = self.eq_expr()
            if left[0] == "v":
                left = right if truthy(left[1]) else left
            elif left[0] == "u" or right[0] == "u":
                left = left if left[0] == "u" else right
            elif right[0] == "v" and not truthy(right[1]):
                left = right  # 実行時の値 && 偽 = 偽（左の副作用は見ない）
            else:
                left = ("r", None)
        return left

    def eq_expr(self) -> Val:
        left = self.rel_expr()
        while self.peek() in ("===", "!==", "==", "!="):
            op = self.take()[1]
            right = self.rel_expr()
            if left[0] == "v" and right[0] == "v":
                eq = strict_eq(left[1], right[1]) if op in ("===", "!==") else loose_eq(left[1], right[1])
                if eq is None:
                    left = ("u", "型の変換を伴う比較")
                else:
                    left = ("v", eq if op in ("===", "==") else not eq)
            elif left[0] == "u" or right[0] == "u":
                left = left if left[0] == "u" else right
            else:
                left = ("r", None)
        return left

    def rel_expr(self) -> Val:
        left = self.unary()
        while self.peek() in ("<", "<=", ">", ">="):
            op = self.take()[1]
            right = self.unary()
            if left[0] == "v" and right[0] == "v":
                a, b = left[1], right[1]
                if js_type(a) == js_type(b) and js_type(a) in ("number", "string"):
                    left = ("v", {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op])
                else:
                    left = ("u", "型の変換を伴う比較")
            elif left[0] == "u" or right[0] == "u":
                left = left if left[0] == "u" else right
            else:
                left = ("r", None)
        return left

    def unary(self) -> Val:
        if self.peek() == "!":
            self.take()
            v = self.unary()
            return ("v", not truthy(v[1])) if v[0] == "v" else v
        if self.peek() == "typeof":
            self.take()
            v = self.unary()
            return ("v", js_type(v[1])) if v[0] == "v" else v
        return self.primary()

    def primary(self) -> Val:
        if self.k >= len(self.t):
            raise TsError("式が途中で終わっている")
        kind, val, _ = self.t[self.k]
        if val == "(" and kind == "p":
            self.take()
            v = self.or_expr()
            if self.peek() != ")":
                raise TsError("括弧が閉じていない")
            self.take()
            return v
        if kind in ("str", "num") or (kind == "tmpl" and "${" not in val):
            self.take()
            return ("v", decode_string(val) if kind == "str" else val[1:-1] if kind == "tmpl" else number_value(val))
        if kind == "id" and val in LITERAL_WORDS:
            self.take()
            return ("v", LITERAL_WORDS[val])
        if kind == "id" and val == "undefined":
            self.take()
            return ("v", UNDEFINED)
        if kind == "p" and val == "-" and self.k + 1 < len(self.t) and self.t[self.k + 1][0] == "num":
            self.take()
            return ("v", -number_value(self.take()[1]))
        if kind == "id":
            path = [self.take()[1]]
            while self.peek() == "." and self.k + 1 < len(self.t) and self.t[self.k + 1][0] == "id":
                self.take()
                path.append(self.take()[1])
            if self.peek() in ("(", "[", "?.", "!", "as"):
                raise TsError("扱わない書き方")
            # import.meta.env.X の import はキーワードだが、名前の並びとして読む
            return self.scope.lookup(path)
        raise TsError("扱わない書き方")


def evaluate(cond: list[tuple[str, str, int]], scope: FileScope) -> Val:
    try:
        return Parser(cond, scope).parse()
    except TsError as e:
        if scope.mentions(cond):
            return ("u", str(e))
        return ("r", None)


def analyse_file(rel: str, text: str, defines: dict) -> tuple[set[int], list[dict]]:
    """1 つのファイルの通らない行と、決められなかった条件。字句にできないファイルは TsError。"""
    tokens = tokenize(text, Path(rel).suffix.lower() in JSX_EXTS)
    pairs = match_brackets(tokens)
    scope = FileScope(rel, tokens, defines)
    skipped: set[int] = set()
    dead_tokens: list[tuple[int, int]] = []  # 通らない枝の字句の範囲（中の if は調べない）
    undecided: list[dict] = []
    consumed: set[int] = set()

    def block_lines(open_at: int) -> set[int]:
        a, b = tokens[open_at][2], tokens[pairs[open_at]][2]
        return set(range(a + 1, b))

    for k, (kind, val, _) in enumerate(tokens):
        if (kind, val) != ("id", "if") or k in consumed or (k > 0 and tokens[k - 1][1] in (".", "?.")):
            continue
        if any(a <= k <= b for a, b in dead_tokens):
            continue
        at, decided_true = k, False
        while True:
            consumed.add(at)
            if at + 1 >= len(tokens) or tokens[at + 1][1] != "(":
                break
            close = pairs[at + 1]
            cond = tokens[at + 2 : close]
            body = close + 1
            braced = body < len(tokens) and tokens[body][1] == "{"
            v = ("v", False) if decided_true else evaluate(cond, scope)
            if v[0] == "u":
                undecided.append({"path": rel, "line": tokens[at][2], "reason": str(v[1])})
                break
            if v[0] == "r":
                if not braced:
                    break
                after = pairs[body] + 1
            else:
                take = truthy(v[1])
                if not braced:
                    multi = statement_end_line(tokens, body) != tokens[at][2]
                    if not take and multi or (take and has_else(tokens, body)):
                        undecided.append({"path": rel, "line": tokens[at][2], "reason": "波括弧の無い枝"})
                    break
                if not take:
                    skipped |= block_lines(body)
                    dead_tokens.append((body, pairs[body]))
                after = pairs[body] + 1
                decided_true = decided_true or take
            if after < len(tokens) and tokens[after][1] == "else":
                nxt = after + 1
                if nxt < len(tokens) and tokens[nxt][1] == "if":
                    at = nxt
                    continue
                if nxt < len(tokens) and tokens[nxt][1] == "{":
                    if decided_true:
                        skipped |= block_lines(nxt)
                        dead_tokens.append((nxt, pairs[nxt]))
                elif decided_true:
                    undecided.append({"path": rel, "line": tokens[after][2], "reason": "波括弧の無い枝"})
            break
    return skipped, undecided


def statement_end_line(tokens: list[tuple[str, str, int]], start: int) -> int:
    """波括弧の無い枝の終わりの行（; か、外側の閉じ括弧か、; を省いた文の行の終わりまで）。"""
    depth, prev = 0, None
    nested = start < len(tokens) and tokens[start][1] in ("if", "for", "while", "do", "switch", "try")
    for kind, v, line in tokens[start:]:
        if prev and not nested and depth == 0 and line > prev[2] + prev[1].count("\n"):
            goes_on = prev[0] == "p" and prev[1] not in (")", "]", "}", "++", "--")
            joins = kind == "tmpl" or v in ("in", "instanceof", "as") or (kind == "p" and v not in ("{", "}", "!", "~"))
            if not goes_on and not (joins and v not in ("++", "--")):
                return prev[2] + prev[1].count("\n")
        prev = (kind, v, line)
        if kind != "p":
            continue
        depth += (v in ("(", "[", "{")) - (v in (")", "]", "}"))
        if depth < 0 or (v == ";" and depth == 0):
            return line
    return tokens[-1][2]


def has_else(tokens: list[tuple[str, str, int]], start: int) -> bool:
    depth = 0
    for k in range(start, len(tokens)):
        v = tokens[k][1]
        if v in ("(", "[", "{"):
            depth += 1
        elif v in (")", "]", "}"):
            depth -= 1
            if depth < 0:
                return False
        elif v == ";" and depth == 0:
            return k + 1 < len(tokens) and tokens[k + 1][1] == "else"
    return False


def to_ranges(lines: set[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in sorted(lines):
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def source_files(
    root: Path, exclude: Path | None, read_dirs: Iterable[str] = ()
) -> tuple[list[str], dict[str, list[str]]]:
    """(読むファイル, 出力の置き場と見なして読まないディレクトリ → その中のファイル)。どちらも断面からの相対。

    dist・build・out・coverage は、断面のルートか、パッケージの設定（package.json など）と並んでいるときだけ出力の
    置き場と見なす。src の下で並ぶのが tsconfig.json だけなら、普通のソースなので読む（#203）。
    """
    keep = set()
    for d in read_dirs:
        path = (root / d).resolve()
        if not path.is_dir():
            raise TsError(f"--read-dir のディレクトリがありません: {d}")
        if not path.is_relative_to(root.resolve()):
            raise TsError(f"--read-dir は断面の中のディレクトリにしてください: {d}")
        keep.add(path.relative_to(root.resolve()).as_posix())
    found: list[str] = []
    excluded: dict[str, list[str]] = {}

    def is_output(here: Path, name: str) -> bool:
        rel = (here / name).relative_to(root).as_posix()
        if name not in OUTPUT_DIRS or rel in keep:
            return False
        beside = {f for f in PACKAGE_FILES if (here / f).is_file()}
        if beside == {"tsconfig.json"} and "src" in here.relative_to(root).parts:
            return False  # src/tsconfig.json と並ぶ src/build/ はソース。src/<アプリ>/package.json の隣の dist は出力
        return here == root or bool(beside)

    for top, dirs, names in os.walk(root):
        here = Path(top)
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and not (exclude and (here / d).resolve().is_relative_to(exclude))
        )
        rel = here.relative_to(root).as_posix()
        inside = next((d for d in excluded if rel.startswith(d + "/")), None)
        if any(rel == d or rel.startswith(d + "/") for d in keep):  # 読まない置き場の中でも、足した所は読む
            inside = None
        if inside is None and here != root and is_output(here.parent, here.name):
            inside = rel
            excluded[rel] = []
        into = found if inside is None else excluded[inside]
        into += [
            (here / n).relative_to(root).as_posix()
            for n in names
            if Path(n).suffix.lower() in TS_EXTS and (here / n).is_file()
        ]
    return sorted(found), {d: sorted(fs) for d, fs in sorted(excluded.items()) if fs}


def build(source: Path, defines: dict, exclude: Path | None = None, read_dirs: Iterable[str] = ()) -> dict:
    """atlas_view.build と同じ形の結果（skipped・variance・unknown・unbuilt・translation_units）。

    出力の置き場と見なして読まなかったファイルは unbuilt に入れ、置き場ごとの数を excluded に残す（#203）。
    """
    root = source.resolve()
    outside = exclude.resolve() if exclude is not None else None
    words = {k.split(".")[0] for k in [*defines.get("values", {}), *defines.get("unknown", [])]}
    words |= {e["name"] for e in defines.get("imports", [])}
    skipped, failed, conditions = [], [], []
    found, excluded = source_files(root, outside, read_dirs)
    files = [f for f in found if not f.endswith(".d.ts")]
    for rel in files:
        text = "\n".join(atlas_unit.inspect_source((root / rel).read_bytes()).lines)
        if not any(re.search(rf"(?<![\w$]){re.escape(w)}(?![\w$])", text) for w in words):
            continue  # 定数の名前が出てこないファイルは字句にしない（JSX の地の文で止まらないように）
        try:
            lines, undecided = analyse_file(rel, text, defines)
        except TsError as e:
            failed.append({"tu": rel, "exit": 1, "reason": str(e)})
            continue
        if undecided:
            conditions += undecided
            failed.append({"tu": rel, "exit": 1, "reason": "決められない条件がある"})
            continue
        skipped += [{"path": rel, "start": a, "end": b} for a, b in to_ranges(lines)]
    return {
        "skipped": skipped,
        "variance": {},
        "unknown": {"tus": failed, "files": sorted(f["tu"] for f in failed), "conditions": conditions},
        "unbuilt": sorted(f for fs in excluded.values() for f in fs),
        "excluded": {d: len(fs) for d, fs in excluded.items()},
        "built": found,  # 構成ビューに写すファイル（通らない行の無いものも。#179）
        "kind": "ts",
        "translation_units": len(files),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract", help="ビルドの設定から 1 つの構成の定数の表を作る")
    e.add_argument("--source", required=True, help="断面の写し（根拠のパスはここからの相対にする）")
    e.add_argument("--vite", action="append", default=[], help="vite.config.* の define を読む")
    e.add_argument("--webpack", action="append", default=[], help="webpack の設定の DefinePlugin を読む")
    e.add_argument("--bun", help="package.json（--script のコマンドの --define を読む）")
    e.add_argument("--script")
    e.add_argument("--angular", help="angular.json（fileReplacements と environment.ts を読む）")
    e.add_argument("--project")
    e.add_argument("--configuration")
    e.add_argument("--define", action="append", default=[], help="KEY=VALUE（VALUE はコード。文字列は '\"x\"'）")
    args = ap.parse_args(argv)
    try:
        source = Path(args.source)
        table = Table(source)
        for f in args.vite:
            table.vite(Path(f))
        for f in args.webpack:
            table.webpack(Path(f))
        if args.bun:
            if not args.script:
                raise TsError("--bun には --script が要ります")
            table.bun(Path(args.bun), args.script)
        if args.angular:
            if not args.project:
                raise TsError("--angular には --project が要ります")
            table.angular(Path(args.angular), args.project, args.configuration)
        for d in args.define:
            table.define_arg(d)
        json.dump(table.dump(), sys.stdout, ensure_ascii=False, indent=1, sort_keys=True)
        print()
    except (TsError, OSError, json.JSONDecodeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    atlas_unit.utf8_stdio()
    sys.exit(main())
