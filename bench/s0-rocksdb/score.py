#!/usr/bin/env python3
"""S0 の 2 つ目（RocksDB の書き込みの経路）の答え合わせ（#34）。LLM を使わずに決定的に採点する。

使い方: python3 -I score.py <解析対象のリポジトリ> <answer-key> <断面の写し> [--surface 一覧] [--json 出力]
        [--candidates 出力] [--grades 判定.json] [--sample 件数 --seed 種]

  P. 要点: propositions.json（隔離した write_flow の 8 つの章から人が選んだ 50 の要点）の
     手がかりの語が、事実の文に出てくるか。語が出ても正しく述べているとは限らないので、候補の事実を並べて出し、人が採点する（--candidates）。
     判定は grades.json（要点の ID → grade: full|partial|none と、判定に使った事実の ID）に残し、--grades で集計する（#237）
  I. 識別子: 隔離した write_flow の文書が `…` で挙げた識別子のうち、単位にしたファイルか
     分母の宣言にあるものが、事実の文に出てくるか
  D. 依存: relations の includes の適合率と、実際の #include の再現率
  E. 隔離: 根拠に .md が無いこと、根拠のパスが断面に実在すること
  F. コードの分母: list-surface の一覧の名前が、根拠を持つ事実の文に出てくるか（クラスのメンバは クラス::名前 で）。
     loose は、クラスを付けずに最後の名前だけで書いたものも数えた値（分母を固定する前の走行と比べるため）
  S. 抜き取り: --sample は、種を決めて台帳から事実を選び、ID を出す。どれを読んだかを後から確かめられる
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INCLUDE = re.compile(r'^\s*#\s*include\s*[<"]([^">]+)[">]')
TICK = re.compile(r"`([^`\n]+)`")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
CHAPTERS = "01 02 03 04 05 06 07 09".split()  # 08（コンパクションでの削除）と 10（性能の助言）は、選んだ範囲の外


def chapter_docs(key: Path) -> dict[str, list[Path]]:
    """隔離した文書を章ごとに。s1-mojo/score.py は、ここと HERE だけを差し替えて同じ採点をする。"""
    return {ch: sorted((key / "docs/components/write_flow").glob(f"{ch}_*.md")) for ch in CHAPTERS}


def rate(hit: set, total: set) -> dict:
    return {
        "total": len(total),
        "hit": len(hit),
        "rate": round(len(hit) / max(1, len(total)), 3),
        "missed": sorted(total - hit),
    }


GRADES = ("full", "partial", "none")


def tally(grades: dict, wanted: list[str], fact_ids: set[str]) -> tuple[dict, list[str]]:
    """人の判定を数える。返すのは（集計, 使えない理由）。欠け・知らない要点・台帳に無い事実があれば数えない。"""
    problems = [f"判定がありません: {p}" for p in wanted if p not in grades]
    problems += [f"要点の表にありません: {p}" for p in sorted(set(grades) - set(wanted))]
    count = dict.fromkeys(GRADES, 0)
    bare = []
    for pid, g in grades.items():
        if g.get("grade") not in GRADES:
            problems.append(f"{pid}: grade は {'・'.join(GRADES)} のどれかです: {g.get('grade')}")
            continue
        count[g["grade"]] += 1
        problems += [f"{pid}: 台帳に無い事実です: {f}" for f in g.get("facts", []) if f not in fact_ids]
        if g["grade"] != "none" and not g.get("facts"):
            bare.append(pid)
    return {"total": len(wanted), **count, "without_facts": sorted(bare)}, problems


def sample(fact_ids: list[str], count: int, seed: str) -> list[str]:
    """種から決まる抜き取り。台帳の並びや Python の版によらず、事実が増えても選ばれ方が大きく変わらない。"""
    return sorted(fact_ids, key=lambda i: hashlib.sha256(f"{seed}:{i}".encode()).hexdigest())[:count]


def words(text: str) -> set[str]:
    return set(IDENT.findall(text))


def coded(token: str) -> bool:
    """文書の中の語のうち、コードの名前とみなすもの（_ か、途中の大文字を含む）。"""
    return len(token) > 3 and (
        "_" in token.strip("_") or token.endswith("_") or bool(re.search(r"[a-z][A-Z]|^k[A-Z]", token))
    )


def main(argv: list[str]) -> int:
    target, key, snap = (Path(a).resolve() for a in argv[:3])
    atlas = target / "codebase-atlas"
    facts = [json.loads(x) for x in (atlas / "facts/ledger.jsonl").read_text("utf-8").split("\n") if x.strip()]
    said = "\n".join(f["claim"] for f in facts if f.get("refs"))
    said_words = words(said)
    specs = [json.loads(p.read_text("utf-8")) for p in sorted((atlas / "01-plan/units").glob("*.json"))]
    files = sorted({s["path"] for u in specs if u["type"] == "module" for s in u["sources"]})
    out: dict = {"facts": len(facts), "files": len(files)}

    props = json.loads((HERE / "propositions.json").read_text("utf-8"))
    hits = {p[0]: [f for f in facts if re.search(p[3], f["claim"], re.I)] for p in props}
    out["P_propositions_keyword"] = rate({k for k, v in hits.items() if v}, {p[0] for p in props})

    if "--grades" in argv:
        given = json.loads(Path(argv[argv.index("--grades") + 1]).read_text("utf-8"))["grades"]
        out["P_graded"], problems = tally(given, [p[0] for p in props], {f["id"] for f in facts})
        if problems:
            raise SystemExit("判定のファイルを直してください:\n  " + "\n  ".join(problems))
    if "--sample" in argv:
        seed = argv[argv.index("--seed") + 1] if "--seed" in argv else "0"
        chosen = sample([f["id"] for f in facts], int(argv[argv.index("--sample") + 1]), seed)
        out["S_sample"] = {"seed": seed, "facts": chosen}

    code = set()
    for f in files:
        code |= words((snap / f).read_text("utf-8", errors="replace"))
    listing = (
        [x.split("\t") for x in Path(argv[argv.index("--surface") + 1]).read_text("utf-8").splitlines()]
        if "--surface" in argv
        else []
    )
    code |= {n.rsplit("::", 1)[-1] for _, n, _, role in listing if role == "decl"}
    out["I_identifiers"] = {}
    everything: set[str] = set()
    for ch, docs in chapter_docs(key).items():
        if not docs:
            raise SystemExit(f"隔離した文書がありません: {ch}（{key}）")
        doc = "\n".join(d.read_text("utf-8") for d in docs)
        ids = {w for t in TICK.findall(doc) if "/" not in t for w in IDENT.findall(t) if coded(w)} & code
        everything |= ids
        r = rate(ids & said_words, ids)
        out["I_identifiers"][ch] = f"{r['hit']}/{r['total']}"
    out["I_identifiers"]["all"] = rate(everything & said_words, everything)

    fileset = {str(p.relative_to(snap)) for p in snap.rglob("*") if p.suffix in (".cc", ".h", ".c")}

    def resolve(src: str, name: str) -> str | None:
        return next((c for c in (str(Path(src).parent / name), name, "include/" + name) if c in fileset), None)

    real = {
        (f, d)
        for f in files
        for x in (snap / f).read_text("utf-8", errors="replace").splitlines()
        if (m := INCLUDE.match(x)) and (d := resolve(f, m[1]))
    }
    told = set()
    slugs = {"mod__" + f.replace("/", "__"): f for f in files}
    for p in sorted((atlas / "runs").glob("*/outputs/mod__*.json")):
        src = slugs.get(re.sub(r"__\d+$", "", p.stem), "")  # 分けたファイルの 2 つ目からは :2 が付く
        for rel in json.loads(p.read_text("utf-8")).get("relations", []):
            if src in files and rel.get("kind") == "includes" and (d := resolve(src, rel.get("target", ""))):
                told.add((src, d))
    out["D_includes"] = {
        "told": len(told),
        "precision": round(len(told & real) / max(1, len(told)), 3),
        "real": len(real),
        "recall": round(len(told & real) / max(1, len(real)), 3),
    }

    refs = {r["path"] for f in facts for r in f.get("refs", [])}
    out["E_isolation"] = {
        "md_refs": sorted(r for r in refs if r.lower().endswith(".md")),
        "not_in_snapshot": sorted(r for r in refs if not (snap / r).is_file()),
    }

    if listing:
        out["F_code_surface"], out["F_loose"] = {}, {}
        for kind in sorted({x[0] for x in listing}):
            names = {x[1] for x in listing if x[0] == kind and x[3] == "decl"}
            strict = {n for n in names if re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", said)}
            out["F_code_surface"][kind] = rate(strict, names)
            out["F_loose"][kind] = {
                k: v
                for k, v in rate({n for n in names if n.rsplit("::", 1)[-1] in said_words}, names).items()
                if k != "missed"
            }
    if "--candidates" in argv:
        lines = []
        for pid, ch, text, _ in props:
            lines.append(f"## {pid}（{ch}）: {text}")
            lines += [
                f"- {f['id']} {f['claim']} ({f['refs'][0]['path']}:{f['refs'][0]['start']})" for f in hits[pid][:12]
            ]
        Path(argv[argv.index("--candidates") + 1]).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if "--json" in argv:
        Path(argv[argv.index("--json") + 1]).write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.exit(main(sys.argv[1:]))
