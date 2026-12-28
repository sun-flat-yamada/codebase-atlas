#!/usr/bin/env python3
"""書き終えた答えを台帳の事実と 1 件ずつ突き合わせ、足りないものを足した答えを作る（tools/atlas_cover.py の測定用）。

使い方: python3 cover.py <tasks.json> <runs.jsonl> <ledger.jsonl> <weights.jsonl> <出力.jsonl> --plan w3-atlas:heavy,w3-atlas:all,w0-source:all
もとの答えの文は変えない。項目の数は、もとの課題と同じ 60 件まで。1 つの答えで 2〜3 回呼ぶ（突き合わせ・聞き直し・選び直し）。
"""

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import atlas_cover  # noqa: E402

TOP = 60
PICK = """課題への答えを仕上げる。「いまの項目」（d で始まる番号）と「足す候補」（a で始まる番号。コードから確かめた事実）から、
答えに載せるものを選び、重要なものから並べる。
- 全部で {top} 件まで。収まるなら、いまの項目は全部残す。収まらないときは、破ったり直し忘れたりしても気づかれないまま壊れるものを優先し、
  課題との関わりの薄いもの・見れば分かるもの・ほかの項目と同じ中身のものから外す。
- いまの項目は番号だけを返す（文は変えない）。足す候補は、課題の求める形の文（日本語で 1〜2 文）に直し、file と func（関数の名前）を付ける。
  候補に書いてあることだけを使う。同じ約束の候補がいくつもあれば、1 つにまとめる。

課題: {task}

いまの項目:
{now}

足す候補:
{cand}
"""
CITED = {k: {"type": "string"} for k in ("id", "file", "func", "claim")}
PICKED = {
    "type": "object",
    "required": ["items"],
    "properties": {
        "items": {"type": "array", "items": {"type": "object", "required": ["id"], "properties": CITED}},
    },
}


def call(system: str, body: str, schema: dict, model: str) -> tuple[dict, float]:
    argv = ["claude", "-p", "--model", model, "--output-format", "json", "--setting-sources", ""]
    argv += ["--strict-mcp-config", "--tools", "", "--json-schema", json.dumps(schema, ensure_ascii=False)]
    if system:
        argv += ["--append-system-prompt", system]
    r = subprocess.run(argv, input=body, capture_output=True, text=True, encoding="utf-8")
    out = json.loads(r.stdout)
    if not out.get("structured_output"):
        raise RuntimeError(str(out)[:300])
    return out["structured_output"], out.get("total_cost_usd") or 0


def one(run: dict, kind: str, task: str, facts: list[dict], model: str) -> dict:
    now = {f"d{i:02d}": x for i, x in enumerate(run["items"])}
    text = "\n".join(f"{i} {x.get('file')} {x.get('func')}: {x.get('claim')}" for i, x in now.items())
    shown = atlas_cover.aliases(facts)
    out, cost = call(atlas_cover.PROMPT, atlas_cover.context(task, text, shown), atlas_cover.SCHEMA, model)
    verdict, missing = atlas_cover.accept(out, shown)
    asked_again = len(missing)
    if missing:
        rest = {a: shown[a] for a in missing}
        out, more = call(atlas_cover.PROMPT, atlas_cover.context(task, text, rest), atlas_cover.SCHEMA, model)
        cost += more
        again, missing = atlas_cover.accept(out, rest)
        verdict |= again
    add = {f"a{a[1:]}": shown[a] for a, v in verdict.items() if v == "add"}
    items = list(now.values())
    kept = list(now)
    if add:
        cand = "\n".join(f"{a} {atlas_cover.text_of(f)}" for a, f in add.items())
        out, more = call("", PICK.format(top=TOP, task=task, now=text, cand=cand), PICKED, model)
        cost += more
        items, kept = [], []
        for x in out["items"]:
            if x["id"] in now and x["id"] not in kept:
                items.append(now[x["id"]])
                kept.append(x["id"])
            elif x["id"] in add and x.get("claim"):
                items.append({k: x.get(k, "") for k in ("file", "func", "claim")})
                kept.append(x["id"])
        items, kept = items[:TOP], kept[:TOP]
    said = {shown[a]["id"]: v for a, v in verdict.items()}
    counts = {k: sum(1 for v in verdict.values() if v == k) for k in atlas_cover.VERDICTS}
    done = {"task": run["task"], "cond": f"{run['cond']}+{kind}", "rep": run["rep"], "items": items, "from": kept}
    return done | {
        "verdicts": counts,
        "asked_again": asked_again,
        "unanswered": len(missing),
        "check_cost": cost,
        "said": said,
    }


def main() -> int:
    p = argparse.ArgumentParser()
    for n in ("tasks", "runs", "ledger", "weights", "out"):
        p.add_argument(n, type=Path)
    p.add_argument("--plan", required=True)
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument("--model", default="sonnet")
    a = p.parse_args()
    read = lambda f: [json.loads(x) for x in f.read_text("utf-8").split("\n") if x.strip()]  # noqa: E731
    tasks, runs, facts = json.loads(a.tasks.read_text("utf-8")), read(a.runs), read(a.ledger)
    heavy = {r["id"] for r in read(a.weights) if r["breaks"]}
    pools = {"all": facts, "heavy": [f for f in facts if f["id"] in heavy]}
    done = {(r["task"], r["cond"], r["rep"]) for r in read(a.out)} if a.out.exists() else set()
    todo = [
        (r, kind)
        for cond, kind in (x.split(":") for x in a.plan.split(","))
        for r in runs
        if r["cond"] == cond and (r["task"], f"{cond}+{kind}", r["rep"]) not in done
    ]
    with ThreadPoolExecutor(a.jobs) as ex, a.out.open("a", encoding="utf-8", newline="\n") as f:
        for r in ex.map(lambda x: one(x[0], x[1], tasks[x[0]["task"]], pools[x[1]], a.model), todo):
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            new = sum(1 for i in r["from"] if i.startswith("a"))
            print(r["task"], r["cond"], r["rep"], r["verdicts"], f"items={len(r['items'])} new={new}", end=" ")
            print(f"again={r['asked_again']} left={r['unanswered']} ${r['check_cost']:.2f}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
