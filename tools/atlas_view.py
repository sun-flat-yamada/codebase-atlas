#!/usr/bin/env python3
"""構成ビューの生成器（#35。docs/designs/configuration-views.md）。Python の標準ライブラリだけ。

構成ごとの compile_commands.json の翻訳単位ごとに pp-trace を動かし、コンパイラ自身が判定した
「通らなかった範囲」を元のファイルの行で集める。正本は小さな JSON（skipped.json・include-variance.json・
unknown.json・unbuilt.txt）で、ファイルの写し（構成ビュー本体）は --materialize を付けたときだけ作る。

    python3 tools/atlas_view.py build --compile-commands <dir|json> --source <断面の写し> --config <構成名> --out <dir>
    python3 tools/atlas_view.py presence --out <dir> --configs <構成名>... > presence.json
    python3 tools/atlas_view.py ts-build --defines <表.json> --source <断面の写し> --config <構成名> --out <dir>

TypeScript のビルド時定数（#145）は `ts-build` で同じ形の正本を作る（定数の表と枝の決め方は tools/atlas_tsconst.py）。

決まり:
- **ディレクティブの行は残す。** pp-trace の範囲は `#elif`・`#else`・`#endif` の行を両端に含むが、ディレクティブの行
  （継続行を含む）は通らない行に数えない。
- **確定できない翻訳単位は使わない（fail-closed）。** 終了コードが 0 でない翻訳単位（`#include` の解決に 1 件でも
  失敗したものを含む）の結果は捨て、`unknown.json` に理由を書く。
  それらからしか見えなかったファイルも UNKNOWN（`GP-5`）。
- **ヘッダは、それを読む翻訳単位すべてで通らない行だけを空白にする。** 翻訳単位で食い違う行は `include-variance.json`。
- 生成ヘッダが無いと `#include` の解決に失敗する。先に作っておく（CMake の生成ターゲット・Kconfig の `make prepare`。
  docs/analysis-devcontainer.md）。
"""

from __future__ import annotations

import argparse
import codecs
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_tsconst  # noqa: E402
import atlas_unit  # noqa: E402
import atlas_units  # noqa: E402

PP_TRACE_ENV = "ATLAS_PP_TRACE"
SOURCE_EXTS = frozenset(".c .cc .cpp .cxx .c++ .m .mm .h .hh .hpp .hxx .h++ .inl .ipp .tcc".split())
# compile_commands.json のコマンドのうち、前処理の判定に要らない・害のある引数（出力・依存ファイル）
DROP_WITH_VALUE = frozenset("-o -MF -MT -MQ -Xclang".split())
DROP_FLAGS = frozenset("-c -M -MM -MD -MMD -MG -MP -S -E".split())
RANGE_RE = re.compile(r'^\s*Range: \["(.+):(\d+):\d+", "(.+):(\d+):\d+"\]')
LOC_RE = re.compile(r'^\s*Loc: "(.+):\d+:\d+"')
DIRECTIVE_RE = re.compile(r"^\s*#")


class ViewError(Exception):
    pass


def entry_argv(entry: dict) -> list[str]:
    """compile_commands.json の 1 項目から、pp-trace の `--` の後ろに渡すフラグ。"""
    argv = list(entry["arguments"]) if "arguments" in entry else shlex.split(entry["command"])
    out: list[str] = []
    skip = False
    src = os.path.normpath(os.path.join(entry["directory"], entry["file"]))
    for arg in argv[1:]:  # 先頭はコンパイラ
        if skip:
            skip = False
            continue
        if arg in DROP_WITH_VALUE:
            skip = True
            continue
        if arg in DROP_FLAGS or any(arg.startswith(f) and len(arg) > len(f) for f in ("-o", "-MF", "-MT", "-MQ")):
            continue  # -ofoo.o・-MFfoo.d のように値をつなげた形も外す
        if os.path.normpath(os.path.join(entry["directory"], arg)) == src:
            continue
        out.append(arg)
    return out


