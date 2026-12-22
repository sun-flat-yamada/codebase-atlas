#!/usr/bin/env python3
"""構成ビューの生成器（#35。docs/designs/configuration-views.md）。Python の標準ライブラリだけ。

構成ごとの compile_commands.json の翻訳単位ごとに pp-trace を動かし、コンパイラ自身が判定した
「通らなかった範囲」を元のファイルの行で集める。正本は小さな JSON（skipped.json・include-variance.json・
unknown.json・built.txt・unbuilt.txt）で、ファイルの写し（構成ビュー本体）は --materialize を付けたときだけ作る。

    python3 tools/atlas_view.py build --compile-commands <dir|json> --source <断面の写し> --config <構成名> --out <dir>
        [--include <glob>]...    # 調査する範囲だけの正本を作る（読まない翻訳単位は動かさない）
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
- **構文木は作らせない。** 前処理の判定に要らないので、中身を読み飛ばす包み（scan_wrapper）越しに読ませる。
  失敗したら、包まずに動かし直した結果を使う。
- **`--include` の範囲の通らない行は、全部を動かしたときと同じ。** 範囲のファイルを読みうる翻訳単位を、
  字句の `#include` から多めに選んで動かす。範囲の外のファイルのことは何も言わない
  （`scope.json`・`presence.json` の `scope`）。
- 生成ヘッダが無いと `#include` の解決に失敗する。先に作っておく（CMake の生成ターゲット・Kconfig の `make prepare`。
  docs/analysis-devcontainer.md）。
"""

from __future__ import annotations

import argparse
import codecs
import functools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_tsconst  # noqa: E402
import atlas_unit  # noqa: E402
import atlas_units  # noqa: E402

PP_TRACE_ENV = "ATLAS_PP_TRACE"
SOURCE_EXTS = frozenset(".c .cc .cpp .cxx .c++ .m .mm .h .hh .hpp .hxx .h++ .inl .ipp .tcc".split())
# compile_commands.json のコマンドのうち、前処理の判定に要らない・害のある引数（出力・依存ファイル）
DROP_WITH_VALUE = frozenset("-o -MF -MT -MQ".split())
DROP_FLAGS = frozenset("-c -M -MM -MD -MMD -MG -MP -S -E".split())
# 古い pp-trace が知らない新しい clang のフラグのうち、前処理に関わらないと分かっている系統だけを外して続ける（#34）。
# ここに無いものは外さず、その翻訳単位を UNKNOWN にする（-fhardened・-fptrauth-* のように、マクロを変えるものがある）
SOFT_FLAG_RE = re.compile(
    r"--(?:no-)?warning-|-f(?:no-)?(?:diagnostics-|lifetime-dse|module-local-hints$|sanitize-ignore-for-ubsan-feature=)"
    # GCC だけのもの（gcc -dM -E で、マクロが変わらないことを確かめた）
    r"|-f(?:no-)?(?:conserve-stack|allow-store-data-races|ipa-|canonical-system-headers|callgraph-info|var-tracking)"
    r"|-flto-partition=|-m(?:preferred-stack-boundary=|indirect-branch|record-mcount$|skip-rax-setup$|no-fp-ret-in-387$)"
)
# -Xclang で clang の中へ直接渡すもののうち、前処理に関わらないと分かっているもの（プラグイン・最適化・デバッグ情報）。
# ここに無いものは渡し、pp-trace の clang が知らなければその翻訳単位が UNKNOWN になる（黙って捨てない。#226）
XCLANG_SOFT_RE = re.compile(
    r"-(?:load|plugin|add-plugin|plugin-arg-.+|mllvm)$"
    r"|-(?:disable-|emit-|debug-info-kind=|debugger-tuning=|dwarf-|fdebug-|gcodeview|mrelocation-model$|coverage-(?:notes|data)-file$|no-opaque-)"
    r"|-f(?:no-)?(?:use-ctor-homing|crash-diagnostics|coverage-|profile-|alloc-token-)"
)
XCLANG_SOFT_VALUE_RE = re.compile(
    r"-(?:load|plugin|add-plugin|plugin-arg-.+|mllvm|mrelocation-model|fdebug-compilation-dir|coverage-(?:notes|data)-file)$"
)  # 値が続くもの
RSP_DEPTH = 10  # 応答ファイルの入れ子の上限（輪で止まらなくならないように）
SANITIZE_RE = re.compile(r"-f(?:no-)?sanitize(?:-trap|-recover)?=")  # 知らない値だけを外す
WARN_FLAG_RE = re.compile(r"-W(?![pal],|no-)")  # -Wp, の中には -D・-I が入りうる
KNOWN_ONLY = "-Wno-unknown-warning-option"
# 知らない引数があっても、pp-trace は終了コード 0 で終わることがある（18 で実測）。位置の付かないエラーで見分ける
DRIVER_ERROR_RE = re.compile(r"^(?:[^:\s]+: )?(?:fatal )?error: ")
REFUSED_RE = re.compile(
    r"unknown argument:? '([^']+)'|unsupported (?:argument|option) '([^']+)'(?: (?:to|for) option '([^']+)')?"
)
RANGE_RE = re.compile(r'^\s*Range: \["(.+):(\d+):\d+", "(.+):(\d+):\d+"\]')
LOC_RE = re.compile(r'^\s*Loc: "(.+):\d+:\d+"')
# #if を持ち、#include で読まれうるもの（unbuilt には SOURCE_EXTS だけを載せるが、範囲の中の結果にはこれも入れる）
READ_EXTS = SOURCE_EXTS | frozenset(".inc .def .gen .td .tbl .x .s .cppm .ixx .cu .cuh .cl .hip".split())
# 値がパスかマクロの指定で、ほかのフラグが有効かどうかに関わらないもの
PATH_FLAGS = ("-I", "-isystem", "-iquote", "-idirafter", "-cxx-isystem", "-D", "-U", "-include", "-imacros")
WRAP_TIMEOUT = 120  # 秒。包んだ実行がこれを超えたら（ふつうは 1 秒未満）、包まずに動かし直す
# 包むと結果が変わるもの: 主ファイルと #include の段数を見るマクロと、モジュール（import は括弧の中では効かない）
WRAP_MACROS_RE = re.compile(rb"__(?:INCLUDE_LEVEL|BASE_FILE)__")
WRAP_FLAGS_RE = re.compile(r"-f(?:no-)?(?:cxx-|implicit-|prebuilt-)?modules?\b(?!-name=)|@|--config")
MISSING_HEADER_RE = re.compile(r"fatal error: '[^']+' file not found")
DIRECTIVE_RE = re.compile(r"^\s*#")


