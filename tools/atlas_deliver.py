"""atlas_deliver.py — 納品用の設計書（国内様式など）を事実の台帳と AI 用の項目から投影する（#120）。

理解のための人間用（human-knowledge/）とは別に、決まった様式で納める文書を作る。様式は差し替えられる層で、
固定のファイル名が契約になる（Playbook と同じ考え方）:

  formats/<名前>/format.json   章ごとに、どの記録（items か facts）のどの種類を、どの欄で表にするか
  formats/<名前>/template.md   文書の骨組み（Markdown）。{{title}}・{{baseline}}・{{chapter:<章 ID>}}・{{to_be}} を置く
  formats/<名前>/README.md     様式の説明

決まり:
- 書くのは現状（As-Is）だけ。作り直し（To-Be）の判断は人が deliverables/<様式>/to-be.md に書き、ツールは書き換えない。
- 根拠の無い欄は空にせず UNKNOWN と書く（GP-5）。
- 否認の項目と、否認の項目にしか載っていない事実は載せず、載せなかった数を版の記録に残す。
- 未確認・要再確認は載せる。表には必ず確認状態の欄を置く（様式が書いていなくても最後に足す）。
- 同じ台帳・同じ様式から同じ文書になる（並びは区画・ID の順。日時は入れない）。
"""

from __future__ import annotations

import hashlib
import json
import re

import atlas_review
import atlas_unit

GENERATOR = "atlas_deliver/3"  # 投影の書き方を変えたら上げる
DELIVER_DIR = "deliverables"
CURRENT = "current"
UNKNOWN = "UNKNOWN"
ITEM_FIELDS = ("id", "title", "summary", "type", "part", "presence", "state", "sources")
FACT_FIELDS = ("id", "claim", "kind", "part", "presence", "state", "sources", "impact")
PLACEHOLDER_RE = re.compile(r"\{\{([a-z_]+)(?::([A-Za-z0-9_-]+))?\}\}")
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
FEEDBACK_STATUSES = ("open", "fixed", "rejected")


class FormatError(Exception):
    pass


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_format(spec: dict, template: str) -> dict:
    """format.json と template.md を検査して、章を ID で引ける形にする。"""
    chapters = spec.get("chapters")
    if not spec.get("name") or not isinstance(chapters, list) or not chapters:
        raise FormatError("format.json には name と chapters（1 つ以上）が要ります")
    by_id: dict[str, dict] = {}
    for ch in chapters:
        cid, source = ch.get("id"), ch.get("source")
        if not cid or cid in by_id:
            raise FormatError(f"章の id が無いか重複しています: {cid}")
        if source not in ("items", "facts"):
            raise FormatError(f"章 {cid} の source は items か facts です: {source}")
        fields = ITEM_FIELDS if source == "items" else FACT_FIELDS
        cols = ch.get("columns") or []
        if not cols:
            raise FormatError(f"章 {cid} に columns がありません")
        for col in cols:
            if not isinstance(col, list) or len(col) != 2 or col[1] not in fields:
                raise FormatError(f"章 {cid} の欄は [見出し, {'|'.join(fields)}] です: {col}")
        by_id[cid] = ch
    used = [m.group(2) for m in PLACEHOLDER_RE.finditer(template) if m.group(1) == "chapter"]
    for m in PLACEHOLDER_RE.finditer(template):
        if m.group(1) not in ("title", "baseline", "chapter", "to_be"):
            raise FormatError(f"template.md に知らない差し込みがあります: {m.group(0)}")
    missing = [c for c in by_id if c not in used]
    unknown = [c for c in used if c not in by_id]
    if missing or unknown:
        raise FormatError(f"template.md と章が合いません（置いていない章: {missing}、無い章: {unknown}）")
    return by_id


def ref_text(refs: list[dict]) -> str:
    return ", ".join(f"{r['path']}:{r['start']}-{r['end']}" for r in refs)