def run_tu(entry: dict) -> dict:
    """1 つの翻訳単位で pp-trace を動かし、通らなかった範囲と、読んだファイルを返す。"""
    pp = shlex.split(os.environ.get(PP_TRACE_ENV, "pp-trace"))
    src = os.path.normpath(os.path.join(entry["directory"], entry["file"]))
    argv = [*pp, "--callbacks=FileChanged,SourceRangeSkipped", src, "--", *entry_argv(entry)]
    try:
        proc = subprocess.run(argv, cwd=entry["directory"], capture_output=True, text=True, errors="replace")
    except FileNotFoundError as e:
        raise ViewError(f"pp-trace が見つかりません（{PP_TRACE_ENV} で指定できます）: {pp[0]}") from e
    skipped: list[tuple[str, int, int]] = []
    entered: dict[str, int] = {}  # ファイル → この翻訳単位で読み込んだ回数（同じヘッダを 2 回読むこともある）
    loc = ""
    for line in proc.stdout.splitlines():
        m = RANGE_RE.match(line)
        if m and m.group(1) == m.group(3):
            skipped.append((os.path.normpath(m.group(1)), int(m.group(2)), int(m.group(4))))
            continue
        m = LOC_RE.match(line)
        if m:
            loc = m.group(1)
        elif line.strip() == "Reason: EnterFile" and loc and not loc.startswith("<"):
            path = os.path.normpath(loc)
            entered[path] = entered.get(path, 0) + 1
    entered.setdefault(src, 1)
    reason = ""
    if proc.returncode != 0:
        errors = [x for x in proc.stderr.splitlines() if "error" in x]
        reason = (errors or proc.stderr.splitlines() or [""])[0].strip()[:300]
    return {"tu": src, "exit": proc.returncode, "reason": reason, "skipped": skipped, "entered": entered}


def directive_lines(lines: list[str]) -> set[int]:
    """ディレクティブの行（1 始まり。\\ で続く行も含む）。"""
    out: set[int] = set()
    cont = False
    for n, text in enumerate(lines, 1):
        if cont or DIRECTIVE_RE.match(text):
            out.add(n)
            cont = text.rstrip("\r\n").endswith("\\")
        else:
            cont = False
    return out


