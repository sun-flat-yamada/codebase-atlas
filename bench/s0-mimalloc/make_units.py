#!/usr/bin/env python3
"""S0: 断面の写しから、ファイルごとの module 単位を決定的に作る（#34）。

本体（atlas_run.py plan）には計画から単位の定義を作る道具がまだ無いので、S0 ではこれで作った。
  python3 -I make_units.py <断面の写し> <解析対象>/codebase-atlas <構成> [--write] [--deps]
- 単位: src/ と include/ の .c・.h のうち、その構成でビルドに入るもの（unbuilt.txt に無いもの）を 1 ファイル 1 単位
- 依存: 断面の中のファイル同士の #include（--deps）。輪があれば数えて出す（S0 の mimalloc は 0）
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

INCLUDE = re.compile(r'^\s*#\s*include\s*[<"]([^">]+)[">]')


def part_of(parts: list[tuple[str, list[str]]], rel: str) -> str:
    for pid, paths in parts:
        if any(rel.startswith(x) for x in paths):
            return pid
    return "root"


def resolve(files: set[str], rel: str, name: str) -> str | None:
    for cand in (str(Path(rel).parent / name), "include/" + name, "src/" + name):
        cand = os.path.normpath(cand)
        if cand in files:
            return cand
    return None


def cycles_of(deps: dict[str, set[str]]) -> list[list[str]]:
    state: dict[str, int] = {}
    found: list[list[str]] = []

    def dfs(u: str, stack: list[str]) -> None:
        state[u] = 1
        stack.append(u)
        for v in sorted(deps[u]):
            if state.get(v) == 1:
                found.append([*stack[stack.index(v) :], v])
            elif not state.get(v):
                dfs(v, stack)
        stack.pop()
        state[u] = 2

    for f in sorted(deps):
        if not state.get(f):
            dfs(f, [])
    return found


def main(argv: list[str]) -> int:
    snap, repo, view = Path(argv[0]), Path(argv[1]), argv[2]
    unbuilt = set((repo.parent / ".git" / "atlas-work" / "views" / view / "unbuilt.txt").read_text(encoding="utf-8").split())
    model = json.loads((repo / "01-plan" / "plan" / "model.json").read_text(encoding="utf-8"))
    parts = [(p["id"], p["paths"]) for p in model["partitions"]]
    all_files = sorted(str(p.relative_to(snap)) for p in snap.rglob("*") if p.suffix in (".c", ".h") and p.is_file())
    files = [f for f in all_files if f.split("/", 1)[0] in ("src", "include") and f not in unbuilt]
    fileset = set(files)
    deps: dict[str, set[str]] = {}
    for f in files:
        found = set()
        for line in (snap / f).read_text(encoding="utf-8", errors="replace").splitlines():
            m = INCLUDE.match(line)
            if m and (r := resolve(fileset, f, m.group(1))) and r != f:
                found.add(r)
        deps[f] = found
    cycles = cycles_of(deps)
    print(f"files {len(files)} cycles {len(cycles)}", file=sys.stderr)
    for c in cycles[:10]:
        print("  cycle: " + " -> ".join(c), file=sys.stderr)
    if "--write" not in argv:
        return 0
    out = repo / "01-plan" / "units"
    out.mkdir(parents=True, exist_ok=True)
    for f in files:
        name = "mod/" + f
        spec = {
            "unit": name,
            "part": part_of(parts, f),
            "type": "module",
            "key": "module:" + f,
            "prefix": ["01-plan/rules/conventions.md"],
            "prompt": "01-plan/prompts/module.md",
            "sources": [{"path": f, "start": 1, "end": len((snap / f).read_text(encoding="utf-8", errors="replace").splitlines())}],
            "view": view,
            "presence": "rel || dbg-secure",
            "configs": ["rel", "dbg-secure"],
            "depends_on": sorted("mod/" + d for d in deps[f]) if "--deps" in argv else [],
            "budget_tokens": 24000,
        }
        slug = re.sub(r"[^A-Za-z0-9._-]+", "__", name)
        (out / f"{slug}.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.exit(main(sys.argv[1:]))
