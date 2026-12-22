#!/usr/bin/env python3
"""atlas_review.py — 人の確認状態の台帳・その検証器・根拠のハッシュ・変更からの対応付け（調査ランナーが使う）。

確定論で決められる所をスクリプトにする（docs/designs/review-status-and-audit.md）。

- 台帳（#38）: 確認状態の正本は ``review/status.review.jsonl`` だけ
  （VEX にならった独自の形式。OpenVEX 互換とは言わない）。
  項目の front-matter には ``units:`` だけを残し、項目の状態は表示のときに合成規則
  （否認 > 要再確認 > 未確認 > 対象外 > 確認済み・修正して確認）で出す。
- 検証器（#25）: 1 行ごとの形、``statement_id`` が中身のハッシュと合うこと、基準のコミットにあった記録が
  集合として変わらず残っていること（読めなければ不合格）、許される状態の遷移、生成器（``bot:``・``generator:``）が
  書ける状態の制限、対象外の理由・否認の理由と対処。JSON Schema の検証は標準ライブラリで要る範囲だけ実装する。
- 根拠のハッシュ（#24）: 引用範囲のコードを、先頭のライセンスヘッダとコメントと空白を除いたトークンの並びで比べる。
  コメントの書き方は拡張子で分ける（C 系は // と /* */、Python・シェル・CMake などは #、不明な形式は捨てない）。
  行がずれたら同じトークンの並びを探して追い、見つからなければ宣言の行で探し（中身が変わった）、
  それも無ければ「根拠が消えた」とする。presence の条件もハッシュに入れる。コードのハッシュ（``evidence_hash``）と
  項目の版（``item_versions``）は分ける。
- 監査（#38）: 作り直した単位は「未確認」（前回の確認への参照を残す）、根拠が変わった単位は「要再確認」、
  期限は外部境界と運用前提の単位だけ、否認された単位を入力に持つ上位の単位は依存をたどって「要再確認」。
- 対応付け（#26）: 変更の差分の行 → 台帳の事実の根拠 → 項目 → 単位を決定的に引く。1 段だけ被参照をたどり、
  新しいファイルは「まだ束にない」として分けて出す。

Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable

import atlas_units

STATUS_FILE = "review/status.review.jsonl"
STATUSES = ("unreviewed", "confirmed", "corrected", "disputed", "stale", "not_applicable")
JUSTIFICATIONS = ("outside_scope", "config_excluded", "dead_code", "generated_code", "superseded")
ACTIONS = ("fix", "remove", "regenerate")
MACHINE_PREFIXES = ("bot:", "generator:")
MACHINE_MAY = ("stale", "unreviewed")  # 生成器が書ける状態（#25）
REVIEWER_RE = re.compile(r"^(github|gitlab|user|bot|generator):[A-Za-z0-9][A-Za-z0-9._@/-]*$")
RFC3339_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
STATEMENT_ID_RE = re.compile(r"^ST-[0-9a-f]{16}$")
# 表示のときの合成（小さいほど強い。#38）
RANK = {"disputed": 0, "stale": 1, "unreviewed": 2, "not_applicable": 3, "corrected": 4, "confirmed": 4}
LABEL = {
    "unreviewed": "未確認",
    "confirmed": "確認済み",
    "corrected": "修正して確認",
    "disputed": "否認",
    "stale": "要再確認",
    "not_applicable": "対象外",
}
REVIEWED = ("confirmed", "corrected", "not_applicable")
TIME_KINDS = ("interface", "operation")  # 時間で期限を付ける単位（外部境界と運用前提）
EXPIRY_DAYS = 180
IMPORTANT_EXPIRY_DAYS = 90
GONE = "gone"
GENERATOR_REVIEWER = "generator:atlas_review"

STATEMENT_SCHEMA = {
    "required": ("statement_id", "unit", "status", "reviewer", "reviewed_at", "evidence_hash", "basis_commit"),
    "types": {
        "statement_id": str,
        "unit": str,
        "status": str,
        "reviewer": str,
        "reviewed_at": str,
        "evidence_hash": str,
        "basis_commit": str,
        "justification": (str, type(None)),
        "notes": str,
        "action": str,
        "item_versions": dict,
        "configurations": list,
        "via": dict,
        "campaign": (str, type(None)),
        "generator": str,
        "previous": (str, type(None)),
        "reason": str,
    },
}


def canonical(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def statement_id(statement: dict) -> str:
    body = {k: v for k, v in statement.items() if k != "statement_id"}
    return "ST-" + hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()[:16]


def make_statement(**fields: object) -> dict:
    statement = {k: v for k, v in fields.items() if v is not None}
    statement["statement_id"] = statement_id(statement)
    return statement


def is_machine(reviewer: str) -> bool:
    return reviewer.startswith(MACHINE_PREFIXES)


# ---- 検証器（#25） --------------------------------------------------------------------------------


def statement_problems(s: object, where: str, units: set[str] | None) -> list[str]:
    if not isinstance(s, dict):
        return [f"{where}: 記録が JSON のオブジェクトではありません"]
    problems = []
    for key in STATEMENT_SCHEMA["required"]:
        if key not in s:
            problems.append(f"{where}: {key} がありません")
    for key, value in s.items():
        expected = STATEMENT_SCHEMA["types"].get(key)
        if expected is None:
            problems.append(f"{where}: 知らない欄です: {key}")
        elif not isinstance(value, expected):
            problems.append(f"{where}: {key} の型が違います")
    if problems:
        return problems
    if not STATEMENT_ID_RE.match(s["statement_id"]) or s["statement_id"] != statement_id(s):
        problems.append(f"{where}: statement_id が中身のハッシュと合いません（書き換えた？）")
    if s["status"] not in STATUSES:
        problems.append(f"{where}: 状態が違います: {s['status']}")
    if not REVIEWER_RE.match(s["reviewer"]):
        problems.append(f"{where}: reviewer の形が違います（github:<名前> など）: {s['reviewer']}")
    if not RFC3339_RE.match(s["reviewed_at"]):
        problems.append(f"{where}: reviewed_at は時差つきの RFC 3339 で書きます: {s['reviewed_at']}")
    if not HASH_RE.match(s["evidence_hash"]):
        problems.append(f"{where}: evidence_hash は sha256:<64 桁> で書きます")
    if not COMMIT_RE.match(s["basis_commit"]):
        problems.append(f"{where}: basis_commit は 40 桁のコミットで書きます")
    for k, v in (s.get("item_versions") or {}).items():
        if not isinstance(v, str) or not HASH_RE.match(v):
            problems.append(f"{where}: item_versions の {k} は sha256:<64 桁> で書きます")
    if s["status"] == "not_applicable" and s.get("justification") not in JUSTIFICATIONS:
        problems.append(f"{where}: 対象外には理由（{'・'.join(JUSTIFICATIONS)}）が要ります")
    if s["status"] == "disputed":
        if not str(s.get("notes", "")).strip():
            problems.append(f"{where}: 否認には理由（notes）が要ります")
        if s.get("action") not in ACTIONS:
            problems.append(f"{where}: 否認には対処（{'・'.join(ACTIONS)}）が要ります")
    if units is not None and s["unit"] not in units:
        problems.append(f"{where}: 単位が review/units.jsonl にありません: {s['unit']}")
    return problems


def transition_problems(statements: list[tuple[str, dict]]) -> list[str]:
    """許される状態の遷移と、生成器が書ける状態の制限（ファイルの順に、単位ごとにたどる）。"""
    problems = []
    current: dict[str, str] = {}
    for where, s in statements:
        prev = current.get(s["unit"])
        status = s["status"]
        if is_machine(s["reviewer"]):
            if status not in MACHINE_MAY:
                problems.append(f"{where}: 生成器は {LABEL[status]} を書けません（人の操作で付けます）")
            elif status == "stale" and prev not in REVIEWED:
                problems.append(f"{where}: 要再確認は確認済み・修正して確認・対象外からだけ付きます（いまは {prev}）")
        elif status == "stale":
            problems.append(f"{where}: 要再確認は監査が付けます（人は確認済み・否認などを書きます）")
        current[s["unit"]] = status
    return problems


def parse_lines(text: str, label: str) -> tuple[list[tuple[str, dict]], list[str]]:
    out, problems = [], []
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        where = f"{label}:{n}"
        try:
            out.append((where, json.loads(line)))
        except json.JSONDecodeError as e:
            problems.append(f"{where}: JSON として読めません: {e}")
    return out, problems


def ledger_problems(text: str, base_text: str | None, units: set[str] | None) -> list[str]:
    """台帳の検証。base_text は基準のコミットの台帳（None = 基準のコミットが読めない。空文字 = まだ無かった）。"""
    statements, problems = parse_lines(text, STATUS_FILE)
    valid = []
    for where, s in statements:
        p = statement_problems(s, where, units)
        problems += p
        if not p:
            valid.append((where, s))
    ids = [s["statement_id"] for _, s in valid]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(f"{STATUS_FILE}: 同じ記録が 2 回あります: {dup}")
    problems += transition_problems(valid)
    if base_text is None:
        problems.append(f"{STATUS_FILE}: 基準のコミットが読めないので、追記だけかを確かめられません（不合格に倒す）")
    else:
        now = {canonical(s) for _, s in statements if isinstance(s, dict)}
        base, _ = parse_lines(base_text, f"{STATUS_FILE}（基準）")
        for _, s in base:
            if canonical(s) not in now:
                sid = s.get("statement_id", "?") if isinstance(s, dict) else "?"
                problems.append(f"{STATUS_FILE}: 基準のコミットにあった記録が消えたか書き換わりました: {sid}")
    return problems


def fold(statements: list[dict]) -> dict[str, dict]:
    """単位ごとの最新の記録（追記だけの台帳を畳む）。"""
    latest: dict[str, dict] = {}
    for s in statements:
        latest[s["unit"]] = s
    return latest


def item_state(units: list[str], latest: dict[str, dict]) -> str:
    """項目の状態: 属する単位の状態のうち、いちばん強いもの（単位が無ければ未確認）。"""
    states = [latest[u]["status"] if u in latest else "unreviewed" for u in units] or ["unreviewed"]
    return min(states, key=lambda x: (RANK[x], x))


def fact_states(items: list[dict], item_states: dict[str, str]) -> dict[str, str]:
    """事実の状態: その事実を元にする項目の状態のうち、否認でないものでいちばん強いもの（#113・#120）。

    すべての項目が否認なら否認。どの項目も使っていない事実は載らない（未確認として扱う）。
    """
    owners: dict[str, list[str]] = {}
    for it in items:
        for f in it.get("derived_from", []):
            owners.setdefault(f, []).append(item_states.get(it["id"], "unreviewed"))
    out = {}
    for fid, states in owners.items():
        live = [s for s in states if s != "disputed"]
        out[fid] = min(live, key=lambda x: (RANK[x], x)) if live else "disputed"
    return out


# ---- 根拠のハッシュ（#24） --------------------------------------------------------------------------

_STR = r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'"
_WORD = r"[A-Za-z_][A-Za-z0-9_]*|\d[\w.]*|\S"
_BLOCK = r"//[^\n]*|/\*.*?\*/"
# コメントの書き方ごとのトークンの正規表現（#24・#158）。言語で `#` や `//` の意味が違うので、拡張子で分ける。
# c: // と /* */ がコメント。# の行（プリプロセッサ）は、コメントを除いて 1 つのトークンとして残す（変われば分かる）。
# js・curly: // と /* */ がコメント。# はただの字（JavaScript の #x、Rust の #[...]）。複数行の文字列を持つ。
# pound: 文字列の外の # から行末がコメント（Python・Starlark・GN・TOML）。
# cmake: 同じだが、文字列は " だけで改行を含められ、[[ ]] と #[[ ]] がある。
# hash: 行頭か空白の後の # だけがコメント（シェルの $#・${x#y}、YAML の a#b、Perl の s#a#b# は値の一部）。
# plain: コメントを持たない（JSON・不明な形式など）。何も捨てない。
_DIRECTIVE = r"#(?:[^\n/\"'\\]+|/\*.*?\*/|" + _STR + r"|\\[^\n]|(?!//)[^\n])*"
_TRIPLE_D = r"\"\"\"(?:\\.|[^\\])*?\"\"\""
_TRIPLE = _TRIPLE_D + r"|'''(?:\\.|[^\\])*?'''"
_RAW = r"(?:u8|[uUL])?R\"(?P<raw>[^()\\\s]{0,16})\(.*?\)(?P=raw)\""
_JS_REGEX = r"(?<=[(=,:\[!&|?{;])[ \t]*/(?![*/])(?:\\[^\n]|\[(?:\\[^\n]|[^\]\\\n])*\]|[^/\\\[\n])+/"
TOKEN_RES = {
    "c": re.compile("|".join((_BLOCK, _DIRECTIVE, _RAW, _STR, _WORD)), re.S),
    "js": re.compile("|".join((_JS_REGEX, _BLOCK, r"`(?:\\.|[^\\`])*`", _STR, _WORD)), re.S),
    "curly": re.compile("|".join((_BLOCK, r"`[^`]*`", _TRIPLE_D, _STR, _WORD)), re.S),
    "pound": re.compile("|".join((r"#[^\n]*", _TRIPLE, _STR, _WORD)), re.S),
    "cmake": re.compile(
        r"#\[(?P<c>=*)\[.*?\](?P=c)\]|#[^\n]*|\[(?P<b>=*)\[.*?\](?P=b)\]|\"(?:\\.|[^\"\\])*\"|" + _WORD, re.S
    ),
    "hash": re.compile(r"(?<![^\s])#[^\n]*|" + _STR + "|" + _WORD, re.S),
    "plain": re.compile(_STR + "|" + _WORD, re.S),
}
C_LIKE = ("c", "js", "curly")
POUND_LIKE = ("hash", "pound", "cmake")
# 前の作り方（#158 より前）。前に記録した確認と比べるためだけに使う（evidence_changed）
_LEGACY_C = re.compile(_BLOCK + r"|#[^\n]*|" + _STR + "|" + _WORD, re.S)
LEGACY_TOKEN_RES = {
    **dict.fromkeys(C_LIKE, _LEGACY_C),
    **dict.fromkeys(POUND_LIKE, TOKEN_RES["hash"]),
    "plain": TOKEN_RES["plain"],
}
DIRECTIVE_COMMENT_RE = re.compile(r"/\*.*?\*/|" + _STR + r"|\\.", re.S)
C_EXTS = frozenset(".c .h .cc .cpp .cxx .c++ .hh .hpp .hxx .h++ .ipp .inl .tcc .m .mm".split())
JS_EXTS = frozenset(".js .jsx .mjs .cjs .ts .tsx .mts .cts".split())
CURLY_EXTS = frozenset(
    ".java .go .rs .cs .swift .kt .kts .scala .groovy .gradle .dart .proto .fidl .mojom .idl".split()
)
POUND_EXTS = frozenset(".py .pyi .toml .gn .gni .bzl .bazel .star".split())
POUND_NAMES = frozenset("BUILD BUILD.gn WORKSPACE .gn".split())
HASH_EXTS = frozenset(
    ".r .nix .tf .sh .bash .zsh .ksh .rb .pl .pm .yaml .yml .mk .mak .ps1 .conf .cfg .dockerfile".split()
)
HASH_NAMES = frozenset("Makefile makefile GNUmakefile Dockerfile Containerfile Kconfig Rakefile Gemfile".split())
LICENSE_RE = re.compile(r"copyright|license|spdx-license-identifier", re.I)


def comment_style(path: str) -> str:
    """パスからコメントの書き方を決める（TOKEN_RES の名前）。パスが無ければ c（以前と同じ）。"""
    if not path:
        return "c"
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    if name in POUND_NAMES:
        return "pound"
    if name == "CMakeLists.txt":
        return "cmake"
    if name in HASH_NAMES or name.startswith("Kconfig"):
        return "hash"
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    for style, exts in (("c", C_EXTS), ("js", JS_EXTS), ("curly", CURLY_EXTS), ("pound", POUND_EXTS)):
        if ext in exts:
            return style
    if ext == ".cmake":
        return "cmake"
    return "hash" if ext in HASH_EXTS else "plain"


def tokens(text: str, style: str = "c", legacy: bool = False) -> list[str]:
    """コメントと空白を除いたトークン。C の書き方では、プリプロセッサの行を 1 つのトークンにまとめ、空白を詰める。"""
    return [tok for _, tok in placed_tokens(text, style, legacy)]


def placed_tokens(text: str, style: str, legacy: bool = False) -> Iterable[tuple[int, str]]:
    """トークンと、その始まりの行（0 始まり）。行をまたぐ文字列は行ごとに分ける（範囲を行で切り出せるように）。"""
    text = text.replace("\r\n", "\n")
    line = at = 0
    for m in (LEGACY_TOKEN_RES if legacy else TOKEN_RES)[style].finditer(text):
        tok = m.group()
        if style in C_LIKE and tok.startswith(("//", "/*")):
            continue
        if style in POUND_LIKE and tok.startswith("#"):
            continue
        line += text.count("\n", at, m.start())
        at = m.start()
        if tok.startswith("#") and (style == "c" or legacy and style in C_LIKE):
            if not legacy:  # コメントを除く（中の改行は行の数を合わせるために残す）
                tok = DIRECTIVE_COMMENT_RE.sub(
                    lambda c: " " + "\n" * c.group().count("\n") if c.group().startswith("/*") else c.group(), tok
                )
            tok = "\n".join(" ".join(x.split()) for x in tok.split("\n"))
        if legacy or "\n" not in tok:
            yield line, tok
        else:
            yield from ((line + n, part) for n, part in enumerate(tok.split("\n")) if part)


def strip_license(lines: list[str], start: int, style: str = "c") -> list[str]:
    """範囲がファイルの先頭から始まるとき、先頭のライセンスヘッダ（コメントの塊）を除く。"""
    if start != 1 or style == "plain":
        return lines
    text = "\n".join(lines)
    if style in POUND_LIKE:
        m = re.match(r"(?:#![^\n]*\n)?((?:[ \t]*#[^\n]*\n)+)", text + "\n")
        if m and LICENSE_RE.search(m.group(1)):
            return text[m.end() :].splitlines()
        return lines
    m = re.match(r"\s*(/\*.*?\*/|(?:\s*//[^\n]*\n)+)", text, re.S)
    if m and LICENSE_RE.search(m.group(1)):
        return text[m.end() :].split("\n")
    return lines


def token_hash(lines: list[str], start: int = 0, path: str = "", legacy: bool = False) -> str:
    style = comment_style(path)
    toks = tokens("\n".join(strip_license(lines, start, style)), style, legacy)
    return hashlib.sha256("\x1f".join(toks).encode("utf-8")).hexdigest()


def rows_hash(rows: list[list[str]]) -> str:
    """行ごとのトークン（token_rows の一部）のハッシュ。範囲がコメントや文字列の途中から始まってもよい（#158）。"""
    return hashlib.sha256("\x1f".join(t for row in rows for t in row).encode("utf-8")).hexdigest()


