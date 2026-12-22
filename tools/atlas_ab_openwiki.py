#!/usr/bin/env python3
"""atlas_ab_openwiki.py — OpenWiki を A/B（tools/atlas_ab.py。#30）の方式の 1 つとして走らせる包み（#142・D27）。

OpenWiki（https://github.com/langchain-ai/openwiki。MIT）は、リポジトリから wiki（OKF v0.3）を作り、git の差分で
更新する外部の道具。codebase-atlas は同梱も依存もしない。比べる相手として、同じ問題ファイルで答えさせる。

方式ファイルの例（docs/optional-tools.md）:

    {"arms": {
      "atlas":    {"cmd": ["python3", "arm_atlas.py"]},
      "openwiki": {"cmd": ["python3", "codebase-atlas/tool/tools/atlas_ab_openwiki.py"],
                   "env": {"OPENWIKI_REPO": "/work/subject", "OPENWIKI_TELEMETRY_DISABLED": "1"}}}}

決まり:
- 問題 1 つを標準入力の JSON で受け、`openwiki -p "<問題>"` を題材の作業ツリー（OPENWIKI_REPO）で 1 回走らせる。
  wiki は前もって `openwiki --init`（または `--update`）で題材の断面に合わせておく（この包みは作らない）。
- 答えの文から、題材に実在するファイルのパス（`path`・`path:行`）を出てきた順に `files` にし、
  バッククォートの中のパスでない語を `symbols` にする。presence は答えない（OpenWiki は構成を持たない）。
- OpenWiki は利用量を返さないので `usage` は空（費用は A/B の表で「—」になる。所要時間は atlas_ab が測る）。
- 失敗（コマンドが無い・終了コードが 0 でない）は終了コード 1（atlas_ab がその回を失敗として数える）。

環境変数: OPENWIKI_REPO（必須）・OPENWIKI_CMD（既定 openwiki。空白区切りで引数も書ける）・
OPENWIKI_TIMEOUT（秒。既定 1800）。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_unit  # noqa: E402

PATH_RE = re.compile(r"(?<![\w./-])((?:[\w.-]+/)*[\w.-]+\.[A-Za-z0-9]+)(?::\d+(?:-\d+)?)?")
TICK_RE = re.compile(r"`([^`\n]+)`")
SYMBOL_RE = re.compile(r"^[A-Za-z_][\w:.~]*(?:\(\))?$")


def parse_answer(text: str, repo: Path) -> dict:
    files: list[str] = []
    for m in PATH_RE.finditer(text):
        rel = m.group(1).removeprefix("./")
        if rel not in files and (repo / rel).is_file():
            files.append(rel)
    symbols: list[str] = []
    for m in TICK_RE.finditer(text):
        word = m.group(1).strip()
        if PATH_RE.fullmatch(word) or "/" in word or not SYMBOL_RE.match(word):
            continue
        word = word.removesuffix("()")
        if word not in symbols:
            symbols.append(word)
    return {"files": files, "symbols": symbols, "usage": {}}


def main() -> int:
    try:
        question = json.load(sys.stdin)
        repo = Path(os.environ["OPENWIKI_REPO"])
    except (KeyError, json.JSONDecodeError) as e:
        print(f"error: 入力か OPENWIKI_REPO がありません: {e}", file=sys.stderr)
        return 2
    cmd = [*shlex.split(os.environ.get("OPENWIKI_CMD", "openwiki")), "-p", str(question.get("prompt", ""))]
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=float(os.environ.get("OPENWIKI_TIMEOUT", "1800")),
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"error: openwiki を走らせられません: {e}", file=sys.stderr)
        return 1
    if proc.returncode != 0:
        print(proc.stderr.strip()[-2000:], file=sys.stderr)
        return 1
    json.dump(parse_answer(proc.stdout, repo), sys.stdout, ensure_ascii=False)
    print()
    return 0


if __name__ == "__main__":
    atlas_unit.utf8_stdio()
    sys.exit(main())
