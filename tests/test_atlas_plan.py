"""調査計画（tools/atlas_plan.py と atlas_run.py plan）の単体テスト（#41・#21・#22・#20）。

同じ入力と種からは同じサンプル・同じ図・同じ判定が出ること、図の辺がコードグラフの辺と一致すること、
計画の正本と生成物の食い違いを検査が見つけることを、合成の題材で確かめる。
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "tools"))

import atlas_plan  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_run import RunnerCase, definition, run, sh  # noqa: E402

GRAPH = ROOT / "tests" / "fixtures" / "graphify-out" / "graph.json"

FILES = [f"{d}/f{i}.c" for d in ("core", "net", "ui", "db") for i in range(4)] + ["base/log.c"]
EDGES = Counter(
    {
        ("net/f0.c", "core/f0.c"): 3,
        ("ui/f0.c", "core/f0.c"): 2,
        ("db/f1.c", "core/f0.c"): 1,
        ("net/f1.c", "net/f0.c"): 2,
        ("net/f2.c", "net/f0.c"): 1,
        ("core/f1.c", "base/log.c"): 1,
        ("net/f3.c", "base/log.c"): 1,
        ("ui/f1.c", "base/log.c"): 1,
        ("db/f2.c", "base/log.c"): 1,
        ("ui/f2.c", "net/f1.c"): 1,
    }
)


def parts() -> list[dict]:
    return atlas_plan.partitions_from_files(FILES, 1)


class SamplingTest(unittest.TestCase):
    def test_same_seed_same_sample(self):
        a = atlas_plan.sample(FILES, EDGES, parts(), 1, seed=7, entries=["ui/f3.c"], churn={"db/f3.c": 5})
        b = atlas_plan.sample(FILES, EDGES, parts(), 1, seed=7, entries=["ui/f3.c"], churn={"db/f3.c": 5})
        self.assertEqual(a, b)
        self.assertEqual(atlas_plan.samples_tsv(a), atlas_plan.samples_tsv(b))

    def test_methods(self):
        rows = atlas_plan.sample(FILES, EDGES, parts(), 1, seed=1, entries=["ui/f3.c"], churn={"db/f3.c": 5})
        got = {(r["stratum"], r["method"]): r["file"] for r in rows}
        self.assertEqual(got[("net", "centrality")], "net/f0.c")  # 区画の中で最も参照される
        self.assertEqual(got[("ui", "entry")], "ui/f3.c")
        self.assertEqual(got[("db", "change")], "db/f3.c")
        # 4 つの区画から使われる基盤は shared の枠に分ける
        self.assertIn(("shared", "centrality"), got)
        self.assertNotIn("base/log.c", [r["file"] for r in rows if r["stratum"] != "shared"])
        self.assertEqual(len({r["file"] for r in rows}), len(rows))  # 同じファイルを二度選ばない

    def test_no_git_reassigns_to_other_methods(self):
        rows = atlas_plan.sample(FILES, EDGES, parts(), 1, seed=1, churn={})
        self.assertNotIn("change", {r["method"] for r in rows})


class PartitionIdTest(unittest.TestCase):
    def test_directories_that_slug_alike_get_distinct_stable_ids(self):
        files = ["foo_bar/a.c", "foo-bar/b.c", "Net/c.c", "net/d.c", "core/e.c"]
        ids = [p["id"] for p in atlas_plan.partitions_from_files(files)]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("core", ids)  # ぶつからない名前はそのまま
        self.assertTrue(all(re.fullmatch(r"[a-z0-9][a-z0-9-]*", i) for i in ids))
        self.assertEqual(ids, [p["id"] for p in atlas_plan.partitions_from_files(list(reversed(files)))])

    def test_duplicate_partition_ids_in_the_model_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            model = json.loads(json.dumps(atlas_plan.DEFAULT_MODEL))
            model["partitions"] = [{"id": "net", "paths": ["a/"]}, {"id": "net", "paths": ["b/"]}]
            atlas_plan.write_model(repo, model)
            problems = atlas_plan.plan_problems(repo, None)
            self.assertIn("区画の名前が重複しています: ['net']", problems)


class PartitionBySizeTest(unittest.TestCase):
    """行数で切る区画（#23）: 同じ入力から同じ区画、少しの増減では ID が変わらない、越えたら分けて引き継ぐ。"""

    LINES = {
        "net/http/a.cc": 400,
        "net/http/b.cc": 300,
        "net/dns/c.cc": 200,
        "net/base.cc": 50,
        "ui/view.cc": 300,
        "README": 10,
    }

    def ids(self, parts):
        return [p["id"] for p in parts]

    def test_splits_only_directories_over_the_limit(self):
        parts, split = atlas_plan.partitions_by_size(self.LINES, 600)
        self.assertEqual(split, [])
        self.assertEqual(sorted(self.ids(parts)), ["net", "net-dns", "net-http", "root", "ui"])
        by_id = {p["id"]: p for p in parts}
        self.assertEqual(by_id["net"]["paths"], ["net/"])  # net/ 直下のファイルだけ（子は長い前方一致が取る）
        self.assertEqual(atlas_plan.partition_of("net/base.cc", parts), "net")
        self.assertEqual(atlas_plan.partition_of("net/http/a.cc", parts), "net-http")
        self.assertEqual(atlas_plan.partition_of("README", parts), "root")
        again, _ = atlas_plan.partitions_by_size(dict(reversed(list(self.LINES.items()))), 600)
        self.assertEqual(parts, again)

    def test_small_changes_keep_ids(self):
        first, _ = atlas_plan.partitions_by_size(self.LINES, 1000)
        self.assertEqual(sorted(self.ids(first)), ["net", "root", "ui"])
        grown = dict(self.LINES, **{"net/http/a.cc": 500, "net/dns/d.cc": 30})  # net は 1080 行（上限の 1.2 倍以内）
        del grown["README"]  # 消えたファイルがあっても区画は残す（分母を縮めるのは人）
        again, split = atlas_plan.partitions_by_size(grown, 1000, first)
        self.assertEqual(split, [])
        self.assertEqual(self.ids(again), self.ids(first))
        self.assertEqual(again, first)

    def test_growing_past_the_slack_splits_and_records_the_parent(self):
        first, _ = atlas_plan.partitions_by_size(self.LINES, 1000)
        grown = dict(self.LINES, **{"net/http/a.cc": 900})  # net は 1450 行
        again, split = atlas_plan.partitions_by_size(grown, 1000, first)
        self.assertEqual([(s["id"], s["paths"]) for s in split], [("net", ["net/"])])
        successors = split[0]["superseded_by"]
        loose = atlas_plan.partition_of("net/base.cc", again)  # net/ 直下のファイルの区画（元の ID とは別の名前）
        self.assertRegex(loose, r"^net-[0-9a-f]{6}$")
        self.assertEqual(sorted(successors), sorted(["net-dns", "net-http", loose]))
        children = [p for p in again if p.get("parent_partition") == "net"]
        self.assertEqual(sorted(p["id"] for p in children), sorted(successors))
        self.assertNotIn("net", self.ids(again))  # 元の ID は使い回さない
        # 分けた区画は、中身が引き継がれていれば「分母が減った」と数えない。引き継ぎ先が消えたら数える
        before = {"partitions": self.ids(first)}
        now = {"partitions": self.ids(again), "partition_superseded": {"net": successors}}
        self.assertEqual(atlas_run.denominator_drops(before, now), [])
        now["partitions"] = [i for i in now["partitions"] if i != "net-dns"]
        self.assertEqual(atlas_run.denominator_drops(before, now), [("partition", "net")])
        for keep in ("root", "ui"):
            self.assertIn(keep, self.ids(again))

    def test_new_files_outside_every_partition_get_new_partitions(self):
        first, _ = atlas_plan.partitions_by_size({"core/a.c": 10}, 1000)
        again, _ = atlas_plan.partitions_by_size({"core/a.c": 10, "tools/b.c": 5}, 1000, first)
        self.assertEqual(self.ids(again), ["core", "tools"])
        self.assertEqual(again[0], first[0])