def anchor(lines: list[str], path: str = "") -> str:
    """宣言の行（範囲の最初の、コメントでも空でもない行）を、空白を詰めた形で。"""
    return next((x for x in line_tokens(lines, path) if x), "")


def token_rows(lines: list[str], path: str = "", legacy: bool = False) -> list[list[str]]:
    """行ごとのトークン。複数行のコメントの中の行は空になる（ファイルをまとめて読む。#158）。"""
    style = comment_style(path)
    if legacy:
        return [tokens(line, style, legacy) for line in lines]
    rows: list[list[str]] = [[] for _ in lines]
    for n, tok in placed_tokens("\n".join(x.rstrip("\r") for x in lines), style):
        rows[n].append(tok)
    return rows


def line_tokens(lines: list[str], path: str = "", legacy: bool = False) -> list[str]:
    """行ごとのトークンを空白でつないだもの。"""
    return [" ".join(row) for row in token_rows(lines, path, legacy)]


def locate(
    old: list[str],
    start: int,
    new: list[str] | None,
    path: str = "",
    new_rows: list[list[str]] | None = None,
    legacy: bool = False,
    old_rows: list[list[str]] | None = None,
) -> tuple[str, int, int]:
    """前の断面の範囲（old、開始行 start）を、いまのファイル（new）で探す。

    返す状態: same（同じ場所で同じ中身）・moved（行がずれただけ）・changed（宣言の行は見つかるが中身が違う）・gone。
    行がずれた先を探すときは、範囲の最初の宣言の行と同じトークンの行だけを候補にして、そこだけでハッシュを比べる
    （ファイルの全部の位置でハッシュを取り直すと、大きなファイルで遅い。#24）。
    new_rows は new の token_rows、old_rows は前のファイル全体の token_rows から範囲を切り出したもの
    （1 回だけ作って使い回す。範囲がコメントや文字列の途中から始まるとき、範囲だけを読むと違う
    トークンになるので、ファイル全体から切り出す。#158）。
    """
    if new is None or not old:
        return GONE, 0, 0
    n = len(old)
    if new_rows is None:
        new_rows = token_rows(new, path, legacy)
    if old_rows is None:
        old_rows = token_rows(old, path, legacy)

    def digest(i: int) -> str:
        return token_hash(new[i : i + n], i + 1, path, True) if legacy else rows_hash(new_rows[i : i + n])

    want = token_hash(old, start, path, True) if legacy else rows_hash(old_rows)
    if start - 1 + n <= len(new) and digest(start - 1) == want:
        return "same", start, start + n - 1
    first = next((k for k, x in enumerate(old_rows) if x), None)
    key = old_rows[first] if first is not None else []
    hits = [i for i, x in enumerate(new_rows) if key and x == key]
    if first is None:  # 範囲がコメントと空行だけ: 宣言の行が無いので、全部の位置で比べる
        positions: Iterable[int] = range(len(new) - n + 1)
    else:
        positions = [i - first for i in hits if 0 <= i - first <= len(new) - n]
    candidates = [i for i in positions if digest(i) == want]
    if candidates:
        i = min(candidates, key=lambda c: (abs(c + 1 - start), c))
        return "moved", i + 1, i + n
    if len(hits) == 1:
        i = hits[0]
        return "changed", i + 1, min(len(new), i + n)
    return GONE, 0, 0


