#!/usr/bin/env python3
"""atlas_unit.py — 調査の単位ごとの文脈・入力指紋・構造化出力の部品（調査ランナー tools/atlas_run.py が使う）。

決定的に作れる所をスクリプトにして、LLM には判断の要る所だけを返させる（#15・#17・#14）。

- 文脈（#17）: 変わらない前置き（規約・凍らせた用語集・手順・出力スキーマ）と、単位ごとに変わる本文
  （構成ビューまたは解析対象の抜粋・下位単位の要約）を、決まった順に組み立てる。前置きは Claude Code の
  ``--append-system-prompt-file`` に渡し、同じ前置きの単位でキャッシュが効くようにする。本文は上限の
  トークンの目安を超えたら、行頭から始まる宣言の境目で切り詰め、切り詰めたことを記録する。
- 入力指紋（#14）: 文脈のハッシュ・presence・その単位に効く構成の lock・下位単位の出力のハッシュ・モデル・
  生成器の版から決める。前回と同じなら生成を飛ばす。
- 構造化出力（#15）: LLM は JSON Schema に合う中身（要約・主張・主張ごとの根拠の範囲）だけを返す。
  スクリプトが根拠を解析対象と照らして検証し、事実の台帳と AI 用の項目（front-matter つき Markdown）を組み立てる。

Python 標準ライブラリだけで動く。単体でも ``python3 atlas_unit.py schema`` でスキーマを出せる。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from pathlib import Path

GENERATOR = "atlas_unit/3"  # 文脈の組み立て方・スキーマ・項目の書式を変えたら上げる（入力指紋に入る）
DEFAULT_BUDGET_TOKENS = 24000
CLAIM_KINDS = ["responsibility", "invariant", "dependency", "flow", "api", "note"]
# 高影響で取り消しにくい宣言（#47。調査用の規約 IV-1）: 全称・唯一・不在・外部との境界。
IMPACT_KINDS = ["universal", "unique", "absence", "boundary"]
IMPACT_LABEL = {"universal": "全称", "unique": "唯一", "absence": "不在", "boundary": "外部との境界"}
# 生成役が impact を付け忘れても拾うための語（決定的。拾いすぎは検証範囲を書けば済む側に倒す）
IMPACT_PATTERNS = {
    "absence": re.compile(
        r"使われていない|使われない|呼ばれていない|呼ばれない|参照されていない|存在しない|どこからも|"
        r"\bnever\b|\bunused\b|\bnot used\b|\bno callers?\b|\bdead code\b",
        re.I,
    ),
    "unique": re.compile(r"唯一|ただ一つ|ただ 1 つ|ここだけ|この関数だけ|\bonly one\b|\bthe only\b|\bsole\b", re.I),
    "universal": re.compile(r"すべての|全ての|どの .{0,12}も|例外なく|\bevery\b|\ball callers\b|\balways\b", re.I),
    "boundary": re.compile(
        r"外部と通信しない|外部に出ない|外部へ送らない|ネットワークを使わない|\bno external\b|\bno network\b", re.I
    ),
}

# AI 用の項目の中身（LLM が返すもの）。id・front-matter・根拠の正規化はスクリプトが受け持つ。
ITEM_SCHEMA: dict = {
    "type": "object",
    "required": ["title", "summary", "claims"],
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text", "kind", "source_refs"],
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": CLAIM_KINDS},
                    # 高影響の宣言（#47）: 種類と、確かめた範囲（例: 「src/ 全体を grep で呼び出し元を探した」）
                    "impact": {"type": "string", "enum": IMPACT_KINDS},
                    "scope": {"type": "string"},
                    "source_refs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["path", "start", "end"],
                            "properties": {
                                "path": {"type": "string"},
                                "start": {"type": "integer"},
                                "end": {"type": "integer"},
                            },
                        },
                    },
                },
            },
        },
        "relations": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["target", "kind"],
                "properties": {"target": {"type": "string"}, "kind": {"type": "string"}},
            },
        },
    },
}


class UnitError(Exception):
    """単位の定義・出力の不備。"""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def approx_tokens(text: str) -> int:
    """トークン数の目安（UTF-8 のバイト数 / 4 を切り上げ）。トークナイザーを持たないので上限の判断だけに使う。"""
    return math.ceil(len(text.encode("utf-8")) / 4)


def norm_path(path: str) -> str:
    p = str(path).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


PART_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")  # atlas_run.NAME_RE と同じ


def slug(unit: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "__", unit)


# ---- 単位の定義 ---------------------------------------------------------------------------


def load_spec(path: Path) -> dict:
    spec = json.loads(path.read_text(encoding="utf-8"))
    for key in ("unit", "part", "type", "key", "sources"):
        if key not in spec:
            raise UnitError(f"単位の定義に {key} がありません: {path}")
    for src in spec["sources"]:
        if not {"path", "start", "end"} <= set(src):
            raise UnitError(f"sources の要素には path・start・end が要ります: {src}")
    # 区画は項目の ID に入る（atlas_run.make_id）。生成のあとで止まらないよう、先に確かめる（#43）
    if not PART_RE.match(str(spec["part"])):
        raise UnitError(f"part は英小文字・数字・ハイフンにしてください: {spec['part']}（{path}）")
    return spec


def dependency_view(output: dict) -> dict:
    """下流の入力指紋に入れる、上流の出力の投影（#14）。

    下流が文脈として読む表題と要約、高影響の宣言の形（種類・確かめた範囲・根拠の場所）だけを持つ。
    主張の言い回しが変わっただけでは、下流を作り直さない。
    """
    high = sorted(
        (
            str(c.get("kind", "")),
            str(c.get("impact", "")),
            " ".join(str(c.get("scope", "")).split()),
            tuple(
                sorted(
                    (str(r.get("path", "")), int(r.get("start", 0)), int(r.get("end", 0)))
                    for r in c.get("source_refs", [])
                )
            ),
        )
        for c in output.get("claims", [])
        if c.get("impact")
    )
    return {
        "title": output.get("title", ""),
        "summary": output.get("summary", ""),
        "high_impact": [list(h[:3]) + [[list(r) for r in h[3]]] for h in high],
    }


# ---- 文脈（#17） -----------------------------------------------------------------------------


def read_lines(root: Path, rel: str) -> list[str]:
    path = (root / rel).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError as e:
        raise UnitError(f"解析対象の外を指しています: {rel}") from e
    if not path.is_file():
        raise UnitError(f"ファイルがありません: {rel}")
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def build_prefix(repo: Path, spec: dict) -> str:
    """変わらない前置き: 定義に並べた順の規約・用語集・手順と、出力スキーマ。"""
    parts = [f"<!-- {GENERATOR} -->"]
    for rel in [*spec.get("prefix", []), *([spec["prompt"]] if spec.get("prompt") else [])]:
        path = repo / rel
        if not path.is_file():
            raise UnitError(f"前置きのファイルがありません: {rel}")
        parts.append(f"## {rel}\n\n{path.read_text(encoding='utf-8').rstrip()}")
    parts.append("## 出力スキーマ\n\n" + json.dumps(ITEM_SCHEMA, ensure_ascii=False, indent=1, sort_keys=True))
    return "\n\n".join(parts) + "\n"


def boundary_cut(lines: list[str], limit: int) -> int:
    """lines[:k] の k を返す。limit 行以内で、行頭（字下げなし）から始まる宣言の手前で切る。無ければ limit。"""
    for k in range(min(limit, len(lines)), 0, -1):
        nxt = lines[k] if k < len(lines) else ""
        prev = lines[k - 1]
        if (nxt[:1] not in (" ", "\t", "") and prev.strip() in ("", "}", "};", "end")) or not prev.strip():
            return k
    return min(limit, len(lines))


def excerpt(root: Path, src: dict) -> list[str]:
    lines = read_lines(root, src["path"])
    start, end = int(src["start"]), min(int(src["end"]), len(lines))
    if start < 1 or start > end:
        raise UnitError(f"範囲が正しくありません: {src}")
    return [f"{n:>6}| {lines[n - 1]}" for n in range(start, end + 1)]


def build_body(spec: dict, source_root: Path, dep_summaries: dict[str, dict]) -> tuple[str, dict]:
    """単位ごとに変わる本文と、その記録（各抜粋のハッシュ・切り詰め）。"""
    budget = int(spec.get("budget_tokens", DEFAULT_BUDGET_TOKENS))
    head = [f"# 単位: {spec['unit']}（{spec['type']}）"]
    if spec.get("presence"):
        head.append(f"構成の条件（presence）: `{spec['presence']}`")
    if dep_summaries:
        head.append("## 下位の単位の要約")
        for dep in sorted(dep_summaries):
            d = dep_summaries[dep]
            head.append(f"- {dep}: {d.get('title', '')} — {d.get('summary', '')}")
    head.append("## 根拠（行番号つき。根拠はこの範囲の path:行 で示す）")
    text = "\n\n".join(head) + "\n"
    meta: dict = {"sources": [], "truncated": False}
    for src in spec["sources"]:
        body = excerpt(source_root, src)
        room = budget - approx_tokens(text) - 32
        kept = body
        if approx_tokens("\n".join(body)) > room:
            limit = 0
            used = 0
            for line in body:  # 目安に収まる行数を数える
                used += approx_tokens(line + "\n")
                if used > room:
                    break
                limit += 1
            kept = body[: boundary_cut(body, limit)] if limit > 0 else []
            meta["truncated"] = True
        end = int(src["start"]) + len(kept) - 1
        meta["sources"].append(
            {"path": src["path"], "start": int(src["start"]), "end": end, "requested_end": int(src["end"])}
        )
        if kept:
            text += f"\n### {src['path']}:{src['start']}-{end}\n```\n" + "\n".join(kept) + "\n```\n"
        if meta["truncated"]:
            text += "\n（上限のため、ここで切り詰めた。続きは別の単位で扱う）\n"
            break
    meta["approx_tokens"] = approx_tokens(text)
    return text, meta


# ---- 入力指紋（#14） -------------------------------------------------------------------------------


def lock_subset(lock: object, configs: list[str]) -> object:
    """構成の lock から、その単位に効く構成だけを取り出す（1 構成の追加で全単位が作り直しにならないように）。"""
    if not configs:
        return None
    if isinstance(lock, dict) and isinstance(lock.get("configurations"), dict):
        return {c: lock["configurations"].get(c) for c in sorted(configs)}
    if isinstance(lock, dict) and isinstance(lock.get("configurations"), list):
        return sorted(
            (c for c in lock["configurations"] if isinstance(c, dict) and c.get("name") in configs),
            key=lambda c: str(c.get("name")),
        )
    return lock


def fingerprint(
    prefix: str, body: str, spec: dict, lock: object, dep_outputs: dict[str, str], model: str
) -> tuple[str, dict]:
    parts = {
        "generator": GENERATOR,
        "prefix_sha256": sha256_text(prefix),
        "body_sha256": sha256_text(body),
        "presence": spec.get("presence", ""),
        "configs": lock_subset(lock, list(spec.get("configs", []))),
        "depends_on": {d: dep_outputs[d] for d in sorted(dep_outputs)},
        "model": model,
    }
    return hashlib.sha256(canonical(parts).encode("utf-8")).hexdigest(), parts


# ---- 構造化出力の検査（#15） ----------------------------------------------------------------------


def validate(value: object, schema: dict, where: str = "$") -> list[str]:
    """JSON Schema の一部（type・required・properties・items・enum）で検査する。"""
    errors: list[str] = []
    types = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool}
    want = schema.get("type")
    if want:
        ok = isinstance(value, types[want]) and not (want in ("integer", "number") and isinstance(value, bool))
        if not ok:
            return [f"{where}: {want} ではありません"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: {value!r} は {schema['enum']} のどれでもありません")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{where}: {key} がありません")
        for key, sub in schema.get("properties", {}).items():
            if key in value:
                errors += validate(value[key], sub, f"{where}.{key}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors += validate(item, schema["items"], f"{where}[{i}]")
    return errors


def check_refs(output: dict, included: list[dict], source_root: Path) -> list[str]:
    """根拠の範囲が、その単位に渡した抜粋（切り詰めた後の範囲）の中で、実在する行を指しているか（根拠の捏造 0）。"""
    errors: list[str] = []
    allowed = [(s["path"], int(s["start"]), int(s["end"])) for s in included if int(s["end"]) >= int(s["start"])]
    for i, claim in enumerate(output.get("claims", [])):
        if not claim.get("source_refs"):
            errors.append(f"claims[{i}]: 根拠がありません")
        for ref in claim.get("source_refs", []):
            path = norm_path(ref["path"])
            start, end = int(ref["start"]), int(ref["end"])
            if not any(path == p and s <= start <= end <= e for p, s, e in allowed):
                errors.append(f"claims[{i}]: 渡していない範囲を根拠にしています: {path}:{start}-{end}")
                continue
            if end > len(read_lines(source_root, path)):
                errors.append(f"claims[{i}]: ファイルの行数を超えています: {path}:{start}-{end}")
    return errors


def load_skipped(spec: dict, view_root: Path) -> list[dict]:
    """構成ビューの「通らなかった範囲」（configuration-views.md の skipped.json）。無ければ空。"""
    rel = spec.get("skipped")
    if not rel:
        return []
    path = Path(rel) if Path(rel).is_absolute() else view_root / rel
    if not path.is_file():
        raise UnitError(f"通らなかった範囲のファイルがありません: {path}")
    return [
        {"path": norm_path(x["path"]), "start": int(x["start"]), "end": int(x["end"])}
        for x in json.loads(path.read_text(encoding="utf-8"))
    ]


def claim_impact(claim: dict) -> str:
    """主張の影響の種類: 生成役が付けたもの、無ければ文から拾ったもの（空なら高影響ではない）。"""
    if claim.get("impact"):
        return str(claim["impact"])
    for kind in IMPACT_KINDS:
        if IMPACT_PATTERNS[kind].search(str(claim.get("text", ""))):
            return kind
    return ""


def stage1_problems(output: object, spec: dict, included: list[dict], view_root: Path) -> list[str]:
    """1 段目の検査（#16）: 機械で分かる誤り。ここで落ちたものは検証役に回さない。"""
    if output is None:
        return ["structured_output がありません"]
    problems = validate(output, ITEM_SCHEMA)
    if problems:
        return problems
    assert isinstance(output, dict)
    problems = check_refs(output, included, view_root)
    skipped = load_skipped(spec, view_root)
    for i, claim in enumerate(output.get("claims", [])):
        impact = claim_impact(claim)
        if impact and not str(claim.get("scope", "")).strip():
            problems.append(
                f"claims[{i}]: 高影響の主張（{IMPACT_LABEL[impact]}）に検証範囲（scope）がありません。"
                "どこまで確かめたかを書くか、言い切らない文にする（IV-1）"
            )
        for ref in claim.get("source_refs", []):
            path, start, end = norm_path(ref["path"]), int(ref["start"]), int(ref["end"])
            for sk in skipped:
                if sk["path"] == path and start <= sk["end"] and sk["start"] <= end:
                    problems.append(
                        f"claims[{i}]: この構成では通らない範囲を根拠にしています: {path}:{sk['start']}-{sk['end']}"
                    )
    return problems


