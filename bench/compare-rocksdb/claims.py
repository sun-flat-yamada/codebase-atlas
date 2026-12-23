#!/usr/bin/env python3
"""成果に書かれた主張を種を固定して抜き取り、出所を伏せてソースと照らす（LLM の判定者）。

使い方: python3 claims.py <rsf の 02-analysis> <Atlas の ledger.jsonl> <ソース> <出力.jsonl> [--n 40] [--model opus] [--jobs 2]
2 つの成果の主張を同じ形（文 + path:行）にそろえ、混ぜて渡す。判定者はどちらの手法のものかを知らない。
"""

import argparse
import json
import random
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROMPT = """このフォルダは RocksDB のソースコードである。下の主張を 1 つずつ、根拠として書かれた行とその前後、要れば呼び先まで読んで、
主張がコードと合うかを確かめる。主張に反する読み方を探すつもりで読む。
- "ok" = 合っている（省略はあっても、読んだ人が誤解しない）
- "minor" = 細部が不正確（条件の抜け・言い過ぎ。改修の判断を大きくは誤らせない）
- "wrong" = コードと矛盾する、または読んだ人が誤った改修をしかねない
- "badref" = 書かれた行が主張と関係ない（主張の正否は note に）
最後の返事は JSON の配列だけにする: [{{"n": 1, "verdict": "ok", "note": "minor・wrong・badref の理由（path:行 つき）"}}]

{body}
"""


def rsf_claims(root: Path) -> list[dict]:
    out = []
    for f in sorted(root.glob("wp*.md")):
        for line in f.read_text("utf-8").splitlines():
            c = [x.strip() for x in line.strip().strip("|").split(" | ")]
            if len(c) == 4 and re.match(r"`[A-Z]+-\d+`$", c[0]) and re.search(r":\d", c[2]):
                out.append({"src": "rsf", "id": c[0].strip("`"), "claim": c[1], "refs": c[2].replace("`", "")})
    return out


def atlas_claims(ledger: Path) -> list[dict]:
    out = []
    for r in map(json.loads, ledger.open(encoding="utf-8")):
        refs = ", ".join(f"{x['path']}:{x['start']}-{x['end']}" for x in r["refs"])
        out.append({"src": "atlas", "id": r["id"], "claim": r["claim"], "refs": refs})
    return out


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("rsf", type=Path)
    p.add_argument("ledger", type=Path)
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--n", type=int, default=40)
    p.add_argument("--model", default="opus")
    p.add_argument("--jobs", type=int, default=2)
    a = p.parse_args()
    rnd = random.Random(20261223)
    pools = [rsf_claims(a.rsf), atlas_claims(a.ledger)]
    print("母数", [len(x) for x in pools])
    picks = [c for pool in pools for c in rnd.sample(pool, min(a.n, len(pool)))]
    rnd.shuffle(picks)

    def one(chunk: list[dict]) -> list[dict]:
        body = "\n".join(f"{i}. {c['claim']}（{c['refs']}）" for i, c in enumerate(chunk, 1))
        argv = ["claude", "-p", "--model", a.model, "--output-format", "json", "--setting-sources", ""]
        argv += ["--strict-mcp-config", "--permission-mode", "dontAsk", "--tools", "Read,Grep,Glob"]
        argv += ["--allowedTools", "Read,Grep,Glob"]
        r = subprocess.run(argv, input=PROMPT.format(body=body), capture_output=True, text=True, encoding="utf-8", cwd=a.source)
        o = json.loads(r.stdout)
        rows = json.loads(re.search(r"\[\s*\{.*\}\s*\]", o["result"], re.S).group(0))
        cost = round((o.get("total_cost_usd") or 0) / len(rows), 4)
        return [chunk[x["n"] - 1] | {k: x.get(k) for k in ("verdict", "note")} | {"cost_usd": cost} for x in rows]

    with ThreadPoolExecutor(a.jobs) as ex, a.out.open("w", encoding="utf-8", newline="\n") as f:
        for rows in ex.map(one, [picks[i : i + 10] for i in range(0, len(picks), 10)]):
            f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in rows)
            f.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