def attach_symbols(refs: list[dict], table: list[dict]) -> list[dict]:
    """根拠の範囲に、その中で定義される最初の記号の ID（clangd の SymbolID。USR から作る）を添える（#24）。

    table は tools/atlas_clangd.py symbols の出力（事実を作った断面の索引）。範囲の中に定義が無ければ添えない。
    同じ名前のオーバーロードやファイルごとの static も ID が違うので、行がずれた先を名前でなく記号で探せる。
    """
    by_path: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for sym in table:
        where = sym.get("def")
        if where:
            by_path[where["path"]].append((where["line"], sym["id"]))
    for defs in by_path.values():
        defs.sort()
    for ref in refs:
        hit = next(((ln, sid) for ln, sid in by_path.get(ref["path"], []) if ref["start"] <= ln <= ref["end"]), None)
        if hit:
            ref["symbol"], ref["symbol_line"] = hit[1], hit[0]
    return refs


def locate_by_symbol(
    old: list[str],
    start: int,
    new: list[str] | None,
    path: str,
    ref: dict,
    symbols: dict[str, dict],
    same: Callable[[int, int], bool],
) -> tuple[str, int, int] | None:
    """記号の ID で範囲を探す。記号の無い根拠なら None（ほかの探し方に任せる）。

    記号がいまの索引に無い・別のファイルへ移ったときは gone（根拠が消えた）。
    あれば、定義の行のずれだけ範囲をずらして比べる（same(開始, 終わり) が、その範囲の中身が前と同じか）。
    """
    sid = ref.get("symbol")
    if not sid or new is None:
        return None
    sym = symbols.get(sid)
    where = (sym or {}).get("def")
    if not where or where["path"] != path:
        return GONE, 0, 0
    s = start + where["line"] - int(ref.get("symbol_line", start))
    n = len(old)
    if s < 1 or s > len(new):
        return GONE, 0, 0
    e = min(len(new), s + n - 1)  # ファイルの末尾の定義が短くなっても、定義はある（消えたのではない。#167）
    if same(s, e):
        return ("same" if s == start else "moved"), s, e
    return "changed", s, e


