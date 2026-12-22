#!/usr/bin/env python3
"""atlas_plan.py — 調査計画の正本・観点サンプリング・計画レビューの図・判断条件の測定（調査ランナーが使う）。

決定的に作れる所をスクリプトにする（docs/designs/planned-exploration.md）。

- 計画の正本（#41）: ``01-plan/plan/model.json``（機械が読む）。``work-plan.md``・``roadmap.md``・
  ``plan/overview.md`` はここから生成し、手で書かない。正本と生成物の食い違いはゲートが見つける。
- 観点サンプリング（#21）: 区画（層）ごとに、中心性（区画の中の PageRank）・入口と設定（Playbook の出力）・
  変化（直近のコミットでの変更回数）・無作為（固定の種）・参照の少ない所、から決定的に選ぶ。
  多くの区画から使われる基盤のファイルは別の枠（shared）にする。
- 図（#22）: 区画の依存の地図はコードグラフの辺を区画で集計して Mermaid にする。上限を超えたら重い辺から残し、
  省いた数を書く。並び順を固定し、ラベルをエスケープする。LLM は概念の名前と説明だけを付ける（model.json）。
- 判断条件（#20）: 仮の全体像（model.json の区画間の辺）とコードグラフの区画間の辺の食い違い（Reflexion Models）、
  層ごとの不合格率、予算の比、伸びの停止、直近の単位の失敗率（全体の停止）をスクリプトで測り、しきい値を超えたかも決める。

Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

import atlas_unit

PLAN_MODEL = "01-plan/plan/model.json"
WORK_PLAN = "01-plan/work-plan.md"
ROADMAP = "01-plan/roadmap.md"
OVERVIEW = "01-plan/plan/overview.md"
SAMPLES = "01-plan/plan/samples.tsv"
ENTRIES = "01-plan/plan/entries.tsv"  # Playbook ごとの入口の一覧（#186。記録で、ゲートはかけない）
TERMS = "01-plan/plan/term-candidates.json"  # 用語の候補（#28。参考の出力で、ゲートはかけない）
CHECKPOINTS = "01-plan/plan/checkpoints.jsonl"
UNITS_DIR = "01-plan/units"
GENERATED = (WORK_PLAN, ROADMAP, OVERVIEW)
MAX_DIAGRAM_NODES = 30
MAX_DIAGRAM_EDGES = 60

VIEWPOINTS = ["構造", "ドメイン", "振る舞い", "外部境界", "構成", "変化", "リスク"]

# 既定（planned-exploration.md の「マイルストーン（既定）」「判断条件」と、2026-12-19 に推奨どおり決めた値）。
DEFAULT_MODEL: dict = {
    "version": 1,
    "milestones": [
        {"id": "M0", "name": "計画の承認", "exit": "人が計画レビューで承認した"},
        {"id": "M1", "name": "俯瞰の骨格", "exit": "すべての区画に要約がある。依存の地図ができた。食い違いが基準以下"},
        {"id": "M2", "name": "重点の単位", "exit": "優先度の高い単位の検証合格率が基準以上"},
        {"id": "M3", "name": "網羅", "exit": "分母の消化率が基準以上（SB-11）。残りは保留か判断待ち"},
        {"id": "M4", "name": "まとめ", "exit": "俯瞰を個別の成果からまとめ直し、食い違いが基準以下"},
    ],
    "conditions": {
        "mismatch_rate": 0.20,  # 仮の全体像とコードの区画間の辺の食い違い・欠落の率
        "fail_rate": 0.30,  # 層ごとの検証の不合格率
        "budget_ratio": 1.2,  # 予算の消化 / 進み具合
        "stall_checkpoints": 3,  # 新しい単位・辺が増えない測定が続いた回数（M0・M1 だけに使う）
        "breaker_window": 10,  # 直近の単位の数
        "breaker_rate": 0.5,  # 直近の単位の失敗・保留の率がこれを超えたら走行全体を止める
    },
    "budget": {"total_usd": 0, "sampling_share": 0.075, "overview_share": 0.40, "detail_share": 0.60},
    "partitions": [],  # {"id", "paths": [前方一致], "order", "summary"(, "parent_partition")}
    "superseded_partitions": [],  # 分けた区画: {"id", "paths", "superseded_by": [新しい区画]}（#23）
    "model": {"edges": []},  # 仮の全体像: [[区画, 区画], ...]
    "domain": {"concepts": [], "relations": []},  # LLM・人が付ける名前と説明（図の形は変えない）
    "boundaries": [],  # 外部境界（通信・IDL・設定）: {"id", "kind", "evidence"}
    "priorities": {},  # {"<観点>": {"<区画>": 0〜3}}
    "units": [],  # 01-plan/units/*.json の単位の名前（計画の正本の一部）
}


class PlanError(Exception):
    """計画の不備。"""


def canonical(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def load_model(repo: Path) -> dict:
    path = repo / PLAN_MODEL
    if not path.is_file():
        raise PlanError(f"計画の正本がありません: {PLAN_MODEL}（plan init で作る）")
    try:
        model = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise PlanError(f"{PLAN_MODEL} が JSON として読めません: {e}") from e
    merged = copy.deepcopy(DEFAULT_MODEL)
    for key, value in model.items():
        merged[key] = value
    return merged


def write_model(repo: Path, model: dict) -> None:
    path = repo / PLAN_MODEL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(model, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


# ---- 区画 ---------------------------------------------------------------------------------


def partitions_from_files(files: list[str], depth: int = 1) -> list[dict]:
    """区画の既定: 上位 depth 階層のディレクトリ（決定的。#23 の安定した区画の考え方）。"""
    tops = sorted({"/".join(f.split("/")[:depth]) if f.count("/") >= depth else "(root)" for f in files})
    slugs = {top: re.sub(r"[^a-z0-9-]+", "-", top.lower()).strip("-") or "root" for top in tops}
    taken = Counter(slugs.values())
    out = []
    for i, top in enumerate(tops):
        pid = slugs[top]
        if (
            taken[pid] > 1
        ):  # foo_bar/ と foo-bar/、Net/ と net/ が同じ名前にならないように（#23）。決定的な短いハッシュを足す
            pid = f"{pid}-{hashlib.sha256(top.encode('utf-8')).hexdigest()[:6]}"
        out.append({"id": pid, "paths": [] if top == "(root)" else [top + "/"], "order": i + 1, "summary": ""})
    return out


