#!/usr/bin/env python3
"""用語の候補の網羅と揺れを数える（#28。LLM を使わない）。

使い方: score_terms.py <terms_key.json> <答えの文書を置いた answer-key/> <方式>=<結果.json>[,<結果.json>…] …

  網羅（語）    正解の用語のうち、候補の用語名（英語・日本語）が当たった割合
  網羅（例込み）候補に付いた識別子の例も当たりに数えた割合
  文書に出る語  候補の用語名の単語が、隔離した文書に 1 つでも出る割合（適合の目安。上振れする）
  揺れ          同じ方式の結果どうしの、当たった正解の集合の Jaccard の平均（1.0 なら揺れなし）と、用語名の Jaccard の平均
"""

import itertools
import json
import re
import sys
from pathlib import Path


def words(name: str) -> str:
    return " ".join(re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+|[^\x00-\x7f]+", name)).lower()


def jaccard(sets: list[set]) -> float | None:
    pairs = [len(a & b) / len(a | b) for a, b in itertools.combinations(sets, 2) if a | b]
    return sum(pairs) / len(pairs) if pairs else None


def hits(terms: list[dict], key: list[dict], examples: bool) -> set[str]:
    found = set()
    for t in terms:
        names = [t["name"], t.get("ja", "")] + (t["identifiers"] if examples else [])
        text = "\n".join(x for n in names for x in (n, words(n)))
        found |= {k["id"] for k in key if re.search(k["match"], text, re.I)}
    return found


def main() -> None:
    key = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["terms"]
    docs = [p for pat in ("*.md", "*.h") for p in Path(sys.argv[2]).rglob(pat)]
    known = set(re.findall(r"[a-z]{3,}", " ".join(p.read_text(encoding="utf-8", errors="replace") for p in docs).lower()))
    print("| 方式 | 回 | 用語 | 網羅（語） | 網羅（例込み） | 文書に出る語 | 揺れ（正解） | 揺れ（用語名） | 費用（1 回） | 秒 |")
    print("|" + "---|" * 10)
    for arg in sys.argv[3:]:
        name, files = arg.split("=", 1)
        runs = [json.loads(Path(f).read_text(encoding="utf-8")) for f in files.split(",")]
        strict = [hits(r["terms"], key, False) for r in runs]
        loose = [hits(r["terms"], key, True) for r in runs]
        named = [{words(t["name"]) for t in r["terms"]} for r in runs]
        docs_rate = [sum(any(w in known for w in n.split()) for n in ns) / len(ns) for ns in named]
        mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
        fmt = lambda x: "—" if x is None else f"{x:.2f}"  # noqa: E731
        print(
            f"| {name} | {len(runs)} | {'/'.join(str(len(r['terms'])) for r in runs)} "
            f"| {'・'.join(str(len(s)) for s in strict)}/{len(key)} | {'・'.join(str(len(s)) for s in loose)}/{len(key)} "
            f"| {mean(docs_rate):.0%} | {fmt(jaccard(strict))} | {fmt(jaccard(named))} "
            f"| {mean([r['usage'].get('cost_usd') or 0 for r in runs]):.2f} ドル | {mean([r['usage'].get('elapsed_s') or 0 for r in runs]):.0f} |"
        )
        never = {k["id"] for k in key} - set().union(*strict)
        print(f"<!-- {name}: どの回も語で当たらなかった: {', '.join(sorted(never))} -->")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    main()