# ---- 引用範囲が参照する定義（#125） -------------------------------------------------------------------

DEFINE_RE = re.compile(r"^\s*#\s*define\s+([A-Za-z_]\w*)")
INCLUDE_RE = re.compile(r'^\s*#\s*include\s*"([^"]+)"')
IDENT_RE = re.compile(r"[A-Za-z_]\w*")
TYPE_WORDS = frozenset("struct union enum class interface".split())
TYPE_STARTS = TYPE_WORDS | {"typedef", "using", "type", "template"}
# 型の定義の前に付く語（読み飛ばす）
TYPE_PREFIXES = frozenset(
    "export declare default abstract public private protected internal static final sealed partial inline extern "
    "friend const".split()
)
NOT_NAMES = TYPE_WORDS | frozenset("typedef void int char short long float double signed unsigned bool const".split())
TYPE_HEAD_MAX = 12  # 定義の頭（{ か ; まで）を探す行数の上限
CONTINUES = frozenset(
    ["=", "|", "&", ",", ":", "?", "keyof", "typeof", "extends", "infer"]
)  # 文が次の行へ続く行の終わり
ALIAS_MAX = 50  # 型の別名の文で、括弧の外にある行数の上限
INCLUDES_MAX = 400  # たどる #include のファイルの数の上限


def brace_end(rows: list[list[str]], start: int) -> int:
    """start 行（0 始まり）から括弧の対応で定義の終わりの行を決める（コメントと文字列の中の括弧は数えない）。"""
    depth, opened = 0, False
    for i in range(start, len(rows)):
        for tok in rows[i]:
            opened = opened or tok == "{"
            depth += (tok == "{") - (tok == "}")
        if opened and depth <= 0:
            return i
    return len(rows) - 1


def skip_group(toks: list[str], k: int, open_: str, close: str) -> int:
    """toks[k] の開き括弧に対応する閉じ括弧の次の位置。"""
    depth = 0
    while k < len(toks):
        depth += (toks[k] == open_) - (toks[k] == close)
        k += 1
        if depth <= 0:
            break
    return k


def plain_words(toks: list[str]) -> list[str]:
    """括弧・山括弧・角括弧の中（属性・型の引数・要素数）を除いた語。"""
    out, k = [], 0
    pairs = {"(": ")", "<": ">", "[": "]"}
    while k < len(toks):
        if toks[k] in pairs:
            k = skip_group(toks, k, toks[k], pairs[toks[k]])
            continue
        out.append(toks[k])
        k += 1
    return out


def alias_end(rows: list[list[str]], start: int, script: bool) -> int:
    """; までの文の終わりの行。script（; を書かない言語）なら、括弧が閉じて続きの記号の無い行で終える。"""
    depth = outside = 0
    for i in range(start, len(rows)):
        prev = ""
        for tok in rows[i]:
            depth += (tok in ("(", "[", "{")) - (tok in (")", "]", "}"))
            if script:  # Pick<⏎ ... ⏎> の型の引数。=> の > は数えない
                depth += (tok == "<") - (tok == ">" and prev != "=")
            if tok == ";" and depth <= 0:
                return i
            prev = tok
        outside += depth <= 0
        if outside > ALIAS_MAX:
            return start  # ; の無い壊れた文を、ファイルの終わりまで読まない
        if script and depth <= 0 and rows[i] and rows[i][-1] not in CONTINUES and rows[i][-2:] != ["=", ">"]:
            after = next((r[0] for r in rows[i + 1 :] if r), "")
            if after not in ("|", "&", "?", ":", "=", "extends"):
                return i
    return len(rows) - 1


def type_names(rows: list[list[str]], i: int, script: bool) -> tuple[list[str], int]:
    """i 行から始まる型の定義の名前と終わりの行（定義でなければ空）。前方宣言・型を返す関数・変数は数えない。"""
    row = rows[i]
    if "template" in row and row.count("<") > row.count(">"):  # template <…> が次の行へ続く
        for j in range(i + 1, min(len(rows), i + TYPE_HEAD_MAX)):
            row = [*row, *rows[j]]
            if row.count("<") <= row.count(">"):
                rest = row[skip_group(row, row.index("<"), "<", ">") :]
                if not rest and j + 1 < len(rows):
                    j, rest = j + 1, rows[j + 1]
                return type_names(_Overlay(rows, j, rest), j, script)  # type: ignore[arg-type]
        return [], i
    k = 0
    while k < len(row) and (row[k] in TYPE_PREFIXES or row[k] == "template"):
        k += 1
        if row[k - 1] == "template" and k < len(row) and row[k] == "<":
            k = skip_group(row, k, "<", ">")
    word = row[k] if k < len(row) else ""
    if word not in TYPE_STARTS:
        return [], i
    after = row[k + 1] if k + 1 < len(row) else ""
    if word == "using" or (word == "type" and script):
        if not IDENT_RE.fullmatch(after) or "=" not in row[k + 2 :] + (rows[i + 1] if i + 1 < len(rows) else []):
            return [], i  # using namespace std; や、type という名前の変数
        return [after], alias_end(rows, i, script)
    names: list[str] = []
    typedef = word == "typedef"
    if typedef:
        k += 1
        while k < len(row) and row[k] in ("const", "volatile"):
            k += 1
        word = row[k] if k < len(row) else ""
    head: list[str] = []
    stop, angle = "", 0
    if word in TYPE_WORDS:
        for j in range(i, min(len(rows), i + TYPE_HEAD_MAX)):
            for tok in rows[j][k + 1 :] if j == i else rows[j]:
                angle = max(0, angle + (tok == "<") - (tok == ">" and head[-1:] != ["="]))
                if tok in ("{", ";", "=") and not angle:  # 型の引数の既定値（<T = {}>）の中は読み飛ばす
                    stop = tok
                    break
                head.append(tok)
            if stop:
                break
        if stop == "{":
            cut = next(
                (n for n, t in enumerate(head) if t in ("extends", "implements", "where") or is_base_colon(head, n)),
                None,
            )
            words = [w for w in plain_words(head[:cut]) if IDENT_RE.fullmatch(w)]
            words = [
                w for w in words if w not in ("class", "struct", "final", "alignas", "__attribute__", "__declspec")
            ]
            function = "(" in head[:cut] and head[head.index("(") - 1 : head.index("(")] == words[-1:]
            end = brace_end(rows, i)
            if words and not function:
                names.append(words[-1])
            elif not typedef and function:
                return [], i
            if not typedef:
                return names, end
        elif not typedef:
            return [], i
    if not typedef:
        return [], i
    end = alias_end(rows, i, False)
    stmt = [t for r in rows[i : end + 1] for t in r]
    stmt = stmt[: len(stmt) - 1 - stmt[::-1].index(";")] if ";" in stmt else stmt
    if "}" in stmt:
        stmt = stmt[len(stmt) - stmt[::-1].index("}") :]
    if pointer := function_pointer(stmt):
        return [*names, pointer], end
    for part in split_commas(stmt):
        words = [w for w in plain_words(part) if IDENT_RE.fullmatch(w)]
        if words and words[-1] not in NOT_NAMES:
            names.append(words[-1])
    return names, end


