"""atlas_campaign.py — 確認キャンペーン: 計画・割り当て・一括の記録・進み具合（#116。調査ランナーが使う）。

docs/designs/review-status-and-audit.md の「確認キャンペーン」を、決定的に決められる所だけスクリプトにする。

- 計画（review/campaigns/<名前>.json）: 期間・対象の選び方・参加者・目標の確認率と、選んだ単位ごとの
  計画時の evidence_hash と
  本文の版（版を止める）と担当。単位は ID の順に選び、参加者に順番に振る。重要な単位は 2 人に振る。
- 一括の記録: 表（CSV）の行を 1 件ずつ review record と同じ検証にかけ、全部が通ったときだけ台帳に追記する。
- 進み具合（review/campaigns/<名前>.md）: 対象数・確認済み・否認・未着手、目標との差、2 人の判断の食い違い。
  台帳（review/status.review.jsonl）と計画だけから作るので、同じ台帳から同じ表になる。

担当の割り当てに CODEOWNERS は使わない（解析対象の持ち主の表を読まずに決まる順番で振る）。
"""

from __future__ import annotations

import datetime as _dt
import re

import atlas_review

CAMPAIGNS_DIR = "review/campaigns"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DEFAULT_GOAL = {"important": 1.0, "other": 0.8}
DONE = atlas_review.REVIEWED + ("disputed",)  # 人が判断を書いた状態（否認も判断済み）
CSV_FIELDS = ("unit", "status", "notes", "action", "justification")


class CampaignError(Exception):
    pass


def select_units(units: list[dict], states: dict[str, str], kinds: list[str], wanted: list[str]) -> list[dict]:
    """対象の単位: 種類（空ならすべて）と、いまの確認状態（空ならすべて）で選ぶ。ID の順。"""
    chosen = []
    for u in sorted(units, key=lambda x: x["id"]):
        if kinds and u.get("kind") not in kinds:
            continue
        if wanted and states.get(u["id"], "unreviewed") not in wanted:
            continue
        chosen.append(u)
    return chosen


def assign(units: list[dict], reviewers: list[str], current: dict[str, dict]) -> list[dict]:
    """担当を順番に振る。重要な単位は続く 2 人（参加者が 1 人ならその 1 人）。計画時の版も残す。"""
    if not reviewers:
        raise CampaignError("参加者（--reviewer）を 1 人以上つけてください")
    if len(set(reviewers)) != len(reviewers):
        raise CampaignError("参加者が重複しています")
    out = []
    turn = 0
    for u in units:
        n = 2 if u.get("important") and len(reviewers) > 1 else 1
        who = [reviewers[(turn + k) % len(reviewers)] for k in range(n)]
        turn += n
        out.append(
            {
                "unit": u["id"],
                "important": bool(u.get("important")),
                "assignees": who,
                "evidence_hash": current.get(u["id"], {}).get("evidence_hash", ""),
                "item_versions": current.get(u["id"], {}).get("item_versions", {}),
            }
        )
    return out


def is_date(text: str) -> bool:
    """暦にある日付か（2026-02-31 のような、形だけ合うものは通さない。#210）。"""
    try:
        return bool(DATE_RE.match(text)) and bool(_dt.date.fromisoformat(text))
    except ValueError:
        return False


def plan_problems(plan: dict, units: set[str]) -> list[str]:
    problems = []
    if not NAME_RE.match(str(plan.get("name", ""))):
        problems.append("キャンペーンの名前は英小文字・数字・ハイフンです")
    for key in ("start", "end"):
        if plan.get(key) and not is_date(str(plan[key])):
            problems.append(f"{key} は YYYY-MM-DD です: {plan[key]}")
    if plan.get("start") and plan.get("end") and plan["start"] > plan["end"]:
        problems.append("期間の終わりが始まりより前です")
    seen = set()
    for t in plan.get("targets", []):
        if t["unit"] in seen:
            problems.append(f"対象の単位が重複しています: {t['unit']}")
        seen.add(t["unit"])
        if t["unit"] not in units:
            problems.append(f"対象の単位が review/units.jsonl にありません: {t['unit']}")
    return problems


def campaign_statements(statements: list[dict], name: str) -> list[dict]:
    return [s for s in statements if s.get("campaign") == name]


def changed_units(plan: dict, units: list[str], current: dict[str, dict]) -> list[str]:
    """計画の後に、根拠のコードか項目の本文が変わった単位（#171）。本文の版を持たない前の計画は、コードだけを比べる。"""
    fixed = {t["unit"]: t for t in plan.get("targets", [])}
    out = []
    for u in sorted(set(units) & fixed.keys() & current.keys()):
        code = atlas_review.evidence_changed(fixed[u].get("evidence_hash", ""), current[u])
        text = "item_versions" in fixed[u] and fixed[u]["item_versions"] != current[u]["item_versions"]
        if code or text:
            out.append(u)
    return out