# 検証役（GP-16 の考え方。#37）が返すもの。
VERDICT_SCHEMA: dict = {
    "type": "object",
    "required": ["verdict", "problems"],
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fail"]},
        "problems": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["fact", "reason"],
                "properties": {"fact": {"type": "string"}, "reason": {"type": "string"}},
            },
        },
    },
}

DEFAULT_VERIFIER_PROMPT = """あなたは検証役です。生成役とは別に、次の AI 用の項目の各主張が、
示した根拠の行で本当に言えるかを確かめます。根拠のファイルは読み取り専用で読めます（Read・Grep・Glob）。
根拠に書かれていないことを主張していたら fail にし、problems にその事実の ID（[[F-...]] の中身）と理由を書きます。
〔高影響〕の主張（全称・唯一・不在・外部との境界）は、書かれた検証範囲の中で反例を探し、見つけたら fail にします。
すべて言えるなら pass にし、problems は空にします。
"""


# ---- 秘密情報（#27） -------------------------------------------------------------------------------

# 検査器が無いときは送らない。この組み込みの型は、明示して選んだとき（ATLAS_SECRET_SCANNER=builtin）だけ使う。
BUILTIN_SECRET_RULES = [
    (
        "private-key",
        re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z]+ )?PRIVATE KEY-----"),
    ),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    (
        "generic-secret",
        re.compile(r"(?i)(?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*[\"']([^\"'\s]{8,})[\"']"),
    ),
]


