"""tools/atlas_analysis.py（ユースケース分析・コンポーネントと責務の分析・NLR 法）と analyze の単体テスト（#240）。

合成の題材（本の貸し出し）で、引用の無い要素・当てはまらない視点の要素を外して記録に残すこと、独立検証の結果を反映する
こと、対応表・依存の向き・コードグラフとの突き合わせを計算で出すこと、章が決定的で、引用がすべて台帳に解決すること、
古い分析と検証前の分析を完了のゲートが止めること、NLR 法の合意を人だけが書けて作り直しても残ることを確かめる。
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_analysis as aa  # noqa: E402
import atlas_cover  # noqa: E402
import atlas_human  # noqa: E402
import atlas_nlr  # noqa: E402
import atlas_run  # noqa: E402
import atlas_unit  # noqa: E402
import atlas_weight  # noqa: E402
from test_atlas_run import run  # noqa: E402
from test_atlas_unit import UnitPipelineCase  # noqa: E402

FILES = ["domain/loan.py", "app/lend.py", "web/api.py", "db/sql.py"]


def fact(n: int, path: str, claim: str, kind: str = "responsibility", part: str = "lib") -> dict:
    return {
        "id": f"F-{part}-{n:010x}",
        "kind": kind,
        "claim": claim,
        "refs": [{"path": path, "start": n, "end": n + 1}],
    }


FACTS = [
    fact(1, "domain/loan.py", "`Loan` は貸し出しの期限を持つ。"),
    fact(2, "domain/loan.py", "`Loan` は延長を 2 回までに限る。", "invariant"),
    fact(3, "app/lend.py", "`lend` は在庫を確かめてから `Loan` を作る。", "flow"),
    fact(4, "web/api.py", "`POST /loans` は `lend` を呼ぶ。", "api"),
    fact(5, "db/sql.py", "`SqlLoans` は `Loan` を保存する。"),
    fact(6, "domain/loan.py", "`Loan` は保存に `SqlLoans` を直接呼ぶ。", "dependency"),
    fact(7, "web/api.py", "`GET /health` は 200 を返す。", "api"),
]
F = {n: f["id"] for n, f in enumerate(FACTS, 1)}


def usecases() -> dict:
    return {
        "purpose": {"text": "本の貸し出しを扱う。", "facts": ["f1"]},
        "actors": [
            {"id": "member", "name": "利用者", "kind": "human", "description": "本を借りる人。", "facts": ["f4"]},
            {"id": "ghost", "name": "幽霊", "kind": "human", "description": "根拠なし。", "facts": []},
        ],
        "usecases": [
            {
                "id": "borrow",
                "name": "本を借りる",
                "group": "貸し出し",
                "level": "user-goal",
                "primary_actor": "member",
                "supporting_actors": ["ghost"],
                "goal": "手元に本を置く。",
                "trigger": "`POST /loans` を送る。",
                "preconditions": [{"text": "在庫がある。", "facts": ["f3"]}],
                "steps": [
                    {"from": "member", "to": "web", "action": "貸し出しを頼む; 急ぎ", "facts": ["f4"]},
                    {"from": "web", "to": "nowhere", "action": "占いをする", "facts": ["f99"]},
                    {"from": "web", "to": "lending", "action": "`Loan<T>` を作る", "facts": ["f3"]},
                ],
                "alternatives": [
                    {"step": 3, "condition": "在庫が無い", "handling": "断る", "facts": ["f3"]},
                    {"step": 2, "condition": "全体の失敗", "handling": "戻す", "facts": ["f3"]},
                ],
                "outcomes": [{"text": "期限が決まる。", "facts": ["f1"]}],
                "facts": ["f3", "f4"],
            },
            {
                "id": "extend-loan",
                "name": "期限を延ばす",
                "group": "貸し出し",
                "level": "user-goal",
                "primary_actor": "member",
                "supporting_actors": [],
                "goal": "長く借りる。",
                "trigger": "期限が近い。",
                "preconditions": [],
                "steps": [],
                "alternatives": [],
                "outcomes": [],
                "facts": ["f2"],
            },
        ],
        "relations": [
            {"from": "extend-loan", "to": "borrow", "kind": "extend", "facts": ["f2"]},
            {"from": "borrow", "to": "missing", "kind": "include", "facts": ["f2"]},
        ],
        "unknowns": ["延長は誰が決めるか"],
    }


def component(cid: str, name: str, path: str, layer: str, role: str, facts: list[str], group: str = "本体") -> dict:
    return {
        "id": cid,
        "name": name,
        "group": group,
        "responsibility": f"{name}を受け持つ。",
        "paths": [path],
        "layer": layer,
        "ddd_role": role,
        "rationale": "そう読める。",
        "facts": facts,
    }


def architecture(ddd: str = "applies", clean: str = "applies") -> dict:
    def rel(a: str, b: str, kind: str, label: str, facts: list[str]) -> dict:
        return {"from": a, "to": b, "kind": kind, "label": label, "facts": facts}

    return {
        "fit": [
            {"view": "clean-architecture", "verdict": clean, "reason": "層に分かれる。", "facts": ["f3"]},
            {"view": "ddd", "verdict": ddd, "reason": "業務の決まりを持つ。", "facts": ["f2"]},
        ],
        "components": [
            component("loan", "貸し出し", "domain/", "entities", "aggregate-root", ["f1", "f2"]),
            component("lending", "貸し出しの手順", "app/lend.py", "use-cases", "application-service", ["f3"]),
            component("web", "受け口", "web/", "interface-adapters", "none", ["f4"], "外側"),
            component("store", "保存", "no/such/", "frameworks", "repository", ["f5"], "外側"),
        ],
        "relations": [
            rel("lending", "loan", "creates", "作る", ["f3"]),
            rel("web", "lending", "uses", "呼ぶ", ["f4"]),
            rel("loan", "store", "uses", "直接保存", ["f6"]),
            rel("web", "nobody", "uses", "無い相手", ["f4"]),
        ],
        "contexts": [
            {
                "id": "lending-ctx",
                "name": "貸し出し",
                "subdomain": "core",
                "description": "借りる・返す。",
                "components": ["loan", "nobody"],
                "facts": ["f1"],
            },
            {
                "id": "storage-ctx",
                "name": "保存",
                "subdomain": "generic",
                "description": "残す。",
                "components": ["store"],
                "facts": ["f5"],
            },
        ],
        "context_relations": [
            {"from": "lending-ctx", "to": "storage-ctx", "pattern": "unclear", "label": "保存する", "facts": ["f6"]}
        ],
        "aggregates": [
            {
                "root": "`Loan`",
                "context": "lending-ctx",
                "members": ["`Loan`", "`Term<T>`"],
                "invariants": [{"text": "延長は 2 回まで。", "facts": ["f2"]}],
                "facts": ["f1"],
            }
        ],
        "terms": [{"term": "延長", "meaning": "期限を延ばす。", "context": "lending-ctx", "facts": ["f2"]}],
        "observations": [
            {"kind": "risk", "text": "`Loan` が保存を直接呼ぶ。", "facts": ["f6"]},
            {"kind": "strength", "text": "根拠なし。", "facts": []},
        ],
    }


def candidate(cid: str, aspect: str, segment: str, parameter: str, text: str, **extra) -> dict:
    row = {
        "id": cid,
        "aspect": aspect,
        "segment": segment,
        "parameter": parameter,
        "stage": "",
        "who": "",
        "text": text,
        "scene": "窓口が混む。",
        "question": "どうするか。",
        "proposal": "B",
        "reason": "起こりうる。",
        "impact": "medium",
        "usecases": ["borrow", "nowhere"],
        "facts": ["f3"],
    }
    return {**row, **extra}


def nlr() -> dict:
    def entry(eid: str, aspect: str, segment: str, parameter: str, facts: list[str]) -> dict:
        row = {"id": eid, "aspect": aspect, "segment": segment, "parameter": parameter}
        return {**row, "text": f"{parameter}が使う。", "facts": facts}

    def segment(aspect: str, name: str, adopted: bool, parameters: list[str]) -> dict:
        return {"aspect": aspect, "segment": name, "adopted": adopted, "parameters": parameters, "reason": "見た。"}

    return {
        "kind": "service",
        "product": {"text": "本を貸す。", "facts": ["f3"]},
        "whys": [{"text": "読む機会を増やす。", "facts": ["f1"]}, {"text": "根拠なし。", "facts": []}],
        "segments": [
            segment("when", "運用状況", True, ["平常時", "災害時"]),
            segment("who", "利用者", False, ["会員", "子ども", "館員"]),
            segment("who", "利き腕", False, ["左", "右"]),
        ],
        "entries": [entry("member", "who", "利用者", "会員", ["f4"]), entry("ghost", "who", "利用者", "幽霊", ["f99"])],
        "hows": [
            {"id": "lend", "stage": "E1", "who": "会員", "action": "本を借りる。", "facts": ["f3"]},
            {"id": "ship", "stage": "R", "who": "会員", "action": "捨てる。", "facts": ["f3"]},
        ],
        "candidates": [
            candidate("children", "who", "利用者", "子ども", "子どもが 1 人で借りる。", impact="high"),
            candidate("disaster", "when", "運用状況", "災害時", "災害で返せない。", proposal="C"),
            candidate("migrate", "how", "", "", "前のシステムから記録を移す。", stage="G", who="館員"),
            candidate("no-stage", "how", "", "", "段階が無い。"),
            candidate("member", "who", "利用者", "会員", "id が重なる。"),
        ],
    }


BUILD = {"usecases": usecases, "architecture": architecture, "nlr": nlr}


ALIASES = {f"f{n}": i for n, i in F.items()}


def record(lens: str, content: dict, facts: list[dict] | None = None, **extra) -> dict:
    facts = facts or FACTS
    clean, dropped = aa.normalize(lens, content, facts, ALIASES)
    given = {"shown": len(facts), "source_commit": "abc", "model": "m", "context_sha256": "x", **extra}
    return aa.make_record(lens, clean, dropped, facts, **given)


def chapters(records: dict[str, dict], facts: list[dict] | None = None) -> dict[str, str]:
    return atlas_human.render(facts or FACTS, [], None, [], Counter(), atlas_run.make_id, None, analysis=records)


class NormalizeTest(unittest.TestCase):
    def test_uncited_elements_are_dropped_and_reported(self):
        out, dropped = aa.normalize("usecases", usecases(), FACTS, ALIASES)
        self.assertEqual([a["id"] for a in out["actors"]], ["member"])
        borrow = out["usecases"][0]
        self.assertEqual(borrow["supporting_actors"], [])
        self.assertEqual([s["action"] for s in borrow["steps"]], ["貸し出しを頼む; 急ぎ", "`Loan<T>` を作る"])
        # 手順が減っても、分岐は同じ手順を指す。外した手順の分岐は全体のものになる
        self.assertEqual([a["step"] for a in borrow["alternatives"]], [2, 0])
        self.assertEqual([(r["from"], r["to"]) for r in out["relations"]], [("extend-loan", "borrow")])
        self.assertEqual({d["key"] for d in dropped}, {"actor:ghost", "step:borrow:2", "rel:borrow>missing"})
        self.assertEqual(out["purpose"]["facts"], [F[1]])  # 番号は台帳の ID に直す

    def test_normalize_is_idempotent(self):
        for lens, make in BUILD.items():
            once, _ = aa.normalize(lens, make(), FACTS, ALIASES)
            self.assertEqual(aa.normalize(lens, once, FACTS), (once, []))

    def test_a_view_that_does_not_fit_keeps_no_elements(self):
        out, dropped = aa.normalize("architecture", architecture("not-applicable", "not-applicable"), FACTS, ALIASES)
        self.assertEqual({(c["layer"], c["ddd_role"]) for c in out["components"]}, {("none", "none")})
        self.assertEqual((out["contexts"], out["aggregates"], out["context_relations"]), ([], [], []))
        self.assertTrue(any(d["key"].startswith("agg:") for d in dropped))
        self.assertEqual(out["terms"][0]["context"], "")  # 用語は残る

    def test_paths_that_match_no_fact_fall_back_to_the_cited_files(self):
        out, _ = aa.normalize("architecture", architecture(), FACTS, ALIASES)
        self.assertEqual({c["id"]: c["paths"] for c in out["components"]}["store"], ["db/sql.py"])

    def test_fact_numbers_written_in_sentences_become_ids(self):
        self.assertEqual(aa.name_facts("f1 と f10 と `f1` と xf1", ALIASES), f"{F[1]} と f10 と `f1` と xf1")
        self.assertEqual(aa.name_facts({"paths": ["src/f1.c"]}, ALIASES), {"paths": ["src/f1.c"]})
        content = usecases()
        content["usecases"][0]["goal"] = "f2 のため。"
        self.assertEqual(
            aa.normalize("usecases", content, FACTS, ALIASES)[0]["usecases"][0]["goal"], f"{F[2]} のため。"
        )

    def test_bad_shape_and_nothing_left_are_errors(self):
        with self.assertRaises(aa.AnalysisError):
            aa.normalize("usecases", {"actors": []}, FACTS)
        with self.assertRaises(aa.AnalysisError):
            aa.normalize("usecases", usecases(), FACTS, {})  # 番号が 1 つも解決しない


class VerdictTest(unittest.TestCase):
    def test_unsupported_is_dropped_with_reason_and_overreach_is_marked(self):
        content, _ = aa.normalize("usecases", usecases(), FACTS, ALIASES)
        results = [{"key": k, "verdict": "supported", "reason": ""} for k, _, _ in aa.statements("usecases", content)]
        for r in results:
            if r["key"] == "step:borrow:2":
                r.update(verdict="unsupported", reason="作るとは書いていない")
            if r["key"] == "uc:borrow":
                r.update(verdict="overreach", reason="目的は推測")
        out, dropped, missing = aa.apply_verdicts("usecases", content, {"results": results[:-1]}, FACTS)
        self.assertEqual(len(out["usecases"][0]["steps"]), 1)
        self.assertEqual(out["usecases"][0]["check"], "目的は推測")
        self.assertEqual(dropped[0]["reason"], "独立検証で支えられなかった: 作るとは書いていない")
        self.assertEqual(missing, [results[-1]["key"]])
        self.assertEqual(aa.normalize("usecases", out, FACTS), (out, []))

    def test_statement_keys_are_unique_and_context_holds_only_cited_facts(self):
        for lens, make in BUILD.items():
            clean, _ = aa.normalize(lens, make(), FACTS, ALIASES)
            keys = [k for k, _, _ in aa.statements(lens, clean)]
            self.assertEqual(len(keys), len(set(keys)))
            text, _ = aa.verify_context(lens, clean, FACTS, set(keys))
            self.assertNotIn("GET /health", text)

    def verdicts(self, lens: str, content: dict, wrong: dict[str, str]) -> dict:
        rows = [k for k, _, _ in aa.statements(lens, content)]
        return {"results": [{"key": k, "verdict": wrong.get(k, "supported"), "reason": f"理由 {k}"} for k in rows]}

    def test_any_single_verdict_leaves_a_record_the_gate_accepts_and_shows_its_reason(self):
        for lens, make in BUILD.items():
            content, _ = aa.normalize(lens, make(), FACTS, ALIASES)
            for key, _, _ in aa.statements(lens, content):
                for verdict in ("unsupported", "overreach"):
                    if (key, verdict) == ("actor:member", "unsupported"):
                        continue  # 唯一の主アクターが消えると、ユースケースが残らない（作り直しになる）
                    given = self.verdicts(lens, content, {key: verdict})
                    out, dropped, _ = aa.apply_verdicts(lens, content, given, FACTS)
                    r = record(lens, out, verified={"model": "m", "unchecked": []})
                    r = aa.seal({**r, "dropped": dropped})
                    self.assertEqual(aa.record_problems(lens, r, FACTS, True, True), [], key)
                    text = "\n".join(v for k, v in chapters({lens: r}).items() if re.search(r"/(08|09|10)-", k))
                    self.assertIn(f"理由 {key}", text, f"{verdict} {key}")

    def test_reasons_stay_with_their_own_element(self):
        content = usecases()
        content["usecases"][0]["steps"][2]["action"] = content["usecases"][0]["steps"][0]["action"]
        content, _ = aa.normalize("usecases", content, FACTS, ALIASES)
        wrong = {"step:borrow:1": "unsupported", "step:borrow:2": "unsupported"}
        _, dropped, _ = aa.apply_verdicts("usecases", content, self.verdicts("usecases", content, wrong), FACTS)
        for d in dropped:
            self.assertIn(f"理由 {d['key']}", d["reason"])

    def test_a_view_without_support_is_not_applied(self):
        content = architecture()
        content["fit"][1]["facts"] = []
        out, dropped = aa.normalize("architecture", content, FACTS, ALIASES)
        self.assertEqual((out["fit"][1]["verdict"], out["contexts"]), ("not-applicable", []))
        self.assertIn("fit:ddd", {d["key"] for d in dropped})
        content, _ = aa.normalize("architecture", architecture(), FACTS, ALIASES)
        given = self.verdicts("architecture", content, {"fit:ddd": "unsupported"})
        out, dropped, _ = aa.apply_verdicts("architecture", content, given, FACTS)
        self.assertEqual(out["aggregates"], [])
        self.assertTrue(any(d["key"].startswith("agg:") for d in dropped))


class ComputedTest(unittest.TestCase):
    def test_component_of_prefers_the_longest_path(self):
        comps = [{"id": "a", "paths": ["src/"]}, {"id": "b", "paths": ["src/net/", "src/x.c"]}]
        self.assertEqual(
            [aa.component_of(p, comps) for p in ("src/net/a.c", "src/x.c", "src/x.cc", "lib/a")], list("bba") + [""]
        )

    def test_dependency_rule_reads_relations_and_the_code_graph(self):
        content = architecture()
        clean, _ = aa.normalize("architecture", content, FACTS, ALIASES)
        edges = aa.component_edges(
            Counter(
                {("web/api.py", "app/lend.py"): 3, ("app/lend.py", "web/api.py"): 1, ("domain/loan.py", "db/sql.py"): 2}
            ),
            clean["components"],
        )
        self.assertIn(["lending", "web", 1], edges)
        text = chapters({"architecture": record("architecture", content, code_edges=edges)})[aa.ARCHITECTURE]
        self.assertIn("内側から外側へ向く依存が 2 組ある", text)
        self.assertIn("コードグラフの参照 1", text)  # 分析が挙げていない逆向きも、コードから見つける
        self.assertIn("### コードにはあるが、分析が挙げていない依存", text)
        self.assertRegex(text, r"-\.->\|\"作る\"\|")  # コードグラフに無い関係は点線
        self.assertIn("stroke:#c53030", text)

    def test_facts_are_taken_from_every_file_when_over_budget(self):
        many = [fact(n, "big.py", "長い主張 " * 10) for n in range(100, 200)] + [fact(1, "small.py", "小さい")]
        chosen = aa.select_facts(many, "usecases", 400)
        self.assertLess(len(chosen), 100)
        self.assertIn("small.py", {f["refs"][0]["path"] for f in chosen})
        body, aliases, _ = aa.build_context("usecases", many, [], [], 1000)
        self.assertIn(f"{len(many) - len(aliases)} 件は渡していない", body)


class ChapterTest(unittest.TestCase):
    def records(self) -> dict[str, dict]:
        return {"usecases": record("usecases", usecases()), "architecture": record("architecture", architecture())}

    def test_chapters_are_deterministic_and_references_resolve(self):
        a, b = chapters(self.records()), chapters(self.records(), list(reversed(FACTS)))
        self.assertEqual(a, b)
        self.assertIn(f"{aa.USECASE_DIR}/borrow.md", a)
        for rel in (aa.USECASES, aa.ARCHITECTURE, f"{aa.USECASE_DIR}/borrow.md"):
            self.assertLessEqual(set(re.findall(r"\[\[(F-[^\]]+)\]\]", a[rel])), set(F.values()))
        self.assertIn("08-usecases.md", a[atlas_human.ENTRY])
        self.assertNotIn(aa.USECASES, chapters({}))

    def test_usecase_chapters_show_the_diagrams_and_the_computed_tables(self):
        out = chapters(self.records())
        text, detail = out[aa.USECASES], out[f"{aa.USECASE_DIR}/borrow.md"]
        self.assertIn("この章は解釈です", text)
        self.assertIn("flowchart LR", text)
        self.assertIn(". 拡張する .->", text)
        self.assertIn("| 本を借りる | ● 1 | ● 1 | ● 1 |", text)  # 事実の根拠のファイルから出す対応表
        self.assertIn("API の事実 2 件のうち 1 件は、どのユースケースの根拠にもなっていない", text)
        self.assertIn("sequenceDiagram", detail)
        self.assertIn("貸し出しを頼む； 急ぎ", detail)  # ; は文の区切りなので全角に
        self.assertIn("opt 在庫が無い", detail)
        self.assertIn("分岐・失敗", detail)
        self.assertIn("Loan＜T＞", detail)

    def test_architecture_chapter_shows_both_views_or_says_why_not(self):
        text = chapters(self.records())[aa.ARCHITECTURE]
        for want in ("## 層の図", "## コンテキストマップ", "classDiagram", "集約ルート", "## 用語", "延長は 2 回まで"):
            self.assertIn(want, text)
        text = chapters({"architecture": record("architecture", architecture("not-applicable", "not-applicable"))})
        text = text[aa.ARCHITECTURE]
        for gone in ("## 層の図", "## コンテキストマップ", "classDiagram", "| 層 |"):
            self.assertNotIn(gone, text)
        self.assertIn("**当てはまらない**", text)
        self.assertIn("## コンポーネントの地図", text)

    def test_many_components_are_split_into_smaller_diagrams(self):
        content = architecture()
        for n in range(12):
            content["components"].append(
                component(f"extra-{n}", f"部品{n}", "web/", "none", "none", ["f4"], f"まとまり{n % 3}")
            )
        text = chapters({"architecture": record("architecture", content)})[aa.ARCHITECTURE]
        self.assertIn("まとまりどうしの関係", text)
        self.assertIn(":::weak", text)

    def test_changed_and_disputed_facts_are_marked(self):
        records = self.records()
        changed = [f for f in FACTS if f["id"] != F[2]] + [{**FACTS[1], "claim": "延長は 3 回まで。"}]
        text = chapters(records, changed)[aa.ARCHITECTURE]
        self.assertIn("〔根拠が変わった〕", text)
        gone = [f for f in FACTS if f["id"] != F[2]]
        text = chapters(records, gone)[aa.ARCHITECTURE]
        self.assertNotIn(f"[[{F[2]}]]", text)  # 無くなった事実への参照は残さない
        self.assertEqual(aa.record_problems("architecture", records["architecture"], gone, False, True), [])
        found = aa.record_problems("architecture", records["architecture"], gone, True, True)
        self.assertTrue(any("変わりました" in p for p in found))
        self.assertTrue(any("独立検証の前" in p for p in found))

    def test_a_hand_edited_or_broken_record_is_a_problem(self):
        good = self.records()["usecases"]
        self.assertEqual(aa.record_problems("usecases", good, FACTS, False, False), [])
        r = copy.deepcopy(good)
        r["content"]["usecases"][0]["goal"] = "別の目的。"
        self.assertIn("手で直されています", aa.record_problems("usecases", r, FACTS, False, False)[0])
        r = copy.deepcopy(good)
        r["content"]["usecases"][1]["facts"] = ["F-lib-ffffffffff"]
        self.assertTrue(aa.record_problems("usecases", aa.seal(r), FACTS, False, False))
        for key in aa.ENVELOPE:
            r = aa.seal({k: v for k, v in good.items() if k != key})
            self.assertTrue(aa.record_problems("usecases", r, FACTS, False, False), key)

    def test_losing_a_fact_nobody_cited_is_not_a_problem(self):
        content = architecture()
        content["components"][0]["paths"] = ["domain/", "extra/x.py"]
        r = record("architecture", content, [*FACTS, fact(9, "extra/x.py", "使わない。")])
        self.assertEqual(aa.record_problems("architecture", r, FACTS, True, False), [])

    def test_odd_names_still_make_drawable_diagrams(self):
        content = architecture()
        content["components"][0].update(name="`", group="")
        content["aggregates"].append({**content["aggregates"][0], "context": "storage-ctx", "members": ["`"]})
        text = chapters({"architecture": record("architecture", content)})[aa.ARCHITECTURE]
        self.assertNotIn('[""]', text)
        self.assertNotIn("<<", text)  # 注釈は英数字しか描けない
        self.assertEqual(text.count("（集約ルート）"), 2)


class NlrTest(unittest.TestCase):
    def content(self) -> dict:
        return aa.normalize("nlr", nlr(), FACTS, ALIASES)[0]

    def chapter(self, agreements: dict | None = None, content: dict | None = None) -> str:
        records = {"nlr": record("nlr", content or nlr()), "usecases": record("usecases", usecases())}
        out = atlas_human.render(
            FACTS, [], None, [], Counter(), atlas_run.make_id, None, analysis=records, agreements=agreements
        )
        self.assertIn("10-nlr.md", out[atlas_human.ENTRY])
        return out[atlas_nlr.CHAPTER]

    def agreed(self, cid: str, cls: str = "B") -> dict:
        row = atlas_nlr.items(self.content())[cid]
        return {cid: atlas_nlr.agreement(row, cls, "春に対応する", "user:mori", "2026-12-22T00:00:00Z")}

    def test_bad_rows_are_dropped_and_the_segment_table_is_completed(self):
        out, dropped = aa.normalize("nlr", nlr(), FACTS, ALIASES)
        self.assertEqual([x["id"] for x in out["candidates"]], ["children", "disaster", "migrate"])
        self.assertEqual([h["id"] for h in out["hows"]], ["lend"])  # R（廃棄）は機器の段階
        self.assertEqual(
            {d["key"] for d in dropped}, {"entry:ghost", "how:ship", "cand:no-stage", "cand:member", "why:2"}
        )
        table = {s["segment"]: s for s in out["segments"]}
        self.assertTrue(table["利用者"]["adopted"])  # 使っている区分は、採らないと答えていても採る
        self.assertFalse(table["利き腕"]["adopted"])

    def test_the_verifier_sees_uncited_facts_that_may_already_cover_a_candidate(self):
        content = self.content()
        facts = [*FACTS, fact(8, "web/kids.py", "子どもが借りるときは保護者の同意を求める。", "invariant")]
        text, _ = aa.verify_context("nlr", content, facts, {"cand:children"})
        self.assertIn("保護者の同意", text)
        self.assertRegex(text, r"cand:children \| .* \| f0001 \| 近い事実: f0002")
        self.assertNotIn("近い事実", aa.verify_context("nlr", content, facts, {"entry:member"})[0])
        self.assertIn("近い事実", aa.verify_prompt("nlr"))
        self.assertNotIn("近い事実", aa.verify_prompt("usecases"))

    def test_chapter_keeps_facts_candidates_and_agreements_apart(self):
        text = self.chapter()
        self.assertEqual(text, self.chapter())
        self.assertIn(atlas_nlr.SOURCE_URL, text)
        self.assertIn("実装に無いという意味ではない", text)
        self.assertRegex(text, r"\| `member` \| .* \| A \|  \| — \|")
        self.assertRegex(text, r"\| `children` \| .* \|  \| B \| 合意待ち \|")
        self.assertIn("候補 3 件のうち 3 件が合意待ち", text)
        self.assertIn("平常時 (未)、災害時 (C)", text)  # 扱っていない値を計算で出す
        self.assertIn("何も無い段階: 開発中、テスト", text)
        self.assertIn("| 移行 |  | B 1 |", text)  # 段階 × 誰が
        self.assertIn("[本を借りる](08-usecases/borrow.md)", text)
        self.assertNotIn("nowhere", text)

    def test_agreement_changes_the_class_and_survives_a_new_analysis(self):
        a = self.agreed("children", "A")
        text = self.chapter(a)
        self.assertIn("**A**", text)
        self.assertIn("春に対応する（user:mori・2026-12-22）", text)
        self.assertIn("候補 3 件のうち 2 件が合意待ち", text)
        changed = nlr()
        changed["candidates"][0]["text"] = "子どもが親の名前で借りる。"
        text = self.chapter(a, changed)  # 文が変われば、合意は移さない（id の使い回しかもしれない）
        self.assertIn("合意待ち（文が変わった）", text)
        self.assertIn("候補 3 件のうち 3 件が合意待ち", text)
        self.assertNotIn("**A**", text)
        self.assertIn("| `children` | A | 子どもが 1 人で借りる。 |", text)
        del changed["candidates"][0]
        text = self.chapter(a, changed)
        self.assertIn("いまの分析に同じ文の要素が無いもの", text)
        self.assertIn("子どもが 1 人で借りる。", text)

    def test_a_candidate_the_verifier_doubts_is_labelled_in_its_own_words(self):
        content = nlr()
        content["candidates"][0]["check"] = "同意の仕組みがある"
        text = self.chapter(content=content)
        self.assertIn(f"{atlas_nlr.PARTLY}子どもが 1 人で借りる。", text)
        self.assertIn("（検証役: 同意の仕組みがある）", text)

    def test_only_people_can_agree(self):
        good = self.agreed("children")["children"]
        self.assertEqual(atlas_nlr.agreement_problems(good, "x"), [])
        for key, value in (
            ("by", "bot:claude"),
            ("by", ""),
            ("class", "D"),
            ("reason", " "),
            ("id", ""),
            ("id", 5),
            ("class", []),
        ):
            self.assertTrue(atlas_nlr.agreement_problems({**good, key: value}, "x"), key)

    def test_no_candidates_is_not_reported_as_complete(self):
        content = nlr()
        content["candidates"] = []
        self.assertIn("抜け漏れが無いことを示すものではない", self.chapter(content=content))


FAKE = """
import json, os, re, sys
from pathlib import Path
argv = sys.argv[1:]
stdin = sys.stdin.read()
schema = json.loads(argv[argv.index("--json-schema") + 1])
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": argv, "stdin": stdin}) + "\\n")
result = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.5}
result["usage"] = {"input_tokens": 1}
if "results" in schema["properties"]:
    keys = re.findall(r"^([a-z]+(?::[^ |]+)*) \\|", stdin.split("# 確かめる要素")[1], re.M)
    bad = os.environ.get("FAKE_BAD", "")
    skip = os.environ.get("FAKE_SKIP", "")
    result["structured_output"] = {"results": [
        {"key": k, "verdict": "unsupported" if k == bad else "supported", "reason": "x"} for k in keys if k != skip]}
