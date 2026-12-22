#!/usr/bin/env python3
"""atlas_human.py — 人間用ナレッジ（human-knowledge/）を事実の台帳から投影し、検査する（調査ランナーが使う。#42）。

人間用と AI 用は、同じ事実の台帳（``facts/ledger.jsonl``）から作る。章はスクリプトで組み立て、手で書かない
（手で書き足す注記は ``human-knowledge/notes/`` に置く）。章立ては ISO/IEC/IEEE 29148 の章立てと
統合ビューの考え方を借り、調査の観点（全体像・区画・ドメイン・振る舞い・外部境界・構成の違い）に合わせる。

- 入口: ``human-knowledge/README.md``（章の一覧・断面・件数・読み方）
- 全体像: ``01-overview.md``（区画の図・区画間の依存の地図・区画ごとの件数）
- 区画: ``02-partitions/<区画>.md``（その区画の AI 用の項目と、すべての事実。事実は必ずどこかの区画の章に載る）
- ドメイン: ``03-domain.md``（計画の正本の概念の図と、責務・不変条件の事実）
- 振る舞い: ``04-behavior.md``（流れの事実）
- 外部境界: ``05-boundaries.md``（外部境界の図と、API・依存の事実）
- 分析（#240。あるときだけ）: ``08-usecases.md``・``09-architecture.md``・``10-nlr.md``（解釈。atlas_analysis.py）
- 構成の違い: ``06-configurations.md``（構成ごとに効く事実の数と、presence 条件ごとの事実）

検査（ゲートから呼ぶ）: 章の欠落と手直し、入口の存在、図の中身、台帳への参照の解決、
AI 用との一致（G-AIK-COVER。AI 用の項目と台帳の事実がすべて人間用に載り、
人間用が載せる事実と項目が台帳と AI 用にある）。

Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable

import atlas_analysis
import atlas_c4
import atlas_ops
import atlas_plan
import atlas_review
import atlas_unit

GENERATOR = "atlas_human/1"  # 章立て・書式を変えたら上げる
HUMAN_DIR = "human-knowledge"
NOTES_DIR = f"{HUMAN_DIR}/notes/"
ENTRY = f"{HUMAN_DIR}/README.md"
OVERVIEW = f"{HUMAN_DIR}/01-overview.md"
PARTITIONS_DIR = f"{HUMAN_DIR}/02-partitions"
DOMAIN = f"{HUMAN_DIR}/03-domain.md"
BEHAVIOR = f"{HUMAN_DIR}/04-behavior.md"
BOUNDARIES = f"{HUMAN_DIR}/05-boundaries.md"
CONFIGURATIONS = f"{HUMAN_DIR}/06-configurations.md"
REF_RE = re.compile(r"\[\[([A-Z]+-[a-z0-9][a-z0-9.-]*)\]\]")
MERMAID_RE = re.compile(r"```mermaid\n(.*?)```", re.S)
ID_HASH_LEN = atlas_c4.ID_HASH_LEN

# 章ごとに載せる事実の種類（atlas_unit.CLAIM_KINDS）
DOMAIN_KINDS = ("responsibility", "invariant")
BEHAVIOR_KINDS = ("flow",)
BOUNDARY_KINDS = ("api", "dependency")


id_part = atlas_c4.id_part  # 区画の取り出し方は 1 か所（atlas_c4）


def config_names(lock: object) -> list[str]:
    """構成の lock から構成の名前を取り出す（dict・名前の list・name を持つ dict の list のどれでも）。"""
    if isinstance(lock, dict):
        lock = lock.get("configurations", [])
    if isinstance(lock, dict):
        return sorted(str(k) for k in lock)
    if isinstance(lock, list):
        names = [c.get("name") if isinstance(c, dict) else c for c in lock]
        return sorted(str(n) for n in names if n)
    return []


def is_conditional(presence: str) -> bool:
    """構成で変わる事実か。presence: all は全構成で成り立つ（configuration-views.md。省略とは区別する）。"""
    return bool(presence) and str(presence).strip().lower() != "all"


def shown_presence(x: dict) -> str:
    """見せる構成の条件: 根拠の行が同じに通る構成（applies。#228）。分からなければ、確かめた構成（presence）。"""
    return str(x.get("applies") or x.get("presence") or "")


def condition_mark(x: dict) -> str:
    cond = shown_presence(x)
    return f"〔{cond}〕" if is_conditional(cond) else ""


PRESENCE_TOKEN_RE = re.compile(r"\s*(\|\||&&|!|\(|\)|[A-Za-z0-9][A-Za-z0-9._-]*)")


