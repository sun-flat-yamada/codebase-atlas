#!/usr/bin/env python3
"""atlas_gaps.py — どの事実も根拠にしていないコードを決定的に数え、そこだけを調べる単位を作る部品（#227・#238）。

調査ランナーの ``atlas_run.py units gaps``・``plan gaps``・``plan mechanism`` が使う。LLM は使わない。

- ファイルが単位に入ったこと（G-COVER）は、中の関数を述べたことを意味しない。台帳の根拠の行と、ビルドで通る
  コードの行（空行・注釈・括弧だけの行・ディレクティブを除く）を突き合わせ、続けて述べていない範囲を出す。
- 足す単位は前の単位を作り直さないので、前にあった事実は消えない。
- 注釈だけを根拠にした主張を見分ける行の判定（#230）も、ここの comment_lines を使う。

Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Iterable

import atlas_unit
import atlas_units

GAP_MADE_BY = "plan gaps"
MECHANISM_MADE_BY = "plan mechanism"
MIN_LINES = 30  # コードの行がこれ以上続けて根拠に出てこない所を数える
GAPS_FILE = "facts/gaps.json"
GAP_PROMPT = "01-plan/prompts/gap.md"
MECHANISM_PROMPT = "01-plan/prompts/mechanism.md"
WIDEN = 40  # 範囲の両端を、宣言の境目まで広げる上限の行数

DEFAULT_GAP_PROMPT = """# 手順（gap）

渡した根拠は、前の調査でどの事実も根拠にしていない範囲である。同じファイルの前の調査の要約は「下位の単位の要約」にある。

1. 範囲の中の関数・型ごとに、最低 1 件の主張を書く。優先: 何をするか、分岐の条件と結果、失敗したときの扱い、
   状態の変化、具体的な定数と計算の式、ほかの関数・スレッドとの順序。
2. 下位の単位の要約に書いてあることは繰り返さない。
3. `title` は扱う関数や型が分かる短い名前、`summary` は範囲が担うことを 1〜2 文で書く。
4. 定型の代入や単純な受け渡しだけの範囲は、まとめて 1 件にする。
5. 出力は出力スキーマの JSON だけ。
"""

DEFAULT_MECHANISM_PROMPT = """# 手順（mechanism）

渡した根拠は、1 つの仕組みに関わる複数のファイルの抜粋である。本文の「この単位の問い」に答える。

1. `summary` に、問いへの答えを 2〜4 文で書く。抜粋から答えられない部分は、答えられないと書く。
2. `claims` に、仕組みの段階を順に書く: 何が始まりで、どの関数がどの関数・表・メッセージへつなぎ、誰が終わらせるか。
   つながりを述べる主張は、呼ぶ側と受ける側の両方の行を `source_refs` に入れる。
