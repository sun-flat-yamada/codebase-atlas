#!/usr/bin/env python3
"""atlas_surface.py — 名前の分母（公開 API・設定項目など）を固定し、漏れなく述べさせる（#151。調査ランナーが使う）。

ファイルを 1 単位にした調査では、1 つのヘッダに 200 を超える関数があっても主張は十数件で、残りは「…など」に
まとめられる（#34 S0）。書いた主張が正しいかを見る検査では、書かなかったものは見つからない。そこで、

1. 分母: Playbook の ``gate-snippets.sh list-surface``（か同じ形のファイル）の一覧を
   ``01-plan/surface/<種類>.tsv`` に固定する。
   1 行は ``種類<TAB>名前<TAB>path:行<TAB>decl|def``。目印の読み方は本体に書かない（GP-105）。
2. 単位: 分母を宣言の順に少数ずつ分けた ``surface`` の単位を作る。宣言（と直前の注釈）と定義の抜粋を渡し、
   ``must_name`` に述べるべき名前を持たせる。1 段目の検査（atlas_unit.stage1_problems）が、足りない名前を落とす。
3. ゲート: 分母の名前が、根拠を持つ事実に省略なしで出てくるか、ADR で外してあるかを数える（G-SURFACE）。

Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

SURFACE_DIR = "01-plan/surface"
UNIT_TYPE = "surface"
PROMPT_FILE = "01-plan/prompts/surface.md"
PER_UNIT = 20  # 1 単位で述べる名前の数の既定
MAX_NAMES_PER_CLAIM = 6  # 1 つの主張に名前を並べるだけの出力を通さない
KIND_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PLACE_RE = re.compile(r"^(?:\./)?(?P<path>.+):(?P<line>\d+)$")
DECL_LINES = 8  # 宣言が続くとみなす行の上限
COMMENT_LINES = 40  # 宣言の直前から付ける注釈の行の上限（C++ の設定項目は、既定値や注意が長い注釈にある）
SEARCH_LINES = 40  # 一覧の行から名前を探す行の上限
DEF_LINES = 40  # 定義の抜粋の行の上限
GAP = 2  # これ以下の間しか空いていない範囲はつなぐ

DEFAULT_PROMPT = """# 手順（surface）: 名前の分母を漏れなく述べる

1. 「必ず述べる名前」の全部を、`claims` の文に**省略しないで**書く。「…など」「`name(_at)`」
   「接頭辞 `xx_` の関数群」では述べたことにならない（1 段目の検査が、名前ごとに落とす）。
2. 名前ごとに、使う人に要ることを書く: 何をするか、引数と戻り値の意味、失敗したときの振る舞い、似た名前との違い。
   設定項目なら、効果・値の意味・既定値。抜粋から読み取れないことは書かない。
