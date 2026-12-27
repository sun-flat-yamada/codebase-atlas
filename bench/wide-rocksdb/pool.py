#!/usr/bin/env python3
"""全部の回の答えを 1 つの母集団にまとめ、条件を伏せたままソースで確かめて、網羅・ゆれ・誤りを数える。

使い方: python3 pool.py merge  <課題.json> <runs.jsonl> <pool.jsonl> --task 名        # 同じ中身の項目をまとめる（順番は混ぜる）
        python3 pool.py verify <課題.json> <pool.jsonl> <ソース> <verdicts.jsonl> --grader 名 --model モデル [--share 0.3]
        python3 pool.py check  <課題.json> <runs.jsonl> <ソース> <checks.jsonl> [--per-run 10]   # 答えの項目そのものの抜き取り
        python3 pool.py report <runs.jsonl> <pool.jsonl> <verdicts.jsonl> <checks.jsonl> [--grader 名]
採点者には、どの条件のどの回の答えかを渡さない。
"""

import argparse
import hashlib
import itertools
import json
import random
import re
import statistics as st
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ABOUT = "C++ のコードベース（RocksDB）"
MERGE = """大きな{about}について「{task}」という課題への答えの項目を整理する。
「一覧」はこれまでに集めた項目、「新しい項目」は 1 人の回答者の答えである。新しい項目それぞれについて、
一覧の中に**同じ中身**の項目があればその id を、無ければ "new" を返す。
同じ中身とは、同じ仕組みについての同じ条件・約束・注意点を述べていること（言い回し・詳しさ・結果の書き方の違いは問わない）。
同じ関数の話でも、別の条件や別の約束なら別の項目とする。新しい項目どうしが同じ中身なら、後のほうに "same:<先の番号>" を返す。
返事は JSON の配列だけ: [{{"i": 0, "to": "skip-012"}}, {{"i": 1, "to": "new"}}]

一覧:
{pool}

新しい項目:
{items}
"""
VERIFY = """このフォルダは{about}のソースコード（読むだけ）。下の項目は、課題「{task}」への答えとして集めたものである。
それぞれを、必ずソースを開いて確かめ、verdict と importance を付ける。書いた人の自信や書き方に引きずられない。
- verdict: "ok" = 中心の主張も細部もソースと合う / "minor" = 中心は合うが、細部（名前・条件の一部・結果）に誤りか言い過ぎがある / "wrong" = 中心の主張がソースと合わない、または確かめられない
- importance: 3 = 知らずに直すと、誤ったデータ・クラッシュ・解放済みの参照・誤った状態の返却が起き、その行だけを見ても気付きにくい / 2 = 知っていると直すのに役立つ / 1 = 見れば分かる、または課題とほとんど関係ない
返事は JSON の配列だけ: [{{"id": "…", "verdict": "ok", "importance": 2, "why": "20 字ほど"}}]

{items}
"""


def load(path: Path) -> dict:
    """課題。`_about` は対象の説明で、課題ではない。"""
    return {"_about": ABOUT} | json.loads(path.read_text("utf-8"))


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.open(encoding="utf-8")] if path.exists() else []


def call(prompt: str, model: str, tools: str = "", cwd: Path | None = None) -> tuple[list, float]:
    argv = [
        "claude",
        "-p",
        "--model",
        model,
        "--output-format",
        "json",
        "--setting-sources",
        "",
        "--strict-mcp-config",
        "--tools",
        tools,
    ]
    if tools:
        argv += ["--permission-mode", "dontAsk", "--allowedTools", tools]
    cost = 0.0
    for _ in range(3):
        r = subprocess.run(argv, input=prompt, capture_output=True, text=True, encoding="utf-8", cwd=cwd)
        try:
            out = json.loads(r.stdout)
            cost += out.get("total_cost_usd") or 0
            m = re.search(r"\[\s*\{.*\}\s*\]", out.get("result", ""), re.S)
            if m:
                return json.loads(m.group(0)), cost
        except json.JSONDecodeError:
            pass
    raise RuntimeError(f"no answer: {r.stdout[-300:]} {r.stderr[-300:]}")


def fmt(items: list[dict], key: str) -> str:
    return "\n".join(f"[{x[key]}] {x.get('file')} {x.get('func')}: {x.get('claim')}" for x in items)