3. 失敗したとき・順序が入れ替わったときの扱いが抜粋にあれば書く。
4. 1 つのファイルの中だけで閉じる細部は書かない（ファイルごとの単位が受け持つ）。
5. `relations` に、関わるファイルのつながり（target はパス）を書く。出力は出力スキーマの JSON だけ。
"""

# 注釈だけの行を判定する言語の拡張子。C/C++ の書き方（文字列・生の文字列）だけを読むので、同じ // と /* */ でも、
# 複数行の文字列や正規表現の書き方が違う言語（TypeScript・Go・Java など）は入れない（コードを注釈と取り違えるため）
C_LIKE = frozenset(".c .cc .cpp .cxx .h .hh .hpp .hxx .inc .ipp .inl .tcc .m .mm .mojom .proto".split())
RAW_STRING_RE = re.compile(r'(?:u8|[uUL])?R"([^()\\\s]{0,16})\(')
TRIVIAL_RE = re.compile(r"[\s{}()\[\];,]*$")
SAID_COMMENT_RE = re.compile(r"コメント|注釈|ドキュメント|と説明|と書かれ|と記され|\bcomments?\b|\bdocumented\b", re.I)


def c_like(path: str) -> bool:
    return posixpath.splitext(path)[1].lower() in C_LIKE


def comment_lines(lines: list[str]) -> set[int]:
    """注釈だけの行（1 始まり。/* */ の中の空行も含む）。文字列の中の // や /* は注釈と取り違えない。"""
    out: set[int] = set()
    block = False  # /* */ の中
    raw = ""  # C++ の生の文字列の中（終わりの印）
    for n, line in enumerate(lines, 1):
        i, code, comment = 0, bool(raw), block
        while i < len(line):
            if raw:
                end = line.find(raw, i)
                if end < 0:
                    break
                i, raw = end + len(raw), ""
            elif block:
                end = line.find("*/", i)
                if end < 0:
                    break
                i, block = end + 2, False
            elif line.startswith("//", i):
                comment = True
                break
            elif line.startswith("/*", i):
                block = comment = True
                i += 2
            elif m := RAW_STRING_RE.match(line, i):
                code, raw, i = True, f'){m.group(1)}"', m.end()
            elif line[i] == '"' or (line[i] == "'" and not (i and line[i - 1].isalnum())):
                quote, code, i = line[i], True, i + 1
                while i < len(line) and line[i] != quote:
                    i += 2 if line[i] == "\\" else 1
                i += 1
            else:
                code = code or not line[i].isspace()
                i += 1
        if comment and not code:
            out.add(n)
    return out


def code_lines(path: str, lines: list[str]) -> list[int]:
    """中身のあるコードの行。構成ビューの通らない行は空行になっているので、数えない。"""
    skip = comment_lines(lines) if c_like(path) else set()
    out, cont = [], False
    for n, line in enumerate(lines, 1):
        directive = cont or (c_like(path) and line.lstrip().startswith("#"))
        cont = directive and line.rstrip().endswith("\\")
        if n not in skip and not directive and not TRIVIAL_RE.match(line):
            out.append(n)
    return out


def uncited_runs(code: Iterable[int], cited: set[int], minimum: int) -> list[tuple[int, int, int]]:
    """根拠に出てこないコードの行が minimum 行以上続く範囲（始まり, 終わり, 行数）。間の空行や注釈では切らない。"""
    out, run = [], []
    for n in [*code, None]:
        if n is not None and n not in cited:
            run.append(n)
            continue
        if run and len(run) >= minimum:
            out.append((run[0], run[-1], len(run)))
        run = []
    return out


def starts_declaration(lines: list[str], n: int) -> bool:
    """n 行目（1 始まり）が、字下げの無い宣言の始まりか。"""
    before = lines[n - 2].strip() if n > 1 else ""
    return not atlas_unit.NOT_A_START_RE.match(lines[n - 1]) and before in ("", "}", "};", "end")


def widen(lines: list[str], start: int, end: int, limit: int = WIDEN) -> tuple[int, int]:
    """範囲を宣言の境目まで広げる（関数の頭だけが根拠に出ていて、中身が抜けていることが多い）。見つからなければそのまま。"""
    for n in range(start, max(0, start - limit - 1), -1):
        if starts_declaration(lines, n):
            start = n
            break
    for n in range(end, min(len(lines), end + limit) + 1):
        if n == len(lines) or starts_declaration(lines, n + 1):
            end = n
            break
    while end > start and not lines[end - 1].strip():
        end -= 1
    return start, end