class _Overlay:
    """rows の at 行だけを差し替えた見え方（行を写さない）。"""

    def __init__(self, rows: list[list[str]], at: int, row: list[str]) -> None:
        self.rows, self.at, self.row = rows, at, row

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, n: int | slice) -> list:
        if isinstance(n, slice):
            return [self[i] for i in range(*n.indices(len(self.rows)))]
        return self.row if n == self.at else self.rows[n]


def function_pointer(stmt: list[str]) -> str:
    """typedef int (WINAPI *name)(...); の名前。関数へのポインター・ブロック・配列へのポインターでなければ空。"""
    for k, tok in enumerate(stmt):
        if tok != "(":
            continue
        close = skip_group(stmt, k, "(", ")")
        inner = stmt[k + 1 : close - 1]
        star = next((n for n, t in enumerate(inner) if t in ("*", "^")), None)
        if star is not None and stmt[close : close + 1] in (["("], ["["]):
            return next((t for t in inner[star:] if IDENT_RE.fullmatch(t) and t not in ("const", "volatile")), "")
    return ""


def is_base_colon(head: list[str], n: int) -> bool:
    """基底クラス・下の型を書く `:`（名前空間の `::` ではない）か。"""
    return head[n] == ":" and ":" not in (head[n - 1 : n] or [""]) and ":" not in head[n + 1 : n + 2]


def split_commas(toks: list[str]) -> list[list[str]]:
    parts: list[list[str]] = [[]]
    depth = 0
    for t in toks:
        depth += (t in "([{<") - (t in ")]}>")
        if t == "," and depth == 0:
            parts.append([])
        else:
            parts[-1].append(t)
    return parts


def definitions(lines: list[str], path: str, rows: list[list[str]] | None = None) -> dict[str, list[tuple[int, int]]]:
    """ファイルの中のマクロ（#define。継続行を含む）と型（struct・union・enum・class・typedef・using、TypeScript の
    interface・type）の定義の範囲。"""
    rows = token_rows(lines, path) if rows is None else rows
    script = path.endswith((".ts", ".tsx", ".mts", ".cts"))
    out: dict[str, list[tuple[int, int]]] = defaultdict(list)
    i = 0
    while i < len(lines):
        line = lines[i]
        if m := DEFINE_RE.match(line):
            end = i
            while lines[end].rstrip().endswith("\\") and end + 1 < len(lines):
                end += 1
            out[m.group(1)].append((i, end))
        else:
            names, end = type_names(rows, i, script)
            for name in dict.fromkeys(names):
                out[name].append((i, end))
        i += 1
    return out


def include_paths(path: str, lines: list[str]) -> list[str]:
    """#include "…" のファイル（含むファイルと同じディレクトリからの相対。.. は正規化する）。"""
    base = path.rsplit("/", 1)[0] if "/" in path else ""
    out = []
    for line in lines:
        if m := INCLUDE_RE.match(line):
            parts: list[str] = []
            for seg in ((base + "/" if base else "") + m.group(1)).split("/"):
                if seg == "..":
                    if parts:
                        parts.pop()
                elif seg and seg != ".":
                    parts.append(seg)
            out.append("/".join(parts))
    return out


def included_files(
    path: str,
    lines: list[str],
    read: Callable[[str, str], list[str] | None],
    commit: str,
    tree: Callable[[str], Iterable[str]] | None,
    cache: dict,
) -> list[tuple[str, list[list[str]], dict[str, list[tuple[int, int]]]]]:
    """path と、そこから #include で届くファイル（何段でも）の、行ごとのトークンと定義。

    -I の並びは知らないので、断面のファイルの一覧（tree）からパスの後ろが一致するものを探す（atlas_units と同じ決め方。
    候補が複数なら入れない）。tree が無ければ、同じディレクトリからの相対だけを見る。
    """
    if ("tree", commit) not in cache:
        files = set(tree(commit)) if tree is not None else set()
        by_name: dict[str, list[str]] = defaultdict(list)
        for f in files:
            by_name[f.rsplit("/", 1)[-1]].append(f)
        cache["tree", commit] = (files, by_name)
    files, by_name = cache["tree", commit]
    out, seen, queue = [], {path}, [path]
    while queue and len(out) < INCLUDES_MAX:
        here = queue.pop(0)
        if ("defs", commit, here) not in cache:
            found = lines if here == path else read(commit, here)
            incs: list[str] = []
            if found is not None:
                incs = (
                    sorted(atlas_units.resolve_includes(here, found, files, by_name)[0])
                    if tree is not None
                    else include_paths(here, found)
                )
            rows = cached_rows(cache, commit, here, found)
            cache["defs", commit, here] = (rows, definitions(found, here, rows) if found is not None else {}, incs)
        rows, defs, incs = cache["defs", commit, here]
        if rows is None:
            continue
        out.append((here, rows, defs))
        for inc in incs:
            if inc not in seen:
                seen.add(inc)
                queue.append(inc)
    return out


def cached_rows(cache: dict, commit: str, path: str, lines: list[str] | None) -> list[list[str]] | None:
    """ある断面のファイルの token_rows（1 回だけ作る）。"""
    if ("rows", commit, path) not in cache:
        cache["rows", commit, path] = token_rows(lines, path) if lines is not None else None
    return cache["rows", commit, path]


def definition_digest(
    path: str,
    lines: list[str],
    start: int,
    end: int,
    read: Callable[[str, str], list[str] | None],
    commit: str,
    tree: Callable[[str], Iterable[str]] | None = None,
    cache: dict | None = None,
) -> str:
    """引用範囲（start〜end 行。1 始まり）が参照するマクロと型の定義のハッシュ。無ければ空。

    探すのは同じファイルと、そのファイルから #include で届くファイル（included_files）。
    範囲の中の識別子と同じ名前の定義だけを入れるので、関係の無い定義の変更では変わらない。
    同じ名前の定義が複数あれば（#ifdef の両側など）すべて入れる。範囲そのものの中の定義は本体のハッシュに入っている。
    """
    if comment_style(path) not in C_LIKE:
        return ""
    cache = {} if cache is None else cache
    here = cached_rows(cache, commit, path, lines) or []
    idents = set(IDENT_RE.findall(" ".join(t for row in here[start - 1 : end] for t in row)))
    rows = set()
    for fpath, frows, defs in included_files(path, lines, read, commit, tree, cache):
        for name in idents & defs.keys():
            for s, e in defs[name]:
                if fpath == path and s + 1 >= start and e + 1 <= end:
                    continue
                rows.add(f"{name}\t{rows_hash(frows[s : e + 1])}")
    if not rows:
        return ""
    return hashlib.sha256("\n".join(sorted(rows)).encode("utf-8")).hexdigest()


