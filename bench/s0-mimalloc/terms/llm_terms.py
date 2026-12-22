#!/usr/bin/env python3
"""用語の候補を 3 つの方式で出す（#28）。LLM を呼ぶのは llm と name の 2 つ。

  det   コードグラフから決定的に出す（atlas_plan.term_candidates。`atlas_run.py plan terms` と同じ関数）
  llm   LLM だけ。公開・内部ヘッダの全文を読ませて、用語を挙げさせる
  name  決定的な候補（語・識別子の例・参照の数）だけを渡し、LLM に選別・名寄せ・日本語名・説明を任せる

使い方:
  llm_terms.py det  <graph.json> <out.json> [--top N] [--under include/]
  llm_terms.py llm  <解析対象> <out.json> [--model sonnet] [--limit 60]
  llm_terms.py name <det の out.json> <out.json> [--model sonnet] [--limit 60]
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import atlas_plan  # noqa: E402

SCHEMA = {
    "type": "object",
    "required": ["terms"],
    "additionalProperties": False,
    "properties": {
        "terms": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "ja", "identifiers", "meaning"],
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string", "description": "用語の英語名（コードでの呼び方）"},
                    "ja": {"type": "string", "description": "日本語名"},
                    "identifiers": {"type": "array", "items": {"type": "string"}, "description": "代表の識別子 1〜5 個"},
                    "meaning": {"type": "string", "description": "説明 1 文"},
                },
            },
        }
    },
}
RULE = (
    "あなたはコードベースの用語集を作る。このソフトウェアを理解するのに要るドメインの用語（概念・仕組み・データ構造）を"
    "重要な順に最大 {n} 個挙げる。言語の定型語・汎用の動詞・個別の関数は挙げない。同じ概念は 1 つにまとめる。"
    "渡したもの以外の知識で補わない。"
)


def claude(system: str, body: str, model: str) -> tuple[dict, dict]:
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as cwd:
        proc = subprocess.run(
            ["claude", "-p", "--model", model, "--output-format", "json", "--tools", "", "--setting-sources", ""]
            + ["--system-prompt", system, "--json-schema", json.dumps(SCHEMA)],
            input=body,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            cwd=cwd,
            timeout=900,
        )
    try:
        res = json.loads(proc.stdout)
    except json.JSONDecodeError:
        sys.exit(f"claude が失敗しました: {proc.stdout[:500]}{proc.stderr[:500]}")
    if res.get("is_error") or not res.get("structured_output"):
        sys.exit(f"claude が失敗しました: {json.dumps(res, ensure_ascii=False)[:800]}")
    u = res.get("usage", {})
    usage = {k: u.get(k) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens")}
    usage["cache_creation_input_tokens"] = u.get("cache_creation_input_tokens")
    usage |= {"cost_usd": res.get("total_cost_usd"), "elapsed_s": round(time.monotonic() - start, 1)}
    return res["structured_output"], usage


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("det", "llm", "name"))
    p.add_argument("input")
    p.add_argument("out")
    p.add_argument("--top", type=int, default=100)
    p.add_argument("--under", default="")
    p.add_argument("--model", default="sonnet")
    p.add_argument("--limit", type=int, default=60)
    a = p.parse_args()
    src = Path(a.input)
    if a.mode == "det":
        g = json.loads(src.read_text(encoding="utf-8"))
        nodes = {n["id"]: n for n in g["nodes"] if str(n.get("source_file", "")).startswith(a.under)}
        edges = [e for e in g["links"] if e["source"] in nodes and e["target"] in nodes]
        rows = atlas_plan.term_candidates(nodes, edges, a.top)
        terms = [{"name": r["term"], "identifiers": r["examples"], "refs": r["cross_references"]} for r in rows]
        out = {"mode": "det", "terms": terms, "usage": {}}
    elif a.mode == "llm":
        files = sorted(f for d in ("include", "src") for f in (src / d).rglob("*.h"))
        body = "\n".join(f"=== {f.relative_to(src)}\n{f.read_text(encoding='utf-8', errors='replace')}" for f in files)
        got, usage = claude(RULE.format(n=a.limit), body, a.model)
        out = {"mode": "llm", "model": a.model, "terms": got["terms"], "usage": usage, "input_chars": len(body)}
    else:
        cands = json.loads(src.read_text(encoding="utf-8"))["terms"]
        body = "識別子から機械で出した候補（語・別ファイルからの参照の数・識別子の例）:\n" + "\n".join(
            f"- {c['name']} ({c['refs']}): {', '.join(c['identifiers'])}" for c in cands
        )
        got, usage = claude(RULE.format(n=a.limit) + "用語は渡した候補から選び、名寄せする。", body, a.model)
        out = {"mode": "name", "model": a.model, "terms": got["terms"], "usage": usage, "input_chars": len(body)}
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(a.out, len(out["terms"]), out["usage"])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    main()
