"""atlas_nlr.py — NLR 法（要求には無いが想定しておくべき条件の洗い出し）の分析と、その章（#240）。

NLR 法は、日本科学技術連盟 ソフトウェア品質管理研究会 第34年度 研究コース2 の「『要求には無いが想定しておくべき条件』に
着目した設計着手前レビューの提案」（2019-02-22。出典は ``SOURCE_URL``）。要求を 5W1H のフレームワークに並べ、区分と
パラメータの表で「提示されていないが合理的に予見できる仕様」（仕様分類 B）を洗い出し、関係者と合意して記録する。

もとは設計の前に要求仕様書を読む方法で、ここではコードから確かめた事実に読み替える。

- 仕様分類 A: コードに作られている仕様。台帳の事実の引用で支える（要求の資料が無いので、意図されたものと見なす）。
- 仕様分類 B・C: LLM が挙げた**候補**。引用は候補を思いついたきっかけで、候補そのものの証拠ではない。
  「台帳の事実から対応を確かめられなかった」ことだけを言い、「実装に無い」とは言わない。検証役には、台帳の全事実から
  機械的に探した近い事実（``related_facts``）も渡し、もう対応している候補を外させる。
- 合意は人だけが決める。``analysis/nlr-agreements.jsonl``（``atlas_run.py agree``）に追記し、分析を作り直しても残る。

共通の処理（引用の検査・独立検証・ゲート）は atlas_analysis.py にある。Python 標準ライブラリだけで動く。
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from typing import Any

import atlas_plan
import atlas_review
import atlas_unit

SOURCE_URL = "https://www.juse.or.jp/sqip/workshop/report/attachs/2018/2_chakushumae_happyou.pdf"
CHAPTER = "human-knowledge/10-nlr.md"
AGREEMENTS = "analysis/nlr-agreements.jsonl"
MAX_COLUMNS = 10
MAX_CANDIDATES_PER_DIAGRAM = 12
STAGES_PER_ROW = 6
PARTLY = "〔一部は対応済みか、場面に無理〕"
MAX_RELATED = 6  # 候補 1 つについて、検証役に見せる近い事実の数

ASPECTS = {
    "who": "Who 誰（どのシステム）が使う（使われる）か",
    "when": "When いつ使う（使われる）か",
    "where-place": "Where どこで使う（使われる）か",
    "where-situation": "Where どんな状況で使う（使われる）か",
    "how": "How どのように使う（使われる）か",
}
CLASSES = {
    "A": "意図する仕様",
    "B": "提示されていないが合理的に予見できる仕様",
    "C": "予見できたうえで対象外とする仕様",
}
IMPACTS = {"high": "大", "medium": "中", "low": "小"}
# NLR 法のフレームワークの How の欄にある段階（出典の記号のまま）
LIFECYCLES = {
    "service": {
        "A": "開発中",
        "B": "テスト",
        "C": "リリース",
        "D": "デプロイ",
        "E1": "使用（通常時）",
        "E2": "使用（災害時）",
        "F": "運用",
        "G": "移行",
        "H": "メンテナンス",
        "J": "バージョンアップ",
        "K": "運用終了（廃止）",
    },
    "device": {
        "A": "開発中",
        "B": "生産",
        "C": "出荷検査",
        "D": "輸送（工場→倉庫）",
        "E": "受入検査",
        "F": "輸送（倉庫→店舗・オフィス）",
        "G": "設置・据え付け",
        "H": "準備",
        "J": "操作",
        "K": "使用",
        "L": "使用終了",
        "M": "保管",
        "N": "保守",
        "P": "修理",
        "Q": "回収",
        "R": "廃棄",
    },
}
KIND_LABEL = {"service": "サービス・アプリ・ライブラリ", "device": "デバイス（機器）"}
STAGES = sorted({s for table in LIFECYCLES.values() for s in table})


def obj(required: list[str], **props: object) -> dict:
    return {"type": "object", "required": required, "properties": props}


def listof(item: dict) -> dict:
    return {"type": "array", "items": item}


def enum(values: Iterable[str]) -> dict:
    return {"type": "string", "enum": list(values)}


_T = {"type": "string"}
_F = listof(_T)
_SEEN = [a for a in ASPECTS if a != "how"]

SCHEMA: dict = obj(
    ["kind", "product", "whys", "segments", "entries", "hows", "candidates"],
    kind=enum(LIFECYCLES),
    product=obj(["text", "facts"], text=_T, facts=_F),
    whys=listof(obj(["text", "facts"], text=_T, facts=_F)),
    segments=listof(
        obj(
            ["aspect", "segment", "adopted", "parameters", "reason"],
            aspect=enum(_SEEN),
            segment=_T,
            adopted={"type": "boolean"},
            parameters=listof(_T),
            reason=_T,
        )
    ),
    entries=listof(
        obj(
            ["id", "aspect", "segment", "parameter", "text", "facts"],
            id=_T,
            aspect=enum(_SEEN),
            segment=_T,
            parameter=_T,
            text=_T,
            facts=_F,
        )
    ),
    hows=listof(obj(["id", "stage", "who", "action", "facts"], id=_T, stage=enum(STAGES), who=_T, action=_T, facts=_F)),
    candidates=listof(
        obj(
            ["id", "aspect", "segment", "parameter", "stage", "who", "text", "scene", "question"]
            + ["proposal", "reason", "impact", "usecases", "facts"],
            id=_T,
            aspect=enum(ASPECTS),
            segment=_T,
            parameter=_T,
            stage=enum([*STAGES, ""]),
            who=_T,
            text=_T,
            scene=_T,
            question=_T,
            proposal=enum(["B", "C"]),
            reason=_T,
            impact=enum(IMPACTS),
            usecases=listof(_T),
            facts=_F,
        )
    ),
)


def _stage_list(kind: str) -> str:
    return "・".join(f"{k} {v}" for k, v in LIFECYCLES[kind].items())


PROMPT = f"""
# すること: NLR 法による「要求には無いが想定しておくべき条件」の洗い出し