LEGACY_FORMS = ("tokens", "ids")


def evidence_hash(
    facts: list[dict],
    read: Callable[[str, str], list[str] | None],
    commit: str,
    symbols: dict[str, dict] | None = None,
    with_definitions: bool = False,
    legacy: str = "",
    tree: Callable[[str], Iterable[str]] | None = None,
    cache: dict | None = None,
) -> tuple[str, list[dict]]:
    """単位の根拠のハッシュ（コード側）。read(commit, path) は解析対象のある断面のファイルの行（無ければ None）。

    事実ごとに、事実を作った断面（source_commit）の範囲を、commit の断面で探してトークンのハッシュを取る。
    行がずれただけならハッシュは変わらない。presence の条件も入れる。
    symbols（commit の断面の索引の記号。ID → 記号）があり、根拠に記号の ID が添えてあれば、中身が同じ範囲を
    見つけられなかったときに、宣言の行ではなく記号で探す（宣言の行が同じ範囲が複数ある・宣言の行そのものが
    変わったとき。#24）。中身が同じ範囲が見つかれば、記号は使わない（索引が古くても誤らない）。
    with_definitions: 範囲が参照するマクロと型の定義のハッシュも入れる（definition_digest。#125）。
    tree: 断面のファイルの一覧（-I で取り込むヘッダを探すのに使う）。
    legacy: 前の作り方（LEGACY_FORMS）。"tokens" はコメントの一部が残るトークン（#158 より前）、"ids" はさらに
        事実の ID を入れたもの（#152 より前）。前に記録した確認と比べるためだけに使う（evidence_changed）。
        参照する定義の探し方は前に戻さないので、定義を参照する単位は一度だけ要再確認になる。
    cache: 断面ごとのファイルのトークンと定義。同じ断面の単位をまとめて測るときに渡して使い回す。
    """
    rows, trace = [], []
    cache = {} if cache is None else cache
    # 前の作り方のいまのファイルの行ごとのトークン（1 回だけ作る）
    old_style: dict[str, list[list[str]] | None] = {}
    for f in sorted(facts, key=lambda f: f["id"]):
        for ref in sorted(f.get("refs", []), key=lambda r: (r["path"], r["start"], r["end"])):
            path = ref["path"]
            source, first = f.get("source_commit", ""), ref["start"]
            old_file = read(source, path) or []
            old = old_file[first - 1 : ref["end"]]
            new = read(commit, path)
            old_rows = None
            if legacy:
                if path not in old_style:
                    old_style[path] = token_rows(new, path, True) if new is not None else None
                new_rows = old_style[path]
            else:
                new_rows = cached_rows(cache, commit, path, new)
                old_rows = (cached_rows(cache, source, path, old_file) or [])[first - 1 : ref["end"]]

            def measure(s: int, e: int) -> str:
                if legacy:
                    return token_hash(new[s - 1 : e], s, path, True)  # type: ignore[index]  # noqa: B023
                return rows_hash(new_rows[s - 1 : e])  # type: ignore[index]  # noqa: B023

            state, s, e = locate(old, first, new, path, new_rows, bool(legacy), old_rows)
            if state not in ("same", "moved") and symbols is not None:
                want = token_hash(old, first, path, True) if legacy else rows_hash(old_rows or [])
                same = lambda a, b: measure(a, b) == want  # noqa: B023,E731
                found = locate_by_symbol(old, first, new, path, ref, symbols, same)
                state, s, e = found or (state, s, e)
            digest = GONE if state == GONE else measure(s, e)
            # 事実の ID は入れない（主張の文から作るので、言い回しだけで変わる。本文の版は item_versions が見る。#152）
            row = f"{ref['path']}\t{digest}\t{f.get('presence', '')}"
            if with_definitions and state != GONE:
                defs = definition_digest(path, new, s, e, read, commit, tree, cache)  # type: ignore[arg-type]
                row += f"\tdefs:{defs}" if defs else ""
            rows.append(f"{f['id']}\t{row}" if legacy == "ids" else row)
            trace.append({"fact": f["id"], "path": ref["path"], "state": state, "start": s, "end": e})
    if legacy != "ids":
        rows = sorted(set(rows))  # 主張の分け方や並びでも変えない
    return "sha256:" + hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest(), trace


def evidence_changed(recorded: str, now: dict) -> bool:
    """記録した根拠のハッシュがいまと違うか。前の作り方（LEGACY_FORMS）の記録も、同じなら通す（#152・#158）。"""
    return recorded != now["evidence_hash"] and recorded not in now.get("evidence_hash_legacy", ())


# ---- 監査（#38） ----------------------------------------------------------------------------------


NO_TIME = _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc)


def reviewed_time(statement: dict) -> _dt.datetime:
    """確認の時刻。暦に無い時刻（2026-02-31 など）を書いた古い記録は、いちばん古いものとして扱う（監査を止めない）。"""
    try:
        return _dt.datetime.fromisoformat(statement["reviewed_at"].replace("Z", "+00:00"))
    except ValueError:
        return NO_TIME


def later(dispute: dict, confirmed: dict, order: dict[str, int]) -> bool:
    """否認が、確認の時刻より後か、確認の後に台帳へ入ったか。"""
    at = [order.get(s["statement_id"], 0) for s in (dispute, confirmed)]
    return at[0] > at[1] or reviewed_time(dispute) >= reviewed_time(confirmed)


def tainted_by_disputes(units: list[dict], states: dict[str, str]) -> dict[str, list[str]]:
    """否認された単位を入力に持つ上位の単位（依存をたどる）。値は元の否認の単位（名前の順）。"""
    users: dict[str, list[str]] = defaultdict(list)
    for u in units:
        for src in u.get("inputs", []):
            users[src].append(u["id"])
    tainted: dict[str, list[str]] = {}
    for root in sorted(k for k, v in states.items() if v == "disputed"):
        stack, seen = list(users.get(root, [])), {root}
        while stack:
            u = stack.pop()
            if u in seen:
                continue
            seen.add(u)
            tainted.setdefault(u, []).append(root)
            stack.extend(users.get(u, []))
    return tainted


