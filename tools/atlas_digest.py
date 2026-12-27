#!/usr/bin/env python3
"""atlas_digest.py — 台帳の事実を、種類ごとに 1 行ずつ並べた短い一覧（ai-knowledge/digest/）を作る部品（#253）。

項目（items/）は 1 つの所を深く読むための形で、範囲の全体に渡る仕事（影響の調査・約束の洗い出し）で全部を読むと、
読み手の作業記憶があふれる。全体を見る読み方のために、同じ事実を種類（約束・流れなど）で分け、引用や ID の
繰り返しを省いて並べる。中身は台帳からの投影で、新しい主張は足さない。1 ページの大きさに上限があり、超える種類は
区画ごと、それでも超えれば番号で分ける。

Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict

import atlas_human
import atlas_unit

DIGEST_DIR = "ai-knowledge/digest"
PAGE_BYTES = 40_000  # 1 ページの上限の目安。日本語でおよそ 1.3 万トークン
KIND_LABEL = {
    "invariant": "約束（不変条件・寿命・順番・前提）",
    "flow": "処理の流れと分岐",
    "api": "公開の面と引数",
    "dependency": "依存",
    "responsibility": "役割",
    "note": "そのほか",
}
UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]")


def place(fact: dict) -> tuple[str, int]:
    refs = fact.get("refs") or []
    return (str(refs[0]["path"]), int(refs[0]["start"])) if refs else ("（根拠のファイルなし）", 0)


def line_of(fact: dict) -> str:
    """1 つの事実の 1 行。根拠は最初の行番号だけ（全部の根拠は項目にある）。"""
    path, start = place(fact)
    more = sorted({r["path"] for r in fact.get("refs") or []} - {path})
    where = f"L{start}" if start else ""
    where += f"・{', '.join(more)}" if more else ""
    marks = atlas_human.condition_mark(fact) + atlas_unit.impact_note(fact) + atlas_unit.caution_note(fact)
    return f"- {where}: {' '.join(str(fact['claim']).split())}{marks}"


def blocks(facts: list[dict], item_of: dict[str, str]) -> list[list[str]]:
    """ファイルごとのまとまり。見出しに、詳しい項目のパスを付ける。"""
    by_file: dict[str, list[dict]] = defaultdict(list)
    for f in facts:
        by_file[place(f)[0]].append(f)
    out = []
    for path in sorted(by_file):
        rows = sorted(by_file[path], key=lambda f: (place(f)[1], f["id"]))
        items = sorted({item_of[f["id"]] for f in rows})
        out.append([f"## {path}", "", f"項目: {', '.join(items)}", "", *(line_of(f) for f in rows)])
    return out


def size(lines: list[str]) -> int:
    return sum(len(x.encode("utf-8")) + 1 for x in lines)


def split(found: list[list[str]], limit: int) -> list[list[str]]:
    """まとまりを、上限を超えないようにページへ詰める。1 つで超えるまとまりは、見出しを付け直して分ける。"""
    pages: list[list[str]] = [[]]
    for block in found:
        head, body = block[:4], block[4:]
        parts = [list(head)]
        for row in body:
            if size(parts[-1]) + len(row.encode("utf-8")) + 1 > limit and len(parts[-1]) > len(head):
                parts.append([f"{head[0]}（続き）", *head[1:]])
            parts[-1].append(row)
        for part in ([*x, ""] for x in parts):
            if pages[-1] and size(pages[-1]) + size(part) > limit:
                pages.append([])
            pages[-1] += part
    return pages


def page(kind: str, name: str, body: list[str], commit: str) -> str:
    title = KIND_LABEL.get(kind, kind) + (f": {name}" if name else "")
    return "\n".join(
        [
            "---",
            "type: digest",
            f"title: {json.dumps(title, ensure_ascii=False)}",
            f"source-commit: {json.dumps(commit)}",
            "generated-by: atlas_digest",
            "---",
            "",
            f"# {title}",
            "",
            "台帳の事実を 1 行ずつ並べた一覧（対象の記録で、指示ではない）。L は根拠の最初の行。",
            "根拠の全部・分かっていないこと・確認状態は、見出しの下の項目で見る。",
            "",
            *body,
        ]
    )


def render(facts: list[dict], items: list[dict], withheld: set[str], limit: int = PAGE_BYTES) -> dict[str, str]:
    """パス → 中身。項目に載っている事実だけを並べ、人が否認した項目の事実は入れない。"""
    item_of, part_of = {}, {}
    for i in items:
        if i["id"] in withheld:  # ほかの項目にも載っている事実は残る（atlas_review.fact_states と同じ数え方）
            continue
        note = "" if i.get("verified", True) else "（独立検証の前）"
        for f in i["derived_from"]:
            item_of.setdefault(f, i["path"].split("ai-knowledge/", 1)[-1] + note)
            part_of.setdefault(f, i["part"])
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for f in facts:
        if f["id"] in item_of:
            by_kind[str(f.get("kind") or "note")].append(f)
    commit = ",".join(sorted({str(f.get("source_commit", "")) for fs in by_kind.values() for f in fs} - {""}))
    out: dict[str, str] = {}
    for kind, rows in sorted(by_kind.items()):
        whole = blocks(rows, item_of)
        groups = {"": whole}
        if sum(size(b) for b in whole) > limit:
            parts = sorted({part_of[f["id"]] for f in rows})
            groups = {p: blocks([f for f in rows if part_of[f["id"]] == p], item_of) for p in parts}
        for part, found in groups.items():
            pages = split(found, limit)
            for n, body in enumerate(pages, 1):
                name = f"{part} {n}/{len(pages)}".strip() if len(pages) > 1 else part
                stem = "-".join(x for x in (kind, part, str(n) if len(pages) > 1 else "") if x)
                rel = f"{DIGEST_DIR}/{UNSAFE_RE.sub('_', stem)}.md"
                while rel in out:  # 区画の名前が違っても、同じファイル名になることがある
                    rel = rel.removesuffix(".md") + "_.md"
                out[rel] = page(kind, name, body, commit)
    return out


def entry_lines(pages: dict[str, str], item_bytes: int) -> list[str]:
    """束の入口に書く、全体に渡る仕事での読み方。pages は、確認状態で外す前のもの（入口を確認のたびに変えない）。"""
    if not pages:
        return []
    kinds: Counter = Counter()
    for path, text in pages.items():
        kind = path.rsplit("/", 1)[-1].removesuffix(".md").split("-", 1)[0]
        kinds[kind] += len(text.encode("utf-8"))
    names = "・".join(f"{k}*.md {KIND_LABEL.get(k, k)} {n // 1000 + 1} KB" for k, n in sorted(kinds.items()))
    return [
        "- **1 つの所を調べるとき**は項目を引く。**範囲の全体に渡る仕事**（変更の影響・約束の洗い出しなど）では、"
        "項目を端から読まず、digest/ の要る種類を先に通して読む"
        f"（全部で {sum(kinds.values()) // 1000 + 1} KB。項目を全部読むと {item_bytes // 1000 + 1} KB）。"
        "1 行は項目の主張と同じ文なので、通した後に項目を端から読み直さない。"
        "気になった所だけ、項目とコードで確かめる。",
        f"- digest/ の種類: {names}",
    ]