NLR 法は、要求を 5W1H に並べ、区分とパラメータを手がかりに、書かれていないが利用の場面を想像すれば予見できる条件
（仕様分類 B）を見つける方法。ここには要求仕様書が無いので、台帳の事実（コードに作られていること）を要求の代わりに使う。

- kind: 対象がソフトウェア（サービス・アプリ・ライブラリ）なら service、機器なら device。
- product（What）: 何をする製品・サービスか。
- entries（仕様分類 A）: 事実から読める、使う人・使うシステム（who）、使う時・契機（when）、使う場所・動く環境
  （where-place）、使う状況（where-situation）。1 つに 1 件。segment は区分の名前、parameter はその区分の中の値。
- hows（仕様分類 A）: 事実から読める「誰が・どうする」を、ライフサイクルの段階 stage に当てる。30 件まで。
  service の段階: {_stage_list("service")}
  device の段階: {_stage_list("device")}
- whys（Why）: その機能がもたらす価値と、作られた目的の推測。1〜4 件。
- segments: 検討した区分・パラメータの表。例（対象に合わせて変え、足す）:
  who = 利用者の役割・接続相手・経験や習熟度・IT の知識・悪意のある者・保守の担当・語学や身体の特徴
  when = 頻度・時間帯・実行のきっかけ・終了のしかた・更新やリリースの時・平常時と災害時・特異日（月末など）
  where-place = OS・動作の環境（開発・検証・本番）・クラウドか手元か・国や地域
  where-situation = CPU・メモリの逼迫・ネットワークの状態・時差や時刻の変化・冗長化・混み具合・入手のしかた
  当てはまらない区分は adopted を false にして理由を書く。parameters には検討した値を並べ、
  まだ扱いを決めていない値も残す。
- candidates（仕様分類 B・C の候補）: 事実からは対応を確かめられなかったが、利用の場面から合理的に予見できる条件。
  - 5〜25 件。どの製品にも言える一般論ではなく、この対象の事実から具体的な場面を描けるものだけを書く。
  - text は、想定しておくべき条件を 1 文で（「〜する場合」のように
    条件だけを書き、「想定しておく」と書かない）。scene は、誰がどんな場面で困るか。question は、関係者に確かめる問い。
  - facts は、その場面を思いついたきっかけの事実。候補そのものの証拠ではない。
  - 「実装されていない」「対応が無い」と言い切らない。渡していない事実やコードに対応があるかもしれない。
  - aspect が how のものは stage を必ず入れる（ほかは空文字でよい）。who は関わる人かシステム（分からなければ空文字）。
  - proposal は、想定に入れるべきなら B、予見できるが対象外にしてよさそうなら C。reason はその理由。決めるのは人。
  - impact は、想定から漏れたまま使われたときの影響の見積もり。
  - usecases は、後で渡すユースケースの id のうち関わるもの（無ければ空）。