class TermCandidateTest(unittest.TestCase):
    """用語の候補（#28）: 識別子から決定的に、ほかから使われる語を上に。"""

    def node(self, nid: str, label: str, path: str, line: int = 1) -> tuple[str, dict]:
        return nid, {"label": label, "source_file": path, "source_location": f"L{line}", "file_type": "code"}

    def graph(self) -> tuple[dict, list]:
        nodes = dict(
            [
                self.node("ledger", "LedgerEntry", "billing/ledger.cc", 10),
                self.node("post", "postLedgerEntry", "billing/post.cc", 3),
                self.node("invoice", "InvoiceBuilder", "billing/invoice.cc", 5),
                self.node("ui", "showInvoice", "ui/view.cc", 7),
                self.node("tmp", "get_tmp_buffer", "ui/helper.cc", 2),
                self.node("lonely", "LonelyWidget", "ui/lonely.cc", 1),
                ("doc", {"label": "README", "source_file": "README.md", "file_type": "document"}),
            ]
        )
        edges = [
            {"source": "post", "target": "ledger"},
            {"source": "ui", "target": "invoice"},
            {"source": "invoice", "target": "ledger"},
            {"source": "ledger", "target": "ledger"},
        ]
        return nodes, edges

    def test_split_identifier(self):
        self.assertEqual(atlas_plan.split_identifier("HTTPServerConfig_v2"), ["http", "server", "config", "v", "2"])
        self.assertEqual(atlas_plan.split_identifier(".postLedgerEntry()"), ["post", "ledger", "entry"])

    def test_candidates_are_deterministic_and_ranked_by_use(self):
        nodes, edges = self.graph()
        terms = atlas_plan.term_candidates(nodes, edges)
        names = [t["term"] for t in terms]
        self.assertEqual(sorted(names[:2]), ["entry", "ledger"])  # 2 つのファイルから参照される（同点は語の順）
        self.assertIn("invoice", names)
        self.assertIn("billing", names)  # ディレクトリの名前も候補
        self.assertNotIn("get", names)  # 汎用の語
        self.assertNotIn("lonely", names)  # 1 か所だけで、ほかから使われない
        ledger = next(t for t in terms if t["term"] == "ledger")
        self.assertEqual((ledger["files"], ledger["cross_references"]), (2, 2))
        self.assertIn("billing/ledger.cc:10", ledger["evidence"])
        self.assertEqual(terms, atlas_plan.term_candidates(dict(reversed(list(nodes.items()))), list(reversed(edges))))