def _slug(prefix: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", prefix.rstrip("/").lower()).strip("-") or "root"


def _subdirs(prefix: str, files: list[str]) -> list[str]:
    return sorted({prefix + f[len(prefix) :].split("/", 1)[0] + "/" for f in files if "/" in f[len(prefix) :]})


def _split_by_size(prefix: str, lines: dict[str, int], max_lines: int, min_depth: int) -> list[str]:
    """prefix の下を、行数が max_lines を超えるディレクトリだけ子に分ける（決定的）。返すのは区画の前方一致の列。"""
    files = [f for f in lines if f.startswith(prefix)]
    depth = prefix.count("/")
    subs = _subdirs(prefix, files)
    if not subs or (depth >= min_depth and sum(lines[f] for f in files) <= max_lines):
        return [prefix]
    out: list[str] = []
    for sub in subs:
        out += _split_by_size(sub, lines, max_lines, min_depth)
    if any("/" not in f[len(prefix) :] for f in files):
        out.append(prefix)  # 直下のファイル（子の区画より短い前方一致なので、子に入らない分だけが入る）
    return out


def _ids_for(prefixes: list[str], taken: set[str]) -> dict[str, str]:
    """前方一致から区画の ID を作る。ディレクトリの組で決まり、行数や順番では変わらない（#23）。"""
    slugs = {pre: _slug(pre) for pre in prefixes}
    counts = Counter(slugs.values())
    out = {}
    for pre in sorted(prefixes):
        pid = slugs[pre]
        if counts[pid] > 1 or pid in taken:
            pid = f"{pid}-{hashlib.sha256(pre.encode('utf-8')).hexdigest()[:6]}"
        out[pre] = pid
    return out


def partitions_by_size(
    lines: dict[str, int],
    max_lines: int,
    previous: list[dict] | None = None,
    slack: float = 0.2,
    depth: int = 1,
) -> tuple[list[dict], list[dict]]:
    """行数で区画を切る（#23）。返すのは（区画, この呼び出しで分けた区画）。

    - 初めて切るときは、上位 depth 階層から、max_lines を超えるディレクトリだけを子に分ける。
    - previous（前の区画）があれば、それを残す。分けるのは区画の行数が max_lines × (1 + slack) を超えたときだけ
      （少し増えた・減っただけでは ID を変えない）。分けた区画は superseded_by に新しい区画を、新しい区画は
      parent_partition に元の区画を持つ。どの区画にも入らない新しいファイルは、初めて切るときと同じ規則で区画にする。
    - 小さくなった区画を自動ではまとめない（分母を縮めるのは人の判断。ADR）。
    """
    if max_lines <= 0:
        raise PlanError("max_lines は 1 以上にしてください")
    previous = [dict(p) for p in (previous or [])]
    kept: list[dict] = []
    superseded: list[dict] = []
    taken = {p["id"] for p in previous}
    assigned: dict[str, list[str]] = {p["id"]: [] for p in previous}
    loose: dict[str, int] = {}
    for f in sorted(lines):
        pid = partition_of(f, previous) if previous else "unassigned"
        if pid == "unassigned":
            loose[f] = lines[f]
        else:
            assigned[pid].append(f)
    order = max((p.get("order", 0) for p in previous), default=0)
    for p in sorted(previous, key=lambda x: (x.get("order", 0), x["id"])):
        own = {f: lines[f] for f in assigned[p["id"]]}
        prefixes = p.get("paths") or [""]
        if len(prefixes) != 1 or sum(own.values()) <= max_lines * (1 + slack):
            kept.append(p)  # 前方一致が複数の区画（人が組んだもの）は自動では分けない
            continue
        pieces = _split_by_size(prefixes[0], own, max_lines, prefixes[0].count("/") + 1)
        if pieces == [prefixes[0]]:
            kept.append(p)  # 子のディレクトリが無いので分けられない
            continue
        ids = _ids_for(pieces, taken - {p["id"]})
        taken |= set(ids.values())
        children = []
        for pre in pieces:
            pid = ids[pre]
            if pid == p["id"]:
                pid = f"{pid}-{hashlib.sha256(pre.encode('utf-8')).hexdigest()[:6]}"
            children.append(
                {
                    "id": pid,
                    "paths": [pre] if pre else [],
                    "order": p.get("order", 0),
                    "summary": "",
                    "parent_partition": p["id"],
                }
            )
        kept += children
        superseded.append({"id": p["id"], "paths": p.get("paths", []), "superseded_by": [c["id"] for c in children]})
    if loose:
        pieces = _split_by_size("", loose, max_lines, depth)
        ids = _ids_for(pieces, taken)
        for pre in sorted(pieces):
            order += 1
            kept.append({"id": ids[pre], "paths": [pre] if pre else [], "order": order, "summary": ""})
    return sorted(kept, key=lambda x: (x.get("order", 0), x["id"])), superseded


def partition_of(path: str, partitions: list[dict]) -> str:
    best, best_len = "", -1
    for p in partitions:
        prefixes = p.get("paths") or [""]
        for prefix in prefixes:
            if path.startswith(prefix) and len(prefix) > best_len:
                best, best_len = p["id"], len(prefix)
    return best or "unassigned"


def partition_edges(file_edges: Counter, partitions: list[dict]) -> Counter:
    """ファイル間の依存を区画間に集計する（同じ区画の中の辺は数えない）。"""
    out: Counter = Counter()
    for (a, b), w in file_edges.items():
        pa, pb = partition_of(a, partitions), partition_of(b, partitions)
        if pa != pb:
            out[(pa, pb)] += w
    return out


# ---- 観点サンプリング（#21） -----------------------------------------------------------------------


def pagerank(
    nodes: list[str], edges: list[tuple[str, str]], damping: float = 0.85, iterations: int = 50
) -> dict[str, float]:
    """素朴な PageRank（決定的。反復回数を固定）。参照される側ほど高い。"""
    if not nodes:
        return {}
    idx = {n: i for i, n in enumerate(nodes)}
    out_links: dict[int, list[int]] = defaultdict(list)
    for a, b in edges:
        if a in idx and b in idx:
            out_links[idx[a]].append(idx[b])
    n = len(nodes)
    rank = [1.0 / n] * n
    for _ in range(iterations):
        new = [(1.0 - damping) / n] * n
        dangling = sum(rank[i] for i in range(n) if not out_links.get(i))
        for i in range(n):
            for j in out_links.get(i, []):
                new[j] += damping * rank[i] / len(out_links[i])
        for j in range(n):
            new[j] += damping * dangling / n
        rank = new
    return {nodes[i]: round(rank[i], 12) for i in range(n)}


def sample(
    files: list[str],
    file_edges: Counter,
    partitions: list[dict],
    per_method: int,
    seed: int,
    entries: list[str] | None = None,
    churn: dict[str, int] | None = None,
) -> list[dict]:
    """層（区画）ごとに、選び方ごとの上位を選ぶ。同じ入力と種からは同じ結果。"""
    files = sorted(set(files))
    by_part: dict[str, list[str]] = defaultdict(list)
    for f in files:
        by_part[partition_of(f, partitions)].append(f)
    # 多くの区画から参照される基盤のファイルは shared の枠にする（素の PageRank が基盤に偏るのを避ける）
    referrers: dict[str, set[str]] = defaultdict(set)
    for (a, b), _ in file_edges.items():
        referrers[b].add(partition_of(a, partitions))
    n_parts = max(1, len(by_part))
    shared = {f for f, ps in referrers.items() if len(ps - {partition_of(f, partitions)}) >= max(3, n_parts // 2)}
    strata: dict[str, list[str]] = {p: [f for f in fs if f not in shared] for p, fs in by_part.items()}
    if shared:
        strata["shared"] = sorted(shared)
    entries_set = set(entries or [])
    degree: Counter = Counter()
    for (a, b), w in file_edges.items():
        degree[a] += w
        degree[b] += w
    rows: list[dict] = []
    for stratum in sorted(strata):
        members = strata[stratum]
        if not members:
            continue
        member_set = set(members)
        inner = [(a, b) for (a, b) in file_edges if a in member_set and b in member_set]
        pr = pagerank(members, inner)
        picked: set[str] = set()
        ranked_by_method: list[tuple[str, list[tuple[str, float]]]] = [
            ("centrality", sorted(pr.items(), key=lambda x: (-x[1], x[0]))),
            ("entry", sorted(((f, 1.0) for f in members if f in entries_set), key=lambda x: x[0])),
        ]
        if churn:
            changed = ((f, float(churn[f])) for f in members if churn.get(f))
            ranked_by_method.append(("change", sorted(changed, key=lambda x: (-x[1], x[0]))))
        ranked_by_method.append(
            ("sparse", sorted(((f, float(degree.get(f, 0))) for f in members), key=lambda x: (x[1], x[0])))
        )
        for method, ranked in ranked_by_method:
            rows += take(stratum, method, ranked, picked, per_method)
        rng = random.Random(f"{seed}:{stratum}")
        rest = [f for f in members if f not in picked]
        rows += take(
            stratum, "random", [(f, 0.0) for f in rng.sample(rest, min(len(rest), per_method))], picked, per_method
        )
    return rows


def take(stratum: str, method: str, ranked: list[tuple[str, float]], picked: set[str], limit: int) -> list[dict]:
    """ranked の上から、まだ選んでいないものを limit 個選ぶ（選んだものは picked に足す）。"""
    out: list[dict] = []
    for f, score in ranked:
        if len(out) >= limit:
            break
        if f in picked:
            continue
        picked.add(f)
        out.append({"stratum": stratum, "method": method, "file": f, "score": score})
    return out


def samples_tsv(rows: list[dict]) -> str:
    lines = ["stratum\tmethod\tfile\tscore"]
    lines += [f"{r['stratum']}\t{r['method']}\t{r['file']}\t{r['score']:.6g}" for r in rows]
    return "\n".join(lines) + "\n"


# ---- 図（#22） -------------------------------------------------------------------------------------


def mermaid_id(text: str) -> str:
    return "n_" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def mermaid_label(text: str) -> str:
    """Mermaid のラベルに入れられる形にする（引用符・山括弧・角括弧・縦線を文字参照に）。"""
    table = {'"': "#quot;", "<": "#lt;", ">": "#gt;", "[": "#91;", "]": "#93;", "|": "#124;", "\n": " "}
    return "".join(table.get(c, c) for c in text)


def dependency_diagram(
    edges: Counter, max_nodes: int = MAX_DIAGRAM_NODES, max_edges: int = MAX_DIAGRAM_EDGES
) -> tuple[str, dict]:
    """区画の依存の地図。重い辺から残し、上限を超えた分は数だけ書く。"""
    ranked = sorted(edges.items(), key=lambda kv: (-kv[1], kv[0]))
    kept: list[tuple[tuple[str, str], int]] = []
    nodes: set[str] = set()
    for (a, b), w in ranked:
        if len(kept) >= max_edges:
            break
        new_nodes = {a, b} - nodes
        if len(nodes) + len(new_nodes) > max_nodes:
            continue
        kept.append(((a, b), w))
        nodes |= {a, b}
    lines = ["flowchart LR"]
    for n in sorted(nodes):
        lines.append(f'  {mermaid_id(n)}["{mermaid_label(n)}"]')
    for (a, b), w in sorted(kept, key=lambda kv: kv[0]):
        lines.append(f"  {mermaid_id(a)} -->|{w}| {mermaid_id(b)}")
    omitted = {"edges": len(edges) - len(kept), "weight": sum(edges.values()) - sum(w for _, w in kept)}
    return "\n".join(lines), omitted


def container_diagram(partitions: list[dict], files_by_part: Counter) -> str:
    lines = ["flowchart TB", '  sys["対象システム（仮説）"]']
    for p in sorted(partitions, key=lambda x: (x.get("order", 0), x["id"])):
        label = f"{p['id']}（{files_by_part.get(p['id'], 0)} ファイル）"
        lines.append(f'  sys --- {mermaid_id(p["id"])}["{mermaid_label(label)}"]')
    return "\n".join(lines)


def context_diagram(boundaries: list[dict]) -> str:
    lines = ["flowchart LR", '  sys["対象システム（仮説）"]']
    if not boundaries:
        lines.append('  none["外部境界は未確定（通信・IDL・設定を集めて足す）"]')
    for b in sorted(boundaries, key=lambda x: x["id"]):
        lines.append(f'  sys --- {mermaid_id(b["id"])}["{mermaid_label(b["id"] + "（" + b.get("kind", "") + "）")}"]')
    return "\n".join(lines)


def class_label(text: str) -> str:
    """classDiagram のラベル（#22）。flowchart の文字参照（#quot; など）は展開されないので、全角に置き換える。"""
    table = {
        '"': "”",
        "<": "＜",
        ">": "＞",
        "[": "［",
        "]": "］",
        "|": "｜",
        ":": "：",
        "{": "｛",
        "}": "｝",
        "\n": " ",
    }
    return "".join(table.get(c, c) for c in text).strip()


def domain_diagram(domain: dict) -> str:
    lines = ["classDiagram", "  direction LR"]
    concepts = sorted(domain.get("concepts", []), key=lambda c: c["name"])
    if not concepts:
        lines.append(f'  class {mermaid_id("未確定")}["未確定"]')
    for c in concepts:
        lines.append(f'  class {mermaid_id(c["name"])}["{class_label(c["name"])}"]')
    for r in sorted(domain.get("relations", []), key=lambda r: (r["from"], r["to"], r.get("label", ""))):
        label = class_label(r.get("label", ""))
        edge = f"  {mermaid_id(r['from'])} --> {mermaid_id(r['to'])}"
        lines.append(f"{edge} : {label}" if label else edge)  # 空のラベルで「 : 」だけを残すと構文が壊れる
    return "\n".join(lines)


def milestone_diagram(model: dict) -> str:
    lines = ["flowchart LR"]
    ms = model["milestones"]
    for m in ms:
        lines.append(f'  {m["id"]}["{mermaid_label(m["id"] + " " + m["name"])}"]')
    for a, b in zip(ms, ms[1:], strict=False):
        lines.append(f"  {a['id']} --> {b['id']}")
    c = model["conditions"]
    cond = f"判断条件: 食い違い {c['mismatch_rate']:.0%} / 不合格率 {c['fail_rate']:.0%} / 予算の比 {c['budget_ratio']}"
    lines.append(f'  cond{{"{mermaid_label(cond)}"}}')
    if ms:
        lines.append(f"  cond -. 超えたら計画を直す .-> {ms[1]['id'] if len(ms) > 1 else ms[0]['id']}")
    return "\n".join(lines)


def priority_table(model: dict) -> str:
    parts = [p["id"] for p in sorted(model["partitions"], key=lambda x: (x.get("order", 0), x["id"]))]
    head = "| 観点 | " + " | ".join(parts) + " |"
    sep = "|---|" + "---|" * len(parts)
    rows = [head, sep]
    for v in VIEWPOINTS:
        prio = model.get("priorities", {}).get(v, {})
        rows.append(f"| {v} | " + " | ".join("●" * int(prio.get(p, 1)) or "・" for p in parts) + " |")
    return "\n".join(rows)


# ---- 生成する文書（#41） ----------------------------------------------------------------------------


def render_work_plan(model: dict) -> str:
    c, b = model["conditions"], model["budget"]
    lines = [
        "# 分析作業計画（調査ワークフロー）",
        "",
        f"`{PLAN_MODEL}` から `atlas_run.py plan render` が作る。手で直さない（直すのは model.json）。",
        "",
        "## マイルストーン",
        "",
        "| ID | 名前 | 終わる条件 |",
        "|----|------|-----------|",
    ]
    lines += [
        f"| {m['id']} | {atlas_unit.table_cell(m['name'])} | {atlas_unit.table_cell(m['exit'])} |"
        for m in model["milestones"]
    ]
    lines += [
        "",
        "## 判断条件（スクリプトで測る。plan measure）",
        "",
        "| 測ること | しきい値 |",
        "|---------|---------|",
        f"| 仮の全体像とコードの食い違い・欠落の率 | {c['mismatch_rate']:.0%} |",
        f"| 層ごとの検証の不合格率 | {c['fail_rate']:.0%} |",
        f"| 予算の消化 / 進み具合 | {c['budget_ratio']} |",
        f"| 伸びの停止（M0・M1 だけ） | {c['stall_checkpoints']} 回続けて増えない |",
        f"| 直近 {c['breaker_window']} 単位の失敗・保留の率（走行全体を止める） | {c['breaker_rate']:.0%} |",
        "",
        "## 予算配分",
        "",
        f"- 全体: {b['total_usd'] or '未設定'}（USD の見積もり）",
        f"- サンプリング: {b['sampling_share']:.1%}・俯瞰: {b['overview_share']:.0%}・個別: {b['detail_share']:.0%}",
        "",
        "## 単位",
        "",
        f"計画した単位は {len(model['units'])} 件（`{UNITS_DIR}/*.json`）。",
        "",
    ]
    lines += [f"- {u}" for u in sorted(model["units"])]
    return "\n".join(lines).rstrip() + "\n"


def render_roadmap(model: dict) -> str:
    lines = [
        "# ロードマップ（区画の順番）",
        "",
        f"`{PLAN_MODEL}` から生成する。",
        "",
        "| 順 | 区画 | パス | 要約（仮説） |",
        "|---|---|---|---|",
    ]
    for p in sorted(model["partitions"], key=lambda x: (x.get("order", 0), x["id"])):
        paths = "<br>".join(atlas_unit.table_cell(x) for x in p.get("paths") or ["（その他）"])
        lines.append(f"| {p.get('order', '')} | {p['id']} | {paths} | {atlas_unit.table_cell(p.get('summary', ''))} |")
    return "\n".join(lines) + "\n"


def render_overview(model: dict, part_edges: Counter, files_by_part: Counter, samples: list[dict]) -> str:
    dep, omitted = dependency_diagram(part_edges)
    lines = [
        "# 計画レビューの資料（仮説・未確認）",
        "",
        "図はコードグラフと計画の正本から決定的に作る。名前と説明は人と LLM が付けるが、図の形は入力で決まる。",
        "",
        "## 1. システムの全体（C4 のコンテキスト）",
        "",
        "```mermaid",
        context_diagram(model.get("boundaries", [])),
        "```",
        "",
        "## 2. 中の大きな部品（区画）",
        "",
        "```mermaid",
        container_diagram(model["partitions"], files_by_part),
        "```",
        "",
        "## 3. ドメインモデルの概観",
        "",
        "```mermaid",
        domain_diagram(model.get("domain", {})),
        "```",
        "",
        "## 4. 区画の依存の地図（コードグラフの辺を区画で集計）",
        "",
        "```mermaid",
        dep,
        "```",
        "",
    ]
    if omitted["edges"]:
        lines += [f"上限のため、辺 {omitted['edges']} 本（重み {omitted['weight']}）を省いた。", ""]
    lines += ["## 5. 観点 × 区画の計画表", "", priority_table(model), "", "## 6. マイルストーンと判断条件", ""]
    lines += ["```mermaid", milestone_diagram(model), "```", "", "## サンプルとして読むファイル", ""]
    counts = Counter((r["stratum"], r["method"]) for r in samples)
    lines += ["| 層 | 選び方 | 件数 |", "|---|---|---|"]
    lines += [f"| {s} | {m} | {n} |" for (s, m), n in sorted(counts.items())]
    lines += ["", f"一覧は `{SAMPLES}`。", ""]
    return "\n".join(lines).rstrip() + "\n"


def render_all(model: dict, part_edges: Counter, files_by_part: Counter, samples: list[dict]) -> dict[str, str]:
    return {
        WORK_PLAN: render_work_plan(model),
        ROADMAP: render_roadmap(model),
        OVERVIEW: render_overview(model, part_edges, files_by_part, samples),
    }


def read_samples(repo: Path) -> list[dict]:
    path = repo / SAMPLES
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").split("\n")[1:]:
        if line.strip():
            s, m, f, score = line.split("\t")
            rows.append({"stratum": s, "method": m, "file": f, "score": float(score)})
    return rows


def plan_problems(repo: Path, rendered: dict[str, str] | None) -> list[str]:
    """計画の正本が 1 つであること: 生成物が正本と合い、単位の一覧が 01-plan/units と合うか。"""
    if not (repo / PLAN_MODEL).is_file():
        return []
    try:
        model = load_model(repo)
    except PlanError as e:
        return [str(e)]
    problems = []
    dup = sorted(pid for pid, c in Counter(p["id"] for p in model.get("partitions", [])).items() if c > 1)
    if dup:  # 区画の名前は項目の ID と区画の作業木の名前になる（#23）
        problems.append(f"区画の名前が重複しています: {dup}")
    on_disk = sorted(
        json.loads(p.read_text(encoding="utf-8")).get("unit", p.stem) for p in (repo / UNITS_DIR).glob("*.json")
    )
    if sorted(model["units"]) != on_disk:
        missing = sorted(set(model["units"]) - set(on_disk))
        extra = sorted(set(on_disk) - set(model["units"]))
        problems.append(f"計画の単位と {UNITS_DIR} が合いません（定義が無い: {missing[:5]} / 計画に無い: {extra[:5]}）")
    for rel, text in (rendered or {}).items():
        path = repo / rel
        if not path.is_file():
            problems.append(f"生成していません: {rel}（plan render）")
        elif path.read_text(encoding="utf-8") != text:
            problems.append(f"正本と合いません（手で直した？）: {rel}（plan render で作り直す）")
    return problems


# ---- 用語の候補（#28） -------------------------------------------------------------------------------

# どのコードにも出る言語・枠組みの語。用語の候補から外す（名寄せや説明は LLM・人の仕事で、ここでは数えるだけ）。
TERM_STOPWORDS = frozenset(
    """
    the and for with from into get set has have new old add del delete remove update create make init impl
    internal detail details util utils utility helper helpers manager base common core main test tests mock
    std ptr unique shared weak const static void int long char bool float double string str size len count
    num idx index iter iterator begin end next prev first last list map vec vector array dict hash key value
    val data info type types kind obj object item items elem element node nodes context ctx config cfg opt
    options param params arg args result results error errors err status state handle handler callback
    component service module props prop dto payload observable interface abstract default factory builder
    wrapper adapter proxy util tmp temp buf buffer src dst lhs rhs this self other none null true false
    """.split()
)
_SPLIT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def split_identifier(name: str) -> list[str]:
    """識別子を語に分ける（CamelCase・snake_case・kebab-case・数字）。小文字で返す。"""
    words: list[str] = []
    for part in re.split(r"[^A-Za-z0-9]+", name):
        words += [w.lower() for w in _SPLIT_RE.findall(part)]
    return words


def _term_words(name: str) -> list[str]:
    return [w for w in split_identifier(name) if len(w) >= 3 and not w.isdigit() and w not in TERM_STOPWORDS]


def term_candidates(nodes: dict[str, dict], edges: list[dict], top: int = 100) -> list[dict]:
    """コードグラフの記号とディレクトリの名前から、用語の候補を決定的に出す（#28）。

    - 語は、型・関数などの記号の名前と、ディレクトリの名前を分けたもの（ローカル変数などは graphify が持たない）。
    - 数えるのは、その語を名前に持つ記号が、別のファイルからどれだけ参照されるか（ファイルをまたぐ参照の数）。
    - 多くのファイルに現れる語は弱める（IDF）。全ファイルの半分を超えて現れる語は汎用の語として外す。
    - 1 つのファイルにしか無く、ほかから参照もされない語は外す。
    候補の名寄せ・日本語名・説明は LLM と人が付ける（ここでは候補と根拠だけ）。
    """
    code = {i: n for i, n in nodes.items() if n.get("file_type", "code") == "code" and n.get("source_file")}
    files = sorted({n["source_file"] for n in code.values()})
    if not files:
        return []
    cross_in: Counter = Counter()
    for e in edges:
        a, b = code.get(e["source"]), code.get(e["target"])
        if a and b and a["source_file"] != b["source_file"]:
            cross_in[e["target"]] += 1
    word_files: dict[str, set[str]] = defaultdict(set)
    word_refs: Counter = Counter()
    word_examples: dict[str, set[str]] = defaultdict(set)
    word_where: dict[str, set[str]] = defaultdict(set)
    for nid, n in code.items():
        label = str(n.get("label", "")).strip().lstrip(".").removesuffix("()")
        if not label or label == Path(n["source_file"]).name:
            continue
        for w in set(_term_words(label)):
            word_files[w].add(n["source_file"])
            word_refs[w] += cross_in[nid]
            word_examples[w].add(label)
            loc = str(n.get("source_location", "")).lstrip("L")
            word_where[w].add(f"{n['source_file']}:{loc}" if loc.isdigit() else n["source_file"])
    for f in files:
        for d in f.split("/")[:-1]:
            for w in set(_term_words(d)):
                word_files[w].add(f)
                word_examples[w].add(d + "/")
    n_files = len(files)
    out = []
    for w, fs in word_files.items():
        df = len(fs)
        if df > n_files / 2 and n_files >= 4:
            continue  # 汎用の語
        if df < 2 and word_refs[w] == 0:
            continue  # 1 か所だけで、ほかから使われない
        idf = math.log((n_files + 1) / (df + 1)) + 1
        out.append(
            {
                "term": w,
                "score": round((word_refs[w] + df) * idf, 4),
                "files": df,
                "cross_references": word_refs[w],
                "examples": sorted(word_examples[w])[:5],
                "evidence": sorted(word_where[w])[:5],
            }
        )
    return sorted(out, key=lambda x: (-x["score"], x["term"]))[:top]


# ---- 判断条件（#20） -------------------------------------------------------------------------------


def reflexion(model_edges: list[list[str]], code_edges: Counter) -> dict:
    """仮の全体像（区画間の辺）とコードの区画間の辺を比べる（Reflexion Models）。"""
    hypo = {tuple(e) for e in model_edges}
    code = set(code_edges)
    union = hypo | code
    divergences = sorted(code - hypo)  # コードにあるのに全体像に無い
    absences = sorted(hypo - code)  # 全体像にあるのにコードに無い
    rate = (len(divergences) + len(absences)) / len(union) if union else 0.0
    return {
        "convergences": len(hypo & code),
        "divergences": [list(x) for x in divergences],
        "absences": [list(x) for x in absences],
        "mismatch_rate": round(rate, 6),
    }


def measure(
    model: dict,
    code_edges: Counter,
    records: list[dict],
    unit_parts: dict[str, str],
    previous: list[dict],
    milestone: str,
    history: list[dict] | None = None,
) -> dict:
    """しきい値を超えたかを決める。同じ記録からは同じ判定（時刻は呼び出し側が足す）。

    records はこの走行の記録（不合格率・全体の停止）、history はこれまでの走行すべての記録（時刻の順）で、
    進み具合と消化に使う（#20。再開や差分の走行で、前の走行で終えた単位を数え落とさない）。
    """
    history = records if history is None else history
    c = model["conditions"]
    refl = reflexion(model["model"].get("edges", []), code_edges)
    triggers: list[str] = []
    if refl["mismatch_rate"] > c["mismatch_rate"]:
        triggers.append("mismatch")
    # 層ごとの不合格率: 単位の生成と検証の結果のうち、不合格（invalid・rejected・held）の割合
    tried: Counter = Counter()
    failed: Counter = Counter()
    for r in records:
        part = unit_parts.get(r.get("unit", ""), "")
        if not part or r.get("status") in ("paused", "failed"):
            continue
        tried[part] += 1
        if r["status"] in ("invalid", "rejected", "held"):
            failed[part] += 1
    fail_rates = {p: round(failed[p] / tried[p], 6) for p in sorted(tried)}
    # 参考: 単位で数えた「この走行の最後が不合格のまま」の割合（やり直しで回復した単位は数えない。#20）
    last: dict[str, str] = {}
    for r in records:
        if unit_parts.get(r.get("unit", "")) and r.get("status") not in ("paused", "failed"):
            last[r["unit"]] = r["status"]
    units_by_part: Counter = Counter(unit_parts[u] for u in last)
    stuck: Counter = Counter(unit_parts[u] for u, s in last.items() if s in ("invalid", "rejected", "held"))
    stuck_rates = {p: round(stuck[p] / units_by_part[p], 6) for p in sorted(units_by_part)}
    over = sorted(p for p, rate in fail_rates.items() if rate > c["fail_rate"])
    if over:
        triggers.append("fail_rate")
    # 予算の比: 消化（見積もり費用 / 予算）と進み具合（終えた単位 / 計画した単位）
    planned = set(model["units"])
    # 終えたかは単位の最後の状態で決める（一度できても、その後に差し戻された・不合格になった単位は数えない。#155）
    gen: dict[str, str] = {}
    rejected: set[str] = set()
    for r in history:
        unit = r.get("unit", "")
        if r.get("phase", "generate") == "verify":
            if r.get("status") in ("verified", "rejected"):
                (rejected.add if r["status"] == "rejected" else rejected.discard)(unit)
        elif r.get("status") not in ("paused", "failed"):  # 呼べなかっただけの記録では、前の成果は消えない
            gen[unit] = str(r.get("status"))
            rejected.discard(unit)
    finished = {u for u, s in gen.items() if u in planned and u not in rejected and s in ("done", "held")}
    progress = len(finished) / len(planned) if planned else 0.0
    cost = sum(float(r.get("cost_usd") or 0) for r in history)
    total = float(model["budget"].get("total_usd") or 0)
    spent = cost / total if total else 0.0
    ratio = round(spent / progress, 6) if progress else (float("inf") if spent else 0.0)
    if total and ratio > c["budget_ratio"]:
        triggers.append("budget")
    # 伸びの停止（M0・M1 だけ）: 前回から新しい単位も新しい辺も増えない測定が続いた
    growth = {"units": len(finished), "edges": len(code_edges)}
    stalled = 0
    if milestone in ("M0", "M1"):
        last = [p.get("growth") for p in previous][-int(c["stall_checkpoints"]) :]
        if len(last) == int(c["stall_checkpoints"]) and all(g == growth for g in last):
            stalled = len(last)
            triggers.append("stall")
    # 全体の停止: 直近の生成と検証の結果のうち、失敗・保留・検証役の不合格の率（#20。根拠が全面的にずれたときも止める）
    tail = [r for r in records if r.get("status") not in ("paused",)]
    window = tail[-int(c["breaker_window"]) :]
    bad = sum(1 for r in window if r["status"] in ("invalid", "held", "failed", "rejected"))
    breaker = round(bad / len(window), 6) if window else 0.0
    stop = len(window) >= int(c["breaker_window"]) and breaker > c["breaker_rate"]
    if stop:
        triggers.append("breaker")
    return {
        "milestone": milestone,
        "reflexion": refl,
        "fail_rates": fail_rates,
        "fail_rate_over": over,
        "stuck_rates": stuck_rates,
        "progress": round(progress, 6),
        "spent": round(spent, 6),
        "budget_ratio": ratio if ratio != float("inf") else "inf",
        "growth": growth,
        "stalled": stalled,
        "breaker_rate": breaker,
        "stop": stop,
        "triggers": triggers,
    }
