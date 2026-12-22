#!/usr/bin/env python3
"""clangd の静的索引を作り、常駐サーバーなしで読む（#36）。Python の標準ライブラリだけ。

構成ごとに 1 回だけ clangd-indexer で静的索引を作り、作業者はそのファイルを読むだけにする
（作業者ごとに背景索引を作り直さない。`clangd-index-server` は複数台で共有するときの任意の手段で、使わない）。

    python3 tools/atlas_clangd.py index --compile-commands <dir> --out <索引> [--format yaml]
    python3 tools/atlas_clangd.py symbols <索引.yaml> [--root <断面のルート>]        # 記号の一覧（JSON Lines）
    python3 tools/atlas_clangd.py query <索引> --root <断面のルート> <名前>...  # --index-file で読ませて引く

- clangd-indexer は `.clangd` の `CompileFlags` を読まない。フラグは compile_commands.json の側で完結させる。
- `query` は解析対象の `.clangd`（`Index.External.Server` で外へつなぐ設定もありうる）を読まないよう、
  `--enable-config=false` で clangd を起動する。`--index-file` は clangd 18 では実験的な扱いの引数なので、
  clangd の版を上げるときは `atlas-verify-tools` の確認で動くことを確かめる。
- 記号の ID（`id`）は clangd の SymbolID（USR のハッシュ）。同じ名前のオーバーロードや、ファイルごとの `static` も
  別の ID になるので、根拠の鍵に使える（#24）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_unit  # noqa: E402

INDEXER_ENV = "ATLAS_CLANGD_INDEXER"
CLANGD_ENV = "ATLAS_CLANGD"


class ClangdError(Exception):
    pass


def tool(env: str, default: str) -> list[str]:
    return shlex.split(os.environ.get(env, default))


# ---- 索引を作る -----------------------------------------------------------------------------------


# clangd-indexer は、一部の翻訳単位に失敗しても部分的な索引を出して 0 で終わる。失敗は標準エラーにだけ出る
FAILED_TU_RE = re.compile(r"(?:Error while processing|Failed to run action on) (.+?)\.?$")


def build_index(compile_commands: Path, out: Path, fmt: str = "binary") -> list[str]:
    """compile_commands.json の全翻訳単位から静的索引を作る（構成ごとに 1 回）。返すのは、解析に失敗した翻訳単位。

    一時ファイルに書き、索引ができたときだけ out に置く（失敗しても前の索引を壊さない。#215）。
    """
    db = compile_commands / "compile_commands.json" if compile_commands.is_dir() else compile_commands
    if not db.is_file():
        raise ClangdError(f"compile_commands.json がありません: {db}")
    argv = [*tool(INDEXER_ENV, "clangd-indexer"), "--executor=all-TUs", f"--format={fmt}", str(db)]
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    try:
        with part.open("wb") as fh:
            try:
                proc = subprocess.run(argv, stdout=fh, stderr=subprocess.PIPE)
            except FileNotFoundError as e:
                raise ClangdError(f"clangd-indexer が見つかりません（{INDEXER_ENV} で指定できます）: {argv[0]}") from e
        log = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        if proc.returncode != 0:
            raise ClangdError(f"clangd-indexer が失敗しました（exit {proc.returncode}）: " + " / ".join(log[-5:]))
        if not part.stat().st_size:
            raise ClangdError("clangd-indexer の索引が空です: " + " / ".join(log[-5:]))
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    return sorted({m.group(1) for line in log if (m := FAILED_TU_RE.search(line.strip()))})


# ---- YAML の索引を読む ------------------------------------------------------------------------------


def _scalar(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return json.loads(text)
    return text


def yaml_documents(text: str) -> list[tuple[str, dict]]:
    """clangd-indexer の YAML（--format=yaml）を読む。読むのは字下げ 2 の写像だけ（この形式に足りる分）。"""
    docs: list[tuple[str, dict]] = []
    stack: list[tuple[int, dict]] = []
    for raw in text.split("\n"):
        if raw.startswith("---"):
            root: dict = {}
            docs.append((raw[3:].strip(), root))
            stack = [(-1, root)]
            continue
        if not stack or not raw.strip() or raw.strip() == "..." or raw.lstrip().startswith("- "):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        key, sep, value = raw.strip().partition(":")
        if not sep:
            continue
        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        if value.strip():
            parent[key] = _scalar(value)
        else:
            child: dict = {}
            parent[key] = child
            stack.append((indent, child))
    return docs


def _loc(node: dict | None, root: Path | None) -> dict | None:
    if not node or not node.get("FileURI"):
        return None
    path = unquote(urlparse(node["FileURI"]).path)
    if root is not None:
        try:
            path = Path(path).resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass  # 断面の外（システムのヘッダなど）は絶対パスのまま
    start = node.get("Start", {})
    end = node.get("End", {})
    # 索引の行と桁は 0 始まり。根拠（path:line）に合わせて行は 1 始まりにする
    return {
        "path": path,
        "line": int(start.get("Line", 0)) + 1,
        "column": int(start.get("Column", 0)) + 1,
        "end_line": int(end.get("Line", 0)) + 1,
    }


def symbols(text: str, root: Path | None = None) -> list[dict]:
    """索引の記号を、決定的な順（パス・行・ID）で返す。"""
    out = []
    for tag, doc in yaml_documents(text):
        if tag != "!Symbol":
            continue
        decl = _loc(doc.get("CanonicalDeclaration"), root)
        out.append(
            {
                "id": doc.get("ID", ""),
                "name": doc.get("Name", ""),
                "scope": doc.get("Scope", ""),
                "kind": (doc.get("SymInfo") or {}).get("Kind", ""),
                "decl": decl,
                "def": _loc(doc.get("Definition"), root),
                "refs": int(doc.get("References", 0) or 0),
            }
        )
    return sorted(out, key=_order)


def _order(sym: dict) -> tuple[str, int, str]:
    where = sym["def"] or sym["decl"] or {}
    return where.get("path", ""), where.get("line", 0), sym["id"]


def load_symbols(path: Path) -> dict[str, dict]:
    """symbols の出力（JSON Lines）を ID ごとに読む。"""
    table = {}
    for line in path.read_text(encoding="utf-8").split("\n"):
        if line.strip():
            s = json.loads(line)
            table[s["id"]] = s
    return table


# ---- clangd に --index-file で読ませて引く --------------------------------------------------------


class Lsp:
    """clangd との最小の LSP のやり取り（標準入出力）。"""

    def __init__(self, argv: list[str]) -> None:
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except FileNotFoundError as e:
            raise ClangdError(f"clangd が見つかりません（{CLANGD_ENV} で指定できます）: {argv[0]}") from e
        self.next_id = 0

    def send(self, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        assert self.proc.stdin is not None
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def recv(self) -> dict:
        assert self.proc.stdout is not None
        length = 0
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise ClangdError("clangd が応答の途中で終わりました")
            if line in (b"\r\n", b"\n"):
                break
            name, _, value = line.decode("ascii").partition(":")
            if name.strip().lower() == "content-length":
                length = int(value)
        return json.loads(self.proc.stdout.read(length))

    def call(self, method: str, params: object) -> object:
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        while True:
            msg = self.recv()
            if msg.get("id") == self.next_id and "method" not in msg:
                if "error" in msg:
                    raise ClangdError(f"{method}: {msg['error']}")
                return msg.get("result")

    def close(self) -> None:
        try:
            self.call("shutdown", None)
            self.send({"jsonrpc": "2.0", "method": "exit"})
            self.proc.wait(timeout=10)
        except (ClangdError, OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        finally:
            for pipe in (self.proc.stdin, self.proc.stdout):
                if pipe is not None:
                    pipe.close()


def query(
    index: Path, root: Path, names: list[str], compile_commands_dir: Path | None = None, timeout: float = 30.0
) -> list[dict]:
    """静的索引だけで記号の場所を引く（背景索引は作らない・解析対象の .clangd は読まない）。"""
    argv = [
        *tool(CLANGD_ENV, "clangd"),
        f"--index-file={index}",
        "--background-index=false",
        "--enable-config=false",
        "--log=error",
    ]
    if compile_commands_dir is not None:
        argv.append(f"--compile-commands-dir={compile_commands_dir}")
    lsp = Lsp(argv)
    try:
        lsp.call("initialize", {"processId": None, "rootUri": root.resolve().as_uri(), "capabilities": {}})
        lsp.send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        # clangd は静的索引を別のスレッドで読み込むので、読み終わる前の問い合わせは空になる。
        # どれかの名前が引けるまで待ってから、すべての名前を引き直す（全部が無い名前なら timeout 秒で諦める）。
        deadline = time.monotonic() + timeout
        while not any(lsp.call("workspace/symbol", {"query": n}) for n in names) and time.monotonic() < deadline:
            time.sleep(0.2)
        out = []
        for name in names:
            for hit in lsp.call("workspace/symbol", {"query": name}) or []:  # type: ignore[union-attr]
                if hit.get("name") != name:
                    continue
                loc = _loc(
                    {
                        "FileURI": hit["location"]["uri"],
                        "Start": {"Line": hit["location"]["range"]["start"]["line"]},
                        "End": {"Line": hit["location"]["range"]["end"]["line"]},
                    },
                    root,
                )
                out.append(
                    {"query": name, "name": hit["name"], "container": hit.get("containerName", ""), **(loc or {})}
                )
        return sorted(out, key=lambda h: (h["query"], h.get("path", ""), h.get("line", 0)))
    finally:
        lsp.close()


# ---- コマンド -----------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("index", help="clangd-indexer で静的索引を作る")
    a.add_argument("--compile-commands", required=True, help="compile_commands.json か、それがあるディレクトリ")
    a.add_argument("--out", required=True)
    a.add_argument("--format", choices=["binary", "yaml"], default="binary")
    s = sub.add_parser("symbols", help="YAML の索引から記号の一覧（JSON Lines）を出す")
    s.add_argument("index")
    s.add_argument("--root", help="パスをこのディレクトリからの相対にする（断面の写しのルート）")
    q = sub.add_parser("query", help="clangd に --index-file で索引を読ませて、名前から場所を引く")
    q.add_argument("index")
    q.add_argument("--root", required=True)
    q.add_argument("--compile-commands-dir")
    q.add_argument("names", nargs="+")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "index":
            failed = build_index(Path(args.compile_commands), Path(args.out), args.format)
            print(f"wrote {args.out}")
            if failed:  # 欠けた索引を、全部入った索引と取り違えない
                shown = "、".join(failed[:5]) + (f" ほか {len(failed) - 5} 件" if len(failed) > 5 else "")
                print(
                    f"warning: 解析に失敗した翻訳単位が {len(failed)} 件あり、索引に欠けがあります: {shown}",
                    file=sys.stderr,
                )
                return 1
        elif args.cmd == "symbols":
            text = Path(args.index).read_text(encoding="utf-8")
            for sym in symbols(text, Path(args.root) if args.root else None):
                print(json.dumps(sym, ensure_ascii=False, sort_keys=True))
        else:
            cdb = Path(args.compile_commands_dir) if args.compile_commands_dir else None
            for hit in query(Path(args.index), Path(args.root), args.names, cdb):
                print(json.dumps(hit, ensure_ascii=False, sort_keys=True))
    except (ClangdError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    atlas_unit.utf8_stdio()
    sys.exit(main())
