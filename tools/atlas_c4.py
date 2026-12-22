"""atlas_c4.py — 計画の正本と事実の台帳から、C4 のモデル（システムコンテキスト・コンテナ）を決定的に書き出す（#118）。

C4 のモデルを人間用の図の正本にする。描画の道具は必須にしない（Structurizr DSL のテキストと JSON を書くだけ）。

- システム: 解析対象の全体（1 つ）
- コンテナ: 計画の区画（01-plan/plan/model.json の partitions）と、台帳の事実か AI 用の項目がある区画
- 外部のシステム: 計画の外部境界（boundaries）
- 関係: 区画間の依存（コードグラフを区画で集計したもの）と、システムから外部境界へ
- 根拠: コンテナはその区画の事実、外部のシステムは計画の evidence が指す事実か根拠のファイル。
  根拠の無い要素は unsupported に並べる（モデルからは消さない。消すかは人が決める）
- 確認の単位: review/units.jsonl の単位のうち `c4` にモデルの要素 ID を持つものを、その要素に結ぶ

人間用の全体像の図（01-overview.md）と外部境界の図（05-boundaries.md）は、このモデルの要素から作る
（atlas_human.py）。計画レビューの図（atlas_plan.render_overview）も同じ区画と外部境界から作るので、要素は一致する。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter

C4_DIR = "human-knowledge/c4"
MODEL_FILE = f"{C4_DIR}/model.json"
DSL_FILE = f"{C4_DIR}/workspace.dsl"
GENERATOR = "atlas_c4/1"
SYSTEM_ID = "system"
ID_HASH_LEN = 10  # ID（<種類>-<区画>-<ハッシュ>）のハッシュの桁（atlas_run.make_id）


def element_id(kind: str, name: str) -> str:
    return f"{kind}-{name}"


def id_part(ident: str) -> str:
    """ID（<種類>-<区画>-<ハッシュ 10 桁>）から区画を取り出す。"""
    _, _, rest = ident.partition("-")
    return rest[: -(ID_HASH_LEN + 1)] if len(rest) > ID_HASH_LEN + 1 else "all"


def build(
    model: dict | None,
    facts: list[dict],
    items: list[dict],
    part_edges: Counter,
    units: list[dict] | None = None,
) -> dict:
    """同じ計画・台帳・項目・依存の集計から同じモデル。コンテナは計画の区画と、事実か項目がある区画。"""
    model = model or {}
    planned = {p["id"]: p for p in model.get("partitions", [])}
    facts_by_part: dict[str, list[str]] = {}
    for f in facts:
        facts_by_part.setdefault(id_part(f["id"]), []).append(f["id"])
    parts = sorted(set(planned) | set(facts_by_part) | {i["part"] for i in items})
    linked: dict[str, list[str]] = {}
    for u in units or []:
        if u.get("c4"):
            linked.setdefault(str(u["c4"]), []).append(u["id"])
    fact_ids = {f["id"] for f in facts}
    ref_paths: dict[str, list[str]] = {}
    for f in facts:
        for r in f.get("refs", []):
            ref_paths.setdefault(r["path"], []).append(f["id"])

    containers = []
    for p in parts:
        eid = element_id("container", p)
        containers.append(
            {
                "id": eid,
                "partition": p,
                "name": p,
                "description": str(planned.get(p, {}).get("summary", "")),
                "facts": sorted(facts_by_part.get(p, [])),
                "units": sorted(linked.get(eid, [])),
            }
        )
    externals = []
    for b in sorted(model.get("boundaries", []), key=lambda x: x["id"]):
        eid = element_id("external", b["id"])
        evidence = b.get("evidence", "")
        refs = evidence if isinstance(evidence, list) else [evidence] if evidence else []
        found: set[str] = set()
        for ref in refs:
            ref = str(ref)
            if ref in fact_ids:
                found.add(ref)
            path = ref.split(":", 1)[0]
            found.update(ref_paths.get(path, []))
        externals.append(
            {
                "id": eid,
                "boundary": b["id"],
                "name": b["id"],
                "kind": str(b.get("kind", "")),
                "evidence": [str(r) for r in refs],
                "facts": sorted(found),
                "units": sorted(linked.get(eid, [])),
            }
        )
    relations = [
        {
            "from": element_id("container", a),
            "to": element_id("container", b),
            "weight": int(w),
        }
        for (a, b), w in sorted(part_edges.items())
        if a in parts and b in parts and a != b
    ]
    relations += [{"from": SYSTEM_ID, "to": e["id"], "kind": e["kind"]} for e in externals]
    elements = [*containers, *externals]
    return {
        "generator": GENERATOR,
        "system": {
            "id": SYSTEM_ID,
            "name": str(model.get("name") or "対象システム"),
            "units": linked.get(SYSTEM_ID, []),
        },
        "containers": containers,
        "externals": externals,
        "relations": relations,
        "unsupported": [e["id"] for e in elements if not e["facts"]],
        "unlinked_units": sorted(u for u in linked if u != SYSTEM_ID and u not in {e["id"] for e in elements}),
    }


def dsl_id(eid: str) -> str:
    """要素の ID から DSL の識別子を作る。DSL は大文字と小文字を区別せず、記号と日本語は使えないので、
    英小文字・数字・- だけでない ID には ID のハッシュを付けて、違う要素が同じ識別子にならないようにする（#173）。"""
    name = re.sub(r"[^A-Za-z0-9]", "_", eid)
    if re.fullmatch(r"[a-z0-9-]+", eid):
        return name
    return f"{name}_{hashlib.sha256(eid.encode('utf-8')).hexdigest()[:8]}"


