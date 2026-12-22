"""atlas_okf.py — AI 用の項目を Open Knowledge Format（OKF）v0.3 の Markdown の束として書き出す（#142・D27）。

正本は ai-knowledge/items/ と review/status.review.jsonl のままで、OKF の束はそこから作る写し（手で直さない）。
OKF の仕様: https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md（v0.3）

    python3 codebase-atlas/tool/tools/atlas_run.py okf     # okf/ を作り直す

対応付け:
- 項目 1 つ → 概念 1 つ（okf/<区画>/<項目 ID>.md）。概念の ID は束の中のパス（OKF の決まり）。
- `type`（必須）は項目の種類。`title`・`description` は項目の見出しと要約。
- `generated.by` は `codebase-atlas/<生成器>`、`generated.at` は項目を最後にコミットした時刻（分からなければ書かない）。
- `verified` は、項目の確認状態が「確認済み」か「修正して確認」のときだけ、属する単位の最新の記録を書く
  （`github:`・`gitlab:`・`user:` は `human:<名前>`、`bot:`・`generator:` は `process:<名前>`）。
  未確認・要再確認の項目は `status: draft`。否認の項目は束に入れない（AI に渡さないのと同じ。数は索引に残す）。
- `sources` は根拠の範囲（`path:開始-終了`）。`resource` は断面のコミットつきの範囲の文字列（OKF の scope descriptor）。
- codebase-atlas に固有の欄は `x-codebase-atlas-*`（OKF の拡張の決まり）。
- 束の索引（okf/index.md）は `okf_version: "0.3"` を持ち、区画ごとに項目を並べる。区画の索引に front-matter は付けない。
- 同じ入力から同じ束になる（並びは区画・ID の順。いまの時刻は入れない）。
"""

from __future__ import annotations

import json

OKF_VERSION = "0.3"
OKF_DIR = "okf"
GENERATOR = "codebase-atlas/atlas_okf-1"  # 書き方を変えたら上げる
X = "x-codebase-atlas-"
HUMAN_PREFIXES = ("github:", "gitlab:", "user:")
REVIEWED_FOR_OKF = ("confirmed", "corrected")


def q(value: object) -> str:
    """YAML の値（JSON の文字列は YAML 1.2 の二重引用符の値として読める）。"""
    return json.dumps(value, ensure_ascii=False)


def actor(reviewer: str) -> str:
    """codebase-atlas の確認者を OKF の actor にする。"""
    scheme, _, name = reviewer.partition(":")
    if reviewer.startswith(HUMAN_PREFIXES):
        return f"human:{name}"
    return f"process:{name or scheme}"


def one_sentence(text: str) -> str:
    text = " ".join(text.split())
    for mark in ("。", ". "):
        if mark in text:
            return text.split(mark, 1)[0] + mark.strip()
    return text


def source_entries(item: dict) -> list[dict]:
    commit = item.get("source_commit", "")
    out = []
    for n, ref in enumerate(sorted(item.get("source_paths", [])), 1):
        out.append({"id": f"src-{n}", "resource": f"{ref}@{commit}" if commit else ref, "title": ref})
    return out


def concept(item: dict, state: str, latest: dict[str, dict], generated_at: str) -> str:
    fm = ["---", f"type: {q(item.get('type') or 'Knowledge Item')}", f"title: {q(item['title'])}"]
    if item.get("summary"):
        fm.append(f"description: {q(one_sentence(item['summary']))}")
    gen = f"by: {q(GENERATOR)}" + (f", at: {q(generated_at)}" if generated_at else "")
    fm.append("generated: { " + gen + " }")
    if state in REVIEWED_FOR_OKF:
        events = [latest[u] for u in sorted(item.get("units", [])) if u in latest]
        if events:
            fm.append("verified:")
            for s in events:
                fm += [f"  - by: {q(actor(s['reviewer']))}", f"    at: {q(s['reviewed_at'])}"]
    else:
        fm.append("status: draft")
    sources = source_entries(item)
    if sources:
        fm.append("sources:")
        for s in sources:
            fm += [f"  - id: {q(s['id'])}", f"    resource: {q(s['resource'])}", f"    title: {q(s['title'])}"]
    fm.append(f"{X}id: {q(item['id'])}")
    fm.append(f"{X}state: {q(state)}")
    if item.get("presence"):
        fm.append(f"{X}presence: {q(item['presence'])}")
    if item.get("applies"):
        fm.append(f"{X}applies: {q(item['applies'])}")
    if item.get("units"):
        fm.append(f"{X}units: {q(sorted(item['units']))}")
    if item.get("derived_from"):
        fm.append(f"{X}derived-from: {q(sorted(item['derived_from']))}")
    fm.append("---")
    body = item.get("body", "").strip()
    return "\n".join(fm) + "\n\n" + (body + "\n" if body else f"# {item['title']}\n")


def render(
    items: list[dict], item_states: dict[str, str], latest: dict[str, dict], generated_at: dict[str, str], name: str
) -> dict[str, str]:
    """束のファイル（okf/ からの相対パス → 中身）。

    items: read_items の項目に body（front-matter を除いた本文）と source_commit を足したもの。
    item_states: 項目 ID → 合成した確認状態。latest: 単位 → 最新の記録。generated_at: 項目 ID → 時刻。
    """
    files: dict[str, str] = {}
    by_part: dict[str, list[dict]] = {}
    withheld = 0
    for item in sorted(items, key=lambda i: (i["part"], i["id"])):
        state = item_states.get(item["id"], "unreviewed")
        if state == "disputed":
            withheld += 1
            continue
        files[f"{item['part']}/{item['id']}.md"] = concept(item, state, latest, generated_at.get(item["id"], ""))
        by_part.setdefault(item["part"], []).append(item)
    root = [
        "---",
        f"okf_version: {q(OKF_VERSION)}",
        f"title: {q(name + ' の知識束')}",
        f"description: {q('codebase-atlas が ' + name + ' のコードから作った、根拠つきの知識の束')}",
        f"{X}withheld: {withheld}",
        "---",
        "",
    ]
    for part, members in by_part.items():
        root += [f"# {part}", "", f"* [{part}](/{part}/) - 区画 {part} の項目（{len(members)} 件）", ""]
        lines = [f"# {part}", ""]
        for it in members:
            desc = one_sentence(it.get("summary", "")) or it["title"]
            lines.append(f"* [{it['title']}](/{part}/{it['id']}.md) - {desc}")
        files[f"{part}/index.md"] = "\n".join(lines) + "\n"
    if not by_part:
        root += ["項目はまだありません。", ""]
    files["index.md"] = "\n".join(root).rstrip() + "\n"
    return files