class DiagramTest(unittest.TestCase):
    def test_dependency_edges_match_the_code_graph(self):
        pe = atlas_plan.partition_edges(EDGES, parts())
        text, omitted = atlas_plan.dependency_diagram(pe)
        ids = {atlas_plan.mermaid_id(p): p for e in pe for p in e}
        drawn = Counter()
        for m in re.finditer(r"^\s+(n_[0-9a-f]+) -->\|(\d+)\| (n_[0-9a-f]+)$", text, re.MULTILINE):
            drawn[(ids[m.group(1)], ids[m.group(3)])] = int(m.group(2))
        self.assertEqual(drawn, pe)
        self.assertEqual(omitted["edges"], 0)
        self.assertEqual(
            text, atlas_plan.dependency_diagram(Counter(dict(reversed(list(pe.items())))))[0]
        )  # 並びで変わらない

    def test_large_graph_is_folded_with_the_omitted_count(self):
        edges = Counter({(f"p{i}", f"p{i + 1}"): i + 1 for i in range(80)})
        text, omitted = atlas_plan.dependency_diagram(edges, max_nodes=30, max_edges=60)
        self.assertLessEqual(len(re.findall(r"-->", text)), 60)
        self.assertGreater(omitted["edges"], 0)
        self.assertIn("p80", text)  # 重い辺から残す

    def test_class_diagram_uses_plain_labels_and_no_empty_relation_label(self):
        text = atlas_plan.domain_diagram(
            {
                "concepts": [{"name": 'Order "A"'}, {"name": "Item<T>"}],
                "relations": [
                    {"from": 'Order "A"', "to": "Item<T>"},
                    {"from": "Item<T>", "to": 'Order "A"', "label": "a:b"},
                ],
            }
        )
        self.assertNotIn("#quot;", text)
        self.assertNotIn("#lt;", text)
        self.assertIn('["Order ”A”"]', text)
        self.assertIn('["Item＜T＞"]', text)
        lines = text.splitlines()
        self.assertFalse(any(line.rstrip().endswith(":") for line in lines))  # 空のラベルの「 : 」を残さない
        self.assertTrue(any(line.endswith(" : a：b") for line in lines))
        self.assertRegex(atlas_plan.domain_diagram({}), r'class n_[0-9a-f]+\["未確定"\]')

    def test_labels_are_escaped(self):
        self.assertEqual(atlas_plan.mermaid_label('a"b<c>[d]|e'), "a#quot;b#lt;c#gt;#91;d#93;#124;e")