def dsl_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text)).replace("\\", "\\\\").replace('"', '\\"').strip()


def render_dsl(c4: dict) -> str:
    """Structurizr DSL（workspace）。描画は道具に任せる（必須にしない）。"""
    sys_ = c4["system"]
    lines = [
        f'workspace "{dsl_text(sys_["name"])}" "codebase-atlas が計画と台帳から作る（{GENERATOR}。手で直さない）" {{',
        "  model {",
        f'    {dsl_id(sys_["id"])} = softwareSystem "{dsl_text(sys_["name"])}" {{',
    ]
    for c in c4["containers"]:
        lines.append(f'      {dsl_id(c["id"])} = container "{dsl_text(c["name"])}" "{dsl_text(c["description"])}" {{')
        lines.append(f'        properties {{\n          "atlas.facts" "{len(c["facts"])}"\n        }}')
        lines.append("      }")
    lines.append("    }")
    for e in c4["externals"]:
        lines.append(f'    {dsl_id(e["id"])} = softwareSystem "{dsl_text(e["name"])}" "{dsl_text(e["kind"])}" {{')
        lines.append('      tags "External"')
        lines.append("    }")
    for r in c4["relations"]:
        label = f"参照 {r['weight']}" if "weight" in r else r.get("kind", "")
        lines.append(f'    {dsl_id(r["from"])} -> {dsl_id(r["to"])} "{dsl_text(label)}"')
    lines += [
        "  }",
        "  views {",
        f'    systemContext {dsl_id(sys_["id"])} "context" {{',
        "      include *",
        "      autolayout lr",
        "    }",
        f'    container {dsl_id(sys_["id"])} "containers" {{',
        "      include *",
        "      autolayout tb",
        "    }",
        "  }",
        "}",
    ]
    return "\n".join(lines) + "\n"


def render_files(c4: dict) -> dict[str, str]:
    return {
        MODEL_FILE: json.dumps(c4, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        DSL_FILE: render_dsl(c4),
    }


def boundaries_of(c4: dict) -> list[dict]:
    """外部境界の図に渡す形（atlas_plan.context_diagram の入力）。"""
    return [{"id": e["boundary"], "kind": e["kind"]} for e in c4["externals"]]


def partitions_of(c4: dict) -> list[str]:
    return [c["partition"] for c in c4["containers"]]