class ViewError(Exception):
    pass


def response_args(path: str) -> list[str] | None:
    """応答ファイルの中の引数。読めなければ None。"""
    try:
        data = Path(path).read_bytes()
        wide = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
        text = data.decode("utf-16") if wide else data.decode("utf-8-sig", "surrogateescape")
        lexer = shlex.shlex(text, posix=True, punctuation_chars=False)
        lexer.whitespace_split, lexer.commenters = True, ""
        return list(lexer)
    except (OSError, ValueError):
        return None


def expand_responses(argv: list[str], cwd: str, depth: int = 0) -> list[str]:
    """`@応答ファイル` を中身に置き換える（入れ子も。起点は clang と同じく作業フォルダ）。

    pp-trace は `--` の後ろの @… を黙って無視し、中の -D が効かないまま逆の枝を記録する（#226）。
    読めないものは @… のまま残し、trace がその翻訳単位を UNKNOWN にする。
    """
    out: list[str] = []
    for arg in argv:
        inner = response_args(os.path.join(cwd, arg[1:])) if arg.startswith("@") and depth < RSP_DEPTH else None
        out += [arg] if inner is None else expand_responses(inner, cwd, depth + 1)
    return out


def drop_soft_xclang(argv: list[str]) -> list[str]:
    """`-Xclang X` のうち、前処理に関わらないと分かっているものを、続く値（`-Xclang -load -Xclang a.so`）ごと外す。"""
    out: list[str] = []
    i = 0
    while i < len(argv):
        if argv[i] != "-Xclang" or i + 1 >= len(argv):
            out.append(argv[i])
            i += 1
        elif XCLANG_SOFT_RE.match(argv[i + 1]):
            valued = XCLANG_SOFT_VALUE_RE.match(argv[i + 1]) and argv[i + 2 : i + 3] == ["-Xclang"]
            i += 4 if valued else 2
        else:
            out += argv[i : i + 2]
            i += 2
    return out


def entry_argv(entry: dict) -> list[str]:
    """compile_commands.json の 1 項目から、pp-trace の `--` の後ろに渡すフラグ。"""
    argv = list(entry["arguments"]) if "arguments" in entry else shlex.split(entry["command"])
    out: list[str] = []
    skip = False
    src = os.path.normpath(os.path.join(entry["directory"], entry["file"]))
    keep = False  # -Xclang の値は、そのまま渡す（-Xclang -o のような形は無い）
    for arg in drop_soft_xclang(expand_responses(argv[1:], entry["directory"])):  # 先頭はコンパイラ
        if keep or arg == "-Xclang":
            keep = not keep
            out.append(arg)
            continue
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
        if WARN_FLAG_RE.match(arg):
            continue  # 警告は通る枝を変えない。-Werror と、pp-trace の clang が知らない -W が合わさると止まる。
            # -Wno-… は残す（外すと、エラーが既定の警告で止まる）。-pedantic-errors は __has_extension を変えるので残す
        out.append(arg)
    return out


def split_flags(entry: dict) -> tuple[list[str], tuple[str, ...]]:
    """渡すフラグと、pp-trace の clang が知らないので外したフラグ（-fsanitize= は、外した値だけを書く）。"""
    argv = entry_argv(entry)
    # 試すのは、パスとマクロの指定を除いた全部（-target・-march で、有効なフラグが変わる）
    tried, skip, inner = [], False, False
    for arg in argv:
        if inner or arg == "-Xclang":  # -Xclang の組は試さない（知らないものは外さず、trace が失敗にする）
            inner = not inner
        elif skip or arg in PATH_FLAGS:
            skip = not skip
        elif not arg.startswith(PATH_FLAGS):
            tried.append(arg)
    swap = dict(refused_flags(tuple(pp_trace()), tuple(tried), entry["directory"], Path(entry["file"]).suffix))
    kept = [swap.get(a, a) for a in argv]
    dropped = []
    for old, new in swap.items():
        if new:
            left = new.partition("=")[2].split(",")
            old = old.partition("=")[0] + "=" + ",".join(v for v in old.partition("=")[2].split(",") if v not in left)
        dropped.append(old)
    return [a for a in kept if a], tuple(sorted(dropped))