def applies_in(presence: str, config: str) -> bool:
    """presence の条件が、構成 config で成り立つか。`!cfg-a` は cfg-a では成り立たず、ほかの構成で成り立つ（#219）。

    名前は構成の名前（atlas_run.py の G-PRESENCE が確かめる）。読めない書き方は、否定なしで名前が出てくるかで決める。
    """
    text, at = (presence or "").strip(), 0
    tokens: list[str] = []
    while at < len(text) and (m := PRESENCE_TOKEN_RE.match(text, at)):
        tokens.append(m.group(1))
        at = m.end()

    def either() -> bool:
        value = both()
        while tokens and tokens[0] == "||":
            tokens.pop(0)
            value = both() or value
        return value

    def both() -> bool:
        value = one()
        while tokens and tokens[0] == "&&":
            tokens.pop(0)
            value = one() and value
        return value

    def one() -> bool:
        t = tokens.pop(0)
        if t == "!":
            return not one()
        if t == "(":
            value = either()
            if tokens.pop(0) != ")":
                raise ValueError(presence)
            return value
        if t in ("||", "&&", ")"):
            raise ValueError(presence)
        return t == config

    try:
        value = either()
        if not tokens and at == len(text):
            return value
    except (IndexError, ValueError):
        pass
    return bool(re.search(rf"(?<![A-Za-z0-9_.!-]){re.escape(config)}(?![A-Za-z0-9_.-])", text))


# 人の確認状態の印（#113）。確認済み・修正して確認は印を付けない。否認は載せたうえで使わないと明示する。
STATE_MARK = {
    "unreviewed": "〔未確認〕",
    "stale": "〔要再確認〕",
    "disputed": "〔否認・使わない〕",
    "not_applicable": "〔対象外〕",
}


def state_mark(state: str | None) -> str:
    return STATE_MARK.get(state or "", "")


def fact_line(f: dict) -> str:
    refs = ", ".join(f"{r['path']}:{r['start']}-{r['end']}" for r in f.get("refs", []))
    cond = condition_mark(f)
    notes = f"{cond}{atlas_unit.impact_note(f)}{atlas_unit.caution_note(f)}"
    return f"- {state_mark(f.get('review_state'))}{f['claim']}（{refs}）{notes}[[{f['id']}]]"


def chapter(make_id: Callable[[str, str, str], str], rel: str, part: str, title: str, facts: list[str]) -> list[str]:
    fm = [
        "---",
        f"id: {make_id('human', part, 'chapter:' + rel)}",
        "type: chapter",
        f"title: {json.dumps(title, ensure_ascii=False)}",
    ]
    if facts:
        fm.append("derived-from: [" + ", ".join(sorted(facts)) + "]")
    fm += [f"generated-by: {GENERATOR}", "---", "", f"# {title}", ""]
    return fm


def finish(lines: list[str]) -> str:
    return "\n".join(lines).rstrip() + "\n"


def mermaid(diagram: str) -> list[str]:
    return ["```mermaid", diagram, "```", ""]


