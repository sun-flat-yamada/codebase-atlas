#!/usr/bin/env python3
"""gn の compile_commands.json から、解析対象の断面の写しを読む compile_commands.json を作る（#34 S1）。

  python3 compdb.py <src/out/構成> <断面の写し> <出力先のフォルダ> [単独で読ませるヘッダ]...

gn gen は Chromium の作業ツリー（src/）で動かし、解析対象の断面にはその一部（mojo・ipc・ipcz）だけがある。そこで、
断面にあるファイルの翻訳単位だけを残し、src/ より先に断面を探させる。生成ヘッダ・base・libc++ は src/ のものを読む。
テストと fuzzer の翻訳単位は、生成物をそろえていないので外す。断面の中の翻訳単位が読まないヘッダ（使うのは断面の外）は、
同じ場所の翻訳単位のフラグで単独で読ませる。
"""

import json
import re
import shlex
import sys
from pathlib import Path

SKIP = re.compile(r"(^|[/_])(tests?|fuzz\w*|\w*test_support\w*|\w*unittest\w*|\w*perftest\w*|\w*fuzzer\w*)([/._]|$)")


def main(out: Path, snap: Path, dest: Path, headers: list[str]) -> None:
    out, snap = out.resolve(), snap.resolve()
    picked = []
    for entry in json.loads((out / "compile_commands.json").read_text("utf-8")):
        rel = entry["file"].removeprefix("../../")
        if not (snap / rel).is_file() or SKIP.search(rel):
            continue

        command = re.sub(r"-I\.\./\.\.(/\S*)?(?=\s)", lambda m: include_dir(m, snap), entry["command"])
        picked.append(
            {
                "directory": entry["directory"],
                "file": str(snap / rel),
                "command": command.replace(f"../../{rel}", shlex.quote(str(snap / rel))),
            }
        )
    for rel in headers:
        near = next(e for e in picked if Path(e["file"]).is_relative_to((snap / rel).parent))
        command = near["command"].replace(shlex.quote(near["file"]), f"-x c++ {shlex.quote(str(snap / rel))}")
        picked.append({**near, "file": str(snap / rel), "command": command})
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "compile_commands.json").write_text(json.dumps(picked, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(picked)} 翻訳単位 → {dest}")


def include_dir(m: re.Match, snap: Path) -> str:
    sub = (m[1] or "").lstrip("/")
    return f"{shlex.quote(f'-I{snap / sub}')} {m[0]}" if (snap / sub).is_dir() else m[0]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    main(*(Path(a) for a in sys.argv[1:4]), sys.argv[4:])