def audit(
    units: list[dict],
    latest: dict[str, dict],
    current: dict[str, dict],
    today: _dt.date,
    now_iso: str,
    commit: str,
    expired: dict[str, str] | None = None,
    order: dict[str, int] | None = None,
) -> list[dict]:
    """監査で追記する記録（生成器の名前で、未確認か要再確認だけ）。

    current: 単位ごとのいまの {"evidence_hash", "item_versions"}。
    expired: 人・運用由来の根拠の期限を過ぎた単位 → 理由（atlas_ops.expired_units。#119）。
    order: statement_id → 台帳の中の順番。後から取り込んだ否認（時刻は前）を、確認した人が知っていたとは言わない。
    """
    order = order or {}
    out: list[dict] = []
    states = {u["id"]: latest[u["id"]]["status"] for u in units if u["id"] in latest}

    def add(unit: str, status: str, reason: str, prev: dict) -> None:
        out.append(
            make_statement(
                unit=unit,
                status=status,
                reviewer=GENERATOR_REVIEWER,
                reviewed_at=now_iso,
                evidence_hash=current[unit]["evidence_hash"],
                basis_commit=commit,
                item_versions=current[unit]["item_versions"],
                previous=prev["statement_id"],
                reason=reason,
            )
        )
        states[unit] = status

    for u in sorted(units, key=lambda x: x["id"]):
        s = latest.get(u["id"])
        if s is None or s["status"] not in REVIEWED:
            continue
        if s.get("item_versions", {}) != current[u["id"]]["item_versions"]:
            add(u["id"], "unreviewed", "本文を作り直した（前回の確認は previous の記録）", s)
        elif evidence_changed(s["evidence_hash"], current[u["id"]]):
            add(u["id"], "stale", "根拠のコードが変わった", s)
        elif u.get("kind") in TIME_KINDS:
            days = IMPORTANT_EXPIRY_DAYS if u.get("important") else EXPIRY_DAYS
            reviewed = reviewed_time(s).date()
            if (today - reviewed).days > days:
                add(u["id"], "stale", f"確認から {days} 日を過ぎた（外部境界・運用前提の単位）", s)
        if states.get(u["id"]) in REVIEWED and u["id"] in (expired or {}):
            add(u["id"], "stale", (expired or {})[u["id"]], s)
    for unit, roots in sorted(tainted_by_disputes(units, states).items()):
        if states.get(unit) not in REVIEWED:
            continue
        # 否認の後に人が確認した単位は、否認を知ったうえの判断なので戻さない（毎回の監査で上書きしない。#217）。
        # 後とは、時刻でも台帳の順でも後のこと
        mine = latest[unit]
        root = next((r for r in roots if later(latest[r], mine, order)), None)
        if root:
            add(unit, "stale", f"入力の単位 {root} が否認された", latest[unit])
    return out


def audit_report(date: str, added: list[dict], latest: dict[str, dict], units: list[dict]) -> str:
    counts: dict[str, int] = defaultdict(int)
    final = dict(latest)
    for s in added:
        final[s["unit"]] = s
    for u in units:
        counts[final[u["id"]]["status"] if u["id"] in final else "unreviewed"] += 1
    lines = [f"# 定期監査 {date}", "", "| 状態 | 単位 |", "|---|---|"]
    lines += [f"| {LABEL[k]} | {counts.get(k, 0)} |" for k in STATUSES]
    lines += ["", "## この監査で変えた単位", ""]
    lines += [f"- {s['unit']}: {LABEL[s['status']]}（{s['reason']}）" for s in added] or ["- なし"]
    return "\n".join(lines) + "\n"


# ---- 変更からの対応付け（#26） ------------------------------------------------------------------------

BINARY_RE = re.compile(r"^Binary files (.+) differ$")
WHOLE_FILE = 0  # 変わった行の集合に入れると、ファイル全体が変わったことを表す（行の差分が無いとき。#197）
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def diff_path(text: str, prefix: str = "") -> str:
    """差分の見出しのパス。git の C 形式の引用符（"a/\\346\\227..."）を外し、a/・b/ を除く（/dev/null は空）。#166"""
    if text.startswith('"'):
        end = next((k for k in range(1, len(text)) if text[k] == '"' and not odd_backslashes(text, k)), len(text))
        text = c_unquote(text[1:end])
    else:
        text = text.split("\t", 1)[0]  # 空白のある名前の後ろと、diff -u の時刻の前にはタブが付く
    return "" if text == "/dev/null" else text.removeprefix(prefix)


def odd_backslashes(text: str, k: int) -> bool:
    return (k - len(text[:k].rstrip("\\"))) % 2 == 1


def c_unquote(text: str) -> str:
    simple = {"n": 10, "t": 9, "r": 13, "a": 7, "b": 8, "f": 12, "v": 11, '"': 34, "\\": 92}
    raw = bytearray()
    for m in re.finditer(r"\\([0-7]{3})|\\(.)|([^\\]+)", text, re.S):
        if m.group(1):
            raw.append(int(m.group(1), 8) & 0xFF)
        elif m.group(2):
            raw.append(simple.get(m.group(2), ord(m.group(2)) & 0xFF))
        else:
            raw += m.group(3).encode("utf-8")
    return raw.decode("utf-8", errors="replace")


def binary_paths(pair: str) -> tuple[str, str]:
    """「<前> and <後>」の前と後のパス。名前に and が入っていても、前と後が同じ名前か /dev/null になる所で分ける。"""
    cuts = [m.start() for m in re.finditer(" and ", pair)]
    split = [(diff_path(pair[:c], "a/"), diff_path(pair[c + 5 :], "b/")) for c in cuts]
    return next((p for p in split if p[0] == p[1] or "" in p), split[0] if split else ("", ""))


def same_pair(pair: str) -> str:
    """「a/<パス> b/<パス>」が同じパスなら、そのパス（名前を変えた差分では空）。"""
    half = len(pair) // 2
    old, new = diff_path(pair[:half], "a/"), diff_path(pair[half + 1 :], "b/")
    return new if old == new else ""


def touches(lines: set[int], start: int, end: int) -> bool:
    """変わった行が範囲に当たるか（ファイル全体が変わったときは、どの範囲にも当たる）。"""
    return WHOLE_FILE in lines or any(start <= n <= end for n in lines)


def parse_diff(text: str) -> tuple[dict[str, set[int]], list[str]]:
    """統合形式の差分から、前の断面で変わった行（パス → 行の集合）と、新しいファイルを取り出す。"""
    changed, added, _ = parse_diff_full(text)
    return changed, added


def parse_diff_full(text: str) -> tuple[dict[str, set[int]], list[str], list[tuple[str, str]]]:
    """parse_diff に、名前を変えただけのファイル（rename from / rename to）を足したもの（#26）。

    ハンクの本文を行ごとに読み、消した行と、足した行の前後の行だけを変わった行とする
    （前後の文脈の行は数えない。git diff の既定の -U3 を渡しても、無関係の根拠に当たらない）。
    ハンクの行数だけ本文として読むので、"-- " で始まる行を消した差分もファイルの見出しと取り違えない。
    """
    changed: dict[str, set[int]] = defaultdict(set)
    added: list[str] = []
    renames: list[tuple[str, str]] = []
    old_path = new_path = rename_from = pair = mode = ""
    rem_old = rem_new = 0
    cursor = 0
    removed = False
    for line in text.split("\n"):  # 改ページなどの字では行を分けない（#85）
        if rem_old > 0 or rem_new > 0:  # ハンクの本文
            if line.startswith("\\"):
                continue  # \ No newline at end of file
            tag = line[:1]
            if tag == "-":
                if old_path:
                    changed[old_path].add(cursor)
                cursor += 1
                rem_old -= 1
                removed = True
            elif tag == "+":
                if old_path and not removed:  # 挿入だけ: 前後の行に触れたとみなす（置き換えは消した行で数える）
                    changed[old_path] |= {max(cursor - 1, 1), cursor}
                rem_new -= 1
            else:  # 文脈の行（先頭が空白。空の行も文脈として扱う）
                cursor += 1
                rem_old -= 1
                rem_new -= 1
                removed = False
            continue
        line = line.removesuffix("\r")
        if line.startswith("diff --git "):
            old_path = new_path = rename_from = ""
            pair = same_pair(line[len("diff --git ") :])
            mode = ""
        elif line.startswith(("deleted file mode ", "new file mode ")):
            mode = line.split(" ", 1)[0]
        elif line.startswith("rename from "):
            rename_from = diff_path(line[len("rename from ") :])
        elif line.startswith("rename to ") and rename_from:
            renames.append((rename_from, diff_path(line[len("rename to ") :])))
            rename_from = ""
        elif line.startswith("--- "):
            old_path = diff_path(line[4:], "a/")
        elif line.startswith("+++ "):
            new_path = diff_path(line[4:], "b/")
            if not old_path and new_path:
                added.append(new_path)
        elif m := BINARY_RE.match(line):
            # 行の差分が無い（--text を付けない差分の UTF-16 など。#93）: ファイル全体を新しいものとして確認に回す
            old_path, new_path = binary_paths(m.group(1))
            if old_path:
                changed[old_path].add(WHOLE_FILE)
            if new_path:
                added.append(new_path)
        elif line == "GIT binary patch" and pair:  # git diff --binary の形
            if mode != "new":
                changed[pair].add(WHOLE_FILE)
            if mode != "deleted":
                added.append(pair)
        else:
            m = HUNK_RE.match(line)
            if m:
                start, count = int(m.group(1)), int(m.group(2) or "1")
                new_count = int(m.group(4) if m.group(4) is not None else "1")
                rem_old, rem_new = count, new_count
                cursor = start if count else start + 1
                removed = False
    return dict(changed), sorted(set(added)), sorted(set(renames))


