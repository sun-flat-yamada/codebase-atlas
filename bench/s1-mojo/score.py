#!/usr/bin/env python3
"""S1（Chromium の mojo）の答え合わせ（#34）。

採点の中身は s0-rocksdb/score.py と同じで、要点の表と隔離した文書だけが違う。

使い方: python3 -I score.py <解析対象のリポジトリ> <answer-key> <断面の写し>
        [--surface 一覧] [--candidates 出力] [--json 出力]
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCS = {  # propositions.json の 2 列目
    "csys": ["public/c/system/README.md"],
    "cppsys": ["public/cpp/system/README.md"],
    "plat": ["public/cpp/platform/README.md"],
    "bind": ["public/cpp/bindings/README.md"],
    "core": ["core/README.md", "core/embedder/README.md"],
}


def main(argv: list[str]) -> int:
    spec = importlib.util.spec_from_file_location("s0_score", HERE.parent / "s0-rocksdb" / "score.py")
    score = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(score)
    score.HERE = HERE
    score.chapter_docs = lambda key: {ch: [key / "mojo" / d for d in docs] for ch, docs in DOCS.items()}
    return score.main(argv)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.exit(main(sys.argv[1:]))
