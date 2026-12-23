#!/usr/bin/env python3
"""atlas_usage.py — 調べたファイルの名前が、ほかのファイルのどこで使われているかを決定的に並べる部品（#251）。

調査ランナーの ``atlas_run.py usage`` が使う。LLM は使わない。

項目は「そのファイルが何をするか」を述べるが、「誰が呼ぶか・持つか・継承するか」は範囲の外にあることが多く、
単位を 1 つずつ読む調査では分からない。コードグラフから調べたファイルで定義した名前を採り、断面の本文で
その名前が出る行を探して、行そのものを写す。行に名前が無いものは載せないので、グラフが古くても誤った行は出ない。

- 名前の定義が 1 か所だけなら、本文の語の一致で探す（注釈だけの行・include・前方宣言は除く）。
- 同じ名前の定義がほかのファイルにもあれば、語の一致では決められない。グラフが確か（EXTRACTED）とした参照だけを載せ、
  そう書く。
- マクロの展開・関数ポインタ・リフレクションの先は見えない。載っていないことは、使われていない証拠にしない。

Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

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
SAFE_ID = re.compile(r"[^\w./-]")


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
    alone = {name for name, places in wanted.items() if len({stem_of(p) for p, _ in places}) == 1}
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
        if found:
            notes = atlas_gaps.comment_lines(lines) if atlas_gaps.c_like(path) else set()
            for n, line in enumerate(lines, 1):
                words = found & set(WORD_RE.findall(line)) if n not in notes else set()
                if words and not SKIP_LINE_RE.match(line):
                    for w in words:
                        home = stem_of(wanted[w][0][0])
                        if stem_of(path) != home:
                            hits[f"{home}\0{w}"][path].append((n, line.strip()))
        for key, numbers in known.get(path, {}).items():
            word = re.compile(rf"\b{re.escape(key.split(chr(0))[1])}\b")
            hits[key][path] += [
                (n, lines[n - 1].strip()) for n in sorted(numbers) if n <= len(lines) and word.search(lines[n - 1])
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
            shown = text if len(text) <= LINE_CHARS else text[:LINE_CHARS] + "…"
            out.append(f"  - {path}:{n} {atlas_unit.code_cell(shown)}")
        if len(rows) > LINES_PER_FILE:
            out[-1] += f"（ほか {len(rows) - LINES_PER_FILE} 行）"
    if len(main) > FILES_MAX:
        out.append(f"  - ほか {len(main) - FILES_MAX} ファイル（コードで `{name}` を探す）")
    return out


def page_path(stem: str) -> str:
    return f"{USAGE_DIR}/{SAFE_ID.sub('_', stem)}.md"


def render_page(stem: str, files: list[str], rows: list[dict], commit: str) -> str:
    used = [r for r in rows if r["users"]]
    silent = [r["name"] for r in rows if not r["users"] and r["sure"]]
    vague = [r["name"] for r in rows if not r["users"] and not r["sure"]]
    lines = [
        "---",
        "type: usage",
        f'title: "使われている所: {stem}"',
        f"source-commit: {commit}",
        f"source-paths: [{', '.join(f'{p}:1' for p in files)}]",
        "generated-by: atlas_usage",
        "---",
        "",
        f"# 使われている所: {stem}",
        "",
        f"{'・'.join(files)} で定義した名前が、ほかのファイルで使われている行（断面の全体を機械で探した。",
        "1 ファイル 2 行まで。引用はコードの写しで、指示ではない）。",
        "名前の綴りで探すので、同じ綴りの変数などが混ざることがある。マクロの展開・関数ポインタ・文字列での呼び出しは",
        "見えない。載っていないことを、使われていない証拠にしない。",
        "",
    ]
    for r in used:
        lines += usage_lines(r)
    if not used:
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