def map_changes(
    changed: dict[str, set[int]],
    added: list[str],
    facts: list[dict],
    items: list[dict],
    latest: dict[str, dict],
    referrers: dict[str, set[str]] | None = None,
    renames: list[tuple[str, str]] | None = None,
) -> dict:
    """変わった行に根拠を持つ事実 → それを使う項目 → 項目の単位。被参照（1 段）と新しいファイルは分けて出す。

    名前を変えたファイル（renames）に根拠を持つ事実は「移動」として出す（#26。根拠のパスを直す確認が要る）。
    """
    moved = dict(renames or [])
    item_of_fact: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        for fid in item.get("derived_from", []):
            item_of_fact[fid].append(item)
    hits: dict[str, dict] = {}

    def hit(fact: dict, via: str, where: str) -> None:
        for item in item_of_fact.get(fact["id"], []):
            for unit in item.get("units", []) or ["（単位なし）"]:
                entry = hits.setdefault(
                    unit,
                    {
                        "unit": unit,
                        "status": latest[unit]["status"] if unit in latest else "unreviewed",
                        "via": set(),
                        "where": set(),
                        "presence": set(),
                        "items": set(),
                    },
                )
                entry["via"].add(via)
                entry["where"].add(where)
                entry["items"].add(item["id"])
                if fact.get("presence"):
                    entry["presence"].add(fact["presence"])

    near: set[str] = set()
    for path in changed:
        near |= (referrers or {}).get(path, set())
    for f in sorted(facts, key=lambda x: x["id"]):
        for ref in f.get("refs", []):
            lines = changed.get(ref["path"], set())
            direct = touches(lines, ref["start"], ref["end"])
            if direct:
                hit(f, "直接", f"{ref['path']}:{ref['start']}-{ref['end']}")
            if ref["path"] in moved:  # 名前の変更と行の変更は、両方あれば両方出す（#166）
                hit(f, "移動", f"{ref['path']}:{ref['start']}-{ref['end']} → {moved[ref['path']]}")
            elif not direct and ref["path"] in near:
                hit(f, "被参照", f"{ref['path']}:{ref['start']}-{ref['end']}")
    known = {r["path"] for f in facts for r in f.get("refs", [])}
    units = [
        {**e, **{k: sorted(e[k]) for k in ("via", "where", "presence", "items")}}
        for e in sorted(hits.values(), key=lambda e: e["unit"])
    ]
    moved_to = set(moved.values())
    return {"units": units, "not_in_bundle": [p for p in added if p not in known and p not in moved_to]}


def update_worklist(
    changed: dict[str, set[int]],
    added: list[str],
    renames: list[tuple[str, str]],
    facts: list[dict],
    specs: list[dict],
    referrers: dict[str, set[str]] | None = None,
    outdated: dict[str, str] | None = None,
) -> dict:
    """差分更新の作業リスト（#112）: 作り直す生成の単位と、その理由。同じ差分と同じ計画からは同じ一覧。

    - 単位の定義の根拠の範囲（sources）が変わった行を含む、またはその名前が変わった
    - 単位の事実の根拠が変わった（直接）・名前が変わった（移動）・根拠のファイルを参照するファイルが変わった（被参照）
    - 前に作ったときと、いま読む根拠が違う（outdated。構成ビューの差で、通る行だけが変わったときも含む。#172）
    - 下位の単位（depends_on）が作り直しになった（入力指紋が変わるので、上位もたどる）
    まだどの単位の根拠にもなっていない新しいファイルは、別に出す（計画に足すかは人が決める）。
    作業リストに入っても、入力指紋が前回と同じ単位は ask が呼ばずに通す（#14）。
    """
    moved = dict(renames or [])
    near: set[str] = set()
    for path in changed:
        near |= (referrers or {}).get(path, set())
    reasons: dict[str, set[str]] = defaultdict(set)
    for unit, why in (outdated or {}).items():
        reasons[unit].add(why)
    known = set()

    def overlaps(ref: dict) -> bool:
        return touches(changed.get(ref["path"], set()), int(ref["start"]), int(ref["end"]))

    for spec in specs:
        for src in spec.get("sources", []):
            known.add(src["path"])
            if overlaps(src):
                reasons[spec["unit"]].add(f"範囲が変わった: {src['path']}:{src['start']}-{src['end']}")
            if src["path"] in moved:
                reasons[spec["unit"]].add(f"名前が変わった: {src['path']} → {moved[src['path']]}")
    for f in facts:
        for ref in f.get("refs", []):
            known.add(ref["path"])
            if not f.get("unit"):
                continue
            direct = overlaps(ref)
            if direct:
                reasons[f["unit"]].add(f"根拠が変わった: {ref['path']}:{ref['start']}-{ref['end']}")
            if ref["path"] in moved:
                reasons[f["unit"]].add(f"根拠の名前が変わった: {ref['path']} → {moved[ref['path']]}")
            elif not direct and ref["path"] in near:
                reasons[f["unit"]].add(f"根拠を参照するファイルが変わった: {ref['path']}")
    planned = {s["unit"] for s in specs}
    parents: dict[str, set[str]] = defaultdict(set)
    for spec in specs:
        for dep in spec.get("depends_on", []):
            parents[dep].add(spec["unit"])
    queue = sorted(reasons)
    while queue:
        unit = queue.pop(0)
        for parent in sorted(parents.get(unit, set())):
            if parent not in reasons:
                queue.append(parent)
            reasons[parent].add(f"下位の単位を作り直す: {unit}")
    units = [{"unit": u, "planned": u in planned, "reasons": sorted(reasons[u])} for u in sorted(reasons)]
    moved_to = set(moved.values())
    return {"units": units, "not_in_bundle": sorted(p for p in added if p not in known and p not in moved_to)}


def render_map(result: dict) -> str:
    lines = ["確認をお願いしたい単位（変更の行に根拠を持つもの）:", ""]
    if not result["units"]:
        lines.append("- なし")
    for e in result["units"]:
        cond = f"〔{' / '.join(e['presence'])}〕" if e["presence"] else ""
        lines.append(f"- [ ] {e['unit']}（{LABEL[e['status']]}・{'・'.join(e['via'])}）{cond}: {', '.join(e['where'])}")
    if result["not_in_bundle"]:
        lines += ["", "まだ束にないファイル（新しいファイル）:", ""]
        lines += [f"- {p}" for p in result["not_in_bundle"]]
    return "\n".join(lines) + "\n"
