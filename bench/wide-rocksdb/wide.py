#!/usr/bin/env python3
"""範囲の全体に渡る課題を、狭い作業記憶で、同じ条件で何回もやらせる。

使い方: python3 wide.py <課題.json> <対象ファイル.txt> <条件のフォルダ> <出力のフォルダ> [--reps 4] [--jobs 6] [--only 条件,…] [--task 名,…]
条件のフォルダの中の 1 フォルダが 1 条件（how.txt・allowed.txt は compare-rocksdb/qa.py と同じ）。
作業記憶は --window トークンに絞る（あふれると自動で圧縮される）。1 回の記録（stream-json）を <課題>.<条件>.<回>.jsonl に残し、
同じ組は走らせ直さない。まとめは <出力>/runs.jsonl。
"""

import argparse
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ABOUT = "C++ のコードベース（RocksDB）"
PROMPT = """あなたは、大きな {about}を保守する人を手伝う。

{how}

対象の範囲は次の {n} ファイルの全部である:
{files}

課題: {task}

決まり:
- 範囲の全部のファイルを考えに入れる。どのファイルが済んだかを自分で管理する。
- 確かめたことだけを書く。一般の知識だけで書かない。
- 1 件は日本語で 1〜2 文。具体的に（名前・条件・結果）。場所はソースのファイルと関数の名前で書く。
- 最大 {top} 件。重要なものから並べる。資料の名前や、資料を作った道具のことは書かない。
- 最後の返事は次の形の JSON の配列だけにする（前後に文を付けない）:
  [{{"file": "<ファイルのパス>", "func": "<関数の名前>", "claim": "…"}}]
"""


def items(text: str) -> list | None:
    m = re.search(r"\[\s*\{.*\}\s*\]", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        return None


def summarize(path: Path) -> dict:
    """1 回の記録から、使った量・あふれ（圧縮）・読んだファイルと答えを取り出す。"""
    peak, compactions, reads, tools, final, seen = 0, 0, set(), {}, {}, set()
    for line in path.open(encoding="utf-8"):
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "system" and ev.get("subtype") == "compact_boundary":
            compactions += 1
        if ev.get("type") == "assistant":
            msg = ev["message"]
            u = msg.get("usage") or {}
            peak = max(
                peak,
                sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")),
            )
            for c in msg.get("content") or []:
                if c.get("type") == "tool_use" and c["id"] not in seen:
                    seen.add(c["id"])
                    tools[c["name"]] = tools.get(c["name"], 0) + 1
                    if c["name"] == "Read":
                        reads.add(c["input"].get("file_path", ""))
        if ev.get("type") == "result":
            final = ev
    task, cond, rep = path.name.removesuffix(".jsonl").split(".")
    usage = {
        k: sum((m.get(k) or 0) for m in (final.get("modelUsage") or {}).values())
        for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "outputTokens")
    }
    row = {
        "task": task,
        "cond": cond,
        "rep": int(rep),
        "cost_usd": final.get("total_cost_usd"),
        "turns": final.get("num_turns"),
    }
    row |= {
        "seconds": round((final.get("duration_ms") or 0) / 1000),
        "peak": peak,
        "compactions": compactions,
        "tools": tools,
    }
    return row | {"usage": usage, "reads": sorted(reads), "items": items(final.get("result", ""))}


def run(cond: Path, task: str, rep: int, a, text: str, files: list[str]) -> str:
    out = a.out / f"{task}.{cond.name}.{rep}.jsonl"
    if out.exists() and summarize(out)["items"]:
        return f"{out.name} skip"
    extra = (cond / "allowed.txt").read_text("utf-8").split("\n") if (cond / "allowed.txt").exists() else []
    allowed = ["Read", "Grep", "Glob", *[x for x in extra if x.strip()]]
    argv = ["claude", "-p", "--model", a.model, "--output-format", "stream-json", "--verbose", "--setting-sources", ""]
    argv += ["--strict-mcp-config", "--permission-mode", "dontAsk", "--max-budget-usd", str(a.cap)]
    argv += ["--tools", ",".join(dict.fromkeys(x.split("(")[0] for x in allowed)), "--allowedTools", ",".join(allowed)]
    env = os.environ | {
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(max(a.window, 100000)),
        "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "90",
    }
    env |= {
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(a.window),
        "CLAUDE_CODE_DISABLE_1M_CONTEXT": "1",
        "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS": str(a.read_max),
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",
    }
    prompt = PROMPT.format(
        how=(cond / "how.txt").read_text("utf-8").strip(),
        n=len(files),
        files="\n".join(files),
        task=text,
        about=a.about,
        top=a.top,
    )
    t = time.time()
    with out.open("w", encoding="utf-8", newline="\n") as f:
        subprocess.run(
            argv, input=prompt, stdout=f, stderr=subprocess.STDOUT, text=True, encoding="utf-8", cwd=cond, env=env
        )
    s = summarize(out)
    return f"{out.name} ${s['cost_usd']} {time.time() - t:.0f}s peak={s['peak']} compact={s['compactions']} items={len(s['items'] or [])}"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("tasks", type=Path)
    p.add_argument("files", type=Path)
    p.add_argument("conds", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--reps", type=int, default=4)
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument("--only", default="")
    p.add_argument("--task", default="")
    p.add_argument("--window", type=int, default=60000)
    p.add_argument("--read-max", type=int, default=25000, help="1 回の Read で返るトークンの上限")
    p.add_argument("--top", type=int, default=60)
    p.add_argument("--cap", type=float, default=2.0)
    p.add_argument("--model", default="sonnet")
    a = p.parse_args()
    a.out = a.out.resolve()
    a.out.mkdir(parents=True, exist_ok=True)
    tasks, files = json.loads(a.tasks.read_text("utf-8")), a.files.read_text("utf-8").split()
    a.about = tasks.pop("_about", ABOUT)
    conds = [
        c.resolve() for c in sorted(a.conds.iterdir()) if c.is_dir() and (not a.only or c.name in a.only.split(","))
    ]
    # 回ごとに条件を回して走らせる（時間帯の偏りを 1 つの条件に寄せない）
    todo = [
        (c, t, r) for r in range(1, a.reps + 1) for t in tasks if not a.task or t in a.task.split(",") for c in conds
    ]
    with ThreadPoolExecutor(a.jobs) as ex:
        for line in ex.map(lambda x: run(*x, a, tasks[x[1]], files), todo):
            print(line, flush=True)
    rows = [summarize(f) for f in sorted(a.out.glob("*.*.*.jsonl"))]
    (a.out / "runs.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), "utf-8", newline="\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