def builtin_scan(text: str) -> list[dict]:
    findings = []
    for rule, rx in BUILTIN_SECRET_RULES:
        for m in rx.finditer(text):
            group = 1 if m.groups() else 0
            findings.append({"rule": rule, "secret": m.group(group), "line": text.count("\n", 0, m.start(group)) + 1})
    return findings


def redact(text: str, findings: list[dict]) -> tuple[str, list[dict]]:
    """見つけた秘密を、同じ行の中で伏せ字にする（行がずれないように。複数行の秘密は行ごとに置き換える）。"""
    redactions = []
    for f in sorted(findings, key=lambda x: (x["line"], x["rule"])):
        secret = str(f.get("secret") or "")
        if not secret:
            continue
        for part in secret.split("\n"):
            if part.strip():
                text = text.replace(part, f"[REDACTED:{f['rule']}]")
        redactions.append({"line": int(f["line"]), "rule": f["rule"], "lines": secret.count("\n") + 1})
    return text, redactions


# ---- 組み立て（#15） --------------------------------------------------------------------------------


def norm_ref(ref: dict) -> dict:
    return {
        "path": norm_path(ref["path"]),
        "start": int(ref["start"]),
        "end": int(ref["end"]),
    }


def build_facts(output: dict, spec: dict, source_root: Path, source_commit: str, fact_id) -> list[dict]:
    """主張ごとに事実を作る。ID は単位・種類・主張の文から決定的に作る（fact_id は atlas_run.make_id）。"""
    facts: list[dict] = []
    seen: set[str] = set()
    for claim in output["claims"]:
        refs = [norm_ref(r) for r in claim["source_refs"]]
        for r in refs:
            lines = read_lines(source_root, r["path"])[r["start"] - 1 : r["end"]]
            r["sha256"] = sha256_text("\n".join(lines))  # 根拠の中身が変わったら分かるように
        text = " ".join(str(claim["text"]).split())
        fid = fact_id("fact", spec["part"], f"{spec['unit']}\n{claim['kind']}\n{text}")
        if fid in seen:
            continue
        seen.add(fid)
        fact = {
            "id": fid,
            "unit": spec["unit"],
            "kind": claim["kind"],
            "claim": text,
            "refs": refs,
            "presence": spec.get("presence", ""),
            "source_commit": source_commit,
            # 空なら解析対象そのもの。構成の名前ならこの機械の構成ビュー（#15）。ゲートが根拠を読み直す場所
            "view": spec.get("view") or spec.get("view_root", ""),
        }
        impact = claim_impact(claim)
        if impact:  # 高影響の宣言は検証範囲を持ち、独立検証（検証役の合格）までは候補として扱う（#47）
            fact.update(impact=impact, scope=" ".join(str(claim.get("scope", "")).split()))
        facts.append(fact)
    return facts