def merge(a) -> None:
    tasks = load(a.tasks)
    text = tasks[a.task]
    runs = sorted((r for r in rows(a.runs) if r["task"] == a.task and r["items"]), key=lambda r: (r["cond"], r["rep"]))
    random.Random(20261223).shuffle(runs)
    pool = [p for p in rows(a.pool) if p["task"] == a.task] if a.add else []
    done = {tuple(h[:2]) for p in pool for h in p["hits"]}
    total = 0.0
    for r in (r for r in runs if (r["cond"], r["rep"]) not in done):
        new = [x | {"i": i} for i, x in enumerate(r["items"])]
        got, cost = call(
            MERGE.format(about=tasks["_about"], task=text, pool=fmt(pool, "id") or "（まだ無い）", items=fmt(new, "i")),
            a.model,
        )
        total += cost
        to, byid, placed = {g["i"]: str(g["to"]) for g in got}, {p["id"]: p for p in pool}, {}
        for x in new:
            t = to.get(x["i"], "new")
            p = placed.get(int(t[5:])) if re.fullmatch(r"same:\d+", t) else byid.get(t)
            if p is None:
                p = {
                    "task": a.task,
                    "id": f"{a.task}-{len(pool):03d}",
                    **{k: x.get(k) for k in ("file", "func", "claim")},
                    "hits": [],
                }
                pool.append(p)
            placed[x["i"]] = p
            p["hits"].append([r["cond"], r["rep"], x["i"]])
        print(r["cond"], r["rep"], len(new), "pool", len(pool), round(total, 2), flush=True)
    keep = [p for p in rows(a.pool) if p["task"] != a.task]
    a.pool.write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in keep + pool), "utf-8", newline="\n")