def votes(target: dict, statements: list[dict]) -> dict[str, dict]:
    """担当ごとの最新の記録。いちばん新しい記録と違うコードか本文を見た記録は数えない（もう一度見てもらう。#171）。"""
    latest = {}
    newest: dict = {}
    for s in statements:
        if s["unit"] == target["unit"] and s["reviewer"] in target["assignees"]:
            latest[s["reviewer"]] = newest = s
    keys = ("evidence_hash", "item_versions")
    return {who: s for who, s in latest.items() if all(s.get(k) == newest.get(k) for k in keys)}


def unit_result(target: dict, mine: list[dict]) -> tuple[str, str]:
    """1 単位の結果（状態, 食い違いの説明）。2 人の単位は 2 人とも書くまで未着手か途中で、食い違えば決める人を待つ。"""
    by = [s for s in mine if s["unit"] == target["unit"]]
    if not by:
        return "pending", ""
    assignees = target["assignees"]
    if len(assignees) < 2:
        return by[-1]["status"], ""
    latest = {who: s["status"] for who, s in votes(target, by).items()}
    last_at = {s["reviewer"]: n for n, s in enumerate(by) if s["reviewer"] in assignees}
    # 担当の 2 人より後に、担当でない人（決める人）が書いたら、それが結論
    decided = [s for n, s in enumerate(by) if s["reviewer"] not in assignees and n > max(last_at.values(), default=-1)]
    if decided:
        return decided[-1]["status"], ""
    if len(latest) < 2:
        return "partial", ""
    a, b = (latest[r] for r in assignees)
    if a != b:
        return (
            "conflict",
            f"{assignees[0]}: {atlas_review.LABEL.get(a, a)} / {assignees[1]}: {atlas_review.LABEL.get(b, b)}",
        )
    return a, ""


def progress(plan: dict, statements: list[dict]) -> dict:
    mine = campaign_statements(statements, plan["name"])
    rows = []
    for t in plan.get("targets", []):
        state, note = unit_result(t, mine)
        rows.append({**t, "result": state, "note": note})
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["result"]] = counts.get(r["result"], 0) + 1
    goal = {**DEFAULT_GOAL, **(plan.get("goal") or {})}
    rates = {}
    for group, important in (("important", True), ("other", False)):
        g = [r for r in rows if r["important"] == important]
        rates[group] = round(sum(r["result"] in DONE for r in g) / len(g), 3) if g else None
    return {"rows": rows, "counts": dict(sorted(counts.items())), "rates": rates, "goal": goal}


LABELS = {**atlas_review.LABEL, "pending": "未着手", "partial": "途中（2 人目待ち）", "conflict": "食い違い"}


def render_progress(plan: dict, statements: list[dict]) -> str:
    p = progress(plan, statements)
    rows = p["rows"]
    lines = [
        f"# 確認キャンペーン {plan['name']}",
        "",
        "review/campaigns/<名前>.json（計画）と review/status.review.jsonl（台帳）から作る。手で直さない"
        "（atlas_run.py review campaign progress）。",
        "",
        f"- 期間: {plan.get('start') or '—'} 〜 {plan.get('end') or '—'}",
        f"- 参加者: {', '.join(plan.get('reviewers', [])) or '—'}",
        f"- 対象: {len(rows)} 単位（選び方: 種類 {', '.join(plan.get('kinds', [])) or 'すべて'}・"
        f"状態 {', '.join(plan.get('states', [])) or 'すべて'}）",
        "- 結果: " + ("、".join(f"{LABELS.get(k, k)} {v}" for k, v in p["counts"].items()) or "—"),
    ]
    for group, label in (("important", "重要な単位"), ("other", "ほかの単位")):
        rate = p["rates"][group]
        if rate is not None:
            mark = "達成" if rate >= p["goal"][group] else "未達"
            lines.append(f"- {label}の判断済みの割合: {rate:.0%}（目標 {p['goal'][group]:.0%}・{mark}）")
    conflicts = [r for r in rows if r["result"] == "conflict"]
    if conflicts:
        lines += ["", "## 食い違い（担当でない人が review record で決める）", ""]
        lines += [f"- {r['unit']}: {r['note']}" for r in conflicts]
    lines += ["", "## 単位", "", "| 単位 | 重要 | 担当 | 結果 |", "|---|---|---|---|"]
    for r in rows:
        mark = "重要" if r["important"] else ""
        lines.append(f"| {r['unit']} | {mark} | {', '.join(r['assignees'])} | {LABELS.get(r['result'], r['result'])} |")
    return "\n".join(lines) + "\n"


def render_assignments(plan: dict, statements: list[dict], reviewer: str = "") -> str:
    """担当ごとの一覧（まだ書いていない単位）。一括の記録に使う CSV の見出しも出す。"""
    mine = campaign_statements(statements, plan["name"])
    lines = [f"# {plan['name']} の担当（まだ書いていない単位）", ""]
    for who in plan.get("reviewers", []):
        if reviewer and who != reviewer:
            continue
        todo = [t["unit"] for t in plan.get("targets", []) if who in t["assignees"] and who not in votes(t, mine)]
        lines += [f"## {who}（{len(todo)} 件）", ""] + [f"- {u}" for u in todo] + [""]
    lines += ["一括で記録する表（CSV）の見出し: " + ",".join(CSV_FIELDS)]
    return "\n".join(lines) + "\n"
