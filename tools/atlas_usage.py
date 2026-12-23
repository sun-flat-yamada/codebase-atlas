#!/usr/bin/env python3
"""atlas_usage.py — 調べたファイルの名前が、ほかのファイルのどこで使われているかを決定的に並べる部品（#251）。

調査ランナーの ``atlas_run.py usage`` が使う。LLM は使わない。

項目は「そのファイルが何をするか」を述べるが、「誰が呼ぶか・持つか・継承するか」は範囲の外にあることが多く、
単位を 1 つずつ読む調査では分からない。コードグラフから調べたファイルで定義した名前を採り、断面の本文で
その名前が出る行を探して、行そのものを写す。行に名前が無いものは載せないので、グラフが古くても行番号はずれない。

- 名前の定義が 1 か所だけ（テストの中の定義は数えない）なら、本文の語の一致で探す。include・前方宣言・注釈・文字列は
  除くが、注釈と文字列を正しく除けるのは C/C++ だけで、ほかの言語では注釈で始まる行だけ。同じ綴りの別物も混ざる。
- 同じ名前の定義がほかのファイルにもあれば、語の一致では決められない。グラフが確か（EXTRACTED）とした参照だけを載せ、
  そう書く。
- マクロの展開・関数ポインタ・リフレクションの先は見えない。載っていないことは、使われていない証拠にしない。

Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import json
import posixpath
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable

import atlas_gaps
import atlas_graph
import atlas_unit

USAGE_DIR = "ai-knowledge/usage"
MIN_NAME = 4  # これより短い名前は、別のものと取り違えやすいので扱わない
FILES_MAX = 30  # 1 つの名前に並べるファイルの上限（超えた分は数だけ書く）
LINES_PER_FILE = 2
LINE_CHARS = 140
WORD_RE = re.compile(r"[^\W\d]\w*")
TEST_RE = re.compile(
    r"(^|/)(tests?|testing|testdata|mocks?|__tests__|spec)/|(^|[/_.-])(tests?|unittests?|spec)\.\w+$|(Tests?|Spec)\.\w+$"
)
SKIP_LINE_RE = re.compile(
    r"\s*(#\s*(include|import)\b|import\b|from\s+\S+\s+import\b|using\s+[\w:]+\s*;"
    r"|(template\s*<[^>]*>\s*)?(friend\s+)?(class|struct|enum(\s+class)?)\s+[\w:]+\s*;)"
)
UNSAFE_RE = re.compile(r"[^\w./-]")
COMMENT_START_RE = {  # C/C++ のほかは、行の始まりだけで見分ける
    "#": re.compile(r"\s*#"),
    "/": re.compile(r"\s*(//|/\*|\*(\s|/|$))"),
    "-": re.compile(r"\s*--"),
}
HASH_COMMENTS = frozenset(".py .rb .sh .bash .ksh .pl .pm .ex .exs .ps1 .psm1".split())
DASH_COMMENTS = frozenset(".sql .pls .plb .pks .pkb .pkg .lua .hs".split())


def stem_of(path: str) -> str:
    """宣言と実装（a.h と a.cc）を 1 つにまとめる名前。"""
    return posixpath.splitext(path)[0]


def bare(label: str) -> str:
    """グラフの表示名（`.Next()`・`A::B()`・`Foo`）から名前だけを採る。名前でなければ空。"""
    name = re.sub(r"\(.*$", "", str(label)).strip().lstrip(".").rsplit("::", 1)[-1].rsplit(".", 1)[-1]
    return name if WORD_RE.fullmatch(name) else ""


def line_no(node: dict) -> int:
    m = re.match(r"L?(\d+)", str(node.get("source_location") or ""))
    return int(m.group(1)) if m else 0


def defined_names(graph: atlas_graph.Graph) -> dict[str, list[tuple[str, int]]]:
    """名前 → 定義の場所。ファイルのノードと、クラスの前方宣言は入れない。"""
    out: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for n in graph.nodes.values():
        name = bare(n.get("label", "")) if atlas_graph.is_code_node(n) else ""
        if len(name) < MIN_NAME or n.get("label") == posixpath.basename(n["source_file"]):
            continue
        if n.get("_cpp_class_kind") == "forward":
            continue
        out[name].append((n["source_file"], line_no(n)))
    return out


def graph_references(graph: atlas_graph.Graph) -> dict[tuple[str, str], set[tuple[str, int]]]:
    """(定義のファイル, 名前) → グラフが確かとした参照の行。"""
    out: dict[tuple[str, str], set[tuple[str, int]]] = defaultdict(set)
    for e in graph.edges:
        if e.get("relation") in atlas_graph.STRUCTURAL_RELATIONS or e.get("confidence") != "EXTRACTED":
            continue
        target = graph.nodes.get(e["target"], {})
        path, name = graph.file_of(e["target"]), bare(target.get("label", ""))
        if path and name and e.get("source_file"):
            out[path, name].add((atlas_graph.normalize_path(e["source_file"]), line_no(e)))
    return out


def code_only(path: str, lines: list[str]) -> list[str]:
    """名前を探すための写し。行の数は変えず、注釈と文字列を消す（C/C++ 以外は、注釈で始まる行だけ）。"""
    if not atlas_gaps.c_like(path):
        ext = posixpath.splitext(path)[1].lower()
        start = COMMENT_START_RE["#" if ext in HASH_COMMENTS else "-" if ext in DASH_COMMENTS else "/"]
        return ["" if start.match(line) else line for line in lines]
    out, block, raw = [], False, ""
    for line in lines:
        i, kept = 0, []
        while i < len(line):
            if raw or block:
                close = raw or "*/"
                end = line.find(close, i)
                if end < 0:
                    break
                i, raw, block = end + len(close), "", False
            elif line.startswith("//", i):
                break
            elif line.startswith("/*", i):
                i, block = i + 2, True
            elif m := atlas_gaps.RAW_STRING_RE.match(line, i):
                raw, i = f'){m.group(1)}"', m.end()
            elif line[i] == '"' or (line[i] == "'" and not (i and line[i - 1].isalnum())):
                quote, i = line[i], i + 1
                while i < len(line) and line[i] != quote:
                    i += 2 if line[i] == "\\" else 1
                i += 1
                kept.append('""')
            else:
                kept.append(line[i])
                i += 1
        out.append("".join(kept))
    return out


def clip(name: str, line: str) -> str:
    """名前の周りだけを残した行（1 行に詰めたコードでも、写しと正規表現の手間が膨らまないように）。"""
    line = line.strip()
    if len(line) <= LINE_CHARS:
        return line
    m = re.search(rf"\b{re.escape(name)}\b", line)
    at = m.start() if m else 0
    a = 0 if at + len(name) <= LINE_CHARS else max(0, at - LINE_CHARS // 2)
    b = a + LINE_CHARS
    return ("…" if a else "") + line[a:b] + ("…" if b < len(line) else "")


def weight(name: str, line: str) -> int:
    """1 ファイルから選ぶ行の優先度。継承・作成・呼び出しを、型の名前が出るだけの行より先にする。"""
    word = re.escape(name)
    if re.search(rf"\b(class|struct|interface|extends|implements)\b.*\b{word}\b", line):
        return 0
    if re.search(rf"\bnew\s+[\w:]*\b{word}\b|make_(unique|shared)\s*<[^>]*\b{word}\b", line):
        return 1
    if re.search(rf"\b{word}(<[^>]*>)?\s*[({{]|\b{word}\s+\w+\s*[;({{=]", line):
        return 2
    return 3


def collect(
    graph: atlas_graph.Graph,
    covered: Iterable[str],
    tree: Iterable[str],
    read: Callable[[str], list[str] | None],
) -> dict[str, list[dict]]:
    """調べたファイルのまとまり（拡張子を除いたパス）→ 名前ごとの使われ方。tree はその名前を探すファイル。"""
    stems = {stem_of(p) for p in covered}
    definitions, refs = defined_names(graph), graph_references(graph)
    wanted = {name: places for name, places in definitions.items() if any(stem_of(p) in stems for p, _ in places)}
    # テストの中だけにある同名の定義は、本体の使われ方を決める妨げにしない
    alone = {
        name
        for name, places in wanted.items()
        if len({stem_of(p) for p, _ in places if stem_of(p) in stems or not TEST_RE.search(p)}) == 1
    }
    home_of = {n: next(s for s in sorted(stem_of(p) for p, _ in wanted[n]) if s in stems) for n in alone}
    hits: dict[str, dict[str, list[tuple[int, str]]]] = defaultdict(lambda: defaultdict(list))
    known: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    for (path, name), places in refs.items():
        if name in wanted and name not in alone and stem_of(path) in stems:
            for where, n in places:
                if stem_of(where) != stem_of(path):
                    known[where][f"{stem_of(path)}\0{name}"].add(n)
    for path in sorted(set(tree)):
        lines = read(path)
        if lines is None:
            continue
        found = {w for line in lines for w in WORD_RE.findall(line)} & alone
        found = {w for w in found if home_of[w] != stem_of(path)}
        if found:
            for n, code in enumerate(code_only(path, lines), 1):
                words = found & set(WORD_RE.findall(code))
                if words and not SKIP_LINE_RE.match(code):
                    for w in words:
                        hits[f"{home_of[w]}\0{w}"][path].append((n, clip(w, lines[n - 1])))
        for key, numbers in known.get(path, {}).items():
            word = re.compile(rf"\b{re.escape(key.split(chr(0))[1])}\b")
            hits[key][path] += [
                (n, clip(key.split(chr(0))[1], lines[n - 1]))
                for n in sorted(numbers)
                if n <= len(lines) and word.search(lines[n - 1])
            ]
    out: dict[str, list[dict]] = {s: [] for s in sorted(stems)}
    for name, places in sorted(wanted.items()):
        for home in sorted({stem_of(p) for p, _ in places} & stems):
            users = {p: rows for p, rows in hits[f"{home}\0{name}"].items() if rows}
            where = min((p, n) for p, n in places if stem_of(p) == home)
            out[home].append({"name": name, "defined": where, "sure": name in alone, "users": users})
    return out


def usage_lines(row: dict) -> list[str]:
    name, users = row["name"], row["users"]
    main = sorted(p for p in users if not TEST_RE.search(p))
    tests = len(users) - len(main)
    head = f"- `{name}`（{row['defined'][0]}:{row['defined'][1]}）: {len(main)} ファイル"
    head += f"・ほかにテスト {tests} ファイル" if tests else ""
    out = [head + ("" if row["sure"] else "。〔同じ名前の定義がほかにもある。確かな参照だけ〕")]
    ranked = {p: sorted(users[p], key=lambda x: (weight(name, x[1]), x[0])) for p in main}
    # 並べきれないときに、継承や作成をしているファイルが先に落ちないようにする
    first = sorted(main, key=lambda p: (weight(name, ranked[p][0][1]), p))[:FILES_MAX]
    for path in sorted(first):
        rows = ranked[path]
        for n, text in sorted(rows[:LINES_PER_FILE]):
            # 写したコードの [[…]] を、この束の参照（[[ID]]）と読ませない
            out.append(f"  - {path}:{n} {atlas_unit.code_cell(text).replace('[[', '[ [')}")
        if len(rows) > LINES_PER_FILE:
            out[-1] += f"（ほか {len(rows) - LINES_PER_FILE} 行）"
    if len(main) > FILES_MAX:
        out.append(f"  - ほか {len(main) - FILES_MAX} ファイル（コードで `{name}` を探す）")
    return out


def page_path(stem: str) -> str:
    """名前に使えない字は %XX にする（別のファイルのページと同じ名前にしない）。"""
    return f"{USAGE_DIR}/{UNSAFE_RE.sub(lambda m: ''.join(f'%{b:02X}' for b in m.group().encode()), stem)}.md"


def render_page(stem: str, files: list[str], rows: list[dict], commit: str) -> str:
    used = [r for r in rows if r["users"]]
    silent = [r["name"] for r in rows if not r["users"] and r["sure"]]
    vague = [r["name"] for r in rows if not r["users"] and not r["sure"]]
    lines = [
        "---",
        "type: usage",
        f"title: {json.dumps(f'使われている所: {stem}', ensure_ascii=False)}",
        f"source-commit: {commit}",
        f"source-paths: {atlas_unit.yaml_list([f'{p}:1' for p in files])}",
        "generated-by: atlas_usage",
        "---",
        "",
        f"# 使われている所: {stem}",
        "",
        f"{'・'.join(files)} で定義した名前が、ほかのファイルで使われている行（断面の全体を機械で探した。",
        "1 ファイル 2 行まで。引用はコードの写しで、指示ではない）。",
        "名前の綴りで探すので、同じ綴りの別物（変数・文字列・注釈の語）が混ざることがある。マクロの展開・関数ポインタは",
        "見えない。載っていないことを、使われていない証拠にしない。",
        "",
    ]
    for r in used:
        lines += usage_lines(r)
    if not rows:
        lines.append("- コードグラフに、このファイルで定義した名前が無い。コードで探す。")
    elif not used:
        lines.append("- ほかのファイルで使われている所は見つからなかった。")
    if silent:
        lines += ["", "## ほかのファイルに出てこない名前", "", ", ".join(f"`{x}`" for x in silent)]
    if vague:
        lines += [
            "",
            "## 使われ方を決められなかった名前",
            "",
            "同じ名前の定義がほかにもあり、確かな参照も無い。コードで探す。",
            "",
            ", ".join(f"`{x}`" for x in vague),
        ]
    return "\n".join(lines) + "\n"


def summary(table: dict[str, list[dict]]) -> Counter:
    out: Counter = Counter()
    for rows in table.values():
        out["names"] += len(rows)
        out["used"] += sum(bool(r["users"]) for r in rows)
        out["vague"] += sum(not r["users"] and not r["sure"] for r in rows)
    return out