def facts_by_kind(facts: list[dict], kinds: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for kind in kinds:
        chosen = [f for f in facts if f["kind"] == kind]
        if not chosen:
            continue
        out += [f"### {kind}", ""]
        out += [fact_line(f) for f in sorted(chosen, key=lambda f: f["id"])]
        out.append("")
    return out


def thematic(
    make_id: Callable[[str, str, str], str],
    rel: str,
    title: str,
    lead: str,
    facts: list[dict],
    kinds: tuple[str, ...],
    diagram: str = "",
) -> str:
    chosen = [f for f in facts if f["kind"] in kinds]
    lines = chapter(make_id, rel, "all", title, [f["id"] for f in chosen]) + [lead, ""]
    if diagram:
        lines += mermaid(diagram)
    if not chosen:
        lines += ["該当する事実はまだありません。", ""]
    by_part: dict[str, list[dict]] = defaultdict(list)
    for f in chosen:
        by_part[id_part(f["id"])].append(f)
    for part in sorted(by_part):
        lines += [f"## 区画 {part}", ""] + facts_by_kind(by_part[part], kinds)
    return finish(lines)


def render(
    facts: list[dict],
    items: list[dict],
    model: dict | None,
    configs: list[str],
    part_edges: Counter,
    make_id: Callable[[str, str, str], str],
    states: dict[str, str] | None = None,
    units: list[dict] | None = None,
    operations: dict[str, dict] | None = None,
    analysis: dict[str, dict] | None = None,
    agreements: dict[str, dict] | None = None,
) -> dict[str, str]:
    """台帳の事実・AI 用の項目・計画の正本から、人間用の章を決定的に作る（パス → 中身）。

    items: ``{"id", "part", "title", "summary", "type", "presence", "derived_from", "path"}`` の list。
    states: 項目 ID → 人の確認状態（review/states.json の items）。None なら確認状態を出さない。
    units: 確認の単位（review/units.jsonl）。``c4`` を持つ単位を C4 のモデルの要素に結ぶ。
    operations: 人・運用由来の事実（atlas_ops.fold の結果）。あれば運用の章を作る（#119）。
    analysis: 分析の記録（視点 → 記録）。あれば、ユースケース・コンポーネント・NLR 法の章を作る（#240）。
    agreements: NLR 法の候補についての人の合意（要素の ID → 記録）。
    """
    # 古い記録や手で足した事実にも欄をそろえる（種類が無ければ note）。
    fstates = atlas_review.fact_states(items, states) if states is not None else {}
    facts = sorted(
        (
            {"kind": "note", "claim": "", "refs": [], **f, "review_state": fstates.get(f["id"], "unreviewed")}
            if states is not None
            else {"kind": "note", "claim": "", "refs": [], **f}
            for f in facts
        ),
        key=lambda f: f["id"],
    )
    items = sorted(items, key=lambda i: (i["part"], i["id"]))
    parts = sorted({i["part"] for i in items} | {id_part(f["id"]) for f in facts})
    c4 = atlas_c4.build(model, facts, items, part_edges, units)  # 全体像と外部境界の図の正本（#118）
    planned = {p["id"]: p for p in (model or {}).get("partitions", [])}
    facts_of = {p: [f for f in facts if id_part(f["id"]) == p] for p in parts}
    items_of = {p: [i for i in items if i["part"] == p] for p in parts}
    out: dict[str, str] = {}

    # 区画の章: その区画のすべての事実と項目（事実は必ずここに 1 回載る）。
    for part in parts:
        rel = f"{PARTITIONS_DIR}/{part}.md"
        lines = chapter(make_id, rel, part, f"区画 {part}", [f["id"] for f in facts_of[part]])
        summary = planned.get(part, {}).get("summary", "")
        if summary:
            lines += [summary, ""]
        lines += ["## AI 用の項目", ""]
        if not items_of[part]:
            lines += ["この区画の項目はまだありません。", ""]
        for i in items_of[part]:
            cond = condition_mark(i)
            mark = state_mark(states.get(i["id"], "unreviewed")) if states is not None else ""
            lines.append(f"- {mark}{i['title']}（{i['type']}）{cond}[[{i['id']}]]: {i['summary']}")
        lines += ["", "## 事実", ""]
        if not facts_of[part]:
            lines += ["この区画の事実はまだありません。", ""]
        lines += facts_by_kind(facts_of[part], tuple(sorted({f["kind"] for f in facts_of[part]})))
        out[rel] = finish(lines)

    # 全体像: 区画の図と、区画間の依存の地図（コードグラフを区画で集計したもの。計画の段で作ったもの）。
    lines = chapter(make_id, OVERVIEW, "all", "全体像", [])
    lines += ["区画ごとの項目と事実の数。各区画の章に、根拠（path:行）つきの事実がある。", ""]
    container = ["flowchart TB", '  sys["対象システム"]']
    for part in atlas_c4.partitions_of(c4):
        label = f"{part}（項目 {len(items_of.get(part, []))}・事実 {len(facts_of.get(part, []))}）"
        container.append(f'  sys --- {atlas_plan.mermaid_id(part)}["{atlas_plan.mermaid_label(label)}"]')
    lines += mermaid("\n".join(container))
    if part_edges:
        diagram, meta = atlas_plan.dependency_diagram(part_edges)
        lines += ["## 区画間の依存", ""] + mermaid(diagram)
        if meta.get("edges"):
            lines += [f"図から省いた辺: {meta['edges']}（参照の数 {meta['weight']}）。", ""]
    lines += ["## 区画", "", "| 区画 | 項目 | 事実 | 章 |", "|---|---|---|---|"]
    for part in parts:
        link = f"[02-partitions/{part}.md](02-partitions/{part}.md)"
        lines.append(f"| {part} | {len(items_of[part])} | {len(facts_of[part])} | {link} |")
    out[OVERVIEW] = finish(lines)

    domain = (model or {}).get("domain", {})
    out[DOMAIN] = thematic(
        make_id,
        DOMAIN,
        "ドメイン",
        "概念の名前と関係は計画の正本（01-plan/plan/model.json の domain）から、責務と不変条件は台帳から。",
        facts,
        DOMAIN_KINDS,
        atlas_plan.domain_diagram(domain) if domain.get("concepts") else "",
    )
    out[BEHAVIOR] = thematic(make_id, BEHAVIOR, "振る舞い", "処理の流れについての事実。", facts, BEHAVIOR_KINDS)
    boundaries = atlas_c4.boundaries_of(c4)
    out[BOUNDARIES] = thematic(
        make_id,
        BOUNDARIES,
        "外部境界",
        "外部との境界（API・依存）についての事実。",
        facts,
        BOUNDARY_KINDS,
        atlas_plan.context_diagram(boundaries) if boundaries else "",
    )

    # 構成の違い: 構成ごとに効く事実の数と、構成の条件ごとの事実。
    conditional = [f for f in facts if is_conditional(shown_presence(f))]
    everywhere = sum(1 for f in facts if shown_presence(f) and not is_conditional(shown_presence(f)))
    read_in = Counter(f["presence"] for f in facts if f.get("applies") and f.get("presence"))
    lines = chapter(make_id, CONFIGURATIONS, "all", "構成の違い", [f["id"] for f in conditional])
    lines += ["構成（00-setup/configurations.lock.json）ごとに、条件つきで効く事実の数。", ""]
    lines += ["| 構成 | 条件つきの事実 |", "|---|---|"]
    lines += [f"| {c} | {sum(applies_in(shown_presence(f), c) for f in conditional)} |" for c in configs]
    if not configs:
        lines.append("| （構成が確定していません） | - |")
    lines.append("")
    by_cond: dict[str, list[dict]] = defaultdict(list)
    for f in conditional:
        by_cond[shown_presence(f)].append(f)
    for cond in sorted(by_cond):
        lines += [f"## 〔{cond}〕", ""] + [fact_line(f) for f in by_cond[cond]] + [""]
    if not conditional:
        lines += ["条件つきの事実はまだありません（すべての構成で同じ）。", ""]
    if everywhere:
        lines += [f"根拠の行がすべての構成で同じに通る事実: {everywhere} 件（区画の章に載せる）。", ""]
    if read_in:
        read = "、".join(f"{c} {n} 件" for c, n in sorted(read_in.items()))
        lines += [f"確かめるのに読んだ構成: {read}。ほかの構成で違いうるのは、マクロの値だけが変わる所。", ""]
    out[CONFIGURATIONS] = finish(lines)

    # 入口
    commits = sorted({f.get("source_commit", "") for f in facts} - {""})
    lines = chapter(make_id, ENTRY, "all", "人間用ナレッジ", [])
    lines += [
        "この束は事実の台帳（facts/ledger.jsonl）からスクリプトで作る。AI 用（ai-knowledge/）と同じ台帳から作るので、",
        "片方だけの記述は検査で見つかる。章は手で直さない（注記は notes/ に書く）。",
        "",
        f"- 断面: {', '.join(c[:12] for c in commits) or '（まだありません）'}",
        f"- AI 用の項目: {len(items)}・事実: {len(facts)}・区画: {len(parts)}",
        *state_counts(items, states),
        "",
        "## 章",
        "",
        "1. [全体像](01-overview.md)",
        "2. 区画: " + (", ".join(f"[{p}](02-partitions/{p}.md)" for p in parts) or "（まだありません）"),
        "3. [ドメイン](03-domain.md)",
        "4. [振る舞い](04-behavior.md)",
        "5. [外部境界](05-boundaries.md)",
        "6. [構成の違い](06-configurations.md)",
        *(["7. [運用](07-operations.md)（人・運用由来の根拠）"] if operations else []),
        *(
            ["8. [ユースケース](08-usecases.md)（分析: アクター・目的・流れの図）"]
            if "usecases" in (analysis or {})
            else []
        ),
        *(
            ["9. [コンポーネントと責務](09-architecture.md)（分析: Clean Architecture・DDD の視点の図）"]
            if "architecture" in (analysis or {})
            else []
        ),
        *(
            ["10. [想定しておくべき条件](10-nlr.md)（分析: NLR 法で洗い出した候補と、関係者の合意）"]
            if "nlr" in (analysis or {})
            else []
        ),
        *(
            ["", "1〜7 は台帳の事実を並べたもの、8〜10 はその事実を分析の視点で読み解いた**解釈**。"]
            if analysis
            else []
        ),
        "",
        "全体像と外部境界の図は C4 のモデル（c4/model.json・Structurizr DSL の c4/workspace.dsl）から作る。"
        + (
            f"根拠の事実が無い要素: {', '.join(c4['unsupported'])}"
            if c4["unsupported"]
            else "どの要素にも根拠の事実がある。"
        ),
        "",
        "## 読み方",
        "",
        "- 各事実の末尾の [[F-…]] は台帳の ID、[[AIK-…]] は AI 用の項目の ID。根拠は（path:開始-終了）。",
        "- 〔…〕は、根拠の行が通る構成の条件。無ければ、根拠の行はすべての構成で同じに通る"
        "（マクロの値の違いまでは見ていない。読んだ構成は「構成の違い」の章）。",
        *(
            [
                "- 〔未確認〕〔要再確認〕は人の確認がまだのもの（根拠のコードで裏を取ってから使う）。"
                "〔否認・使わない〕は人が否認したもの（載せるが使わない）。印の無いものは確認済み。"
                "状態の正本は review/status.review.jsonl、一覧は review/states.md。"
            ]
            if states is not None
            else []
        ),
    ]
    out[ENTRY] = finish(lines)
    if operations:
        out[atlas_ops.CHAPTER] = atlas_ops.render_chapter(
            operations, chapter(make_id, atlas_ops.CHAPTER, "all", "運用", [])
        )
    if analysis:
        out.update(
            atlas_analysis.render(
                analysis,
                facts,
                lambda rel, title, ids: chapter(make_id, rel, "all", title, ids),
                fact_line,
                agreements,
            )
        )
    out.update(atlas_c4.render_files(c4))  # 図の正本も同じ投影として書く（手で直さない。#118）
    return out


def state_counts(items: list[dict], states: dict[str, str] | None) -> list[str]:
    """入口に出す、項目の確認状態ごとの件数（#113）。"""
    if states is None:
        return []
    counts = Counter(states.get(i["id"], "unreviewed") for i in items)
    order = sorted(counts, key=lambda s: (atlas_review.RANK[s], s))
    return ["- 項目の確認状態: " + ("、".join(f"{atlas_review.LABEL[s]} {counts[s]}" for s in order) or "—")]


def human_problems(
    on_disk: dict[str, str], rendered: dict[str, str], facts: list[dict], items: list[dict]
) -> list[str]:
    """人間用の検査。on_disk: human-knowledge/ の .md（notes/ を除く）のパス → 中身。"""
    if not facts and not items:
        return []
    problems: list[str] = []
    if ENTRY not in on_disk:
        problems.append(f"入口がありません: {ENTRY}（G-HK-ENTRY）")
    for rel, text in sorted(rendered.items()):
        if rel not in on_disk:
            problems.append(f"章がありません: {rel}（G-HK-CHAPTER）")
        elif on_disk[rel] != text:
            problems.append(
                f"台帳からの投影と合いません（手で直したか、ツールか presence.json を替えた。"
                f"human render で作り直す）: {rel}（注記は {NOTES_DIR} に書く）"
            )
    for rel in sorted(set(on_disk) - set(rendered)):
        problems.append(f"台帳から作っていない章があります: {rel}（注記は {NOTES_DIR} に書く）")
    fact_ids = {f["id"] for f in facts}
    item_ids = {i["id"] for i in items}
    derived = {x for i in items for x in i.get("derived_from", [])}
    referenced: set[str] = set()
    for rel, text in sorted(on_disk.items()):
        for n, block in enumerate(MERMAID_RE.findall(text), 1):
            if len([x for x in block.splitlines() if x.strip()]) < 2:
                problems.append(f"図が空です: {rel} の {n} 個目（G-HK-DIAGRAM）")
        for ref in REF_RE.findall(text):
            referenced.add(ref)
            if ref.startswith("F-") and ref not in fact_ids:
                problems.append(f"台帳に無い事実を載せています: {rel} [[{ref}]]（G-AIK-COVER）")
            if ref.startswith("AIK-") and ref not in item_ids:
                problems.append(f"AI 用に無い項目を載せています: {rel} [[{ref}]]（G-AIK-COVER）")
    for ident in sorted(item_ids - referenced):
        problems.append(f"人間用に載っていない AI 用の項目: {ident}（G-AIK-COVER）")
    for ident in sorted(fact_ids - referenced):
        problems.append(f"人間用に載っていない事実: {ident}（G-AIK-COVER）")
    for ident in sorted(fact_ids - derived):
        problems.append(f"AI 用の項目が使っていない事実: {ident}（G-AIK-COVER）")
    return problems
