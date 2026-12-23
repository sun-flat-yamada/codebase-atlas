#!/usr/bin/env python3
"""3 つの手法の成果を渡した AI に同じ問いを出し、答え・費用・時間を集める。

使い方: python3 qa.py <問い.json（id と question だけ）> <条件のフォルダ> <出力.jsonl> [--jobs 3] [--only 条件,…]
条件のフォルダの中の 1 フォルダが 1 条件で、how.txt（使い方の 1 段落）と、渡す資料が入っている。
allowed.txt があれば、その道具も許す（例: Bash(graphify:*)）。答えの鍵は渡さない（この入力に入れない）。
同じ条件・同じ組は走らせ直さない。
"""

import argparse
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROMPT = """あなたは RocksDB（C++）を改修する開発者を手伝う。下の問いに、このフォルダにある資料だけを使って答える。

{how}

決まり:
- 資料に無いことは、知っていても推測と断る。わからなければ「わからない」と書く。もっともらしい作り話をしない。
- 1 問につき日本語で 1〜5 文。条件・名前・数は具体的に書く。資料の名前や、資料を作った道具のことは答えに書かない。
- 最後の返事は、次の形の JSON の配列だけにする（前後に文を付けない）:
  [{{"id": "U01", "answer": "…", "refs": ["path:行"], "confident": true}}]

問い:
{questions}
"""


def ask(cond: Path, batch: list[dict], n: int, model: str) -> dict:
    how = (cond / "how.txt").read_text("utf-8").strip()
    qs = "\n".join(f"- {q['id']}: {q['question']}" for q in batch)
    extra = (cond / "allowed.txt").read_text("utf-8").split("\n") if (cond / "allowed.txt").exists() else []
    allowed = ["Read", "Grep", "Glob", *[x for x in extra if x.strip()]]
    tools = ",".join(dict.fromkeys(a.split("(")[0] for a in allowed))
    if (cond / "notools").exists():
        allowed, tools = [], ""
    argv = ["claude", "-p", "--model", model, "--output-format", "json", "--setting-sources", "", "--strict-mcp-config"]
    argv += ["--permission-mode", "dontAsk", "--tools", tools, "--max-budget-usd", "3"]
    if allowed:
        argv += ["--allowedTools", ",".join(allowed)]
    t = time.time()
    r = subprocess.run(argv, input=PROMPT.format(how=how, questions=qs), capture_output=True, text=True, encoding="utf-8", cwd=cond)
    row = {"cond": cond.name, "batch": n, "ids": [q["id"] for q in batch], "seconds": round(time.time() - t, 1)}
    try:
        out = json.loads(r.stdout)
        row |= {"cost_usd": out.get("total_cost_usd"), "turns": out.get("num_turns"), "raw": out.get("result", "")}
        m = re.search(r"\[\s*\{.*\}\s*\]", row["raw"], re.S)
        row["answers"] = json.loads(m.group(0)) if m else None
    except (json.JSONDecodeError, TypeError) as e:
        row |= {"answers": None, "error": f"{e}: {r.stdout[-300:]} {r.stderr[-300:]}"}
    return row


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("questions", type=Path)
    p.add_argument("conds", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--size", type=int, default=10)
    p.add_argument("--only", default="")
    p.add_argument("--model", default="sonnet")
    a = p.parse_args()
    qs = json.loads(a.questions.read_text("utf-8"))
    batches = [qs[i::max(1, len(qs) // a.size)] for i in range(max(1, len(qs) // a.size))]  # 種類が混ざるように配る
    done = set()
    if a.out.exists():
        done = {(r["cond"], r["batch"]) for r in map(json.loads, a.out.open(encoding="utf-8")) if r.get("answers")}
    conds = [c for c in sorted(a.conds.iterdir()) if c.is_dir() and (not a.only or c.name in a.only.split(","))]
    todo = [(c, b, n) for n, b in enumerate(batches) for c in conds if (c.name, n) not in done]
    with ThreadPoolExecutor(a.jobs) as ex, a.out.open("a", encoding="utf-8", newline="\n") as f:
        for row in ex.map(lambda t: ask(*t, a.model), todo):
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print(row["cond"], row["batch"], row.get("cost_usd"), f"{row['seconds']}s", len(row.get("answers") or []))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