"""

VERIFY_EXTRA = """
次の決まりは、key が cand: で始まる要素（想定の候補）だけに使う。候補の引用は「思いついたきっかけ」で、
候補の証拠ではない。
要素の行の終わりにある「近い事実」は、台帳の全体から機械的に探した、同じ話題かもしれない事実。

- supported: きっかけの事実から、その利用の場面が合理的に予見でき、引用した事実と近い事実のどれも、
  その条件をもう扱っていない。
- overreach: 事実が条件の一部をもう扱っているか、場面の予見に無理がある（どこかを理由に書く）。
- unsupported: 事実がその条件をもう扱っている（どの事実かを理由に書く）か、きっかけの事実と場面がつながらない。
"""

# ---- 整える ---------------------------------------------------------------------------------------------


def normalize(content: dict, c: Any) -> dict:
    """c は atlas_analysis の _Cleaner。引用の無い要素を外し、区分の表を要素とそろえる。"""
    kind = content["kind"]
    seen: set[str] = set()

    def rows(name: str, prefix: str, text: str) -> list[dict]:
        out = []
        for r in content[name]:
            key = f"{prefix}:{r['id']}"
            if not _is_id(r["id"]):
                c.drop(key, r[text], "id が英小文字・数字・ハイフンでない")
            elif r["id"] in seen:
                c.drop(key, r[text], "同じ id が 2 つある")
            elif name != "entries" and r["stage"] and r["stage"] not in LIFECYCLES[kind]:
                c.drop(key, r[text], f"ライフサイクルに無い段階: {r['stage']}")
            elif name == "candidates" and r["aspect"] == "how" and not r["stage"]:
                c.drop(key, r[text], "How の候補にライフサイクルの段階が無い")
            elif kept := c.keep(r, key, r[text]):
                seen.add(r["id"])
                out.append(kept)
        return out

    entries = rows("entries", "entry", "text")
    hows = rows("hows", "how", "action")
    candidates = rows("candidates", "cand", "text")
    segments: dict[tuple[str, str], dict] = {}
    for s in content["segments"]:
        row = c.clean(s)
        row["parameters"] = list(dict.fromkeys(p for p in row["parameters"] if p))
        segments.setdefault((row["aspect"], row["segment"]), row)
    for r in [*entries, *candidates]:  # 要素の使う区分・パラメータは、表にも必ず載せる
        if r["aspect"] == "how" or not r["segment"]:
            continue
        blank = {"aspect": r["aspect"], "segment": r["segment"], "adopted": True, "parameters": [], "reason": ""}
        s = segments.setdefault((r["aspect"], r["segment"]), blank)
        s["adopted"] = True
        if r["parameter"] and r["parameter"] not in s["parameters"]:
            s["parameters"].append(r["parameter"])
    order = list(ASPECTS)
    return {
        "kind": kind,
        "product": c.single(content["product"], "product"),
        "whys": c.many(content["whys"], "why"),
        "segments": sorted(segments.values(), key=lambda s: order.index(s["aspect"])),
        "entries": entries,
        "hows": hows,
        "candidates": candidates,
    }


def _is_id(value: object) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(value)))


# ---- 独立検証 -------------------------------------------------------------------------------------------


def statements(content: dict) -> list[tuple[str, str, dict]]:
    rows: list[tuple[str, str, dict]] = []
    if content["product"]["facts"]:
        rows.append(("product", f"何をする製品・サービスか: {content['product']['text']}", content["product"]))
    for n, w in enumerate(content["whys"], 1):
        rows.append((f"why:{n}", f"目的の推測: {w['text']}", w))
    for e in content["entries"]:
        rows.append((f"entry:{e['id']}", f"{ASPECTS[e['aspect']]}: {e['text']}", e))
    for h in content["hows"]:
        stage = LIFECYCLES[content["kind"]][h["stage"]]
        rows.append((f"how:{h['id']}", f"ライフサイクル「{stage}」: {h['who']} が {h['action']}", h))
    for x in content["candidates"]:
        rows.append((f"cand:{x['id']}", f"想定の候補: {x['text']} 場面: {x['scene']}", x))
    return rows


def _grams(text: str) -> set[str]:
    """文の手がかり: 識別子・英数字の語と、日本語の 2 文字組（ありふれた組は重みが小さくなる）。"""
    found = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text)}
    for run in re.findall(r"[ぁ-んァ-ヶー一-鿿]{2,}", text):
        found.update(run[i : i + 2] for i in range(len(run) - 1))
    return found


def related_facts(texts: dict[str, str], facts: list[dict], skip: dict[str, set[str]]) -> dict[str, list[str]]:
    """候補（key → 文）ごとに、台帳の全体から近い事実の ID を近い順に選ぶ（決定的。LLM に聞かない）。"""
    grams = {f["id"]: _grams(f"{f.get('claim', '')} {' '.join(f.get('identifiers') or [])}") for f in facts}
    spread = Counter(g for gs in grams.values() for g in gs)
    weight = {g: math.log((len(grams) + 1) / n) for g, n in spread.items()}
    out = {}
    for key, text in texts.items():
        mine = _grams(text)
        scored = []
        for i, gs in grams.items():
            score = sum(weight[g] for g in sorted(mine & gs))
            if score > 0 and i not in skip.get(key, set()):
                scored.append((-score / math.sqrt(len(gs) + 4), i))
        out[key] = [i for _, i in sorted(scored)[:MAX_RELATED]]
    return out


def nearby(content: dict, facts: list[dict], keys: set[str]) -> dict[str, list[str]]:
    texts, skip = {}, {}
    for x in content["candidates"]:
        key = f"cand:{x['id']}"
        if key in keys:
            texts[key] = f"{x['text']} {x['scene']} {x['segment']} {x['parameter']}"
            skip[key] = set(x["facts"])
    return related_facts(texts, facts, skip) if texts else {}


# ---- 人の合意 -------------------------------------------------------------------------------------------


def text_hash(row: dict) -> str:
    return atlas_unit.sha256_text(str(row.get("text") or row.get("action", "")))[:12]


def items(content: dict) -> dict[str, dict]:
    """合意の対象にできる要素（id → 要素）。"""
    return {r["id"]: r for name in ("entries", "hows", "candidates") for r in content[name]}


def agreement(row: dict, cls: str, reason: str, by: str, at: str) -> dict:
    text = row.get("text") or row.get("action", "")
    return {
        "id": row["id"],
        "class": cls,
        "reason": reason,
        "by": by,
        "text": text,
        "text_sha256": text_hash(row),
        "recorded_at": at,
    }


def agreement_problems(r: object, where: str) -> list[str]:
    if not isinstance(r, dict):
        return [f"{where}: 合意の記録の形ではありません（G-ANALYSIS）"]
    found = []
    if not isinstance(r.get("id"), str) or not _is_id(r["id"]):
        found.append("id が無い")
    if r.get("class") not in list(CLASSES):
        found.append(f"class は {'・'.join(CLASSES)} のどれか")
    by = str(r.get("by", ""))
    if not atlas_review.REVIEWER_RE.match(by) or atlas_review.is_machine(by):
        found.append("by は人の名前（user:<名前> など）。合意は人だけが決める")
    if not str(r.get("reason") or "").strip():
        found.append("reason が無い（なぜその分類にしたかを残す）")
    for key in ("text", "text_sha256", "recorded_at"):
        if not isinstance(r.get(key), str):
            found.append(f"{key} が無い")
    return [f"{where}: {x}（G-ANALYSIS）" for x in found]


def fold(records: list[dict]) -> dict[str, dict]:
    """要素ごとの最新の合意（追記だけの記録なので、後の行が勝つ）。"""
    return {r["id"]: r for r in records}


# ---- 章 -------------------------------------------------------------------------------------------------

STYLES = [
    "  classDef a fill:#d3f2d9,stroke:#2f7d3f,color:#1a1a1a",
    "  classDef b fill:#ffe3bf,stroke:#b7600f,color:#1a1a1a",
    "  classDef c fill:#e5e7eb,stroke:#6b7280,color:#1a1a1a",
    "  classDef none fill:#ffffff,stroke:#a0aec0,color:#1a1a1a,stroke-dasharray:4 3",
    "  classDef w fill:#e1efff,stroke:#2b6cb0,color:#1a1a1a",
    "  classDef human fill:#fff3d6,stroke:#b7791f,color:#1a1a1a",
]
SHORT = 40


def _label(text: str, limit: int = SHORT) -> str:
    text = re.sub(r"\s+", " ", str(text)).replace("`", "").strip()
    return atlas_plan.mermaid_label(text if len(text) <= limit else text[: limit - 1] + "…") or "—"


def _node(kind: str, text: str) -> str:
    return atlas_plan.mermaid_id(f"nlr:{kind}:{text}")


def _block(lines: list[str]) -> list[str]:
    """使ったクラスだけを付けて囲む。"""
    used = {m for x in lines for m in re.findall(r":::(\w+)", x)}
    return ["```mermaid", *lines, *(s for s in STYLES if s.split()[1] in used), "```", ""]


class _Page:
    """1 つの章を描く間の、分析・合意・台帳の突き合わせ。"""

    def __init__(self, v: Any, agreements: dict[str, dict], usecases: dict[str, str]) -> None:
        self.v = v
        self.content = v.content
        # 合意は、そのとき人が読んだ文に対するもの。文が変わった要素や、id の使い回された別の要素には移さない
        rows = items(self.content)
        self.agreements = {i: a for i, a in agreements.items() if i in rows and a["text_sha256"] == text_hash(rows[i])}
        self.moved = {i: a for i, a in agreements.items() if i not in self.agreements}
        self.usecases = usecases
        self.stages = LIFECYCLES[self.content["kind"]]

    def given(self, row: dict) -> str:
        """分析の時点の分類（A か、候補の案）。"""
        return row.get("proposal", "A")

    def cls(self, row: dict) -> str:
        """いまの分類: 人の合意があればそれ、無ければ分析の時点の分類。"""
        return self.agreements.get(row["id"], {}).get("class") or self.given(row)

    def agreed(self, row: dict) -> str:
        a = self.agreements.get(row["id"])
        if a is None and row["id"] in self.moved:
            return "合意待ち（文が変わった）"
        if a is None:
            return "合意待ち" if "proposal" in row else "—"
        return f"**{a['class']}**"

    def mark(self, row: dict) -> str:
        """候補の「言いすぎ」は、事実が一部をもう扱っているか、場面に無理があるという意味なので、そう書く。"""
        return self.v.mark(row).replace("〔言いすぎの疑い〕", PARTLY if "proposal" in row else "〔言いすぎの疑い〕")

    def note(self, row: dict) -> str:
        a = self.agreements.get(row["id"])
        out = f"{a['reason']}（{a['by']}・{a['recorded_at'][:10]}）" if a else ""
        if row.get("check"):
            out += f"（検証役: {row['check']}）"
        return out or "—"

    def rows(self, aspect: str) -> list[dict]:
        out = [e for e in self.content["entries"] if e["aspect"] == aspect]
        if aspect == "how":
            out = list(self.content["hows"])
        return out + [x for x in self.content["candidates"] if x["aspect"] == aspect]


def _steps() -> list[str]:
    rows = [
        ("Ⅰ 資料の入手", "台帳の事実を、要求仕様書の代わりにする", "w"),
        ("Ⅱ 要求の整理", "事実から読めることを 5W1H に並べる（分類 A）", "a"),
        ("Ⅲ 目的の確認", "Why（価値）を推測する", "w"),
        ("Ⅳ 抜け漏れの検出", "区分・パラメータから候補を出す（分類 B・C の案）", "b"),
        ("Ⅴ 関係者との合意", "人が A・B・C を決め、理由を残す", "human"),
    ]
    lines = ["flowchart LR"]
    for n, (name, text, cls) in enumerate(rows, 1):
        lines.append(f'  s{n}["<b>{name}</b><br/>{text}"]:::{cls}')
    return _block([*lines, "  s1 --> s2 --> s3 --> s4 --> s5"])


def _intro(p: _Page) -> list[str]:
    return [
        "## この章の読み方",
        "",
        f"[NLR 法]({SOURCE_URL})（日本科学技術連盟 ソフトウェア品質管理研究会、2019）は、要求を 5W1H に並べ、"
        "「要求には無いが、使われる場面を想像すれば予見できる条件」を設計の前に洗い出して合意する方法。"
        "ここでは、要求仕様書の代わりに、コードから確かめた事実を使う。",
        "",
        *_steps(),
        "| 仕様分類 | もとの意味 | この章での意味 |",
        "|---|---|---|",
        "| A | 意図する仕様（要求に書かれている） | コードに作られていると、台帳の事実から言えること。"
        "要求の資料は見ていないので、意図どおりかは分からない |",
        "| B | 提示されていないが、合理的に予見できる仕様 | "
        "予見できるが、台帳の事実からは対応を確かめられなかったこと。**実装に無いという意味ではない** |",
        "| C | 予見できたうえで、本来の目的から外れるとした仕様 | 対象外にしてよさそうなことの案 |",
        "",
        "- 「INPUT」はコードから読めたもの、「レビュー時」は AI の案、「合意」は人が決めたもの。"
        "**合意は AI では埋まらない。**",
        "- 候補（B・C）の根拠の欄は、その場面を思いついたきっかけの事実で、候補が正しい証拠ではない。",
        f"- {PARTLY}は、検証役が、台帳の事実に照らしてそう見た候補。理由は「案と理由」の欄にある。",
        "- 出典の論文は、この方法だけでは性能・保守性などの非機能の抜け漏れまでは覆えないとしている。",
        "",
    ]


def _overview(p: _Page) -> list[str]:
    lines = ["flowchart LR", f'  what["<b>What</b><br/>{_label(p.content["product"]["text"] or "—", 60)}"]:::w']
    table = ["| 観点 | A コードから読めた | B 想定の候補 | C 対象外の案 | うち合意済み |", "|---|---|---|---|---|"]
    for aspect, title in ASPECTS.items():
        rows = p.rows(aspect)
        n = Counter(p.cls(r) for r in rows)
        done = sum(r["id"] in p.agreements for r in rows)
        cls = "b" if n["B"] else "a" if n["A"] else "none"
        lines.append(f'  {_node("w", aspect)}["<b>{title}</b><br/>A {n["A"]}・B {n["B"]}・C {n["C"]}"]:::{cls}')
        lines.append(f"  what --> {_node('w', aspect)}")
        table.append(f"| {title} | {n['A']} | {n['B']} | {n['C']} | {done} / {len(rows)} |")
    lines += [f'  why["<b>Why 何のために（推測）</b><br/>{len(p.content["whys"])} 件"]:::w', "  what -.-> why"]
    head = [
        "## 全体像",
        "",
        "橙は、想定の候補（B）がある観点。緑は、コードから読めたことがあって B の候補は無い観点。",
        "",
    ]
    return [*head, *_block(lines), *table, ""]


def _candidate_map(p: _Page) -> list[str]:
    out = ["## 想定しておくべきことの地図", ""]
    if not p.content["candidates"]:
        return [*out, "候補は出なかった（抜け漏れが無いことを示すものではない）。", ""]
    out += [
        "観点から区分、候補へ枝を伸ばした図。橙は B、灰色は C、緑は人が A と合意したもの。文は次の表に全部ある。",
        "",
    ]
    for aspect, title in ASPECTS.items():
        chosen = [x for x in p.content["candidates"] if x["aspect"] == aspect]
        for at in range(0, len(chosen), MAX_CANDIDATES_PER_DIAGRAM):
            root = _node("map", aspect)
            lines = ["flowchart LR", f'  {root}["<b>{title}</b>"]:::w']
            groups: dict[str, list[dict]] = defaultdict(list)
            for x in chosen[at : at + MAX_CANDIDATES_PER_DIAGRAM]:
                groups[p.stages[x["stage"]] if aspect == "how" else x["segment"] or "（区分なし）"].append(x)
            for g, rows in groups.items():
                gid = _node("seg", f"{aspect}:{g}")
                lines += [f'  {gid}(["{_label(g)}"]):::w', f"  {root} --> {gid}"]
                for x in rows:
                    cid = _node("cand", x["id"])
                    lines += [f'  {cid}["{_label(x["text"], 56)}"]:::{p.cls(x).lower()}', f"  {gid} --> {cid}"]
            out += _block(lines)
    return out


def _candidate_table(p: _Page) -> list[str]:
    cell = atlas_unit.table_cell
    rank = {k: n for n, k in enumerate(IMPACTS)}
    chosen = sorted(p.content["candidates"], key=lambda x: (p.cls(x), rank[x["impact"]]))
    if not chosen:
        return []
    out = [
        "## 関係者に確かめること",
        "",
        "影響の見積もりの大きい順。影響と案は AI の見積もり。",
        "",
        "| ID | 想定しておくべきこと | 予見できる場面 | 確かめる問い | 影響 | 案と理由 | ユースケース | きっかけ |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for x in chosen:
        links = [f"[{cell(p.usecases[u])}](08-usecases/{u}.md)" for u in x["usecases"] if u in p.usecases]
        cols = [
            f"`{x['id']}`",
            cell(p.mark(x) + x["text"]),
            cell(x["scene"]),
            cell(x["question"]),
            IMPACTS[x["impact"]],
            cell(f"{x['proposal']}: {x['reason']}" + (f"（検証役: {x['check']}）" if x.get("check") else "")),
            "、".join(links) or "—",
            p.v.refs(x),
        ]
        out.append("| " + " | ".join(cols) + " |")
    return [*out, ""]


def _framework(p: _Page) -> list[str]:
    """出典の着手前要求確認フレームワークの並び（No・5W1H・内容・仕様分類・備考）。"""
    cell = atlas_unit.table_cell
    v = p.v
    head = "| ID | 内容 | INPUT | レビュー時 | 合意 | 備考（合意の理由） | 事実 |"
    out = ["## 5W1H のフレームワーク", "", "### 1. What 何をする製品・サービスか", ""]
    product = p.content["product"]
    out += [cell(v.say(product, product["text"])) if product["text"] else "事実からは決められなかった。", ""]
    if product["facts"]:
        out += [f"根拠: {v.refs(product)}", ""]
    number = {"who": "2", "when": "3", "where-place": "4.1", "where-situation": "4.2", "how": "5"}  # 出典の番号
    for aspect, title in ASPECTS.items():
        out += [f"### {number[aspect]}. {title}", ""]
        rows = p.rows(aspect)
        if not rows:
            out += ["何も出なかった。コードから読めないのか、要らないのかは分からない。", ""]
            continue
        if aspect == "how":
            out += _lifecycle(p, rows)
            out += [head.replace("| 内容", "| 段階 | 誰が | どうする"), "|" + "---|" * 9]
            order = list(p.stages)
            rows = sorted(rows, key=lambda r: order.index(r["stage"]))
        else:
            out += [head.replace("| 内容", "| 区分 | 内容"), "|" + "---|" * 8]
        for r in rows:
            text = cell(p.mark(r) + (r.get("text") or r.get("action", "")))
            is_a = "proposal" not in r
            place = (
                f"{r['stage']} {p.stages[r['stage']]} | {cell(r['who'] or '—')}"
                if aspect == "how"
                else cell(" / ".join(x for x in (r["segment"], r["parameter"]) if x) or "—")
            )
            marks = f"{'A' if is_a else ''} | {'' if is_a else r['proposal']} | {p.agreed(r)}"
            out.append(f"| `{r['id']}` | {place} | {text} | {marks} | {cell(p.note(r))} | {v.refs(r)} |")
        out.append("")
    out += ["### 6. Why 何のために・どんな価値をもたらすか（推測）", ""]
    for w in p.content["whys"]:
        out.append(f"- {cell(v.say(w, w['text']))} {v.refs(w)}")
    return [*out, *([] if p.content["whys"] else ["事実からは決められなかった。"]), ""]


def _lifecycle(p: _Page, rows: list[dict]) -> list[str]:
    cell = atlas_unit.table_cell
    count = {s: Counter(p.cls(r) for r in rows if r["stage"] == s) for s in p.stages}
    out = ["ライフサイクルのどの段階が見えているか。破線は、事実も候補も無い段階。", ""]
    lines: list[str] = []
    for s, title in p.stages.items():
        n = count[s]
        cls = "b" if n["B"] else "a" if n["A"] else "c" if n["C"] else "none"
        nums = "・".join(f"{k} {n[k]}" for k in CLASSES if n[k]) or "何も無い"
        lines.append(f'  l{s}["<b>{s} {title}</b><br/>{nums}"]:::{cls}')
    order = list(p.stages)
    for at in range(0, len(order), STAGES_PER_ROW):  # 1 列に並べると字が読めないので、段に分ける
        links = " --> ".join(f"l{s}" for s in order[at : at + STAGES_PER_ROW])
        out += _block(["flowchart LR", *lines[at : at + STAGES_PER_ROW], f"  {links}"])
    empty = [title for s, title in p.stages.items() if not count[s]]
    if empty:
        out += [f"何も無い段階: {'、'.join(empty)}。要らないのか、見落としなのかを人に確かめる。", ""]
    who = Counter(r["who"] or "（不明）" for r in rows)
    if len(who) > 1:  # 誰が・どの段階で、の抜けは表のほうが見つけやすい
        names = [w for w, _ in sorted(who.items(), key=lambda kv: (-kv[1], kv[0]))]
        rest = names[MAX_COLUMNS:]
        names = names[:MAX_COLUMNS]
        out += ["誰が、どの段階に関わるか（空白が、まだ想定していない組み合わせ）。", ""]
        if rest:
            out += [f"件数の多い {MAX_COLUMNS} 者だけを並べる。ほか: {cell('、'.join(rest))}。", ""]
        out += ["| 段階 | " + " | ".join(cell(w) for w in names) + " |", "|---|" + "---|" * len(names)]
        for s, title in p.stages.items():
            cols = []
            for w in names:
                n = Counter(p.cls(r) for r in rows if r["stage"] == s and (r["who"] or "（不明）") == w)
                cols.append("・".join(f"{k} {n[k]}" for k in CLASSES if n[k]))
            out.append(f"| {title} | " + " | ".join(cols) + " |")
        out.append("")
    return out


def _segments(p: _Page) -> list[str]:
    cell = atlas_unit.table_cell
    found: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for r in [*p.content["entries"], *p.content["candidates"]]:
        found[(r["aspect"], r["segment"], r["parameter"])].add(p.cls(r))
    out = [
        "## 区分・パラメータの表",
        "",
        "想定を広げるのに使った切り口。( ) の中は、その値を扱った要素の仕様分類で、「未」はまだ何も書いていない値。"
        "次に見直すときは、「未」と、採らなかった区分から見る。",
        "",
        "| 観点 | 区分 | 採否 | パラメータ | 理由 |",
        "|---|---|---|---|---|",
    ]
    for s in p.content["segments"]:
        params = []
        for x in s["parameters"]:
            got = "".join(sorted(found.get((s["aspect"], s["segment"], x), set())))
            params.append(f"{x} ({got or '未'})" if s["adopted"] else x)
        cols = [ASPECTS[s["aspect"]].split()[0], s["segment"], "○" if s["adopted"] else "—", "、".join(params) or "—"]
        out.append("| " + " | ".join(cell(x) for x in (*cols, s["reason"] or "—")) + " |")
    return [*out, ""]


def _agreements(p: _Page) -> list[str]:
    cell = atlas_unit.table_cell
    waiting = sum(x["id"] not in p.agreements for x in p.content["candidates"])
    out = [
        "## 合意の記録",
        "",
        f"候補 {len(p.content['candidates'])} 件のうち {waiting} 件が合意待ち。決めたら、人の名前と理由を付けて残す"
        "（分析を作り直しても消えない）。",
        "",
        "```bash",
        "python3 codebase-atlas/tool/tools/atlas_run.py agree <ID> A|B|C --by user:<名前> --reason '<合意の理由>'",
        "```",
        "",
    ]
    lost = [a for _, a in sorted(p.moved.items())]
    if lost:
        out += [
            "前の合意のうち、いまの分析に同じ文の要素が無いもの（要るなら、いまの要素で合意し直す）:",
            "",
            "| ID | 合意 | 当時の文 | 理由 | 決めた人 |",
            "|---|---|---|---|---|",
        ]
        out += [
            f"| `{a['id']}` | {a['class']} | {cell(a['text'])} | {cell(a['reason'])} | {cell(a['by'])} |" for a in lost
        ]
        out.append("")
    return out


def render(
    v: Any,
    agreements: dict[str, dict],
    usecases: dict[str, str],
    front: list[str],
    cite: Callable[[str, dict], str],
    cited: list[str],
) -> list[str]:
    """章の行。v は atlas_analysis の _View、usecases は id → 名前（章があるものだけ）。"""
    p = _Page(v, agreements, usecases)
    lines = [*front, *v.banner(), *_intro(p), *_overview(p), *_candidate_map(p), *_candidate_table(p)]
    lines += [*_framework(p), *_segments(p), *_agreements(p), *v.dropped()]
    return [*lines, "## 引用した事実", "", *v.evidence(cited, CHAPTER, cite), ""]