def rows(items: list[dict], facts: list[dict], states: dict[str, str]) -> tuple[list[dict], list[dict], dict]:
    """表に載せる項目と事実（否認を外したもの）と、外した数。"""
    item_rows = []
    withheld_items = 0
    for it in sorted(items, key=lambda i: (i["part"], i["id"])):
        state = states.get(it["id"], "unreviewed")
        if state == "disputed":
            withheld_items += 1
            continue
        item_rows.append({**it, "state": state, "sources": ", ".join(it.get("source_paths", []))})
    # 事実の状態は、その事実を元にする項目の状態のうちいちばん強いもの（項目が無ければ未確認）
    owners: dict[str, list[dict]] = {}
    for it in items:
        for f in it.get("derived_from", []):
            owners.setdefault(f, []).append(it)
    fact_rows = []
    withheld_facts = 0
    for f in sorted(facts, key=lambda x: x["id"]):
        mine = owners.get(f["id"], [])
        st = [states.get(i["id"], "unreviewed") for i in mine] or ["unreviewed"]
        if mine and all(s == "disputed" for s in st):
            withheld_facts += 1
            continue
        live = [s for s in st if s != "disputed"] or st
        state = min(live, key=lambda x: (atlas_review.RANK[x], x))
        part = ", ".join(sorted({i["part"] for i in mine})) if mine else ""
        fact_rows.append({**f, "state": state, "part": part, "sources": ref_text(f.get("refs", []))})
    return item_rows, fact_rows, {"items": withheld_items, "facts": withheld_facts}


def cell(value: object, field: str) -> str:
    if field == "state":
        return atlas_review.LABEL.get(str(value), str(value))
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return "—" if field in ("presence", "impact") else UNKNOWN  # 条件・高影響の無いことは空欄（知らないのとは違う）
    return atlas_unit.table_cell(text)


def shown(record: dict, field: str) -> object:
    """欄の値。構成の条件は、根拠の行が同じに通る構成（applies）が分かればそれを書く（#228）。"""
    return record.get(field) if field != "presence" else record.get("applies") or record.get("presence")


