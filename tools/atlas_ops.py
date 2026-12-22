"""atlas_ops.py — 人・運用由来の根拠を持つ事実と、運用の章（runbook）（#119）。

コードだけからは確かめられない知識（運用の手順、運用の決まり、外部との取り決め）を、
誰が・いつ・何を出典に言ったかを付けて ``facts/human.jsonl`` に追記する。

- ID は ``FH-<区画>-<ハッシュ 10 桁>``（コードの根拠の事実 ``F-`` と区別できる）。同じ区画・同じ題の事実は同じ ID。
- 1 行は 1 つの版。同じ ID の後ろの行が新しい版（確かめ直し・直し）で、``retired`` で取り下げる。行は書き換えない。
- コードの根拠（``refs`` の ``path:line``）を持たないので、根拠のハッシュの検査（#24）・根拠の実在の検査にはかからない。
- 期限: 最後に確かめた日（``verified_on``）から ``expires_days`` 日。期限を過ぎた事実が結ばれた確認の単位は、
  ``review audit`` が要再確認にする（確認済み・修正して確認・対象外のときだけ）。
- コードの根拠と食い違う（``contradicts`` に F- の ID）事実は、判断待ちのキューに積む（ゲートが積んだかを確かめる）。
- 運用の章（human-knowledge/07-operations.md）はここから作る。今日の日付に依らない（期限切れかは監査が言う）。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re

import atlas_review

OPS_FILE = "facts/human.jsonl"
CHAPTER = "human-knowledge/07-operations.md"
ID_RE = re.compile(r"^FH-[a-z0-9][a-z0-9.-]*-[0-9a-f]{10}$")
PART_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KINDS = ("runbook", "operation", "agreement")
KIND_LABEL = {"runbook": "運用の手順", "operation": "運用の決まり", "agreement": "外部との取り決め"}
SOURCE_KINDS = ("interview", "ops-record", "config-value", "agreement", "other")
SOURCE_LABEL = {
    "interview": "聞き取り",
    "ops-record": "運用記録",
    "config-value": "設定の実値",
    "agreement": "取り決めの文書",
    "other": "その他",
}
DEFAULT_EXPIRY_DAYS = 180


def fact_id(part: str, title: str) -> str:
    digest = hashlib.sha256((part + "\n" + title).encode()).hexdigest()[:10]
    return f"FH-{part}-{digest}"


def make_fact(
    *,
    part: str,
    kind: str,
    title: str,
    claim: str,
    steps: list[str],
    by: str,
    source_kind: str,
    cite: str,
    verified_on: str,
    recorded_at: str,
    expires_days: int = DEFAULT_EXPIRY_DAYS,
    unit: str = "",
    contradicts: list[str] | None = None,
) -> dict:
    fact = {
        "id": fact_id(part, title),
        "part": part,
        "kind": kind,
        "title": title,
        "claim": claim,
        "steps": list(steps),
        "source": {"by": by, "kind": source_kind, "cite": cite},
        "verified_on": verified_on,
        "expires_days": int(expires_days),
        "recorded_at": recorded_at,
    }
    if unit:
        fact["unit"] = unit
    if contradicts:
        fact["contradicts"] = sorted(set(contradicts))
    return fact


def date_problems(f: dict, calendar: bool = True) -> list[str]:
    """確かめた日と期限が、暦の日付として決まるか（形だけ合う 2026-02-31 や、暦に収まらない期限を通さない。#210）。

    calendar=False では形だけを見る（もう新しい版に置き換えた、前の版の行）。
    """
    problems = []
    if not DATE_RE.match(str(f.get("verified_on", ""))):
        problems.append("最後に確かめた日（verified_on）は YYYY-MM-DD です")
    if not isinstance(f.get("expires_days"), int) or f["expires_days"] < 1:
        problems.append("期限（expires_days）は 1 以上の日数です")
    if not problems and calendar:
        try:
            expires_on(f)
        except (ValueError, OverflowError):
            problems.append(f"確かめた日と期限が暦の日付になりません: {f['verified_on']} から {f['expires_days']} 日")
    return problems


def fact_problems(
    f: dict,
    where: str,
    units: set[str] | None = None,
    code_facts: set[str] | None = None,
    calendar: bool = True,
) -> list[str]:
    """1 行（1 つの版）の形。units・code_facts を渡すと、結び先と食い違いの相手が実在するかも見る。"""
    problems: list[str] = []
    fid = str(f.get("id", ""))
    if not ID_RE.match(fid):
        return [f"{where}: ID は FH-<区画>-<ハッシュ 10 桁> です: {fid}"]
    if f.get("retired"):
        if not str(f.get("reason", "")).strip():
            problems.append(f"{where}: 取り下げには理由（reason）が要ります")
        by = str(f.get("by", ""))
        if not atlas_review.REVIEWER_RE.match(by) or atlas_review.is_machine(by):
            problems.append(f"{where}: 取り下げた人（by）は人の名前（user:・github: など）です")
        return problems
    if not PART_RE.match(str(f.get("part", ""))) or fid != fact_id(f["part"], str(f.get("title", ""))):
        problems.append(f"{where}: ID が区画と題から作ったものと合いません（題を変えるなら新しい事実にする）")
    if f.get("kind") not in KINDS:
        problems.append(f"{where}: 種類は {'・'.join(KINDS)} のどれかです")
    if not str(f.get("title", "")).strip() or not str(f.get("claim", "")).strip():
        problems.append(f"{where}: 題（title）と中身（claim）が要ります")
    if f.get("kind") == "runbook" and not f.get("steps"):
        problems.append(f"{where}: 運用の手順には手順（steps）が 1 つ以上要ります")
    src = f.get("source") or {}
    by = str(src.get("by", ""))
    if not atlas_review.REVIEWER_RE.match(by) or atlas_review.is_machine(by):
        problems.append(f"{where}: 出典の人（source.by）は人の名前（user:・github: など）です。生成器は書けません")
    if src.get("kind") not in SOURCE_KINDS:
        problems.append(f"{where}: 出典の種類は {'・'.join(SOURCE_KINDS)} のどれかです")
    if not str(src.get("cite", "")).strip():
        problems.append(f"{where}: 出典（source.cite。聞き取りの日と相手、運用記録の場所など）が要ります")
    problems += [f"{where}: {why}" for why in date_problems(f, calendar)]
    if "refs" in f:
        problems.append(f"{where}: 人由来の事実はコードの根拠（refs）を持ちません（コードの根拠は facts/ledger.jsonl）")
    if units is not None and f.get("unit") and f["unit"] not in units:
        problems.append(f"{where}: 単位が review/units.jsonl にありません: {f['unit']}")
    if code_facts is not None:
        for other in f.get("contradicts", []):
            if other not in code_facts:
                problems.append(f"{where}: 食い違う相手が事実の台帳にありません: {other}")
    return problems


def parse(text: str) -> tuple[list[dict], list[str]]:
    out, problems = [], []
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as e:
            problems.append(f"{OPS_FILE}:{n}: JSON として読めません: {e}")
            continue
        if not isinstance(value, dict):
            problems.append(f"{OPS_FILE}:{n}: 1 行は 1 つのオブジェクトです")
            continue
        out.append(value)
    return out, problems


def fold(records: list[dict]) -> dict[str, dict]:
    """ID ごとのいまの版（取り下げたものは除く）。"""
    latest: dict[str, dict] = {}
    for r in records:
        if r.get("retired"):
            latest.pop(str(r.get("id")), None)
        else:
            latest[str(r.get("id"))] = r
    return dict(sorted(latest.items()))


def expires_on(f: dict) -> _dt.date:
    return _dt.date.fromisoformat(f["verified_on"]) + _dt.timedelta(days=int(f["expires_days"]))


def expired(facts: dict[str, dict], today: _dt.date) -> list[dict]:
    return [f for f in facts.values() if expires_on(f) < today]


def expired_units(facts: dict[str, dict], today: _dt.date) -> dict[str, str]:
    """期限を過ぎた事実が結ばれた単位 → 理由（監査が要再確認にする）。"""
    out: dict[str, list[str]] = {}
    for f in expired(facts, today):
        if f.get("unit"):
            out.setdefault(f["unit"], []).append(f["id"])
    return {u: f"人・運用由来の根拠の期限を過ぎた（{', '.join(sorted(ids))}）" for u, ids in sorted(out.items())}


def render_chapter(facts: dict[str, dict], front: list[str]) -> str:
    """運用の章。front は人間用の章の front-matter と見出し（atlas_human.chapter）。"""
    lines = list(front)
    lines += [
        "コードだけからは確かめられない知識。人・運用由来の根拠（facts/human.jsonl）から作る。"
        "最後に確かめた日から期限までに確かめ直す（期限を過ぎた手順は定期監査が要再確認にする）。",
        "コードの根拠と食い違うものは判断待ちのキュー（queue/）に積んである。",
        "",
    ]
    if not facts:
        lines += ["（まだありません）", ""]
    for kind in KINDS:
        chosen = [f for f in facts.values() if f["kind"] == kind]
        if not chosen:
            continue
        lines += [f"## {KIND_LABEL[kind]}", ""]
        for f in sorted(chosen, key=lambda x: (x["part"], x["title"], x["id"])):
            src = f["source"]
            lines += [f"### {f['title']}（{f['id']}）", "", f["claim"], ""]
            lines += [f"{n}. {s}" for n, s in enumerate(f.get("steps", []), 1)]
            if f.get("steps"):
                lines.append("")
            lines += [
                f"- 区画: {f['part']}" + (f"・確認の単位: {f['unit']}" if f.get("unit") else ""),
                f"- 出典: {SOURCE_LABEL[src['kind']]}（{src['cite']}）・{src['by']}",
                f"- 最後に確かめた日: {f['verified_on']}・期限: {expires_on(f).isoformat()}",
            ]
            if f.get("contradicts"):
                lines.append(f"- コードの根拠と食い違う: {', '.join(f['contradicts'])}（判断待ち）")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def contradiction_subject(f: dict) -> str:
    """判断待ちのキューの問い（同じ事実と相手からは同じ問い = 同じキューの ID）。"""
    return f"人・運用由来の根拠 {f['id']} がコードの根拠 {', '.join(f['contradicts'])} と食い違う（どちらを正とするか）"
