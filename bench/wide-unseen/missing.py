#!/usr/bin/env python3
"""書き終えた答えに足りないものを、答えとは別の一覧にする。4 つの作り方を同じ形にそろえる（#260 の測定用）。

  python3 missing.py weigh <tasks.json> <ledger.jsonl> <weights.jsonl>
  python3 missing.py facts <tasks.json> <runs.jsonl> <ledger.jsonl> <weights.jsonl> <出力.jsonl> [--said <cover.py の出力>]
  python3 missing.py ask   <tasks.json> <runs.jsonl> <出力.jsonl>          # 資料もソースも渡さない。件数の上限は facts と同じ
  python3 missing.py plan  <tasks.json> <runs.jsonl> <出力.jsonl> <dir>    # ソースを読み直させる課題（wide.py 用）を作る
facts は、選んだ事実をそのまま全部並べた一覧（chosen）も書く。
"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cover  # noqa: I001  （tools/ を探す場所に足すので、先に読む）
import atlas_analysis
import atlas_cover
import atlas_weight

COND, TASK = "w3-atlas", "contract"
ITEM = {k: {"type": "string"} for k in ("file", "func", "claim")}
LIST = {
    "type": "object",
    "required": ["items"],
    "properties": {"items": {"type": "array", "items": {"type": "object", "required": [*ITEM], "properties": ITEM}}},
}
MORE = """{task}

この課題には、すでに下の答えがある。**答えに無い、重要な項目だけ**を挙げる。同じ中身のものは挙げない。

いまの答え:
{now}
"""
ASK = """{about}について、課題への答えに漏れが無いかを確かめる。資料もソースも渡さない。分かる範囲で、最大 {n} 件、重要なものから挙げる。
1 件は日本語で 1〜2 文。file はファイルのパス、func は関数の名前。

課題: {more}"""


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text("utf-8").split("\n") if x.strip()] if path.exists() else []


def drafts(path: Path) -> list[dict]:
    return sorted((r for r in rows(path) if (r["task"], r["cond"]) == (TASK, COND)), key=lambda r: r["rep"])


def answer(run: dict) -> str:
    return "\n".join(f"- {x.get('file')} {x.get('func')}: {x.get('claim')}" for x in run["items"])


def as_item(f: dict) -> dict:
    return {"file": f["refs"][0]["path"], "func": f"{f['refs'][0]['start']} 行", "claim": f["claim"]}


def add(path: Path, new: list[dict]) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new))
    for r in new:
        print(r["cond"], r["rep"], f"items={len(r['items'])} ${r['cost_usd']:.2f}", r.get("verdicts", ""))


def weigh(a) -> None:
    out: dict[str, dict] = {}
    cost = 0.0
    for batch in atlas_weight.batches(rows(a.ledger), atlas_analysis.DEFAULT_BUDGET_TOKENS):
        shown = [f for f in atlas_weight.attach(rows(a.ledger), out) if f.get("breaks")]
        body, names = atlas_weight.context(batch, sorted(shown, key=lambda f: f["rank"])[: atlas_weight.EXAMPLES])
        got, more = cover.call(atlas_weight.PROMPT, body, atlas_weight.SCHEMA, a.model)
        out |= atlas_weight.accept(got, names, a.model)
        cost += more
    a.weights.write_text(atlas_weight.dump(out), encoding="utf-8", newline="\n")
    print(sum(1 for r in out.values() if r["breaks"]), "/", len(out), f"${cost:.2f}")


def facts(a) -> None:
    ranked = [f for f in atlas_weight.attach(rows(a.ledger), {r["id"]: r for r in rows(a.weights)}) if f.get("breaks")]
    ranked.sort(key=lambda f: (f["rank"], f["id"]))
    said = {r["rep"]: r for r in rows(a.said) if r["cond"] == f"{COND}+heavy"} if a.said else {}
    text = json.loads(a.tasks.read_text("utf-8"))[TASK]

    def one(run: dict) -> dict:
        if run["rep"] in said:
            verdict, cost = said[run["rep"]]["said"], said[run["rep"]]["check_cost"]
        else:
            shown = atlas_cover.aliases(ranked)
            verdict, cost, left = {}, 0.0, shown
            for _ in range(2):
                body = atlas_cover.context(text, answer(run), left)
                got, more = cover.call(atlas_cover.PROMPT, body, atlas_cover.SCHEMA, a.model)
                cost += more
                mine, missing = atlas_cover.accept(got, left)
                verdict |= {shown[k]["id"]: v for k, v in mine.items()}
                left = {k: shown[k] for k in missing}
                if not left:
                    break
        counts = {k: sum(1 for v in verdict.values() if v == k) for k in atlas_cover.VERDICTS}
        items = [as_item(f) for f in ranked if verdict.get(f["id"]) == "add"]
        return {"task": TASK, "cond": "+facts", "rep": run["rep"], "items": items, "cost_usd": cost, "verdicts": counts}

    with ThreadPoolExecutor(3) as ex:
        add(a.out, list(ex.map(one, drafts(a.runs))))
    chosen = {"task": TASK, "cond": "+chosen", "rep": 1, "items": [as_item(f) for f in ranked], "cost_usd": 0.0}
    add(a.out, [chosen])


def ask(a) -> None:
    tasks = json.loads(a.tasks.read_text("utf-8"))
    size = {r["rep"]: len(r["items"]) for r in rows(a.out) if r["cond"] == "+facts"}

    def one(run: dict) -> dict:
        n = size[run["rep"]]
        more = MORE.format(task=tasks[TASK], now=answer(run))
        got, cost = cover.call("", ASK.format(about=a.about, n=n, more=more), LIST, a.model)
        return {"task": TASK, "cond": "+ask", "rep": run["rep"], "items": got["items"][:n], "cost_usd": cost}

    with ThreadPoolExecutor(3) as ex:
        add(a.out, list(ex.map(one, drafts(a.runs))))


def plan(a) -> None:
    tasks = json.loads(a.tasks.read_text("utf-8"))
    size = {r["rep"]: len(r["items"]) for r in rows(a.out) if r["cond"] == "+facts"}
    for run in drafts(a.runs):
        one = {"_about": tasks.get("_about", a.about), f"reread{run['rep']}": ""}
        one[f"reread{run['rep']}"] = MORE.format(task=tasks[TASK], now=answer(run))
        path = a.dir / f"reread{run['rep']}.json"
        path.write_text(json.dumps(one, ensure_ascii=False), encoding="utf-8", newline="\n")
        print(path.name, size[run["rep"]])


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, names in (
        ("weigh", "tasks ledger weights"),
        ("facts", "tasks runs ledger weights out"),
        ("ask", "tasks runs out"),
        ("plan", "tasks runs out dir"),
    ):
        s = sub.add_parser(name)
        for n in names.split():
            s.add_argument(n, type=Path)
        s.add_argument("--model", default="sonnet")
        s.add_argument("--said", type=Path)
        s.add_argument("--about", default="コードベース")
    a = p.parse_args()
    {"weigh": weigh, "facts": facts, "ask": ask, "plan": plan}[a.cmd](a)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