3. 振る舞いが同じで、違いを 1 文で言えるものだけを 1 つの主張にまとめてよい（1 つの主張に 6 個まで）。
4. 根拠（`source_refs`）は、述べた名前が出てくる行を含める。別名・非推奨の名前は、何の別名か・何に置き換わったかを書く。
5. `title` と `summary` は、この単位の名前に共通する役割を書く。`relations` は抜粋から分かるものだけ（無ければ空）。
6. 出力は出力スキーマの JSON だけ。
"""


class SurfaceError(ValueError):
    """分母の一覧・単位の作り方の誤り。"""


def word_re(name: str) -> re.Pattern:
    """名前を語として探す。語の境は ASCII で見る（日本語の文では「lib_allocは」のように名前の直後に仮名が続く）。

    後ろに ``*`` の付いた省略（``lib_alloc* 系``）は名前とみなさない（Markdown の太字 ``**`` は別）。C++ の演算子は、
    一覧では空白を除いた形（``operatornew[]``）なので、コードの ``operator new[]`` も
    読めるように空白をはさめる形で探す。
    """
    if name.startswith("operator") and name != "operator" and not re.match(r"operator[_0-9]", name):
        tokens = [re.escape(t) for t in re.findall(r"[A-Za-z0-9_]+|[^A-Za-z0-9_\s]", name[len("operator") :])]
        tail = r"(?![A-Za-z0-9_]|\s*\[)" if name[-1].isalnum() else r"(?![=<>&|+*-])"
        return re.compile(r"(?<![A-Za-z0-9_])operator\s*" + r"\s*".join(tokens) + tail)
    return re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])(?!\*(?!\*))")


def source_re(name: str) -> re.Pattern:
    """コードの中で名前を探す形。``クラス::名前`` は、クラスの中の宣言には最後の名前だけが書いてある（#34）。

    主張の文では ``word_re`` で全体を求める（``Put`` だけでは、どのクラスの ``Put`` かが分からない）。
    """
    return word_re(name.rsplit("::", 1)[-1])


def parse(text: str) -> dict[str, list[dict]]:
    """一覧を種類ごとに読む。同じ行の重なりは除き、出てきた順を保つ。"""
    kinds: dict[str, list[dict]] = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        cols = [c.strip() for c in line.split("\t")]
        place = PLACE_RE.match(cols[2]) if len(cols) == 4 else None
        if not place or not cols[1] or cols[3] not in ("decl", "def"):
            raise SurfaceError(
                f"一覧の {n} 行目が 種類<TAB>名前<TAB>path:行<TAB>decl|def の形ではありません: {line[:80]}"
            )
        if not KIND_RE.match(cols[0]):
            raise SurfaceError(f"種類は英小文字・数字・ハイフンにしてください: {cols[0]}")
        if place["path"].startswith("/") or ".." in place["path"].split("/"):
            raise SurfaceError(f"一覧の {n} 行目のパスは、断面からの相対にしてください: {place['path']}")
        row = {"name": cols[1], "path": place["path"], "line": int(place["line"]), "role": cols[3]}
        rows = kinds.setdefault(cols[0], [])
        if row not in rows:
            rows.append(row)
    for kind, rows in kinds.items():
        declared = {r["name"] for r in rows if r["role"] == "decl"}
        kinds[kind] = [r for r in rows if r["name"] in declared]  # 分母は宣言。定義は抜粋の材料にだけ使う
    return {k: v for k, v in kinds.items() if v}


def to_tsv(kind: str, rows: list[dict]) -> str:
    return "".join(f"{kind}\t{r['name']}\t{r['path']}:{r['line']}\t{r['role']}\n" for r in rows)


def names(rows: list[dict]) -> list[str]:
    return list(dict.fromkeys(r["name"] for r in rows if r["role"] == "decl"))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(repo: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for path in sorted((repo / SURFACE_DIR).glob("*.tsv")):
        out.update(parse(path.read_text(encoding="utf-8")))
    return out


def unit_names(units_dir: Path) -> set[str]:
    """名前の分母から作った単位の名前。"""
    out = set()
    for path in units_dir.glob("*.json"):
        spec = json.loads(path.read_text(encoding="utf-8"))
        if spec.get("type") == UNIT_TYPE:
            out.add(spec["unit"])
    return out


# ---- 抜粋 ------------------------------------------------------------------------------------

COMMENT_RE = re.compile(r"^\s*(//|/\*|\*|#(?!\s*(define|if|el|end|undef|include|pragma))|--|;)")


TYPE_HEAD_RE = re.compile(
    r"^\s*(?:(?:template\s*<.*>|@?[A-Za-z_][\w.]*(?:<[^()]*>)?)\s+)*?"
    r"(?:class|struct|union|enum|namespace|extern|interface|record)\b(?P<rest>.*)\{$"
)
STRING_RE = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])'")
ATTRIBUTE_RE = re.compile(
    r"\b(?:alignas|decltype|__attribute__|__declspec|[A-Z][A-Z0-9_]+)\s*\((?:[^()]|\([^()]*\))*\)|@\w+\s*\([^()]*\)"
)


def code_of(line: str) -> str:
    """注釈と文字列の中身を除いた行（括弧を数えるため）。"""
    return re.sub(r"//.*|/\*.*?\*/", "", STRING_RE.sub('""', line)).rstrip()


def opens_type(head: str) -> bool:
    """型や名前空間の宣言か（中のメンバーは別の名前なので、本体を渡さない）。関数なら引数の括弧が残る。"""
    m = TYPE_HEAD_RE.match(ATTRIBUTE_RE.sub(" ", head))
    if not m:
        return False
    before = m["rest"].split("(", 1)[0]
    named = r"\b(?:record|class)\s+\w+\s*(?:<[^()]*>)?\s*\("  # 名前のすぐ後に引数を取る型（record P(int x)）
    return before == m["rest"] or bool(re.search(r"(?<!:):(?!:)", before)) or bool(re.search(named, head))


def body_end(lines: list[str], n: int, end: int, limit: int) -> int:
    """n 行目から始まり end 行目の { で開いた本体の、終わりの行（見つからなければ limit）。"""
    braces, comment, branches = 0, False, []
    for i in range(n, limit + 1):
        line = lines[i - 1]
        if comment:  # 前の行から続く注釈
            if "*/" not in line:
                continue
            line, comment = line.split("*/", 1)[1], False
        code = code_of(line)
        if "/*" in code:
            code, comment = code.split("/*", 1)[0], True
        directive = re.match(r"\s*#\s*(if|el|endif)", code)
        if directive:  # 枝ごとに { があるときは、どの枝も同じ深さから数える
            kind = directive.group(1)
            if kind == "if":
                branches.append(braces)
            elif kind == "el" and branches:
                braces = branches[-1]
            elif kind == "endif" and branches:
                branches.pop()
            continue
        braces += code.count("{") - code.count("}")
        if i >= end and braces <= 0 and not branches:
            return i
    return limit


def decl_range(lines: list[str], n: int) -> tuple[int, int]:
    """宣言の範囲: 直前に続く注釈から、文の終わり（; { か、括弧の外の , }）まで。

    ヘッダの中に本体を書いた関数（クラスのメンバーなど）は、本体の終わりまで。本体を渡さないと、
    「bool を返す関数である」としか述べられない。型の宣言は、メンバーが別の名前なので { で止める。
    """
    start = n
    while start > 1 and n - start < COMMENT_LINES and COMMENT_RE.match(lines[start - 2]):
        start -= 1
    end = n
    macro = lines[n - 1].lstrip().startswith("#")  # マクロの定義は、行末の \ が続くあいだ
    depth = 0  # 引数の途中の , では切らない
    head = ""
    while end < len(lines) and end - n < DECL_LINES - 1:
        code = re.sub(r"//.*|/\*.*?\*/", "", lines[end - 1]).rstrip()
        depth += code.count("(") - code.count(")")
        head = f"{head} {code_of(lines[end - 1]).strip()}"
        # コンストラクタの初期化の並び（) : a_(a),）の , では切らない
        members = re.search(r"\)\s*(?:noexcept\s*)?:(?!:)", head)
        stop = r"[;{]$" if depth > 0 else r"[;{}]$" if members else r"[;{},]$"
        if not code.endswith("\\") if macro else re.search(stop, code):
            break
        end += 1
    if macro or not code_of(lines[end - 1]).endswith("{"):
        return start, end
    head = " ".join(code_of(x).strip() for x in lines[n - 1 : end])
    if "(" not in head or opens_type(head):
        return start, end
    return start, body_end(lines, n, end, min(len(lines), n + DEF_LINES - 1))


def def_range(lines: list[str], n: int) -> tuple[int, int]:
    """定義の範囲: 行頭の } まで（上限まで見つからなければ上限で切る）。"""
    start, end = decl_range(lines, n)[0], n
    limit = min(len(lines), n + DEF_LINES - 1)
    while end < limit:
        if lines[end - 1].startswith("}") or (end == n and re.search(r"\}\s*$", lines[end - 1])):
            break
        end += 1
    return start, end


def anchor(lines: list[str], n: int, name: str) -> int:
    """名前が出てくる行。一覧の行は文の始まりなので、名前はその後ろの行のことがある。見つからなければ 0。"""
    pattern = source_re(name)
    return next((i for i in range(n, min(len(lines), n + SEARCH_LINES) + 1) if pattern.search(lines[i - 1])), 0)


def merge(ranges: list[tuple[str, int, int]]) -> list[dict]:
    out: list[dict] = []
    for path, start, end in sorted(set(ranges)):
        last = out[-1] if out else None
        if last and last["path"] == path and start <= last["end"] + GAP + 1:
            last["end"] = max(last["end"], end)
        else:
            out.append({"path": path, "start": start, "end": end})
    return out


# ---- 単位 ------------------------------------------------------------------------------------


def build_units(
    kind: str,
    rows: list[dict],
    read: Callable[[str], list[str] | None],
    dead: Callable[[str, int], bool],
    part_of: Callable[[str], str],
    view: str,
    prefix: list[str],
    per_unit: int = PER_UNIT,
    tag: str = "",
) -> tuple[list[dict], list[str]]:
    """分母から単位の定義を作る。返り値は（単位, この構成では見えない名前）。

    read は構成ビューのファイルの行（無ければ None）、dead はその構成で通らない行か。
    1 つの単位は 1 つのファイルの宣言だけを受け持つ（区画がファイルで決まるように）。
    tag は単位の番号の前に付ける（2 つ目以降の構成ビューの単位が、前のビューの単位と同じ名前にならないように）。
    """
    if per_unit < 1:
        raise SurfaceError("1 単位の名前の数は 1 以上にしてください")
    # 名前の出てくる行に合わせる。名前が見つからない・通らない行の名前は、この構成では根拠を示せないので hidden に出す
    live = []
    for r in rows:
        at = anchor(read(r["path"]) or [], r["line"], r["name"])
        if at and not dead(r["path"], at):
            # 戻り値の型などが前の行にあるときは、文の始まりから渡す（離れていれば名前の行から）
            live.append({**r, "line": r["line"] if at - r["line"] < DECL_LINES // 2 else at})
    first: dict[str, str] = {}
    for r in sorted((r for r in live if r["role"] == "decl"), key=lambda r: (r["path"], r["line"])):
        first.setdefault(r["name"], r["path"])
    hidden = [n for n in names(rows) if n not in first]
    by_file: dict[str, list[str]] = {}
    for name, path in first.items():
        by_file.setdefault(path, []).append(name)
    units = []
    for path, members in sorted(by_file.items()):
        count = -(-len(members) // per_unit)  # 端数の 1 個だけの単位を作らないように、ほぼ同じ数に分ける
        for i in range(count):
            chunk = members[len(members) * i // count : len(members) * (i + 1) // count]
            ranges = []
            for r in live:
                if r["name"] in chunk:
                    span = decl_range if r["role"] == "decl" else def_range
                    start, end = span(read(r["path"]) or [], r["line"])
                    ranges.append((r["path"], start, end))
            sources = merge(ranges)
            sources.sort(
                key=lambda s: (s["path"] != path, s["path"], s["start"])
            )  # 宣言を先に。上限で切れるのは定義から
            number = f"{tag}{i + 1:03d}"
            units.append(
                {
                    "unit": f"{kind}/{path}/{number}",
                    "part": part_of(path),
                    "type": UNIT_TYPE,
                    "key": f"{UNIT_TYPE}:{kind}:{path}:{number}",
                    "surface": kind,
                    "prefix": prefix,
                    "prompt": PROMPT_FILE,
                    "sources": sources,
                    "must_name": chunk,
                    "view": view,
                    "presence": view,
                    "configs": [view],
                    "depends_on": [],
                    "budget_tokens": 24000,
                }
            )
    return units, hidden


# ---- 検査 ------------------------------------------------------------------------------------


def missing_names(
    output: dict, must: list[str], included: list[dict], lines_of: Callable[[str], list[str]]
) -> list[str]:
    """1 段目: 単位の「必ず述べる名前」が、その名前の行を根拠に持つ主張に、省略なしで出てくるか。"""
    problems = []
    claims = output.get("claims", [])
    allowed: dict[str, set[int]] = {}
    for s in included:
        allowed.setdefault(s["path"], set()).update(range(int(s["start"]), int(s["end"]) + 1))
    patterns = {n: word_re(n) for n in must}
    given = [(p, i, text) for p, ok in allowed.items() for i, text in enumerate(lines_of(p), 1) if i in ok]
    in_code = {n: source_re(n) for n in must}
    places = {n: {(p, i) for p, i, text in given if in_code[n].search(text)} for n in must}
    said: dict[str, list[dict]] = {n: [c for c in claims if patterns[n].search(str(c.get("text", "")))] for n in must}
    absent = [n for n in must if not said[n]]
    if absent:
        problems.append(
            f"必ず述べる名前が主張にありません（省略せずに書く。「…など」でまとめない）: {', '.join(absent)}"
        )
    unsupported = [
        n
        for n in must
        if said[n]
        and not any(
            r["path"].removeprefix("./") == p and int(r["start"]) <= i <= int(r["end"])
            for c in said[n]
            for r in c.get("source_refs", [])
            for p, i in places[n]
        )
    ]
    if unsupported:
        problems.append(f"名前が出てくる行を根拠にしていません: {', '.join(unsupported)}")
    for i, c in enumerate(claims):
        count = sum(1 for n in must if c in said[n])
        if count > MAX_NAMES_PER_CLAIM:
            problems.append(
                f"claims[{i}]: 1 つの主張に名前を {count} 個並べています（{MAX_NAMES_PER_CLAIM} 個まで。分けて書く）"
            )
    return problems


def dropped(kind: str, name: str, paths: set[str], drops: set[str]) -> bool:
    """ADR で外したか。``surface:<種類>/<名前の glob>`` か ``surface:<種類>@<宣言のパスの glob>``。"""
    globs = [d.split("@", 1)[1] for d in drops if d.startswith(f"surface:{kind}@")]
    by_name = [d.split("/", 1)[1] for d in drops if d.startswith(f"surface:{kind}/")]
    # 宣言がほかのファイルにもある名前は、宣言のパスが全部外してあるときだけ外す
    return any(fnmatch.fnmatchcase(name, g) for g in by_name) or (
        bool(paths) and all(any(fnmatch.fnmatchcase(p, g) for g in globs) for p in paths)
    )


def drop_text(kind: str, name: str) -> str:
    """ADR に書く形。演算子の * などを glob と読まれないように、記号は囲み、区切りの , は ? にする。"""
    return f"surface:{kind}/" + re.sub(r"[*?\[]", lambda m: f"[{m[0]}]", name).replace(",", "?")


def coverage(rows: list[dict], claims: str) -> tuple[list[str], list[str]]:
    """分母の名前を、文に出てくるものと出てこないものに分ける。"""
    said, unsaid = [], []
    for name in names(rows):
        (said if word_re(name).search(claims) else unsaid).append(name)
    return said, unsaid


def problems(repo: Path, facts: list[dict], recorded: dict, drops: set[str]) -> list[str]:
    """G-SURFACE: 計画で固定した分母の名前が、根拠を持つ事実に出てくるか、ADR で外してあるか。"""
    out = []
    claims = "\n".join(str(f.get("claim", "")) for f in facts if f.get("refs"))
    for kind, meta in sorted(recorded.items()):
        path = repo / SURFACE_DIR / f"{kind}.tsv"
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if digest(text) != meta.get("sha256"):
            out.append(
                f"名前の分母が、承認した計画と違います（G-SURFACE）: {SURFACE_DIR}/{kind}.tsv"
                "（plan surface で作り直す）"
            )
            continue
        rows = parse(text).get(kind, [])
        for name in coverage(rows, claims)[1]:
            where = [r for r in rows if r["name"] == name and r["role"] == "decl"]
            if not dropped(kind, name, {r["path"] for r in where}, drops):
                out.append(
                    f"述べていない名前があります（G-SURFACE）: {kind}/{name} {where[0]['path']}:{where[0]['line']}"
                    f"（事実に書くか、ADR の「分母から外す」に {drop_text(kind, name)} と書く）"
                )
    return out