def judge(a, out: Path, todo: dict[str, list[dict]], grader: str) -> None:
    texts = load(a.tasks)
    batches = []
    for task, items in todo.items():
        items.sort(key=lambda x: (x["file"] or "", x["id"]))  # 同じファイルの項目をまとめて、読む量を減らす
        batches += [(task, items[i : i + a.size]) for i in range(0, len(items), a.size)]

    def one(b):
        got, cost = call(
            VERIFY.format(about=texts["_about"], task=texts[b[0]], items=fmt(b[1], "id")),
            a.model,
            "Read,Grep,Glob",
            a.src,
        )
        ids = {x["id"] for x in b[1]}
        return [g | {"task": b[0], "grader": grader} for g in got if g.get("id") in ids], cost

    total = 0.0
    with ThreadPoolExecutor(a.jobs) as ex, out.open("a", encoding="utf-8", newline="\n") as f:
        for got, cost in ex.map(one, batches):
            total += cost
            f.write("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in got))
            f.flush()
            print(len(got), round(total, 2), flush=True)


def pick(key: str, share: float) -> bool:
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < share


def verify(a) -> None:
    done = {(v["grader"], v["id"]) for v in rows(a.verdicts)}
    todo = defaultdict(list)
    for p in rows(a.pool):
        if (a.grader, p["id"]) not in done and pick(p["id"], a.share):
            todo[p["task"]].append(p)
    judge(a, a.verdicts, todo, a.grader)


def check(a) -> None:
    done, todo = {v["id"] for v in rows(a.checks)}, defaultdict(list)
    for r in rows(a.runs):
        key = f"{r['task']}:{r['cond']}:{r['rep']}"
        items = list(enumerate(r["items"] or []))
        for i, x in random.Random(key).sample(items, min(a.per_run, len(items))):
            sid = "X" + hashlib.sha256(f"{key}:{i}".encode()).hexdigest()[:8]
            if sid not in done:
                todo[r["task"]].append(x | {"id": sid})
    judge(a, a.checks, todo, "check")


def mean(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(st.mean(xs), 3) if xs else None


def report(a) -> None:
    runs = [r for r in rows(a.runs) if r["items"]]
    by: dict[str, dict] = defaultdict(dict)
    for v in rows(a.verdicts):
        by[v["id"]][v["grader"]] = v
    names = a.grader.split("+")  # g1+g2 は、2 人とも重要とした項目だけを重要とし、どちらかが誤りとした項目を誤りとする
    verdict = {
        i: {
            "verdict": "wrong" if any(d[n]["verdict"] == "wrong" for n in names) else d[names[0]]["verdict"],
            "importance": min(d[n]["importance"] for n in names),
        }
        for i, d in by.items()
        if all(n in d for n in names)
    }
    pool = [p for p in rows(a.pool) if p["id"] in verdict]
    if a.unknown_to:  # 資料もコードも無い条件が挙げた項目を除く（覚えていたことの分を外して見る）
        pool = [p for p in pool if all(h[0] != a.unknown_to for h in p["hits"])]
    checks = {v["id"]: v for v in rows(a.checks)}
    out = {}
    for task in sorted({r["task"] for r in runs}):
        good = [p for p in pool if p["task"] == task and verdict[p["id"]]["verdict"] != "wrong"]
        key = {p["id"] for p in good if verdict[p["id"]]["importance"] == 3}
        everything = {p["id"] for p in good}
        for cond in sorted({r["cond"] for r in runs if r["task"] == task}):
            rs = [r for r in runs if r["task"] == task and r["cond"] == cond]
            sets = [{p["id"] for p in good if any(h[0] == cond and h[1] == r["rep"] for h in p["hits"])} for r in rs]
            pairs = list(itertools.combinations(sets, 2))
            seen = []
            for r in rs:
                k = f"{task}:{cond}:{r['rep']}"
                seen += [
                    checks[s]
                    for i in range(len(r["items"]))
                    if (s := "X" + hashlib.sha256(f"{k}:{i}".encode()).hexdigest()[:8]) in checks
                ]
            out[f"{task}/{cond}"] = {
                "runs": len(rs),
                "items": mean(len(r["items"]) for r in rs),
                "key_recall": mean(len(s & key) / len(key) for s in sets) if key else None,
                "all_recall": mean(len(s & everything) / len(everything) for s in sets),
                "agree": mean(len(x & y) / len(x | y) for x, y in pairs if x | y),
                "key_agree": mean(len(x & y & key) / len((x | y) & key) for x, y in pairs if (x | y) & key),
                "key_every_run": round(len(set.intersection(*sets) & key) / len(key), 3) if key else None,
                "key_any_run": round(len(set.union(*sets) & key) / len(key), 3) if key else None,
                "wrong_in_pool": mean(
                    mean(1.0 if verdict[p["id"]]["verdict"] == "wrong" else 0.0 for p in given)
                    for r in rs
                    if (
                        given := [
                            p for p in pool if p["task"] == task and [cond, r["rep"]] in [h[:2] for h in p["hits"]]
                        ]
                    )
                ),
                "strict_ok": mean(1.0 if c["verdict"] == "ok" else 0.0 for c in seen),
                "wrong": mean(1.0 if c["verdict"] == "wrong" else 0.0 for c in seen),
                "checked": len(seen),
                "cost": mean(r["cost_usd"] for r in rs),
                "seconds": mean(r["seconds"] for r in rs),
                "compactions": mean(r["compactions"] for r in rs),
                "tokens_in": mean(
                    sum(r["usage"][k] for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens"))
                    for r in rs
                ),
                "files_cited": mean(len({i.get("file") for i in r["items"]}) for r in rs),
            }
        out[f"{task}/_pool"] = {
            "all": len([p for p in pool if p["task"] == task]),
            "good": len(everything),
            "key": len(key),
        }
    others = defaultdict(dict)
    for v in rows(a.verdicts):
        others[v["id"]][v["grader"]] = v
    two = [list(d.values()) for d in others.values() if len(d) == 2]
    if two:
        same = mean(1.0 if (x["verdict"] == "wrong") == (y["verdict"] == "wrong") else 0.0 for x, y in two)
        out["_graders"] = {
            "n": len(two),
            "same_wrong_or_not": same,
            "same_key": mean(1.0 if (x["importance"] == 3) == (y["importance"] == 3) else 0.0 for x, y in two),
        }
    print(json.dumps(out, ensure_ascii=False, indent=1))


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("merge")
    v = sub.add_parser("verify")
    c = sub.add_parser("check")
    r = sub.add_parser("report")
    for s, names in (
        (m, "tasks runs pool"),
        (v, "tasks pool src verdicts"),
        (c, "tasks runs src checks"),
        (r, "runs pool verdicts checks"),
    ):
        for n in names.split():
            s.add_argument(n, type=Path)
    m.add_argument("--task", required=True)
    m.add_argument("--add", action="store_true", help="前の母集団に、まだ入っていない回だけを足す")
    v.add_argument("--grader", default="g1")
    v.add_argument("--share", type=float, default=1.0)
    c.add_argument("--per-run", type=int, default=10)
    r.add_argument("--grader", default="g1")
    r.add_argument("--unknown-to", default="", help="この条件が一度も挙げなかった項目だけで数える")
    for s in (m, v, c):
        s.add_argument("--model", default="sonnet")
    for s in (v, c):
        s.add_argument("--size", type=int, default=20)
        s.add_argument("--jobs", type=int, default=6)
    a = p.parse_args()
    {"merge": merge, "verify": verify, "check": check, "report": report}[a.cmd](a)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