@functools.cache  # 翻訳単位の大半は同じフラグを使う
def refused_flags(pp: tuple[str, ...], flags: tuple[str, ...], cwd: str, suffix: str) -> tuple[tuple[str, str], ...]:
    """pp-trace の clang が知らないフラグ（空のファイルで試す）と、代わりに渡すもの（空なら渡さない）。

    外してよい系統（SOFT_FLAG_RE・SANITIZE_RE）だけを見る。ほかの知らないフラグは残し、trace が失敗にする。
    """
    swap: dict[str, str] = {a: a for a in flags if SOFT_FLAG_RE.match(a) or SANITIZE_RE.match(a)}
    with tempfile.TemporaryDirectory(prefix="atlas-flags-") as work:
        probe = Path(work) / f"probe{suffix}"
        probe.write_text("", encoding="utf-8", newline="\n")
        while any(swap.values()):
            keep = [x for a in flags if (x := swap.get(a, a))]
            argv = [*pp, "--callbacks=FileChanged", str(probe), "--", *keep, "-w"]
            try:
                err = subprocess.run(argv, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace").stderr
            except FileNotFoundError:
                break  # pp-trace が無いことは trace が言う
            before = dict(swap)
            for unknown, value, option in REFUSED_RE.findall(err):  # -fsanitize=a,b は、値だけが名指しされる
                for a, now in before.items():
                    if SANITIZE_RE.match(a):
                        head, _, values = now.partition("=")
                        if head + "=" == option:
                            left = [v for v in swap[a].partition("=")[2].split(",") if v and v != value]
                            swap[a] = f"{head}={','.join(left)}" if left else ""
                    elif now and now == (unknown or value):
                        swap[a] = ""
            if swap == before:
                break
    return tuple((a, new) for a, new in swap.items() if a != new)


@functools.cache  # 同じヘッダを、多くの翻訳単位が読む
def directives_name(path: str, word: str) -> bool:
    """# で始まる行に、clang が値 word のために持つ名前（word・word_sanitizer・__SANITIZE_WORD__）が出るか。

    SUPPORTS_WORD のような、プロジェクトの名前は見ない。読めなければ、出るとする。
    """
    try:
        data = Path(path).read_bytes()
    except OSError:
        return True
    text = re.sub(rb"\\[ \t]*\r?\n", b" ", data)
    # 注釈は空白にする（# の行の途中で行をまたぐものがある）。文字列と // の中の /* は注釈の始まりではない
    text = re.sub(
        rb"\"(?:\\.|[^\"\\\n])*\"|//[^\n]*|/\*.*?\*/", lambda m: m[0] if m[0][:1] == b'"' else b" ", text, flags=re.S
    )
    name = re.escape(word.lower().replace("-", "_").encode())
    rx = rb"(?m)^[ \t]*(?:#|%:|\?\?=).*(?<![a-z0-9_])(?:__sanitize_)?" + name + rb"(?:_sanitizer)?(?:__)?(?![a-z0-9_])"
    return re.search(rx, text.lower()) is not None


def lost_feature(dropped: Iterable[str], entered: Iterable[str]) -> str:
    """外した -fsanitize= の値などを、読んだファイルの #if などが尋ねていれば、その説明。"""
    for flag in dropped:
        head, _, values = flag.partition("=")
        words = values.split(",") if head == "-fsanitize" else []
        if "sanitize-ignore-for-ubsan-feature" in head:
            words = ["undefined_behavior"]
        for word in words:
            if path := next((p for p in sorted(entered) if directives_name(p, word)), None):
                return f"pp-trace の clang が {flag} を知らず、{path} の条件がそれを見ている可能性がある"
    return ""


def pp_trace() -> list[str]:
    """pp-trace の起動の仕方。指定が無ければ、版の番号つきの名前（pp-trace-18）も探す（いちばん新しいもの）。"""
    named = os.environ.get(PP_TRACE_ENV)
    return shlex.split(named) if named else [newest_pp_trace()]


@functools.cache
def newest_pp_trace() -> str:
    if shutil.which("pp-trace"):
        return "pp-trace"
    found = {}
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        for p in Path(folder or ".").glob("pp-trace-*"):
            if (m := re.fullmatch(r"pp-trace-(\d+)", p.name)) and os.access(p, os.X_OK):
                found.setdefault(int(m[1]), str(p))
    return found[max(found)] if found else "pp-trace"


def run_tu(entry: dict, work: Path | None = None) -> dict:
    """1 つの翻訳単位で pp-trace を動かし、通らなかった範囲と、読んだファイルを返す。

    work（一時フォルダ）があれば、構文木を作らせない包み越しに読む。失敗したら、包まずに動かし直した結果を正とする。
    """
    src = os.path.normpath(os.path.join(entry["directory"], entry["file"]))
    wrapper = scan_wrapper(entry, src, work) if work is not None else None
    if wrapper is not None:
        result = trace(entry, src, str(wrapper), ["-w"], WRAP_TIMEOUT)
        if result["exit"] == 0 and src in result["entered"] and not any(map(sees_main_file, result["entered"])):
            return result
        if result.get("lost") or (MISSING_HEADER_RE.search(result["reason"]) and src in result["entered"]):
            # 外した値を尋ねる条件や、ヘッダが無いことは、包まなくても同じ。
            return result  # 包まない実行の最初のエラーは、別の所を指すことがある
    return trace(entry, src, src, [])


@functools.cache  # 同じヘッダを、多くの翻訳単位が読む
def sees_main_file(path: str) -> bool:
    """主ファイルや #include の段数を見るマクロを使うか（読めなければ、使うとする）。"""
    try:
        return bool(WRAP_MACROS_RE.search(Path(path).read_bytes()))
    except OSError:
        return True


def scan_wrapper(entry: dict, src: str, work: Path) -> Path | None:
    """src を、知らない属性の引数として読ませるファイル。引数は括弧の対応だけを見て読み飛ばされ、前処理だけが走る。

    pp-trace は構文木まで作り、C++ では時間の大半がそこに掛かる（#34 の RocksDB で 1 翻訳単位 3.6 秒が 0.2 秒になる）。
    包むと主ファイルが変わるので、それを見るマクロを使うものと、モジュールを使うものは包まない。
    """
    path, flags = Path(src).as_posix(), split_flags(entry)[0]
    if '"' in path or "\n" in path or sees_main_file(src):
        return None
    if any(WRAP_FLAGS_RE.match(a) or WRAP_MACROS_RE.search(os.fsencode(a)) for a in flags):
        return None
    fd, name = tempfile.mkstemp(suffix=Path(src).suffix, dir=work)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(f'[[atlas::scan(\n#include "{path}"\n)]];\n')
    return Path(name)


def trace(entry: dict, src: str, main_file: str, extra: list[str], timeout: int | None = None) -> dict:
    """pp-trace を 1 回動かして出力を読む。main_file は src か、src を読む包み。"""
    pp = pp_trace()
    flags, refused = split_flags(entry)
    unread = next((a for a in flags if a.startswith("@")), "")
    if unread:  # 中の -D・-I が分からないまま動かすと、逆の枝を記録しうる
        why = f"応答ファイルを読めない: {unread}"
        return {"tu": src, "exit": 1, "reason": why, "skipped": [], "entered": {}, "lost": True}
    argv = [*pp, "--callbacks=FileChanged,SourceRangeSkipped", main_file, "--", *flags, KNOWN_ONLY, *extra]
    try:
        proc = subprocess.run(
            argv,
            cwd=entry["directory"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"tu": src, "exit": 124, "reason": f"{timeout} 秒で終わらない", "skipped": [], "entered": {}}
    except FileNotFoundError as e:
        raise ViewError(f"pp-trace が見つかりません（{PP_TRACE_ENV} で指定できます）: {pp[0]}") from e
    skipped: list[tuple[str, int, int]] = []

    def at(path: str) -> str:  # -I ../.. のような相対の指定で読んだヘッダは、相対のパスで出る（起点は directory）
        return os.path.normpath(os.path.join(entry["directory"], path))

    entered: dict[str, int] = {}  # ファイル → この翻訳単位で読み込んだ回数（同じヘッダを 2 回読むこともある）
    loc = ""
    for line in proc.stdout.splitlines():
        m = RANGE_RE.match(line)
        if m and m.group(1) == m.group(3):
            skipped.append((at(m.group(1)), int(m.group(2)), int(m.group(4))))
            continue
        m = LOC_RE.match(line)
        if m:
            loc = m.group(1)
        elif line.strip() == "Reason: EnterFile" and loc and not loc.startswith("<"):
            path = at(loc)
            entered[path] = entered.get(path, 0) + 1
    if main_file == src:
        entered.setdefault(src, 1)
    reason = ""
    code = proc.returncode
    driver = [x for x in proc.stderr.splitlines() if DRIVER_ERROR_RE.match(x)]
    if code != 0 or driver:
        errors = driver or [x for x in proc.stderr.splitlines() if "error" in x]
        reason = (errors or proc.stderr.splitlines() or [""])[0].strip()[:300]
        code = code or 1
    lost = "" if code or driver else lost_feature(refused, entered)
    out = {"tu": src, "exit": code or int(bool(lost)), "reason": reason or lost, "skipped": skipped}
    return {**out, "entered": entered, "dropped": list(refused), "lost": bool(lost)}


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


@functools.cache  # 標準ヘッダの範囲が翻訳単位ごとに数千あり、毎回たどると判定より遅い
def rel_to(root: Path, path: str) -> str | None:
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except ValueError:
        return None  # 断面の外（システムのヘッダ・生成物の置き場）


INCLUDE_ARG_RE = re.compile(
    r"^(?:[^\n]*\*/)?[ \t]*(?:#|%:)[ \t]*(?:/\*.*?\*/[ \t]*)*(include_next|include|import)\b[ \t]*(?:/\*.*?\*/[ \t]*)*"
    r'(?:"([^"\n]+)"|<([^>\n]+)>|(\S.*))',
    re.MULTILINE,
)
CONDITION_RE = re.compile(r"^(?:.*\*/)?\s*(?:#|%:)\s*(?:/\*.*?\*/\s*)*(\w+)\s*(.*)")
GUARD_NAME_RE = re.compile(r"(?i).*(?:H|HH|HPP|HXX|INC|INL|IPP|DEF|INCLUDED|INCLUDE|GUARD)_*")
FORCED_INCLUDES = ("-include", "-imacros", "--include", "--imacros", "/FI", "-FI")
INCLUDE_DIRS = ("-I", "-isystem", "-iquote", "-idirafter", "-cxx-isystem", "--include-directory", "-imsvc", "/I")
REMAPS_RE = re.compile(r"-F(?!I)|-iframework|-ivfsoverlay|.*\.hmap$")  # #include の名前と、置き場のパスを付け替えるもの


def source_text(path: Path) -> str:
    """#include と #if を字句で見るための中身（\\ で続く行はつなぐ）。読めなければ空。"""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    text = "\n".join(atlas_unit.inspect_source(data).lines) if b"\0" in data[:4096] else data.decode("latin-1")
    text = text.removeprefix("\ufeff").removeprefix("\xef\xbb\xbf").replace("??=", "#").replace("??/", "\\")
    return re.sub(r"\\[ \t]*\r?\n", "", text).replace("\r\n", "\n")


def has_conditions(text: str) -> bool:
    """二重に読まないための囲み（#ifndef X_H・#define X_H）のほかに、条件の枝があるか。無ければ、読まれた行は全部通る。

    囲みらしくない名前（#ifndef BUF_SIZE・#define BUF_SIZE 1 のような既定値）は、枝があるとする。
    """
    found = [(m.group(1), m.group(2).split()) for x in text.split("\n") if (m := CONDITION_RE.match(x))]
    branches = [i for i, (d, _) in enumerate(found) if d.startswith(("if", "el"))]
    if not branches:
        return False
    first, rest = found[0], found[0][1]
    name = rest[0] if first[0] == "ifndef" and rest else ""
    if first[0] == "if":
        m = re.fullmatch(r"!\s*defined\s*\(?\s*(\w+)\s*\)?.*", " ".join(rest))
        name = m.group(1) if m and "&" not in " ".join(rest) and "|" not in " ".join(rest) else ""
    guard = branches == [0] and GUARD_NAME_RE.fullmatch(name) and found[1][0] == "define" and found[1][1][:1] == [name]
    return not (guard and found[-1][0] == "endif")


def include_dirs(entry: dict) -> list[str]:
    """コマンドの -I などのフォルダ（絶対パス）。"""
    out, args = [], plain_args(entry_argv(entry))
    for i, arg in enumerate(args):
        for flag in INCLUDE_DIRS:
            if arg == flag:
                out += args[i + 1 : i + 2]
            elif arg.startswith(flag):
                out.append(arg[len(flag) :].lstrip("="))
    return [os.path.normpath(os.path.join(entry["directory"], d)) for d in out if d]


def plain_args(argv: list[str]) -> list[str]:
    """前処理へ渡すための包み（-Wp,…・-Xpreprocessor・-Xclang）をほどいた引数。"""
    out: list[str] = []
    for arg in argv:
        if arg.startswith("-Wp,"):
            out += arg.split(",")[1:]
        elif arg not in ("-Xpreprocessor", "-Xclang"):
            out.append(arg)
    return out


class Readers:
    """範囲のファイルを読みうる翻訳単位を、字句の #include から多めに選ぶ（#if は見ない）。

    決められない #include（マクロで名前を作るもの）を持つファイルは、何でも読みうるとする。
    ビルドの置き場にある生成ヘッダもたどる。名前は大文字と小文字を区別せず、パスの後ろが合うファイルをすべて候補にする。
    """

    def __init__(self, entries: list[dict], root: Path, files: Iterable[str]) -> None:
        self.root = root
        self.mains = [os.path.normpath(os.path.join(e["directory"], e["file"])) for e in entries]
        self.remapped = any(REMAPS_RE.match(a) for e in entries for a in entry_argv(e))
        self.dir_links: set[str] = set()  # フォルダへのリンクの名前。それを通る #include は、置き場のパスと合わない
        self.aliased: set[str] = set()  # 別の場所のリンクからも読めるファイル
        self.by_name: dict[str, list[str]] = {}
        paths = {str(root / f) for f in files}
        for d in outside_dirs(entries, root):
            for p in Path(d).rglob("*"):
                if p.is_file():
                    paths.add(str(p))
                elif p.is_symlink():
                    self.dir_links.add(p.name.lower())
        self.dir_links |= {p.name.lower() for p in root.rglob("*") if p.is_symlink() and p.is_dir()}
        names: dict[str, set[str]] = {}
        self.real: set[str] = set()
        for path in paths:
            real = os.path.realpath(path)
            self.real.add(real)
            for name in (path, real):
                names.setdefault(os.path.basename(name).lower(), set()).add(real)
            if os.path.islink(path):
                self.aliased.add(real)
                # リンクの場所のパスは real と合わないので、名前だけで選ぶ
                self.dir_links.add(os.path.basename(path).lower())
        self.by_name = {k: sorted(v) for k, v in names.items()}
        self.readers: dict[str, set[str]] = {}  # ファイル → それを #include するファイル
        self.vague: set[str] = set()  # 何を読むか決められないファイル
        seen: set[str] = set()
        work = []
        for e, main_file in zip(entries, self.mains, strict=True):
            here = os.path.realpath(main_file)
            work.append(here)
            for name in self.forced(plain_args(entry_argv(e)), here):
                self.link(here, [*self.candidates(name), *existing(os.path.join(e["directory"], name))], work)
        while work:
            here = work.pop()
            if here in seen:
                continue
            seen.add(here)
            for m in INCLUDE_ARG_RE.finditer(source_text(Path(here))):
                name = m.group(2) or m.group(3)
                if not name:
                    self.vague.add(here)
                    continue
                near = os.path.realpath(os.path.join(os.path.dirname(here), name))
                quoted = m.group(2) and m.group(1) != "include_next"  # "…" はまず同じ場所を見る
                moved = here in self.aliased or (".." in name and self.dir_links)  # 同じ場所が、リンクの側のこともある
                if quoted and near in self.real and not moved:
                    self.link(here, [near], work)
                else:
                    self.link(here, [*self.candidates(name), *existing(near)], work)

    def forced(self, argv: list[str], here: str) -> list[str]:
        """コマンドで先に読ませるファイル（-include）。読めなかった応答ファイル（@…）があれば、決められないとする。"""
        out = []
        for i, arg in enumerate(argv):
            if arg in FORCED_INCLUDES:
                out += argv[i + 1 : i + 2]
            elif arg.startswith("@"):
                self.vague.add(here)
            else:
                out += [
                    arg[len(f) :].lstrip("=")
                    for f in FORCED_INCLUDES
                    if arg.startswith(f) and arg[len(f) : len(f) + 1] != "-"  # -include-pch・--include-directory
                ]
        return out

    def candidates(self, name: str) -> list[str]:
        tail = os.path.normpath(name.strip().replace("\\", "/")).replace(os.sep, "/").lower()
        while tail.startswith("../"):
            tail = tail[3:]
        same = self.by_name.get(tail.rsplit("/", 1)[-1], [])
        if self.remapped or self.dir_links.intersection(tail.split("/")):
            return same
        hits = [p for p in same if p.replace(os.sep, "/").lower().endswith("/" + tail.lstrip("/"))]
        return hits or same  # パスの後ろが合わないもの（-I の付け替え・リンク）は、名前だけで

    def link(self, here: str, targets: list[str], work: list[str]) -> None:
        for t in targets:
            self.readers.setdefault(t, set()).add(here)
            work.append(t)

    def of(self, starts: Iterable[str]) -> list[int]:
        """starts（断面からの相対パス）のどれかを読みうる翻訳単位の番号。#include の段が少ないものから。"""
        level = sorted({os.path.realpath(self.root / s) for s in starts} | (self.vague if starts else set()))
        order: dict[str, int] = {p: 0 for p in level}
        depth = 0
        while level:
            depth += 1
            level = sorted({r for p in level for r in self.readers.get(p, ()) if r not in order})
            order.update(dict.fromkeys(level, depth))
        hits = [(order[p], i) for i, m in enumerate(self.mains) if (p := os.path.realpath(m)) in order]
        return [i for _, i in sorted(hits)]


def existing(path: str) -> list[str]:
    real = os.path.realpath(path)
    return [real] if os.path.isfile(real) else []


def outside_dirs(entries: list[dict], root: Path) -> list[str]:
    """断面の外の、ビルドの置き場と -I のフォルダ（入れ子は外側だけ）。生成ヘッダがここにある。"""
    dirs = {os.path.realpath(d) for e in entries for d in (e["directory"], *include_dirs(e))}
    out: list[str] = []
    for d in sorted(dirs):
        inside = any(Path(d).is_relative_to(x) for x in (*out, root))
        if d != os.sep and not inside and os.path.isdir(d):
            out.append(d)
    return out


def run_scope(entries: list[dict], root: Path, want: set[str], files: list[str], run: Callable) -> list[dict]:
    """範囲 want の結果が、全部の翻訳単位を動かしたときと同じになるだけの翻訳単位を動かす。

    条件の枝があるファイルは、それを読みうる翻訳単位を全部動かす（通る行が翻訳単位で違いうる）。枝の無いファイルは、
    読まれたことが 1 回分かればよいので、近い翻訳単位から順に、見つかるまで動かす（ほかの翻訳単位が失敗することは
    見ないので、全部を動かすと UNKNOWN になる「枝の無いヘッダ」を、読まれたと言うことがある）。
    """
    readers = Readers(entries, root, files)
    plain = {f for f in want if not has_conditions(source_text(root / f))}
    mains = {rel_to(root, m) for m in readers.mains}
    done = dict.fromkeys(readers.of(sorted((want - plain) | (want & mains))))
    results = run([entries[i] for i in done])

    def settled() -> set[str]:
        seen: set[str] = set()
        for r in results:
            if r["exit"] == 0:
                cut = {
                    rel_to(root, path) for path, _, _ in r["skipped"]
                }  # 囲みの名前が重なって丸ごと飛ばされたものは数えない
                seen |= {rel for f in r["entered"] if (rel := rel_to(root, f))} - cut
        return seen

    left, size = plain - settled(), 8
    while left:
        ask = [i for i in readers.of(sorted(left)) if i not in done][:size]
        if not ask:
            break
        done.update(dict.fromkeys(ask))
        results += run([entries[i] for i in ask])
        left, size = left - settled(), size * 2
    return results


def build(
    entries: list[dict],
    source: Path,
    jobs: int = 0,
    exclude: Path | None = None,
    include: list[str] | None = None,
) -> dict:
    """翻訳単位ごとの結果を重ね、構成の正本（skipped・variance・unknown・unbuilt）を作る。

    include（glob）があれば、合うファイルだけの正本を作る。範囲の中の結果は、全部を動かしたときと同じになる。
    """
    if not shutil.which(pp_trace()[0]):  # 翻訳単位を選ぶ前に言う（大きい断面では、選ぶだけで数十秒かかる）
        raise ViewError(f"pp-trace が見つかりません（{PP_TRACE_ENV} で指定できます）: {pp_trace()[0]}")
    root = source.resolve()
    outside = exclude.resolve() if exclude is not None else None
    files = sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file()
        and ".git" not in p.relative_to(root).parts
        and not (outside is not None and p.resolve().is_relative_to(outside))  # 出力先を断面の中に置いたとき
    )
    known = set(files)
    all_sources = [f for f in files if Path(f).suffix.lower() in SOURCE_EXTS]
    mains = {rel_to(root, os.path.normpath(os.path.join(e["directory"], e["file"]))) for e in entries}
    want = {
        f
        for f in (files if include else [])
        if (Path(f).suffix.lower() in READ_EXTS or f in mains) and atlas_units.matches(f, include)
    }
    if include and not want:
        raise ViewError(f"--include に合うソースのファイルがありません: {' '.join(include)}")
    with (
        tempfile.TemporaryDirectory(prefix="atlas-view-") as work,
        ThreadPoolExecutor(max_workers=jobs or os.cpu_count() or 1) as pool,
    ):

        def run(some: list[dict]) -> list[dict]:
            return list(pool.map(lambda e: run_tu(e, Path(work)), some))

        results = run_scope(entries, root, want, files, run) if include else run(entries)
    dropped = sorted({a for r in results for a in r.get("dropped", ())})
    if dropped:
        print(f"note: pp-trace の clang が知らないフラグを外した: {' '.join(dropped)}", file=sys.stderr)
    seen_ok: dict[str, int] = {}  # 成功した翻訳単位のうち、そのファイルを読んだ数
    skip_count: dict[str, dict[int, int]] = {}  # ファイル → 行 → 通らなかった翻訳単位の数
    unknown, seen_failed = [], set()
    line_cache: dict[str, list[str]] = {}

    def lines_of(rel: str) -> list[str]:
        if rel not in line_cache:
            line_cache[rel] = atlas_unit.inspect_source((root / rel).read_bytes()).lines  # 行の分け方をそろえる（#85）
        return line_cache[rel]

    @functools.cache
    def directives_of(rel: str) -> set[int]:
        return directive_lines(lines_of(rel))

    for r in sorted(results, key=lambda x: x["tu"]):
        entered = {rel: n for f, n in r["entered"].items() if (rel := rel_to(root, f))}
        rels = set(entered)
        if r["exit"] != 0:
            tu = rel_to(root, r["tu"]) or r["tu"]
            unknown.append({"tu": tu, "exit": r["exit"], "reason": r["reason"]})
            seen_failed |= rels | ({tu} if tu in known else set())  # 何も読めずに失敗しても「入らない」とは言わない
            continue
        for rel in rels:
            seen_ok[rel] = seen_ok.get(rel, 0) + 1
        hits: dict[str, dict[int, int]] = {}  # ファイル → 行 → この翻訳単位で通らなかった回数
        for path, start, end in r["skipped"]:
            rel = rel_to(root, path)
            if rel is None:
                continue
            keep = directives_of(rel)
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
    if include:  # 範囲の外は、読む翻訳単位を全部は動かしていないので何も言わない

        def inside(rel: str) -> bool:
            return atlas_units.matches(rel, include)

        skipped = [r for r in skipped if inside(r["path"])]
        variance = {rel: rows for rel, rows in variance.items() if inside(rel)}
        built, seen_failed = set(filter(inside, built)), set(filter(inside, seen_failed))
        all_sources = list(filter(inside, all_sources))
    out = {
        "skipped": skipped,
        "variance": variance,
        "unknown": {"tus": unknown, "files": sorted(seen_failed)},
        "unbuilt": [p for p in all_sources if p not in built and p not in seen_failed],
        "built": sorted(built),
        "kind": "c",
        "translation_units": len(results),
    }
    if dropped:
        out["unknown"]["dropped"] = dropped  # 前処理に関わらないとみなして外したフラグ。あとで確かめられるように残す
    if include:
        out["scope"] = {
            "include": sorted(set(include)),
            "files": len(want),
            "translation_units": {"run": len(results), "all": len(entries)},
        }
    return out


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
    if not materialize and view_scope(out) != result.get("scope", {}).get("include", []):
        shutil.rmtree(out / "view", ignore_errors=True)  # 違う範囲で作った写しを、いまの結果と取り違えない

    def dump(name: str, obj: object) -> None:
        (out / name).write_text(
            json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )

    dump("skipped.json", result["skipped"])
    dump("include-variance.json", result["variance"])
    dump("unknown.json", result["unknown"])
    for name in ("built", "unbuilt"):
        text = "".join(p + "\n" for p in result.get(name, []))
        (out / f"{name}.txt").write_text(text, encoding="utf-8", newline="\n")
    dump("view.json", {"kind": result.get("kind", "c")})
    if result.get("scope"):
        dump("scope.json", result["scope"])
    else:
        (out / "scope.json").unlink(missing_ok=True)  # 前に範囲を絞って作った記録を残さない
    if materialize:
        # 構成ビューは、この構成で読むファイルの写しをすべて持つ（通らない行が無いファイルもそのまま写す）。
        # 通らない行のあるファイルだけを写すと、生成役が「ファイルがありません」で止まる（#34 S0 で見つけた）。
        # UNKNOWN のファイルは空白にせず写す（GP-5: 通らないとも言わない）。ビルドに入らないファイルは写さない。
        by_path: dict[str, set[int]] = {rel: set() for rel in result.get("built", [])}
        for rel in result["unknown"].get("files", []):
            by_path.setdefault(rel, set())
        for r in result["skipped"]:
            by_path.setdefault(r["path"], set()).update(range(r["start"], r["end"] + 1))
        for old in sorted((out / "view").rglob("*")):  # 前に広い範囲で作った写しを、いまの結果と取り違えない
            if old.is_file() and old.relative_to(out / "view").as_posix() not in by_path:
                old.unlink()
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
    - `scope`: 範囲を絞って作ったときの glob。その外のソースのことは、何も言っていない。
    - `unknown`: ファイル → [確定できなかった構成]。その構成では、通るとも通らないとも言わない（`GP-5`）。
      ほかの構成の行の集合にも、その構成は入れない。
    - `unbuilt`: ファイル → [ビルドに入らない構成]（#200）。`posix.c`・`win.c` のようにファイルごと分かれる条件と、
      一部の構成でしか読まないヘッダ。`files` の行の集合にも、その構成は入れない。
    - `kinds`: 重ねた構成 → 種類（"c" か "ts"）。C/C++ の構成が .ts を読まないことは
      構成の違いではないので、分かれているかは同じ種類の中で見る（`partly_built`）。
    """
    scopes = {cfg: view_scope(out / cfg) for cfg in configs}
    if len({tuple(x) for x in scopes.values()}) > 1:
        shown = "・".join(f"{c}: {' '.join(x) or '全部'}" for c, x in scopes.items())
        raise ViewError(f"構成ごとに範囲（--include）が違います。同じ範囲で build し直してください（{shown}）")
    scope = scopes[configs[0]] if configs else []
    skipped: dict[str, dict[str, set[int]]] = {}
    unknown: dict[str, list[str]] = {}
    for cfg in configs:
        base = out / cfg
        for r in json.loads((base / "skipped.json").read_text(encoding="utf-8")):
            skipped.setdefault(r["path"], {}).setdefault(cfg, set()).update(range(r["start"], r["end"] + 1))
        for rel in json.loads((base / "unknown.json").read_text(encoding="utf-8")).get("files", []):
            unknown.setdefault(rel, []).append(cfg)
    unbuilt = absent_files(out, configs, unknown)
    files: dict[str, list[dict]] = {}
    for rel in sorted(skipped):
        lines = set().union(*skipped[rel].values())
        out_of = {*unknown.get(rel, []), *unbuilt.get(rel, [])}
        groups: dict[tuple[str, ...], set[int]] = {}
        for n in lines:
            alive = tuple(c for c in configs if n not in skipped[rel].get(c, set()) and c not in out_of)
            groups.setdefault(alive, set()).add(n)
        rows = [{"lines": [a, b], "configs": list(alive)} for alive, ns in groups.items() for a, b in to_ranges(ns)]
        files[rel] = sorted(rows, key=lambda x: x["lines"])
    table: dict = {"files": files, "unknown": {rel: sorted(cs) for rel, cs in sorted(unknown.items())}}
    if unbuilt:
        table["unbuilt"] = unbuilt
    table["kinds"] = {cfg: view_kind(out / cfg) for cfg in configs}
    if scope:
        table["scope"] = scope
    return table


def absent_files(out: Path, configs: list[str], unknown: dict[str, list[str]]) -> dict[str, list[str]]:
    """ファイル → [ビルドに入らない構成]。確定できなかった構成は入れない（GP-5）。

    ヘッダは、どれかの構成が読んだものだけを載せる（どこからも読まれないヘッダのことは unbuilt.txt も言わない）。
    built.txt の無い、前の版で作った結果からは、unbuilt.txt にあるソースだけを載せる。
    失敗した翻訳単位は、#include をマクロで書いたヘッダや -include のヘッダを読む前に止まっていることがある。
    その構成で読まれなかった同じ種類のヘッダは「入らない」と言わず、unknown に足す。
    """

    def listed(cfg: str, name: str) -> set[str]:
        path = out / cfg / name
        return {x for x in path.read_text(encoding="utf-8").split("\n") if x} if path.is_file() else set()

    built = {cfg: listed(cfg, "built.txt") for cfg in configs if (out / cfg / "built.txt").is_file()}
    named = {cfg: listed(cfg, "unbuilt.txt") for cfg in configs}
    kinds = {cfg: view_kind(out / cfg) for cfg in configs}
    mentioned = set().union(*built.values(), *named.values())
    absent: dict[str, list[str]] = {}
    for cfg in configs:
        missing = (mentioned - built[cfg]) if cfg in built else named[cfg]
        if kinds[cfg] == "c" and cfg in built:
            failed = json.loads((out / cfg / "unknown.json").read_text(encoding="utf-8")).get("tus", [])
            same_kind = set().union(*(built[c] for c in built if kinds[c] == "c"))
            for rel in (missing & same_kind) - named[cfg] if failed else ():
                if cfg not in unknown.get(rel, []):
                    unknown.setdefault(rel, []).append(cfg)
        for rel in missing:
            if cfg not in unknown.get(rel, []):
                absent.setdefault(rel, []).append(cfg)
    return dict(sorted(absent.items()))


def view_kind(base: Path) -> str:
    """構成ビューの種類。"c"（翻訳単位から作った）か "ts"（ビルド時定数から作った）。記録の無い古い結果は "c"。"""
    path = base / "view.json"
    return json.loads(path.read_text(encoding="utf-8"))["kind"] if path.is_file() else "c"


def view_scope(base: Path) -> list[str]:
    """構成ビュー（views/<構成>）を作った範囲の glob。絞っていなければ空。"""
    path = base / "scope.json"
    return list(json.loads(path.read_text(encoding="utf-8"))["include"]) if path.is_file() else []


def beyond_scope(scope: list[str], path: str) -> bool:
    """path が、構成ビューを作った範囲の外のソースか（通るとも通らないとも言えない）。"""
    return bool(scope) and Path(path).suffix.lower() in READ_EXTS and not atlas_units.matches(path, scope)


def overlapping(presence: dict, path: str, start: int, end: int) -> list[dict]:
    """presence.json の行のうち、path の start〜end 行と重なるもの（構成で変わる範囲・どの構成でも通らない範囲）。"""
    return [r for r in presence.get("files", {}).get(path, []) if r["lines"][0] <= end and start <= r["lines"][1]]


def partly_built(presence: dict, path: str, configs: Iterable[str]) -> bool:
    """path が、同じ種類の構成の一部でだけビルドに入るか（どの構成にも入らないファイルは、構成の違いではないので偽）。

    比べるのは表を作った構成だけ（表に無い構成のことは分からない）。configs は、kinds の無い表のときに使う。
    """
    out_of = set(presence.get("unbuilt", {}).get(path, []))
    kinds = presence.get("kinds") or dict.fromkeys(configs, "c")
    unknown = set(presence.get("unknown", {}).get(path, []))
    groups = [{c for c, k in kinds.items() if k == kind} - unknown for kind in set(kinds.values())]
    return any(group & out_of and group - out_of for group in groups)


def same_code_in(presence: dict, view: str, refs: Iterable[dict], configs: Iterable[str]) -> str:
    """構成 view で確かめた根拠 refs が、ほかのどの構成でも同じ行として通るか（#228）。"all" か "a || b"。

    単位は 1 つの構成のビューだけを読むので、事実の presence は「確かめた構成」になる。「その構成でだけ成り立つ」と
    見せると、構成で変わらないコードの知識まで狭く読まれる。ここで言うのは、根拠の行の通り方が同じことだけで、
    マクロの値の違いまでは見ない。通るか分からない構成（UNKNOWN・範囲の外）は入れない。決められなければ空。
    確定した構成（configs）に表の無いものがあれば、"all" とは言わずに構成を並べる。
    """
    configs, refs = set(configs), list(refs)
    kinds = presence.get("kinds")
    if not kinds:  # 前の版の表。どこかに名前が出てくる構成だけを、調べたものとして扱う
        rows = [r["configs"] for found in presence.get("files", {}).values() for r in found]
        named = [*rows, *presence.get("unknown", {}).values(), *presence.get("unbuilt", {}).values()]
        kinds = dict.fromkeys(configs & {c for cs in named for c in cs}, "c")
    if view not in kinds or not refs:
        return ""
    group = sorted(c for c, k in kinds.items() if k == kinds[view])

    def dead(cfg: str) -> set[tuple[str, int]] | None:
        out = set()
        for r in refs:
            path = r["path"]
            known = cfg not in presence.get("unknown", {}).get(path, [])
            built = cfg not in presence.get("unbuilt", {}).get(path, [])
            if not known or not built or beyond_scope(presence.get("scope", []), path):
                return None
            start, end = int(r["start"]), int(r["end"])
            for row in overlapping(presence, path, start, end):
                if cfg not in row["configs"]:
                    a, b = row["lines"]
                    out |= {(path, n) for n in range(max(a, start), min(b, end) + 1)}
        return out

    mine = dead(view)
    if mine is None:
        return ""
    same = [c for c in group if c == view or dead(c) == mine]
    return "all" if same == group and configs <= set(kinds) else " || ".join(same)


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
    b.add_argument(
        "--include",
        action="append",
        default=[],
        help="調査するファイルの glob（繰り返せる。plan units の --include と同じ書き方）。既定は全部",
    )
    b.add_argument("--materialize", action="store_true", help="構成ビュー本体（通らない行を空白にした写し）も作る")
    t = sub.add_parser("ts-build", help="TypeScript のビルド時定数で 1 つの構成の正本を作る（#145）")
    t.add_argument("--defines", required=True, help="atlas_tsconst.py extract が出す定数の表")
    t.add_argument("--source", required=True, help="断面の写し（パスはここからの相対にする）")
    t.add_argument("--config", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--materialize", action="store_true", help="構成ビュー本体（通らない行を空白にした写し）も作る")
    t.add_argument(
        "--read-dir",
        action="append",
        default=[],
        help="出力の置き場と見なしたディレクトリのうち、ソースとして読むもの（断面からの相対。繰り返せる）",
    )
    p = sub.add_parser("presence", help="構成ごとの結果を重ねて presence.json を出す")
    p.add_argument("--out", required=True)
    p.add_argument("--configs", nargs="+", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "build":
            source = Path(args.source)
            result = build(load_entries(Path(args.compile_commands)), source, args.jobs, Path(args.out), args.include)
            write(Path(args.out) / args.config, result, source, args.materialize)
            n_unknown = len(result["unknown"]["tus"])
            scope = result.get("scope")
            whole = f"/{scope['translation_units']['all']}（範囲 {scope['files']} ファイル）" if scope else ""
            print(
                f"{args.config}: 翻訳単位 {result['translation_units']}{whole}・通らない範囲 {len(result['skipped'])}・"
                f"確定できない翻訳単位 {n_unknown}・ビルドに入らないファイル {len(result['unbuilt'])}"
            )
            return 1 if n_unknown else 0
        if args.cmd == "ts-build":
            source = Path(args.source)
            defines = json.loads(Path(args.defines).read_text(encoding="utf-8"))
            result = atlas_tsconst.build(source, defines, Path(args.out), args.read_dir)
            write(Path(args.out) / args.config, result, source, args.materialize)
            n_unknown = len(result["unknown"]["tus"])
            print(
                f"{args.config}: ファイル {result['translation_units']}・通らない範囲 {len(result['skipped'])}・"
                f"決められないファイル {n_unknown}"
            )
            if result["excluded"]:  # 読まなかった置き場を黙って落とさない（#203）
                shown = "・".join(f"{d}（{n}）" for d, n in result["excluded"].items())
                print(
                    f"出力の置き場として読まなかったディレクトリ: {shown}。ソースなら --read-dir に足す",
                    file=sys.stderr,
                )
            return 1 if n_unknown else 0
        json.dump(presence(Path(args.out), args.configs), sys.stdout, ensure_ascii=False, indent=1, sort_keys=True)
        print()
    except (ViewError, atlas_tsconst.TsError, OSError, json.JSONDecodeError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    atlas_unit.utf8_stdio()
    sys.exit(main())