def impact_note(fact: dict) -> str:
    """高影響の宣言の注記。verified が添えてあれば（人間用の投影）、独立検証に通ったかも見せる（#16）。"""
    if not fact.get("impact"):
        return ""
    state = ""
    if "verified" in fact:
        state = "・独立検証済み" if fact["verified"] else "・未検証（独立検証の前）"
    return f"〔高影響: {IMPACT_LABEL.get(fact['impact'], fact['impact'])}・検証範囲: {fact.get('scope', '')}{state}〕"


def yaml_list(values: list[str]) -> str:
    return "[" + ", ".join(values) + "]"


def render_item(
    item_id: str, spec: dict, output: dict, facts: list[dict], source_commit: str, generated_by: str
) -> str:
    """AI 用の項目（front-matter は機械が埋める欄だけ。本文はテンプレートで組み立てる）。"""
    paths = sorted({f"{r['path']}:{r['start']}-{r['end']}" for f in facts for r in f["refs"]})
    fm = [
        "---",
        f"id: {item_id}",
        f"type: {spec['type']}",
        f"title: {json.dumps(output['title'], ensure_ascii=False)}",
        f"derived-from: {yaml_list([f['id'] for f in facts])}",
        f"source-commit: {source_commit}",
        f"source-paths: {yaml_list(paths)}",
    ]
    if spec.get("presence"):
        fm.append(f"presence: {json.dumps(spec['presence'], ensure_ascii=False)}")
    if spec.get("review_units"):
        fm.append(f"units: {yaml_list(list(spec['review_units']))}")
    # 人の確認状態は review/status.review.jsonl だけが正本で、項目には書かない（#38）。
    fm += ["verified:", "  gp16: false", f"generated-by: {generated_by}", "---"]
    body = [f"# {output['title']}", "", output["summary"].strip(), ""]
    by_kind: dict[str, list[dict]] = {}
    for f in facts:
        by_kind.setdefault(f["kind"], []).append(f)
    for kind in CLAIM_KINDS:
        if kind not in by_kind:
            continue
        body += [f"## {kind}", ""]
        for f in by_kind[kind]:
            refs = ", ".join(f"{r['path']}:{r['start']}-{r['end']}" for r in f["refs"])
            body.append(f"- {f['claim']}（{refs}）{impact_note(f)}[[{f['id']}]]")
        body.append("")
    if output.get("relations"):
        body += ["## 関係", ""]
        for rel in sorted(output["relations"], key=lambda r: (r["kind"], r["target"])):
            body.append(f"- {rel['kind']}: {rel['target']}")
        body.append("")
    return "\n".join(fm) + "\n\n" + "\n".join(body).rstrip() + "\n"


if __name__ == "__main__":
    if sys.argv[1:] == ["schema"]:
        print(json.dumps(ITEM_SCHEMA, ensure_ascii=False, indent=2, sort_keys=True))
        sys.exit(0)
    print("使い方: python3 atlas_unit.py schema（ほかは tools/atlas_run.py から使う）", file=sys.stderr)
    sys.exit(2)
