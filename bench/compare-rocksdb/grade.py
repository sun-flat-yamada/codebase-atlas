#!/usr/bin/env python3
"""答えを、どの条件のものか伏せて採点する（LLM の採点者。2 人以上を別々に走らせて比べる）。

使い方: python3 grade.py run <questions.json> <answers.jsonl> <grades.jsonl> --grader <名前> --model <モデル> [--jobs 3]
        python3 grade.py report <questions.json> <answers.jsonl> <grades.jsonl> [--json 出力]
採点者に渡すのは、問い・要点・順番を混ぜた答えだけ。条件の名前・根拠の欄・費用は渡さない。
grade: full = 要点を全部含む（言い回しは問わない）/ partial = 一部 / none = 含まない・わからない・違う
wrong: 要点とはっきり矛盾する主張が 1 つでもあれば true（足りないだけなら false）
"""

import argparse
import hashlib
import json
import re
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROMPT = """RocksDB のソースコードについての問いへの答えを採点する。答えは別々の回答者のもので、順番は意味を持たない。
要点は、ソースコードで確かめた正解である。それぞれの答えに grade と wrong を付ける。
- grade: "full" = 要点を全部含む（言い回し・詳しさは問わない。（）で全部でなくてよいと書いてあればそれに従う）/ "partial" = 要点の一部を含む / "none" = 要点を含まない、わからないと答えた、または中心が違う
- wrong: 要点とはっきり矛盾する主張があれば true。足りないだけ、要点に無いことを足しただけなら false
答えの長さや自信のある書き方で点を変えない。返事は次の JSON の配列だけにする:
[{{"q": "U01", "a": "k3", "grade": "full", "wrong": false}}]

{body}
"""
SCORE = {"full": 1.0, "partial": 0.5, "none": 0.0}


def load_answers(path: Path) -> dict:
    got: dict = defaultdict(dict)
    for r in map(json.loads, path.open(encoding="utf-8")):
        for a in r.get("answers") or []:
            got[a.get("id")][r["cond"]] = a.get("answer") or ""
    return got


def label(qid: str, cond: str) -> str:
    return "k" + hashlib.sha256(f"{qid}:{cond}:blind".encode()).hexdigest()[:4]


def run(a) -> int:
    qs = json.loads(a.questions.read_text("utf-8"))["questions"]
    ans = load_answers(a.answers)
    done = set()
    if a.grades.exists():
        done = {(g["grader"], g["q"], g["cond"]) for g in map(json.loads, a.grades.open(encoding="utf-8"))}
    need = [q for q in qs if any((a.grader, q["id"], c) not in done for c in ans[q["id"]])]

    def one(chunk: list[dict]) -> list[dict]:
        body, back = [], {}
        for q in chunk:
            body.append(f"## {q['id']}: {q['question']}\n要点:\n" + "\n".join(f"- {k}" for k in q["key"]) + "\n答え:")
            for lab, c in sorted((label(q["id"], c), c) for c in ans[q["id"]]):
                back[(q["id"], lab)] = c
                body.append(f"[{lab}] {ans[q['id']][c].strip() or '（空）'}")
        argv = ["claude", "-p", "--model", a.model, "--output-format", "json", "--setting-sources", ""]
        argv += ["--strict-mcp-config", "--tools", ""]
        r = subprocess.run(argv, input=PROMPT.format(body="\n".join(body)), capture_output=True, text=True, encoding="utf-8")
        out = json.loads(r.stdout)
        rows = json.loads(re.search(r"\[\s*\{.*\}\s*\]", out["result"], re.S).group(0))
        cost = (out.get("total_cost_usd") or 0) / max(1, len(rows))
        keep = [x for x in rows if (x["q"], x["a"]) in back and x["grade"] in SCORE]
        return [
            {
                "grader": a.grader, "q": x["q"], "cond": back[(x["q"], x["a"])], "grade": x["grade"],
                "wrong": bool(x["wrong"]), "cost_usd": round(cost, 5),
            }
            for x in keep
        ]  # fmt: skip

    chunks = [need[i : i + 5] for i in range(0, len(need), 5)]
    with ThreadPoolExecutor(a.jobs) as ex, a.grades.open("a", encoding="utf-8", newline="\n") as f:
        for rows in ex.map(one, chunks):
            f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in rows)
            f.flush()
    return 0


def report(a) -> int:
    qs = {q["id"]: q for q in json.loads(a.questions.read_text("utf-8"))["questions"]}
    use: dict = defaultdict(lambda: {"cost": 0.0, "seconds": 0.0, "turns": 0})
    for r in map(json.loads, a.answers.open(encoding="utf-8")):
        use[r["cond"]]["cost"] += r.get("cost_usd") or 0
        use[r["cond"]]["seconds"] += r["seconds"]
        use[r["cond"]]["turns"] += r.get("turns") or 0
    by: dict = defaultdict(dict)
    for g in map(json.loads, a.grades.open(encoding="utf-8")):
        by[(g["cond"], g["q"])][g["grader"]] = g
    out: dict = {}
    for cond in sorted(use):
        row: dict = {k: round(v, 2) for k, v in use[cond].items()}
        for name, pick in {
            "all": lambda q: True,
            "understand_doc": lambda q: q["kind"] == "understand" and q["source"] == "doc",
            "understand_code": lambda q: q["kind"] == "understand" and q["source"] == "code",
            "structure": lambda q: q["kind"] == "structure",
        }.items():
            ids = [i for i, q in qs.items() if pick(q)]
            graders = sorted({g for i in ids for g in by[(cond, i)]})
            row[name] = {
                g: round(sum(SCORE[by[(cond, i)][g]["grade"]] for i in ids if g in by[(cond, i)]) / len(ids), 3)
                for g in graders
            }
            row[name]["wrong"] = {g: sum(by[(cond, i)][g]["wrong"] for i in ids if g in by[(cond, i)]) for g in graders}
        out[cond] = row
    pairs = [v for v in by.values() if len(v) > 1]
    same = sum(len({g["grade"] for g in v.values()}) == 1 for v in pairs)
    out["agreement"] = {"pairs": len(pairs), "same_grade": same}
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if a.json:
        a.json.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["run", "report"])
    p.add_argument("questions", type=Path)
    p.add_argument("answers", type=Path)
    p.add_argument("grades", type=Path)
    p.add_argument("--grader", default="g1")
    p.add_argument("--model", default="opus")
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--json", type=Path)
    a = p.parse_args()
    return run(a) if a.cmd == "run" else report(a)


if __name__ == "__main__":
    raise SystemExit(main())