def merged(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def tokens(lines: list[str], start: int, end: int) -> int:
    return sum(atlas_unit.approx_tokens(f"{n:>6}| {lines[n - 1]}\n") for n in range(start, end + 1))


def pack(lines: list[str], ranges: list[tuple[int, int]], room: int) -> list[list[tuple[int, int]]]:
    """1 つのファイルの範囲を、本文の上限に収まる組に分ける（1 つで超える範囲は、宣言の境目で分ける）。"""
    pieces: list[tuple[int, int]] = []
    for a, b in ranges:
        pieces += [(a + s - 1, a + e - 1) for s, e in atlas_units.split_lines(lines[a - 1 : b], room)]
    out: list[list[tuple[int, int]]] = []
    used = 0
    for a, b in pieces:
        size = tokens(lines, a, b) + 32  # 見出しの分
        if not out or used + size > room:
            out.append([])
            used = 0
        out[-1].append((a, b))
        used += size
    return out


def range_digest(lines: list[str], start: int, end: int) -> str:
    return atlas_unit.sha256_text("\n".join(lines[start - 1 : end]))


def source_range(path: str, lines: list[str], start: int, end: int) -> dict:
    """単位の sources の 1 つ。断面が進んで行がずれたときに探し直せるように、中身のハッシュを残す。"""
    return {"path": path, "start": start, "end": end, "text_sha256": range_digest(lines, start, end)}


def relocate(spec: dict, read: Callable[[str], list[str] | None]) -> tuple[dict, list[str]]:
    """中身が同じまま動いた範囲の行番号を直す。返すのは（定義, 中身が変わって探せなかった範囲）。"""
    sources, lost = [], []
    for src in spec["sources"]:
        want, a, b = src.get("text_sha256"), int(src["start"]), int(src["end"])
        lines = read(src["path"])
        if want and lines is None:
            lost.append(f"{src['path']}:{a}-{b}")
        elif want and range_digest(lines, a, b) != want:
            size = b - a
            hits = [n for n in range(1, len(lines) - size + 1) if range_digest(lines, n, n + size) == want]
            if hits:
                near = min(hits, key=lambda n: abs(n - a))
                src = {**src, "start": near, "end": near + size}
            else:
                lost.append(f"{src['path']}:{a}-{b}")
        sources.append(src)
    return {**spec, "sources": sources}, lost


def mark_comment_claims(output: dict, read: Callable[[str], list[str]]) -> tuple[dict, int]:
    """根拠の行がすべて注釈なのに、そう断っていない主張に「コメントでは、」を付ける（#230）。返すのは（出力, 数）。

    規約に書くだけでは守られず、注釈が古いときに、実装を読んだ事実と見分けられない。作り直させると費用が増えるので、
    文の頭に機械で足す。
    """
    cache: dict[str, tuple[list[str], set[int]]] = {}
    claims, count = [], 0
    for claim in output.get("claims", []):
        only = bool(claim.get("source_refs")) and not SAID_COMMENT_RE.search(str(claim.get("text", "")))
        for ref in claim.get("source_refs", []) if only else ():
            path = atlas_unit.norm_path(ref["path"])
            if path not in cache:
                lines = read(path)
                cache[path] = (lines, comment_lines(lines) if c_like(path) else set())
            lines, comments = cache[path]
            cited = [n for n in range(int(ref["start"]), int(ref["end"]) + 1) if lines[n - 1].strip()]
            only = only and bool(cited) and all(n in comments for n in cited)
        if only:
            claim = {**claim, "text": "コメントでは、" + str(claim["text"]).lstrip()}
            count += 1
        claims.append(claim)
    return {**output, "claims": claims}, count


def cited_lines(output: dict) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    for claim in output.get("claims", []):
        for r in claim.get("source_refs", []):
            out.setdefault(atlas_unit.norm_path(r["path"]), set()).update(range(int(r["start"]), int(r["end"]) + 1))
    return out


def no_longer_cited(before: dict, after: dict) -> list[str]:
    """前の出力は根拠にしていて、新しい出力はどの主張も触れていない範囲（#232）。"""
    now = cited_lines(after)
    return [
        f"{path}:{a}-{b}"
        for path, lines in sorted(cited_lines(before).items())
        for a, b in merged((n, n) for n in lines - now.get(path, set()))
    ]
