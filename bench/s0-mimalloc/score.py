#!/usr/bin/env python3
"""S0（mimalloc）の答え合わせ: 調査の成果を、隔離した Reference 文書とコードから決定的に採点する（#34）。

使い方: python3 -I score.py <解析対象のリポジトリ> <answer-key> <断面の写し> [--surface 一覧] [--json 出力]

採点するもの（どれも LLM を使わない）:
  A. 環境変数のオプション: readme.md の MIMALLOC_<名前> が、ナレッジの文に mi_option_<名前> か <名前> で
     出てくるか（再現率）。A2 は、そこから実行時オプションではない 3 件（NOT_OPTIONS）を除いたもの
  B. 公開 API: doc/mimalloc-doc.h が説明し、断面の公開ヘッダにも宣言のある mi_ 関数が、ナレッジに出てくるか（再現率）
  C. 主要な概念: concepts.json（Holdout 文書の見出しから人が作った語の表）の概念が、ナレッジに出てくるか（再現率）
  D. 依存の関係: 生成役が relations に書いた includes の相手が、そのファイルの実際の #include か（適合率）と、
     実際の #include（断面の中のファイル同士）のうち relations に出たものの割合（再現率）
  E. 隔離の検査: 根拠（refs）に .md が無いこと、根拠のパスが断面に実在すること
  F. コードの分母: Playbook の list-surface の一覧（--surface。種類<TAB>名前<TAB>path:行<TAB>decl|def）の名前が、
     根拠を持つ事実の文に出てくるか（再現率。#151）
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INCLUDE = re.compile(r'^\s*#\s*include\s*[<"]([^">]+)[">]')
DECL = re.compile(r"\b(mi_[a-z0-9_]+)\s*\(")

# readme.md に MIMALLOC_<名前> の形で出るが、断面の実行時オプションではないもの（#151 で 1 件ずつ確かめた）
NOT_OPTIONS = {
    "DEFINES": "Rust の crate のビルド用の変数",
    "DISABLE_REDIRECT": "断面のコードに出てこない（Windows の置き換え用の DLL の側）",
    "PAGE_RESET": "変更履歴に出る前の名前。断面では deprecated_page_reset",
}


def surface(listing: Path, facts: list[dict]) -> dict:
    said = "\n".join(f["claim"] for f in facts if f.get("refs"))
    kinds: dict[str, list[str]] = {}
    for line in listing.read_text("utf-8").splitlines():
        kind, name, _, role = line.split("\t")
        if role == "decl":
            kinds.setdefault(kind, []).append(name)
    return {
        k: recall([n for n in ns if re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", said)], ns)
        for k, ns in sorted(kinds.items())
    }


def knowledge_text(atlas: Path) -> tuple[str, list[dict]]:
    facts = [json.loads(x) for x in (atlas / "facts" / "ledger.jsonl").read_text("utf-8").split("\n") if x.strip()]
    parts = [f["claim"] for f in facts]
    for item in sorted((atlas / "ai-knowledge" / "items").rglob("*.md")):
        parts.append(item.read_text("utf-8"))
    return "\n".join(parts), facts


def outputs(atlas: Path) -> list[dict]:
    out = []
    for p in sorted((atlas / "runs").glob("*/outputs/*.json")):
        data = json.loads(p.read_text("utf-8"))
        data["_unit"] = p.stem.replace("__", "/")  # 単位の名前の slug（atlas_unit.slug）を戻す
        out.append(data)
    return out


def recall(found: list[str], universe: list[str]) -> dict:
    hit = sorted(set(found))
    miss = sorted(set(universe) - set(found))
    total = len(set(universe))
    return {"total": total, "hit": len(hit), "rate": round(len(hit) / max(1, total), 3), "missed": miss}


def score(target: Path, key: Path, snap: Path, listing: Path | None = None) -> dict:
    atlas = target / "codebase-atlas"
    text, facts = knowledge_text(atlas)
    low = text.lower()
    # A. オプション
    opts = sorted(set(re.findall(r"MIMALLOC_([A-Z_]+[A-Z])", (key / "readme.md").read_text("utf-8"))))
    a_found = [o for o in opts if f"mi_option_{o.lower()}" in low or re.search(rf"\b{o.lower()}\b", low)]
    real_opts = [o for o in opts if o not in NOT_OPTIONS]
    # B. 公開 API（説明があり、断面の公開ヘッダに宣言があるもの）
    doc = set(DECL.findall((key / "doc" / "mimalloc-doc.h").read_text("utf-8")))
    public = set()
    for h in (snap / "include").glob("*.h"):
        public |= set(DECL.findall(h.read_text("utf-8", errors="replace")))
    api = sorted(doc & public)
    b_found = [f for f in api if re.search(rf"\b{re.escape(f)}\b", text)]
    # C. 概念
    concepts = json.loads((HERE / "concepts.json").read_text("utf-8"))
    c_found = [c["id"] for c in concepts if any(re.search(k, text, re.I) for k in c["any"])]
    # D. 依存
    files = {str(p.relative_to(snap)) for p in snap.rglob("*") if p.suffix in (".c", ".h")}

    def resolve(f: str, name: str) -> str | None:
        for c in (str(Path(f).parent / name), "include/" + name, "src/" + name):
            c = os.path.normpath(c)
            if c in files:
                return c
        return None

    real: dict[str, set[str]] = {}
    for f in sorted(files):
        ds = set()
        for line in (snap / f).read_text("utf-8", errors="replace").splitlines():
            m = INCLUDE.match(line)
            if m and (r := resolve(f, m.group(1))) and r != f:
                ds.add(r)
        real[f] = ds
    said, ok, said_pairs = 0, 0, set()
    for out in outputs(atlas):
        unit = out.get("_unit", "")
        src = unit[len("mod/") :] if unit.startswith("mod/") else ""
        if src not in real:
            continue
        for rel in out.get("relations", []):
            if rel.get("kind") != "includes":
                continue
            t = rel.get("target", "")
            cand = resolve(src, t) or (t if t in files else None)
            if cand is None:
                continue  # 断面の外（標準ヘッダなど）は数えない
            said += 1
            said_pairs.add((src, cand))
            ok += cand in real[src]
    covered = [u for u in outputs(atlas) if u.get("_unit", "").startswith("mod/")]
    units = {u["_unit"][4:] for u in covered}
    real_pairs = {(f, d) for f in units if f in real for d in real[f]}
    d = {
        "relations_includes_in_snapshot": said,
        "precision": round(ok / max(1, said), 3),
        "real_include_edges": len(real_pairs),
        "recall": round(len(said_pairs & real_pairs) / max(1, len(real_pairs)), 3),
    }
    # E. 隔離・実在
    md_refs = [r["path"] for f in facts for r in f.get("refs", []) if r["path"].lower().endswith(".md")]
    missing = [r["path"] for f in facts for r in f.get("refs", []) if not (snap / r["path"]).is_file()]
    return {
        "facts": len(facts),
        "A_options": recall(a_found, opts),
        "A2_runtime_options": recall([o for o in a_found if o in real_opts], real_opts),
        "B_public_api": recall(b_found, api),
        "C_concepts": recall(c_found, [c["id"] for c in concepts]),
        "D_dependencies": d,
        "E_isolation": {"md_refs": md_refs, "refs_not_in_snapshot": sorted(set(missing))},
        **({"F_code_surface": surface(listing, facts)} if listing else {}),
    }


def main(argv: list[str]) -> int:
    target, key, snap = (Path(a).resolve() for a in argv[:3])
    listing = Path(argv[argv.index("--surface") + 1]) if "--surface" in argv else None
    result = score(target, key, snap, listing)
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if "--json" in argv:
        Path(argv[argv.index("--json") + 1]).write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.exit(main(sys.argv[1:]))
