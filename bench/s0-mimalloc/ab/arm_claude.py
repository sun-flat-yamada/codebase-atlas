#!/usr/bin/env python3
"""atlas_ab.py の方式の 1 つ（#30）: 問題を claude -p に解かせ、答えと利用量を JSON で返す。

環境変数:
  AB_TARGET     解析対象の作業ツリー（codebase-atlas/ を含んでよい）
  AB_KNOWLEDGE  on なら AI 用ナレッジ（codebase-atlas/ai-knowledge）も読ませる。off ならコードだけ
  AB_MODEL      モデル（既定 sonnet）
  AB_WORK       題材の写しを置く場所
どちらの方式も、題材の写し（git 管理のファイルだけ。codebase-atlas/ は除く）を作業ディレクトリにし、読む道具だけを渡す。
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SCHEMA = {
    "type": "object",
    "required": ["files", "symbols"],
    "additionalProperties": False,
    "properties": {
        "files": {"type": "array", "items": {"type": "string"}, "description": "リポジトリの根からの相対パス。確かな順"},
        "symbols": {"type": "array", "items": {"type": "string"}, "description": "関数の名前だけ（括弧や説明は付けない）"},
    },
}
SYSTEM = (
    "C のリポジトリについての質問に答える。作業ディレクトリがリポジトリの根。読む道具で確かめてから、"
    "出力スキーマの JSON だけを返す。質問が求めたものだけを挙げ、推測で足さない。"
)
KNOWLEDGE = "このリポジトリを調べた記録が ai-knowledge/ にある（入口は ai-knowledge/AGENTS.md）。まずそれを読んで当たりを付ける。"


def prepare(target: Path, knowledge: bool) -> Path:
    root = Path(os.environ["AB_WORK"]) / ("with-knowledge" if knowledge else "code-only")
    if not root.is_dir():
        tmp = root.with_name(f"{root.name}.{os.getpid()}")
        names = subprocess.run(["git", "ls-files", "-z"], cwd=target, capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", check=True).stdout
        for rel in names.split("\0"):
            if not rel or rel.startswith("codebase-atlas/"):
                continue
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(target / rel, tmp / rel)
        if knowledge:
            shutil.copytree(target / "codebase-atlas" / "ai-knowledge", tmp / "ai-knowledge")
        tmp.rename(root)
    return root


def main() -> None:
    q = json.loads(sys.stdin.buffer.read())
    knowledge = os.environ.get("AB_KNOWLEDGE", "off") == "on"
    cwd = prepare(Path(os.environ["AB_TARGET"]), knowledge)
    proc = subprocess.run(
        ["claude", "-p", "--model", os.environ.get("AB_MODEL", "sonnet"), "--output-format", "json"]
        + ["--tools", "Read,Grep,Glob", "--allowedTools", "Read(./**),Grep,Glob", "--setting-sources", ""]
        + ["--max-turns", "40", "--system-prompt", SYSTEM + (KNOWLEDGE if knowledge else "")]
        + ["--json-schema", json.dumps(SCHEMA)],
        input=q["prompt"],
        capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        cwd=cwd,
    )
    res = json.loads(proc.stdout) if proc.stdout.strip() else {}
    if res.get("is_error") or not res.get("structured_output"):
        sys.exit(f"claude が失敗しました: {json.dumps(res, ensure_ascii=False)[:400]}{proc.stderr[:300]}")
    u = res.get("usage", {})
    keys = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    usage = {k: u.get(k) for k in keys} | {"cost_usd": res.get("total_cost_usd")}
    print(json.dumps({**res["structured_output"], "usage": usage, "num_turns": res.get("num_turns")}, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    main()