elif list(schema["properties"]) == ["facts"]:
    replies = Path(os.environ["FAKE_COVER"])  # 呼ばれるたびに 1 行ずつ返す
    first, _, rest = replies.read_text("utf-8").partition("\\n")
    replies.write_text(rest, encoding="utf-8", newline="\\n")
    result["structured_output"] = {"facts": json.loads(first)}
elif "heavy" in schema["properties"]:
    result["structured_output"] = json.loads(os.environ["FAKE_HEAVY"])
elif "usecases" in schema["properties"]:
    result["structured_output"] = json.loads(os.environ["FAKE_USECASES"])
elif "candidates" in schema["properties"]:
    result["structured_output"] = json.loads(os.environ["FAKE_NLR"])
elif "components" in schema["properties"]:
    result["structured_output"] = json.loads(os.environ["FAKE_ARCHITECTURE"])
else:
    result["structured_output"] = json.loads(os.environ["FAKE_OUTPUT"])
if os.environ.get("FAKE_LIMIT") and "claims" not in schema["properties"]:
    result = {"type": "result", "is_error": True, "result": "You've hit your session limit", "usage": {}}
print(json.dumps(result))
"""


def small(content: dict) -> dict:
    """台帳の事実が 1 件（f1）だけの題材に合わせる。"""
    return json.loads(re.sub(r'"f\d+"', '"f0001"', json.dumps(content, ensure_ascii=False)))


class CoverTest(unittest.TestCase):
    def facts(self, n: int) -> list[dict]:
        ref = [{"path": "src/a.py", "start": 1, "end": 2}]
        return [
            {"id": f"F-{i}", "kind": "note", "claim": f"事実 {i}", "refs": ref, "breaks": "state", "rank": i}
            for i in range(1, n + 1)
        ]

    def test_every_batch_is_asked_and_only_the_unanswered_again(self):
        bodies = []

        def ask(body: str) -> dict:
            bodies.append(body)
            numbers = re.findall(r"(?m)^(f\d+) ", body)
            answered = numbers if "f0001" not in numbers or len(bodies) > 1 else numbers[1:]
            return {"facts": [{"fact": a, "verdict": "add"} for a in answered]}

        facts = self.facts(6)
        one = atlas_unit.approx_tokens(f"f0001 {atlas_cover.text_of(facts[0])}\n")
        got = atlas_cover.check("課題", "答え", facts, one * 3, ask)
        self.assertEqual(got, {f["id"]: "add" for f in facts})
        self.assertEqual([len(re.findall(r"(?m)^f\d+ ", b)) for b in bodies], [3, 1, 3])

    def test_report_shows_only_what_is_missing_and_what_was_not_looked_at(self):
        facts = self.facts(3)
        text = atlas_cover.report(facts, {"F-1": "add", "F-2": "in"}, 4)
        self.assertIn("[[F-1]]", text)
        self.assertNotIn("F-2", text)
        self.assertNotIn("F-3", text)
        self.assertIn("1 件は、聞き直しても", text)
        self.assertIn("まだ見ていない事実が 4 件", text)


class AnalyzeFlowTest(UnitPipelineCase):
    def setUp(self) -> None:
        super().setUp()
        (self.tmp / "fake_claude.py").write_text(FAKE, encoding="utf-8")
        os.environ["FAKE_USECASES"] = json.dumps(small(usecases()))
        os.environ["FAKE_NLR"] = json.dumps(small(nlr()))
        os.environ["FAKE_ARCHITECTURE"] = json.dumps(small(architecture()))
        for key in ("FAKE_BAD", "FAKE_SKIP", "FAKE_LIMIT"):
            os.environ[key] = ""
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        self.cfg = atlas_run.load_config(self.repo)

    def record(self, lens: str = "usecases") -> dict:
        return json.loads((self.repo / aa.path_of(lens)).read_text("utf-8"))

    def problems(self, finish: bool) -> list[str]:
        cfg = {**self.cfg, "ATLAS_ANALYSIS": "architecture usecases nlr"}
        return atlas_run.analysis_problems(self.repo, cfg, atlas_run.read_ledger(self.repo), finish)

    def analyze(self, *argv: str) -> tuple[int, str, str]:
        return self.r("analyze", *argv)

    def test_analyze_all_writes_commits_and_passes_the_gate(self):
        self.assertEqual(len(self.problems(True)), 3)  # 求めた視点がまだ無い
        before = len(self.log.read_text("utf-8").splitlines())
        rc, _, err = self.analyze("all")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.log.read_text("utf-8").splitlines()) - before, 6)  # 視点ごとに分析と検証
        self.assertEqual(atlas_run.git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(self.problems(True), [])
        self.assertEqual(atlas_run.gate_problems(self.repo, self.cfg, "milestone"), [])
        self.assertTrue((self.repo / aa.USECASES).is_file())
        # 分析役にも検証役にも道具を持たせない
        for line in self.log.read_text("utf-8").splitlines()[before:]:
            argv = json.loads(line)["argv"]
            self.assertEqual(argv[argv.index("--tools") + 1], "")
        rc, out, _ = self.analyze("all")
        self.assertIn("skip usecases", out)
        rc, out, _ = run("units", "report", "--repo", str(self.repo))
        self.assertEqual(json.loads(out)["analysis"]["calls"], 6)

    def test_weigh_puts_the_chosen_facts_first_and_looks_at_each_fact_once(self):
        os.environ["FAKE_HEAVY"] = json.dumps({"heavy": [{"fact": "f0001", "breaks": "state"}]})
        fid = atlas_run.read_ledger(self.repo)[0]["id"]
        self.assertFalse((self.repo / atlas_human.FIRST).exists())
        rc, out, err = self.r("weigh")
        self.assertEqual(rc, 0, err)
        self.assertIn("1 / 1 件", out)
        self.assertEqual(atlas_run.git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(atlas_run.gate_problems(self.repo, self.cfg, "milestone"), [])
        self.assertIn(f"[[{fid}]]", (self.repo / atlas_human.FIRST).read_text("utf-8"))
        before = len(self.log.read_text("utf-8").splitlines())
        self.assertEqual(self.r("weigh")[0], 0)
        self.assertEqual(len(self.log.read_text("utf-8").splitlines()), before)  # 見た事実は見直さない
        path = self.repo / atlas_weight.WEIGHTS
        path.write_text(path.read_text("utf-8").replace('"state"', '"all"'), encoding="utf-8")
        self.assertTrue(any("G-WEIGHT" in p for p in atlas_run.gate_problems(self.repo, self.cfg, "milestone")))

    def test_merging_two_choices_leaves_one_row_and_a_clean_projection(self):
        os.environ["FAKE_HEAVY"] = json.dumps({"heavy": [{"fact": "f0001", "breaks": "state"}]})
        self.assertEqual(self.r("weigh")[0], 0)
        here = atlas_run.current_branch(self.repo)
        path = self.repo / atlas_weight.WEIGHTS
        text = path.read_text("utf-8")
        for branch, kind in (("other", "stuck"), (here, "contract")):
            atlas_run.git(self.repo, "switch", "-q", *(["-c", branch] if branch == "other" else [branch]))
            path.write_text(text.replace('"state"', f'"{kind}"'), encoding="utf-8")
            atlas_run.rebuild_human(self.repo)
            atlas_run.git(self.repo, "commit", "-qam", kind)
        with mock.patch.object(atlas_run, "mainline", return_value=here):
            atlas_run.merge_into_mainline(self.repo, self.cfg, "other", "merge")
        self.assertEqual(path.read_text("utf-8").count("\n"), 1)
        self.assertIn('"contract"', path.read_text("utf-8"))
        self.assertEqual(atlas_run.human_problems(self.repo), [])
        self.assertEqual(atlas_run.git(self.repo, "status", "--porcelain"), "")

    def test_weigh_stops_at_the_limit_and_refuses_numbers_not_in_the_list(self):
        os.environ["FAKE_HEAVY"] = json.dumps({"heavy": [{"fact": "f0009", "breaks": "state"}]})
        rc, _, err = self.r("weigh")
        self.assertEqual(rc, atlas_run.EXIT_INVALID, err)
        self.assertFalse((self.repo / atlas_weight.WEIGHTS).exists())
        os.environ["FAKE_LIMIT"] = "1"
        rc, _, err = self.r("weigh")
        self.assertEqual(rc, atlas_run.EXIT_PAUSED, err)
        self.assertIn("weigh で続ける", err)

    def cover(self, *replies: list, answer: str = "- 答え", more: tuple = ()) -> tuple[int, str, str]:
        (self.tmp / "replies").write_text("\n".join(map(json.dumps, replies)), encoding="utf-8", newline="\n")
        (self.tmp / "task.md").write_text("約束を全部挙げる", encoding="utf-8", newline="\n")
        (self.tmp / "answer.md").write_text(answer, encoding="utf-8", newline="\n")
        os.environ["FAKE_COVER"] = str(self.tmp / "replies")
        return self.r("cover", "--task", str(self.tmp / "task.md"), "--answer", str(self.tmp / "answer.md"), *more)

    def test_cover_lists_what_the_answer_lacks_and_leaves_the_repository_alone(self):
        rc, _, err = self.cover()
        self.assertEqual(rc, 2, err)  # 先に weigh が要る
        self.assertIn("weigh", err)
        os.environ["FAKE_HEAVY"] = json.dumps({"heavy": [{"fact": "f0001", "breaks": "state"}]})
        self.assertEqual(self.r("weigh")[0], 0)
        fact = atlas_run.read_ledger(self.repo)[0]
        head = atlas_run.git(self.repo, "rev-parse", "HEAD")
        rc, out, err = self.cover([{"fact": "f0001", "verdict": "add"}])
        self.assertEqual(rc, 0, err)
        self.assertIn(f"[[{fact['id']}]]", out)
        self.assertIn(f"{fact['refs'][0]['path']}:{fact['refs'][0]['start']}", out)
        sent = json.loads(self.log.read_text("utf-8").splitlines()[-1])
        self.assertEqual(sent["argv"][sent["argv"].index("--tools") + 1], "")
        for part in ("約束を全部挙げる", "- 答え", fact["claim"]):
            self.assertIn(part, sent["stdin"])
        rc, out, err = self.cover([{"fact": "f0001", "verdict": "in"}])
        self.assertEqual(rc, 0, err)
        self.assertNotIn(fact["id"], out)
        self.assertEqual(atlas_run.git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(atlas_run.git(self.repo, "rev-parse", "HEAD"), head)

    @staticmethod
    def no_list(real):
        def write(path, *args, **kwargs):
            if path.name == "list.md":
                raise PermissionError(13, "denied")
            return real(path, *args, **kwargs)

        return write

    def test_cover_refuses_a_bad_out_before_calling_and_shows_the_review_mark(self):
        os.environ["FAKE_HEAVY"] = json.dumps({"heavy": [{"fact": "f0001", "breaks": "state"}]})
        self.assertEqual(self.r("weigh")[0], 0)
        before = len(self.log.read_text("utf-8").splitlines())
        for bad in ("answer.md", "task.md", "none/list.md", ".", str(self.repo / atlas_weight.WEIGHTS)):
            self.assertEqual(self.cover([], more=("--out", str(self.tmp / bad)))[0], 2, bad)
        self.assertEqual(len(self.log.read_text("utf-8").splitlines()), before)
        self.assertEqual((self.tmp / "answer.md").read_text("utf-8"), "- 答え")
        reply = [{"fact": "f0001", "verdict": "add"}]
        rc, _, err = self.cover(reply, more=("--out", str(self.tmp / "list.md")))
        self.assertEqual(rc, 0, err)
        with mock.patch.object(Path, "write_text", autospec=True, side_effect=self.no_list(Path.write_text)):
            rc, out, err = self.cover(reply, more=("--out", str(self.tmp / "list.md")))
        self.assertEqual(rc, 1, err)
        self.assertIn("# 答えに無い事実", out)  # 書けなくても、結果は失わない
        mark = atlas_human.state_mark("unreviewed")
        self.assertTrue(mark)
        self.assertIn(f"- {mark}", (self.tmp / "list.md").read_text("utf-8"))

    def test_cover_asks_again_once_and_says_what_stayed_unanswered(self):
        os.environ["FAKE_HEAVY"] = json.dumps({"heavy": [{"fact": "f0001", "breaks": "state"}]})
        self.assertEqual(self.r("weigh")[0], 0)
        rc, out, err = self.cover([], [{"fact": "f0001", "verdict": "add"}])
        self.assertEqual(rc, 0, err)
        self.assertIn("のは 1 件", out)
        rc, out, err = self.cover([], [{"fact": "f0009", "verdict": "add"}])
        self.assertEqual(rc, 0, err)
        self.assertIn("1 件は、聞き直しても判定が返らなかった", out)
        self.assertIn("選んだ事実 1 件", out)
        self.assertEqual(self.cover(answer=" ")[0], 2)
        rc, out, err = self.cover([{"fact": "f0001", "verdict": "maybe"}])
        self.assertEqual((rc, out), (atlas_run.EXIT_INVALID, ""))
        self.assertIn("0.50 ドル分の判定は残りません", err)
        os.environ["FAKE_LIMIT"] = "1"
        self.assertEqual(self.cover([])[0], atlas_run.EXIT_PAUSED)

    def test_hand_edits_of_chapters_and_records_are_found(self):
        self.assertEqual(self.analyze("usecases")[0], 0)
        chapter = self.repo / aa.USECASES
        chapter.write_text(chapter.read_text("utf-8") + "手書き\n", encoding="utf-8")
        self.assertTrue(any(aa.USECASES in p for p in atlas_run.human_problems(self.repo)))
        path = self.repo / aa.path_of("usecases")
        path.write_text("{", encoding="utf-8")
        self.assertTrue(any("JSON" in p for p in self.problems(False)))

    def test_verifier_drops_and_asks_again_for_missing_keys(self):
        os.environ["FAKE_BAD"] = "uc:extend-loan"
        os.environ["FAKE_SKIP"] = "purpose"
        rc, _, err = self.analyze("usecases")
        self.assertEqual(rc, 0, err)
        r = self.record()
        self.assertEqual([u["id"] for u in r["content"]["usecases"]], ["borrow"])
        self.assertEqual(r["verified"]["unchecked"], ["purpose"])
        self.assertTrue(any(d["key"] == "uc:extend-loan" for d in r["dropped"]))
        self.assertEqual(self.problems(False), [])

    def test_limit_pauses_and_unverified_analysis_continues(self):
        self.assertEqual(self.analyze("usecases", "--no-verify")[0], 0)
        self.assertIsNone(self.record()["verified"])
        os.environ["FAKE_LIMIT"] = "1"
        self.assertEqual(self.analyze("usecases")[0], atlas_run.EXIT_PAUSED)
        self.assertEqual(atlas_run.git(self.repo, "status", "--porcelain"), "")
        os.environ["FAKE_LIMIT"] = ""
        self.assertEqual(self.r("resume", "--now")[0], 0)
        self.assertEqual(self.analyze("usecases")[0], 0)
        self.assertTrue(self.record()["verified"])

    def test_agreements_are_written_by_people_and_checked_by_the_gate(self):
        self.assertEqual(self.r("agree", "children", "B", "--by", "user:mori", "--reason", "春")[0], 2)  # 分析の前
        self.assertEqual(self.analyze("nlr")[0], 0)
        self.assertEqual(self.r("agree", "nobody", "B", "--by", "user:mori", "--reason", "春")[0], 2)
        self.assertEqual(self.r("agree", "children", "B", "--by", "bot:claude", "--reason", "春")[0], 2)
        rc, _, err = self.r("agree", "children", "C", "--by", "user:mori", "--reason", "来年に回す")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.analyze("nlr", "--redo")[0], 0)
        self.assertIn("来年に回す", (self.repo / atlas_nlr.CHAPTER).read_text("utf-8"))
        self.assertEqual(self.problems(False), [])
        with (self.repo / atlas_nlr.AGREEMENTS).open("a", encoding="utf-8") as f:
            f.write('{"id": "children", "class": "A", "by": "bot:claude"}\n')
        self.assertTrue(any("人だけが決める" in p for p in self.problems(False)))

    def test_a_person_can_bring_in_an_edited_analysis(self):
        self.assertEqual(self.analyze("usecases")[0], 0)
        edited = self.record()
        edited["content"]["usecases"][0]["name"] = "本を借り出す"
        path = self.tmp / "edited.json"
        path.write_text(json.dumps(edited), encoding="utf-8")
        rc, _, err = self.analyze("usecases", "--from-file", str(path))
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.record()["model"], "file")
        self.assertIn("本を借り出す", (self.repo / aa.USECASES).read_text("utf-8"))
        path.write_text("{}", encoding="utf-8")
        self.assertEqual(self.analyze("usecases", "--from-file", str(path))[0], 2)


if __name__ == "__main__":
    unittest.main()
