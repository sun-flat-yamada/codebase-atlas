#!/usr/bin/env python3
"""cover.py が足した項目だけを母集団に合わせ、もとの項目の対応は引き継ぐ。1 つのフォルダの中で実行する。

  python3 cover_score.py pre    runs0.jsonl（もとの答え）と out.jsonl（cover.py の出力）から pseudo.jsonl を作る
  （課題ごとに pool.jsonl を pool.<課題>.jsonl へ写し、pool.py merge --add で pseudo.jsonl を加える）
  python3 cover_score.py post   pool.jsonl・runs.jsonl と、まだ採点していない new.jsonl を作る（済みは v.report.jsonl）
やり直した答えを数えるときは、前の回の「条件+…」の対応を、先に pool から除く。
"""

import json
import sys
from pathlib import Path


def read(name: str) -> list[dict]:
    return [json.loads(x) for x in Path(name).read_text("utf-8").split("\n") if x.strip()]


def write(name: str, rows: list[dict]) -> None:
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    Path(name).write_text(text, encoding="utf-8", newline="\n")


def pre(out: list[dict]) -> None:
    pseudo, where = [], {}
    for task in dict.fromkeys(r["task"] for r in out):
        items: list[dict] = []
        for r in (r for r in out if r["task"] == task):
            for n, (i, x) in enumerate(zip(r["from"], r["items"], strict=True)):
                if i.startswith("a"):
                    where[f"{task}:{len(items)}"] = [r["cond"], r["rep"], n]
                    items.append(x)
        pseudo.append({"task": task, "cond": "adds", "rep": 1, "items": items})
    write("pseudo.jsonl", pseudo)
    Path("map.json").write_text(json.dumps(where), encoding="utf-8", newline="\n")


def post(runs: list[dict], out: list[dict]) -> None:
    where = json.loads(Path("map.json").read_text("utf-8"))
    kept: dict[tuple, list] = {}
    for r in out:
        for n, i in enumerate(r["from"]):
            if i.startswith("d"):
                key = (r["task"], r["cond"].split("+")[0], r["rep"], int(i[1:]))
                kept.setdefault(key, []).append([r["cond"], r["rep"], n])
    tasks = dict.fromkeys(r["task"] for r in out)
    pool = [p for t in tasks for p in read(f"pool.{t}.jsonl") if p["task"] == t]
    for p in pool:
        hits = []
        for cond, rep, i in p["hits"]:
            if cond == "adds":
                hits.append(where[f"{p['task']}:{i}"])
            else:
                hits += [[cond, rep, i], *kept.get((p["task"], cond, rep, i), [])]
        p["hits"] = hits
    write("pool.jsonl", pool)
    base = {(r["task"], r["cond"], r["rep"]): r for r in runs}
    for r in out:
        b = base[r["task"], r["cond"].split("+")[0], r["rep"]]
        runs.append(b | {"cond": r["cond"], "items": r["items"], "cost_usd": b["cost_usd"] + r["check_cost"]})
    write("runs.jsonl", runs)
    seen = {v["id"] for v in read("v.report.jsonl")}
    write("new.jsonl", [p for p in pool if p["id"] not in seen])


if __name__ == "__main__":
    if sys.argv[1:] == ["pre"]:
        pre(read("out.jsonl"))
    elif sys.argv[1:] == ["post"]:
        post(read("runs0.jsonl"), read("out.jsonl"))
    else:
        raise SystemExit(__doc__)