class MeasureTest(unittest.TestCase):
    def model(self) -> dict:
        m = json.loads(json.dumps(atlas_plan.DEFAULT_MODEL))
        m["partitions"] = parts()
        m["units"] = ["u1", "u2", "u3", "u4"]
        m["budget"]["total_usd"] = 10
        return m

    def test_reflexion_and_same_result(self):
        m = self.model()
        m["model"]["edges"] = [["net", "core"], ["ui", "db"]]
        code = atlas_plan.partition_edges(EDGES, parts())
        r1 = atlas_plan.measure(m, code, [], {}, [], "M1")
        r2 = atlas_plan.measure(m, code, [], {}, [], "M1")
        self.assertEqual(r1, r2)
        self.assertIn(["ui", "db"], r1["reflexion"]["absences"])
        self.assertIn(["ui", "core"], r1["reflexion"]["divergences"])
        self.assertIn("mismatch", r1["triggers"])

    def test_fail_rate_budget_and_breaker(self):
        m = self.model()
        code = Counter()
        recs = [{"unit": "u1", "status": "invalid", "cost_usd": 4}, {"unit": "u1", "status": "done", "cost_usd": 4}]
        r = atlas_plan.measure(m, code, recs, {"u1": "net"}, [], "M2")
        self.assertEqual(r["fail_rates"], {"net": 0.5})
        self.assertIn("fail_rate", r["triggers"])
        self.assertIn("budget", r["triggers"])  # 予算の 80% で進み具合 25%
        bad = [{"unit": f"x{i}", "status": "held"} for i in range(10)]
        self.assertTrue(atlas_plan.measure(m, code, bad, {}, [], "M3")["stop"])

    def test_progress_counts_earlier_runs_and_breaker_sees_the_verifier(self):
        m = self.model()
        code = Counter()
        earlier = [{"unit": f"u{i}", "status": "done", "cost_usd": 1} for i in (1, 2, 3)]
        now = [{"unit": "u4", "status": "done", "cost_usd": 1}]
        r = atlas_plan.measure(m, code, now, {"u4": "net"}, [], "M2", earlier + now)
        self.assertEqual((r["progress"], r["spent"]), (1.0, 0.4))
        self.assertNotIn("budget", r["triggers"])  # この走行だけで数えると 25% の進みに 10% の消化
        recovered = [{"unit": "u1", "status": "invalid"}, {"unit": "u1", "status": "done"}]
        r = atlas_plan.measure(m, code, recovered, {"u1": "net"}, [], "M2")
        self.assertEqual((r["fail_rates"], r["stuck_rates"]), ({"net": 0.5}, {"net": 0.0}))
        rejected = [{"unit": f"x{i}", "phase": "verify", "status": "rejected"} for i in range(10)]
        self.assertTrue(atlas_plan.measure(m, code, rejected, {}, [], "M3")["stop"])

    def test_stall_only_in_early_milestones(self):
        m = self.model()
        code = Counter({("a", "b"): 1})
        prev = [{"growth": {"units": 0, "edges": 1}}] * 3
        self.assertIn("stall", atlas_plan.measure(m, code, [], {}, prev, "M1")["triggers"])
        self.assertNotIn("stall", atlas_plan.measure(m, code, [], {}, prev, "M3")["triggers"])


class PlanCommandTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        self.init()
        self.commit(atlas_run.LOCK_FILE, "{}")
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)

    def plan(self, *argv: str) -> tuple[int, str, str]:
        return run("plan", argv[0], "--repo", str(self.repo), *argv[1:])

    def unit(self, name: str, part: str = "net", depends_on: tuple[str, ...] = ()) -> None:
        spec = {
            "unit": name,
            "part": part,
            "type": "module",
            "key": f"module:{name}",
            "sources": [{"path": "src/a.c", "start": 1, "end": 1}],
            "depends_on": list(depends_on),
        }
        self.commit(f"01-plan/units/{name.replace('/', '__')}.json", json.dumps(spec))

    def test_dependency_cycles_and_bad_units_stop_the_approval(self):
        self.unit("mod/a", depends_on=("mod/b",))
        self.unit("mod/b", depends_on=("mod/c",))
        self.unit("mod/c", depends_on=("mod/a",))
        self.unit("mod/d", depends_on=("mod/d", "mod/missing"))
        self.unit("mod/e", part="Net_Core")
        problems = atlas_run.unit_graph_problems(self.repo)
        self.assertEqual(len(problems), 4, problems)
        self.assertIn("mod/a → mod/b → mod/c", "\n".join(problems))
        self.assertIn("mod/d の依存先 mod/missing", "\n".join(problems))
        self.assertIn("Net_Core", "\n".join(problems))
        self.write_plan()
        rc, _, err = self.plan("sync-units")
        self.assertEqual(rc, 1)
        self.assertIn("輪", err)
        rc, _, err = self.r("approve-plan", "--by", "reviewer")
        self.assertEqual(rc, 2)
        self.assertIn("単位の定義を直してから承認", err)
        self.assertFalse((self.repo / atlas_run.APPROVAL_FILE).exists())

    def test_dependency_cycles_finds_each_group_once(self):
        graph = {"a": ["b"], "b": ["a", "c"], "c": [], "d": ["d"], "e": ["c"]}
        self.assertEqual(atlas_run.dependency_cycles(graph), [["a", "b"], ["d"]])
        self.assertEqual(atlas_run.dependency_cycles({"x": ["y"], "y": []}), [])

    def test_partition_by_lines_keeps_ids_and_records_splits(self):
        sizes = {
            "src/main/java/shop/repo/OrderRepository.java": 100,
            "src/main/java/shop/service/OrderService.java": 100,
            "src/main/java/shop/web/OrderController.java": 100,
        }
        with mock.patch.object(atlas_run, "file_lines", lambda _src, files: {f: sizes[f] for f in files}):
            self.assertEqual(self.plan("init", "--graph", str(GRAPH), "--max-lines", "1000")[0], 0)
            self.assertEqual([p["id"] for p in atlas_plan.load_model(self.repo)["partitions"]], ["src"])
            self.assertEqual(self.plan("partition", "--graph", str(GRAPH), "--max-lines", "1000")[0], 0)
            self.assertEqual([p["id"] for p in atlas_plan.load_model(self.repo)["partitions"]], ["src"])
            rc, out, _ = self.plan("partition", "--graph", str(GRAPH), "--max-lines", "150")
            self.assertEqual(rc, 0)
            self.assertIn("split src ->", out)
            model = atlas_plan.load_model(self.repo)
        ids = sorted(p["id"] for p in model["partitions"])
        self.assertEqual(ids, ["src-main-java-shop-repo", "src-main-java-shop-service", "src-main-java-shop-web"])
        self.assertEqual(model["superseded_partitions"][0]["superseded_by"], ids)
        record = atlas_run.denominator(self.repo, atlas_run.load_config(self.repo))
        self.assertEqual(record["partition_superseded"], {"src": ids})
        self.assertEqual(atlas_run.denominator_drops({"partitions": ["src"]}, record), [])

    def test_terms_command_writes_candidates(self):
        rc, out, _ = self.plan("terms", "--graph", str(GRAPH), "--top", "5")
        self.assertEqual(rc, 0, out)
        data = json.loads((self.repo / atlas_plan.TERMS).read_text(encoding="utf-8"))
        self.assertLessEqual(len(data["terms"]), 5)
        self.assertEqual(data["terms"][0]["term"], "order")

    def test_init_sample_render_and_check(self):
        self.commit("01-plan/units/a.json", json.dumps(definition("web/a")))
        self.assertEqual(self.plan("init", "--graph", str(GRAPH), "--depth", "5")[0], 0)
        model = atlas_plan.load_model(self.repo)
        self.assertEqual(
            [p["id"] for p in model["partitions"]],
            ["src-main-java-shop-repo", "src-main-java-shop-service", "src-main-java-shop-web"],
        )
        self.assertEqual(model["units"], ["web/a"])
        self.assertEqual(self.plan("sample", "--graph", str(GRAPH), "--seed", "3")[0], 0)
        first = (self.repo / atlas_plan.SAMPLES).read_text("utf-8")
        self.assertEqual(self.plan("sample", "--graph", str(GRAPH), "--seed", "3")[0], 0)
        self.assertEqual((self.repo / atlas_plan.SAMPLES).read_text("utf-8"), first)
        self.assertEqual(self.plan("render")[0], 0)
        overview = (self.repo / atlas_plan.OVERVIEW).read_text("utf-8")
        self.assertIn("-->|3|", overview)  # web → service、service → repo（コードグラフの重み）
        self.assertEqual(overview.count("```mermaid"), 5)  # 図 5 つと計画表
        self.assertIn("## 5. 観点 × 区画の計画表", overview)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "plan")
        self.assertEqual(self.r("gate", "milestone")[0], 0)
        # 生成物を手で直すと、正本と合わないことを検査が見つける
        wp = self.repo / atlas_plan.WORK_PLAN
        wp.write_text(wp.read_text("utf-8") + "手で足した行\n", encoding="utf-8")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 1)
        self.assertIn("正本と合いません", out)
        self.assertEqual(self.plan("render")[0], 0)
        # 単位の定義だけ足して正本に入れていない
        self.commit("01-plan/units/b.json", json.dumps({"unit": "web/b"}))
        rc, out, _ = self.r("gate", "milestone")
        self.assertIn("計画の単位と 01-plan/units が合いません", out)
        rc, _, err = self.plan("sync-units")  # 正本には入れるが、足りない定義は知らせる（#14）
        self.assertEqual(rc, 1)
        self.assertIn("part がありません", err)
        self.assertEqual(self.plan("render")[0], 0)
        self.assertIn("part がありません", self.r("gate", "milestone")[1])  # 節目のゲートも定義の形を見る（#162）
        self.commit("01-plan/units/b.json", json.dumps(definition("web/b")))
        self.assertEqual(self.r("gate", "milestone")[0], 0)

    def test_measure_appends_checkpoints(self):
        self.assertEqual(self.plan("init", "--graph", str(GRAPH), "--depth", "5")[0], 0)
        rc, out, _ = self.plan("measure", "--milestone", "M1")
        self.assertEqual(rc, 1)  # 仮の全体像が空なので、コードの辺はすべて食い違い
        self.assertIn('"mismatch"', out)
        model = atlas_plan.load_model(self.repo)
        model["model"]["edges"] = [
            ["src-main-java-shop-service", "src-main-java-shop-repo"],
            ["src-main-java-shop-web", "src-main-java-shop-service"],
        ]
        atlas_plan.write_model(self.repo, model)
        rc, out, _ = self.plan("measure", "--milestone", "M2")
        self.assertEqual(rc, 0, out)
        lines = (self.repo / atlas_plan.CHECKPOINTS).read_text("utf-8").splitlines()
        self.assertEqual(len(lines), 2)


if __name__ == "__main__":
    unittest.main()