def to_ranges(lines: set[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in sorted(lines):
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def rel_to(root: Path, path: str) -> str | None:
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except ValueError:
        return None  # 断面の外（システムのヘッダ・生成物の置き場）


def build(entries: list[dict], source: Path, jobs: int = 0, exclude: Path | None = None) -> dict:
    """翻訳単位ごとの結果を重ね、構成の正本（skipped・variance・unknown・unbuilt）を作る。"""
    root = source.resolve()
    outside = exclude.resolve() if exclude is not None else None
    with ThreadPoolExecutor(max_workers=jobs or os.cpu_count() or 1) as pool:
        results = list(pool.map(run_tu, entries))
    seen_ok: dict[str, int] = {}  # 成功した翻訳単位のうち、そのファイルを読んだ数
    skip_count: dict[str, dict[int, int]] = {}  # ファイル → 行 → 通らなかった翻訳単位の数
    unknown, seen_failed = [], set()
    line_cache: dict[str, list[str]] = {}

    def lines_of(rel: str) -> list[str]:
        if rel not in line_cache:
            line_cache[rel] = atlas_unit.inspect_source((root / rel).read_bytes()).lines  # 行の分け方をそろえる（#85）
        return line_cache[rel]

    for r in sorted(results, key=lambda x: x["tu"]):
        entered = {rel: n for f, n in r["entered"].items() if (rel := rel_to(root, f))}
        rels = set(entered)
        if r["exit"] != 0:
            tu = rel_to(root, r["tu"]) or r["tu"]
            unknown.append({"tu": tu, "exit": r["exit"], "reason": r["reason"]})
            seen_failed |= rels
            continue
        for rel in rels:
            seen_ok[rel] = seen_ok.get(rel, 0) + 1
        hits: dict[str, dict[int, int]] = {}  # ファイル → 行 → この翻訳単位で通らなかった回数
        for path, start, end in r["skipped"]:
            rel = rel_to(root, path)
            if rel is None:
                continue
            keep = directive_lines(lines_of(rel))
            row = hits.setdefault(rel, {})
            for n in range(start, end + 1):
                if n not in keep:
                    row[n] = row.get(n, 0) + 1
        for rel, row in hits.items():
            # 2 回読んだヘッダは、2 回とも通らなかった行だけをこの翻訳単位で通らない行とする
            counts = skip_count.setdefault(rel, {})
            for n, c in row.items():
                if c >= entered.get(rel, 1):
                    counts[n] = counts.get(n, 0) + 1
    skipped, variance = [], {}
    # 失敗した翻訳単位は途中で止まるので、読むはずだったファイルも #include をたどって足す（#if は見ない＝多めに見る）
    if seen_failed:
        seen_failed |= include_closure(root, seen_failed, lines_of)
    # 失敗した翻訳単位も読んだファイルは、その翻訳単位で通ったかが分からない。成功した翻訳単位だけの結果で
    # 「通らない」と言わず、UNKNOWN にする（GP-5。#168）
    for rel in sorted(set(skip_count) - seen_failed):
        always = {n for n, c in skip_count[rel].items() if c >= seen_ok.get(rel, 1)}
        some = set(skip_count[rel]) - always
        skipped += [{"path": rel, "start": a, "end": b} for a, b in to_ranges(always)]
        if some:
            variance[rel] = to_ranges(some)
    built = set(seen_ok)
    all_sources = sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file()
        and p.suffix.lower() in SOURCE_EXTS
        and ".git" not in p.relative_to(root).parts
        and not (outside is not None and p.resolve().is_relative_to(outside))  # 出力先を断面の中に置いたとき
    )
    return {
        "skipped": skipped,
        "variance": variance,
        "unknown": {"tus": unknown, "files": sorted(seen_failed)},
        "unbuilt": [p for p in all_sources if p not in built and p not in seen_failed],
        "built": sorted(built),
        "translation_units": len(results),
    }


def include_closure(root: Path, starts: set[str], lines_of: Callable[[str], list[str]]) -> set[str]:
    """starts から #include の字句で届く、断面の中のファイル（候補が複数の名前は、すべて入れる）。"""
    files = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    by_name: dict[str, list[str]] = {}
    for f in files:
        by_name.setdefault(f.rsplit("/", 1)[-1], []).append(f)
    seen, work = set(starts & files), sorted(starts & files)
    while work:
        here = work.pop()
        found, unclear = atlas_units.resolve_includes(here, lines_of(here), files, by_name)
        found = found | {f for name in unclear for f in by_name.get(name.rsplit("/", 1)[-1], [])}
        work += sorted(found - seen)
        seen |= found
    return seen


def write(out: Path, result: dict, source: Path, materialize: bool) -> None:
    out.mkdir(parents=True, exist_ok=True)

    def dump(name: str, obj: object) -> None:
        (out / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    dump("skipped.json", result["skipped"])
    dump("include-variance.json", result["variance"])
    dump("unknown.json", result["unknown"])
    (out / "unbuilt.txt").write_text("".join(p + "\n" for p in result["unbuilt"]), encoding="utf-8")
    if materialize:
        # 構成ビューは、この構成で読むファイルの写しをすべて持つ（通らない行が無いファイルもそのまま写す）。
        # 通らない行のあるファイルだけを写すと、生成役が「ファイルがありません」で止まる（#34 S0 で見つけた）。
        # UNKNOWN のファイルは空白にせず写す（GP-5: 通らないとも言わない）。ビルドに入らないファイルは写さない。
        by_path: dict[str, set[int]] = {rel: set() for rel in result.get("built", [])}
        for rel in result["unknown"].get("files", []):
            by_path.setdefault(rel, set())
        for r in result["skipped"]:
            by_path.setdefault(r["path"], set()).update(range(r["start"], r["end"] + 1))
        for rel, blank in sorted(by_path.items()):
            dest = out / "view" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blank_lines((source / rel).read_bytes(), blank, rel))


def blank_lines(data: bytes, blank: set[int], rel: str | None = None) -> bytes:
    """blank の行（1 始まり）を空にした中身。行は改行だけで分け、残す行はバイト列のまま写す（#85・#168）。

    文字列に直して書くと、UTF-8 でない行が壊れ、断面と合わないビューになる。
    """
    if not blank:
        return data
    codec, unit = "", 1
    for name, bom in (("utf-32-le", codecs.BOM_UTF32_LE), ("utf-32-be", codecs.BOM_UTF32_BE)):
        if data.startswith(bom):
            codec, unit = name, 4
    if not codec:
        # encoding には読み方の印が付く（"bom:utf-16-le"・"map:utf-16"）
        enc = atlas_unit.inspect_source(data, rel=rel).encoding.rpartition(":")[2].lower().replace("_", "-")
        if enc.startswith("utf-16"):
            codec, unit = "utf-16-be" if enc.endswith("be") or data.startswith(codecs.BOM_UTF16_BE) else "utf-16-le", 2
    newline = "\n".encode(codec) if codec else b"\n"
    out, n, at = bytearray(), 1, 0
    while at < len(data):
        end = data.find(newline, at)
        while end >= 0 and (end - at) % unit:  # 2 バイト・4 バイトの区切りに合う改行だけ
            end = data.find(newline, end + 1)
        stop = len(data) if end < 0 else end + len(newline)
        line = data[at:stop]
        out += (newline if end >= 0 else b"") if n in blank else line
        n, at = n + 1, stop
    return bytes(out)


def presence(out: Path, configs: list[str]) -> dict:
    """構成ごとの skipped.json を重ね、構成で変わる行の範囲と、成り立つ構成の集合（presence.json）を作る。

    - `files`: ファイル → [{"lines": [開始, 終了], "configs": [その行が通る構成]}]。すべての構成で通る行は載せない
      （presence: all）。どの構成でも通らない行は configs が空（never-built）。
    - `unknown`: ファイル → [確定できなかった構成]。その構成では、通るとも通らないとも言わない（`GP-5`）。
      ほかの構成の行の集合にも、その構成は入れない。
    """
    skipped: dict[str, dict[str, set[int]]] = {}
    unknown: dict[str, list[str]] = {}
    for cfg in configs:
        base = out / cfg
        for r in json.loads((base / "skipped.json").read_text(encoding="utf-8")):
            skipped.setdefault(r["path"], {}).setdefault(cfg, set()).update(range(r["start"], r["end"] + 1))
        for rel in json.loads((base / "unknown.json").read_text(encoding="utf-8")).get("files", []):
            unknown.setdefault(rel, []).append(cfg)
    files: dict[str, list[dict]] = {}
    for rel in sorted(skipped):
        lines = set().union(*skipped[rel].values())
        groups: dict[tuple[str, ...], set[int]] = {}
        for n in lines:
            alive = tuple(c for c in configs if n not in skipped[rel].get(c, set()) and c not in unknown.get(rel, []))
            groups.setdefault(alive, set()).add(n)
        rows = [{"lines": [a, b], "configs": list(alive)} for alive, ns in groups.items() for a, b in to_ranges(ns)]
        files[rel] = sorted(rows, key=lambda x: x["lines"])
    return {"files": files, "unknown": {rel: sorted(cs) for rel, cs in sorted(unknown.items())}}


def overlapping(presence: dict, path: str, start: int, end: int) -> list[dict]:
    """presence.json の行のうち、path の start〜end 行と重なるもの（構成で変わる範囲・どの構成でも通らない範囲）。"""
    return [r for r in presence.get("files", {}).get(path, []) if r["lines"][0] <= end and start <= r["lines"][1]]


def never_built(presence: dict) -> list[tuple[str, int, int]]:
    """どの構成でも通らない範囲（configs が空の行）。UNKNOWN の構成があるファイルは除く（言い切らない。GP-5）。"""
    unknown = presence.get("unknown", {})
    return [
        (rel, r["lines"][0], r["lines"][1])
        for rel, rows in sorted(presence.get("files", {}).items())
        if not unknown.get(rel)
        for r in rows
        if not r["configs"]
    ]


def load_entries(path: Path) -> list[dict]:
    db = path / "compile_commands.json" if path.is_dir() else path
    if not db.is_file():
        raise ViewError(f"compile_commands.json がありません: {db}")
    return json.loads(db.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="1 つの構成の正本を作る")
    b.add_argument("--compile-commands", required=True)
    b.add_argument("--source", required=True, help="断面の写し（パスはここからの相対にする）")
    b.add_argument("--config", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--jobs", type=int, default=0)
    b.add_argument("--materialize", action="store_true", help="構成ビュー本体（通らない行を空白にした写し）も作る")
    t = sub.add_parser("ts-build", help="TypeScript のビルド時定数で 1 つの構成の正本を作る（#145）")
    t.add_argument("--defines", required=True, help="atlas_tsconst.py extract が出す定数の表")
    t.add_argument("--source", required=True, help="断面の写し（パスはここからの相対にする）")
    t.add_argument("--config", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--materialize", action="store_true", help="構成ビュー本体（通らない行を空白にした写し）も作る")
    p = sub.add_parser("presence", help="構成ごとの結果を重ねて presence.json を出す")
    p.add_argument("--out", required=True)
    p.add_argument("--configs", nargs="+", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "build":
            source = Path(args.source)
            result = build(load_entries(Path(args.compile_commands)), source, args.jobs, Path(args.out))
            write(Path(args.out) / args.config, result, source, args.materialize)
            n_unknown = len(result["unknown"]["tus"])
            print(
                f"{args.config}: 翻訳単位 {result['translation_units']}・通らない範囲 {len(result['skipped'])}・"
                f"確定できない翻訳単位 {n_unknown}・ビルドに入らないファイル {len(result['unbuilt'])}"
            )
            return 1 if n_unknown else 0
        if args.cmd == "ts-build":
            source = Path(args.source)
            defines = json.loads(Path(args.defines).read_text(encoding="utf-8"))
            result = atlas_tsconst.build(source, defines, Path(args.out))
            write(Path(args.out) / args.config, result, source, args.materialize)
            n_unknown = len(result["unknown"]["tus"])
            print(
                f"{args.config}: ファイル {result['translation_units']}・通らない範囲 {len(result['skipped'])}・"
                f"決められないファイル {n_unknown}"
            )
            return 1 if n_unknown else 0
        json.dump(presence(Path(args.out), args.configs), sys.stdout, ensure_ascii=False, indent=1, sort_keys=True)
        print()
    except (ViewError, atlas_tsconst.TsError, OSError, json.JSONDecodeError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