def render_table(ch: dict, records: list[dict]) -> str:
    cols = [tuple(c) for c in ch["columns"]]
    if not any(f == "state" for _, f in cols):
        cols.append(("確認状態", "state"))  # 未確認を隠さない
    wanted = set(ch.get("types") or ch.get("kinds") or [])
    key = "type" if ch["source"] == "items" else "kind"
    mine = [r for r in records if not wanted or r.get(key) in wanted]
    lines = ["| " + " | ".join(h for h, _ in cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(cell(shown(r, f), f) for _, f in cols) + " |" for r in mine]
    if not mine:
        lines.append("| " + " | ".join(["（該当なし）", *[""] * (len(cols) - 1)]) + " |")
    return "\n".join(lines)


def baseline_record(
    fmt_name: str,
    format_sha: str,
    ledger_text: str,
    items: list[dict],
    states: dict,
    withheld: dict,
    item_rows: list[dict],
    fact_rows: list[dict],
    commits: list[str],
) -> dict:
    counts: dict[str, int] = {}
    for r in [*item_rows, *fact_rows]:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    return {
        "generator": GENERATOR,
        "format": fmt_name,
        "format_sha256": format_sha,
        "source_commits": commits,
        "ledger_sha256": sha256_text(ledger_text),
        # 項目のファイルの中身まで含める（ID だけでは、本文が変わっても同じ値になる。#170）
        "items_sha256": sha256_text(json.dumps(sorted((i["id"], i["sha256"]) for i in items))),
        "states_sha256": sha256_text(json.dumps(states, sort_keys=True)),
        "listed": {"items": len(item_rows), "facts": len(fact_rows)},
        "withheld": withheld,
        "states": dict(sorted(counts.items())),
    }


def render(
    spec: dict,
    template: str,
    items: list[dict],
    facts: list[dict],
    states: dict[str, str],
    ledger_text: str,
    to_be: bool,
) -> dict[str, str]:
    """document.md と baseline.json（ファイル名 → 中身）。"""
    chapters = load_format(spec, template)
    item_rows, fact_rows, withheld = rows(items, facts, states)
    commits = sorted({f.get("source_commit", "") for f in facts} - {""})
    format_sha = sha256_text(json.dumps(spec, sort_keys=True, ensure_ascii=False) + "\n" + template)
    base = baseline_record(
        spec["name"], format_sha, ledger_text, items, states, withheld, item_rows, fact_rows, commits
    )
    summary = [
        f"- 断面: {', '.join(c[:12] for c in commits) or UNKNOWN}",
        f"- 載せた項目 {len(item_rows)}・事実 {len(fact_rows)}（否認で載せなかった項目 {withheld['items']}・"
        f"事実 {withheld['facts']}）",
        "- 確認状態: " + ("、".join(f"{atlas_review.LABEL.get(k, k)} {v}" for k, v in base["states"].items()) or "—"),
        f"- 台帳: `{base['ledger_sha256'][:12]}`・様式: `{format_sha[:12]}`（{GENERATOR}）",
        "- 現状（As-Is）だけを書く。根拠の無い欄は UNKNOWN。未確認・要再確認の行は、根拠で裏を取ってから使う。",
    ]
    to_be_text = (
        "作り直し（To-Be）の判断は [to-be.md](../to-be.md) に人が書く。"
        if to_be
        else "作り直し（To-Be）の判断はまだ書かれていない（人が ../to-be.md に書く）。"
    )

    def fill(m: re.Match) -> str:
        kind, arg = m.group(1), m.group(2)
        if kind == "title":
            return str(spec.get("title") or spec["name"])
        if kind == "baseline":
            return "\n".join(summary)
        if kind == "to_be":
            return to_be_text
        ch = chapters[arg]
        return render_table(ch, item_rows if ch["source"] == "items" else fact_rows)

    doc = PLACEHOLDER_RE.sub(fill, template)
    if not doc.endswith("\n"):
        doc += "\n"
    base["document_sha256"] = sha256_text(doc)
    return {"document.md": doc, "baseline.json": json.dumps(base, ensure_ascii=False, indent=2, sort_keys=True) + "\n"}


# ---- 指摘の管理（追記だけの台帳から一覧を作る） -----------------------------------------------------


def feedback_id(baseline: str, where: str, text: str) -> str:
    return "DF-" + sha256_text(f"{baseline}\n{where}\n{text}")[:10]


def fold_feedback(events: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for e in events:
        if e.get("event") == "add":
            out[e["id"]] = {**e, "status": "open", "note": ""}
        elif e.get("event") == "resolve" and e.get("id") in out:
            out[e["id"]].update(status=e["status"], note=e.get("note", ""), resolved_at=e.get("at", ""))
    return out


def feedback_problems(events: list[dict]) -> list[str]:
    problems = []
    seen: set[str] = set()
    for n, e in enumerate(events, 1):
        if e.get("event") == "add":
            if e.get("id") in seen:
                problems.append(f"指摘の ID が重複しています: {e.get('id')}（{n} 行目）")
            seen.add(e.get("id"))
        elif e.get("event") == "resolve":
            if e.get("id") not in seen:
                problems.append(f"無い指摘を閉じています: {e.get('id')}（{n} 行目）")
            if e.get("status") not in FEEDBACK_STATUSES[1:]:
                problems.append(f"指摘の閉じ方は fixed か rejected です: {e.get('status')}（{n} 行目）")
            if e.get("status") == "rejected" and not str(e.get("note", "")).strip():
                problems.append(f"却下には理由が要ります: {e.get('id')}（{n} 行目）")
        else:
            problems.append(f"知らない記録です（{n} 行目）")
    return problems


def render_feedback(events: list[dict]) -> str:
    folded = fold_feedback(events)
    label = {"open": "未対応", "fixed": "対応済み", "rejected": "却下"}
    lines = [
        "# 受け取った指摘",
        "",
        "feedback.jsonl（正本。追記だけ）から作る。手で直さない（atlas_run.py deliver feedback）。",
        "",
        "| ID | 版 | 場所 | 指摘 | 状態 | 対応 |",
        "|---|---|---|---|---|---|",
    ]
    for fid, f in sorted(folded.items(), key=lambda kv: (kv[1]["status"] != "open", kv[0])):
        cells = [
            fid,
            f.get("baseline", ""),
            f.get("where", ""),
            f.get("text", ""),
            label[f["status"]],
            f.get("note", ""),
        ]
        lines.append("| " + " | ".join(atlas_unit.table_cell(c) for c in cells) + " |")
    return "\n".join(lines) + "\n"
