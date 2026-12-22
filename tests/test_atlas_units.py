"""S1 の前の準備（#34）の単体テスト: 単位を作る（plan units）・単位ごとのモデル・検証役に渡す構成・小さな不具合。

合成の題材で、同じ入力から同じ定義になること、ビルドに入らないファイルを黙って捨てないこと、
差し戻した出力を検証し直して通さないことを確かめる。
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_run  # noqa: E402
import atlas_unit  # noqa: E402
import atlas_units  # noqa: E402
from test_atlas_gate import GateCase  # noqa: E402
from test_atlas_run import RunnerCase, run, sh  # noqa: E402
from test_atlas_unit import output  # noqa: E402

REJECT = {"verdict": "fail", "problems": [{"fact": "F-net-x", "reason": "根拠の 4 行目と合わない"}]}


class PureTest(unittest.TestCase):
    def test_includes_resolve_without_include_paths(self):
        files = {"src/a.c", "src/b.h", "include/lib/b.h", "include/lib/c.h", "x/dup.h", "y/dup.h", "src/string.h"}
        by_name: dict[str, list[str]] = {}
        for f in sorted(files):
            by_name.setdefault(f.rsplit("/", 1)[-1], []).append(f)
        lines = ['#include "b.h"', "#include <lib/c.h>", "#include <string.h>", '#  include "dup.h"', '#include "no.h"']
        found, unclear = atlas_units.resolve_includes("src/a.c", lines, files, by_name)
        self.assertEqual(found, {"src/b.h", "include/lib/c.h"})  # 隣のファイルが先。<string.h> は標準ヘッダとみなす
        self.assertEqual(unclear, {"dup.h"})

    def test_cycles_are_cut_deterministically(self):
        deps = {"a": {"b"}, "b": {"c"}, "c": {"a", "d"}, "d": set(), "e": {"a"}}
        out, cut = atlas_units.break_cycles(deps)
        self.assertEqual(cut, [["c", "a"]])
        self.assertEqual(out, {"a": {"b"}, "b": {"c"}, "c": {"d"}, "d": set(), "e": {"a"}})
        self.assertEqual(atlas_run.dependency_cycles({k: sorted(v) for k, v in out.items()}), [])

    def test_split_covers_every_line_once(self):
        lines = [x for i in range(200) for x in (f"int f{i}(void) {{", "  return 0;", "}", "")]
        ranges = atlas_units.split_lines(lines, 500)
        self.assertGreater(len(ranges), 1)
        self.assertEqual([n for a, b in ranges for n in range(a, b + 1)], list(range(1, len(lines) + 1)))
        self.assertTrue(all(lines[a - 1].startswith("int f") for a, _ in ranges))  # 宣言の途中で切らない
        self.assertEqual(atlas_units.split_lines(["x" * 9000, "y"], 100), [(1, 1), (2, 2)])  # 長すぎる 1 行でも進む

    def test_large_units_ask_for_more_claims(self):
        def lines(n: int) -> list[str]:
            return [f"{i:>6}| x();" for i in range(n)] + ["   999| "] * 900 + ["   999| ⟪この構成では通らない行⟫"] * 900

        self.assertEqual(atlas_units.claims_range(lines(400)), [])  # 空行と通らない行は数えない
        self.assertEqual(atlas_units.claims_range(lines(800)), [12, 25])
        self.assertEqual(atlas_units.claims_range(lines(5000)), [20, 40])


class PlanUnitsTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        files = {
            "src/net.c": '#include "net.h"\nint net(void) { return 1; }\n',
            "src/net.h": "int net(void);\n",
            "src/win.c": "int win(void);\n",
            "src/odd.c": "int odd(void);\n",
        }
        for rel, text in files.items():
            (self.source / rel).write_text(text, encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "files")
        self.init()
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": {"rel": {}, "dbg": {}}}))
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.write_plan()
        for name, rels in (("rel", ["src/main.c"]), ("dbg", ["src/main.c", "src/net.c", "src/net.h", "src/odd.c"])):
            view = atlas_run.view_dir(self.repo, name)
            (view / "src").mkdir(parents=True)
            for rel in rels:
                (view / rel).write_text((self.source / rel).read_text("utf-8"), encoding="utf-8")
        unsure = atlas_run.views_root(self.repo) / "dbg" / "unknown.json"
        unsure.write_text(json.dumps({"files": ["src/odd.c"]}), encoding="utf-8")

    def units(self, *extra: str) -> tuple[int, str, str]:
        return run("plan", "units", "--repo", str(self.repo), *extra)

    def specs(self) -> dict[str, dict]:
        found = (json.loads(p.read_text("utf-8")) for p in (self.repo / "01-plan" / "units").glob("*.json"))
        return {s["unit"]: s for s in found}

    def test_files_beyond_the_scope_of_a_view_are_not_called_unbuilt(self):
        """--include で範囲を絞って作った構成ビューの外を、「ビルドに入らない」と記録しない（#34）。"""
        scope = atlas_run.views_root(self.repo) / "dbg" / "scope.json"
        scope.write_text(json.dumps({"include": ["src/net.*"]}), encoding="utf-8")
        rc, _, err = self.units("--view", "dbg")
        self.assertEqual(rc, 2)
        self.assertIn("src/main.c", err)
        self.assertEqual(self.units("--view", "dbg", "--include", "src/net.*")[0], 0)
        self.assertEqual(sorted(self.specs()), ["mod/src/net.c", "mod/src/net.h"])

    def test_units_follow_the_views_and_nothing_is_dropped_silently(self):
        rc, _, err = self.units()
        self.assertEqual(rc, 2)
        self.assertIn("--view", err)
        rc, out, err = self.units("--view", "rel", "--view", "dbg")
        self.assertEqual(rc, 0, err)
        specs = self.specs()
        self.assertEqual(sorted(specs), ["mod/src/main.c", "mod/src/net.c", "mod/src/net.h"])
        self.assertEqual((specs["mod/src/main.c"]["view"], specs["mod/src/main.c"]["presence"]), ("rel", "rel"))
        self.assertEqual(specs["mod/src/net.c"]["presence"], "dbg")  # 読んだビューの構成だけ
        self.assertEqual(specs["mod/src/net.c"]["configs"], ["dbg"])
        self.assertEqual(specs["mod/src/net.c"]["depends_on"], ["mod/src/net.h"])
        report = json.loads((self.repo / atlas_units.REPORT).read_text("utf-8"))
        self.assertEqual(report["left_out"]["src/win.c"], "どの構成のビルドにも入らない")
        self.assertIn("確定できない構成: dbg", report["left_out"]["src/odd.c"])
        self.assertTrue((self.repo / atlas_units.CONVENTIONS).is_file())
        model = json.loads((self.repo / "01-plan/plan/model.json").read_text("utf-8"))
        self.assertEqual(model["units"], sorted(specs))
        before = {p.name: p.read_bytes() for p in (self.repo / "01-plan" / "units").iterdir()}
        self.assertEqual(self.units("--view", "rel", "--view", "dbg")[0], 0)
        self.assertEqual({p.name: p.read_bytes() for p in (self.repo / "01-plan" / "units").iterdir()}, before)

    def test_the_body_carries_the_number_of_claims(self):
        (self.source / "src/main.c").write_text("int x;\n" * 900, encoding="utf-8")
        view = atlas_run.view_dir(self.repo, "dbg") / "src/main.c"
        view.write_text("int x;\n" * 900, encoding="utf-8")
        self.units("--view", "dbg")
        spec = self.specs()["mod/src/main.c"]
        self.assertEqual(spec["claims"], [13, 27])
        self.assertIn("13〜27 件", atlas_unit.build_body(spec, view.parents[1], {})[0])
        self.assertNotIn("claims", self.specs()["mod/src/net.c"])

    def test_narrowing_needs_a_decision_and_is_told_to_readers(self):
        self.assertNotIn("調べた範囲", atlas_run.render_ai_entry(self.repo))
        rc, out, err = self.units("--view", "rel", "--include", "src/main.c")
        self.assertEqual(rc, 0, err)
        self.assertIn("scope:include", out)
        commit = sh(self.source, "git", "rev-parse", "HEAD~0").strip()
        cfg = {**atlas_run.load_config(self.repo), "ATLAS_PLAN_COVERAGE": "on"}
        problems = atlas_run.coverage_problems(self.repo, cfg, commit)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("--include の外に、調べていないソースのファイルが 4 件", problems[0])
        self.assertIn(
            "ソースのファイルのうち 4 件は調べていない", (self.repo / "ai-knowledge" / "AGENTS.md").read_text("utf-8")
        )
        path = self.repo / atlas_run.DECISIONS_FILE
        path.write_text(path.read_text("utf-8") + "\n## ADR-1: 絞る\n\n- **分母から外す**: scope:include\n", "utf-8")
        self.assertEqual(atlas_run.coverage_problems(self.repo, cfg, commit), [])

    def test_only_its_own_definitions_are_rewritten(self):
        self.assertEqual(self.units("--view", "dbg")[0], 0)
        folder = self.repo / "01-plan" / "units"
        net = folder / "mod__src__net.c.json"
        data = json.loads(net.read_text("utf-8"))
        net.write_text(json.dumps({**data, "model": "opus", "budget_tokens": 1}), encoding="utf-8")
        hand = {k: v for k, v in data.items() if k != "made_by"}
        api = {**hand, "unit": "api/net", "key": "api:net", "type": "api"}
        (folder / "api__net.json").write_text(json.dumps(api), encoding="utf-8")
        (folder / "mod__src__main.c.json").write_text(
            json.dumps({**hand, "unit": "mod/src/main.c", "key": "mine"}), encoding="utf-8"
        )
        rc, out, err = self.units("--view", "dbg", "--exclude", "*.h")
        self.assertEqual(rc, 1, out)  # 手書きの api/net が、消えた net.h に依存している（sync-units と同じ検査）
        self.assertIn("removed mod/src/net.h", out)
        specs = self.specs()
        self.assertEqual(specs["mod/src/net.c"]["model"], "opus")  # 人が足した欄は残す
        self.assertEqual(specs["mod/src/net.c"]["budget_tokens"], atlas_unit.DEFAULT_BUDGET_TOKENS)
        self.assertEqual(specs["mod/src/main.c"]["key"], "mine")
        self.assertIn("api/net", specs)
        self.units("--view", "dbg", "--exclude", "*.h", "--force")
        self.assertEqual(self.specs()["mod/src/main.c"]["key"], "module:src/main.c")
        self.assertIn("api/net", self.specs())

    def test_force_replaces_a_definition_kept_under_another_file_name(self):
        self.assertEqual(self.units("--view", "dbg")[0], 0)
        folder = self.repo / "01-plan" / "units"
        old = folder / "mod__src__net.c.json"
        data = {k: v for k, v in json.loads(old.read_text("utf-8")).items() if k != "made_by"}
        old.unlink()
        (folder / "net.json").write_text(json.dumps({**data, "effort": "high"}), encoding="utf-8")
        self.assertEqual(self.units("--view", "dbg", "--force")[0], 0)
        self.assertFalse((folder / "net.json").exists())
        self.assertEqual(json.loads(old.read_text("utf-8"))["effort"], "high")

    def test_units_never_lose_lines_to_truncation(self):
        root = self.tmp / "big"
        root.mkdir()
        deps = [f"d{i}.h" for i in range(60)]
        for d in deps:
            (root / d).write_text("int x;\n", encoding="utf-8")
        body = [f'#include "{d}"' for d in deps] + [x for i in range(900) for x in (f"int f{i}(void) {{", "}", "")]
        (root / "a.c").write_text("\n".join(body) + "\n", encoding="utf-8")
        specs, _ = atlas_units.make_specs(["a.c", *deps], root, [], lambda f: "p", None, 8000)
        long = {"title": "表題", "summary": "要約" * 400}
        for s in specs:
            _, meta = atlas_unit.build_body(s, root, {d: long for d in s["depends_on"]})
            self.assertFalse(meta["truncated"], s["unit"])

    def test_wide_presence_on_one_view_is_refused(self):
        self.assertEqual(self.units("--view", "dbg")[0], 0)
        path = self.repo / "01-plan" / "units" / "mod__src__net.c.json"
        path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "presence": "rel || dbg"}), encoding="utf-8")
        rc, _, err = run("plan", "sync-units", "--repo", str(self.repo))
        self.assertEqual(rc, 1)
        self.assertIn("presence は dbg にします", err)


class UnitModelTest(GateCase):
    def models(self) -> list[str]:
        out = []
        for c in self.calls():
            out.append(c["argv"][c["argv"].index("--model") + 1] if "--model" in c["argv"] else "")
        return out

    def test_a_held_unit_is_redone_with_its_own_model_and_stays_done(self):
        spec = self.plan_with_unit()
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=1, end=99))
        self.ask(spec)
        self.ask(spec)
        self.assertEqual(atlas_run.unit_state(self.unit_records())["gen"], "held")
        rc, out, err = run("units", "set-model", "--repo", str(self.repo), "mod/net", "--model", "opus")
        self.assertEqual(rc, 0, err)
        self.assertIn("--redo", out)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        os.environ["FAKE_OUTPUT"] = json.dumps(output())
        self.assertEqual(self.ask(spec, "--redo")[0], 0)
        self.assertEqual(self.models()[-1], "opus")
        self.assertEqual(self.unit_records()[-1]["model_rule"], "unit")
        self.assertIn("skip", self.ask(spec)[1])  # 次の周でも指紋が変わらない
        rc, _, _ = run("units", "set-model", "--repo", str(self.repo), "mod/net", "--clear")
        self.assertEqual(rc, 0)
        self.assertNotIn("model", json.loads(spec.read_text("utf-8")))
        self.assertEqual(run("units", "set-model", "--repo", str(self.repo), "mod/none", "--model", "x")[0], 2)

    def test_command_line_wins_over_the_definition(self):
        spec = self.spec(model="opus", effort="high")
        self.assertEqual(self.ask(spec, "--model", "haiku")[0], 0)
        self.assertEqual(self.models()[-1], "haiku")
        self.assertEqual(self.ask(self.spec(effort="huge"))[0], 2)
        cfg = {"ATLAS_MODEL": "haiku", "ATLAS_MODEL_RULES": "module=opus/high"}
        unit = {"type": "module", "sources": [], "effort": "max"}
        self.assertEqual(atlas_run.choose_model(cfg, unit, "", ""), ("opus", "max", "unit"))  # 書いていない欄は表のまま


class VerifierConfigTest(GateCase):
    def view_spec(self) -> Path:
        view = atlas_run.view_dir(self.repo, "cfg-a")
        (view / "src").mkdir(parents=True)
        lines = (self.source / "src" / "net.c").read_text("utf-8").split("\n")
        lines[6:9] = ["", "", ""]
        (view / "src" / "net.c").write_text("\n".join(lines), encoding="utf-8")
        dead = [{"path": "src/net.c", "start": 7, "end": 9}, {"path": "src/other.c", "start": 1, "end": 2}]
        (view.parent / "skipped.json").write_text(json.dumps(dead), encoding="utf-8")
        return self.spec(view="cfg-a", presence="cfg-a")

    def verify(self, spec: Path, *extra: str) -> tuple[int, str, str]:
        return self.r("verify", "--unit-file", str(spec), *extra)

    def test_verifier_knows_the_configuration_of_the_unit(self):
        spec = self.view_spec()
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertEqual(self.verify(spec)[0], 0)
        text = self.calls()[-1]["stdin"]
        self.assertIn("構成の条件（presence）: cfg-a", text)
        self.assertIn('"defines": ["A"]', text)
        self.assertNotIn('"defines": ["B"]', text)
        self.assertIn("src/net.c: 7-9", text)
        self.assertNotIn("src/other.c", text)
        plain = self.spec("mod/plain")
        self.assertEqual(self.ask(plain)[0], 0)
        self.assertEqual(self.verify(plain)[0], 0)
        self.assertNotIn("この項目の構成", self.calls()[-1]["stdin"])  # ビューを使わない単位は元のまま

    def test_a_rejected_output_is_not_verified_again_until_it_is_redone(self):
        spec = self.spec()
        self.assertEqual(self.ask(spec)[0], 0)
        os.environ["FAKE_VERDICT"] = json.dumps(REJECT)
        self.assertEqual(self.verify(spec)[0], atlas_run.EXIT_INVALID)
        os.environ["FAKE_VERDICT"] = json.dumps({"verdict": "pass", "problems": []})
        n = len(self.calls())
        rc, _, err = self.verify(spec)
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        self.assertIn("差し戻し済み", err)
        self.assertEqual(len(self.calls()), n)  # 呼ばない
        plan = self.tmp / "plan.txt"
        plan.write_text("mod/net\n", encoding="utf-8")
        pending = run("units", "pending", "--repo", str(self.repo), "--plan", str(plan))[1]
        self.assertEqual(pending, "mod/net\tgenerate\n")  # verify に回すと、進まない輪になる
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=1, end=99))
        self.assertEqual(self.ask(spec)[0], atlas_run.EXIT_INVALID)  # 作り直しが 1 段目に落ちても
        os.environ["FAKE_OUTPUT"] = json.dumps(output())
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertIn("根拠の 4 行目と合わない", self.calls()[-1]["stdin"])  # 差し戻しの理由は残る
        self.assertIn("その後の作り直しが検査に落ちた理由", self.calls()[-1]["stdin"])
        self.assertIn("## 直す元の出力", self.calls()[-1]["stdin"])  # 理由に挙がった主張だけを直させる
        self.assertIn("接続を張る", self.calls()[-1]["stdin"].split("## 直す元の出力")[1])
        self.assertEqual(self.verify(spec)[0], 0)
        self.assertIn("根拠の 4 行目と合わない", self.calls()[-1]["stdin"])  # 前の理由を次の検証に渡す

    def test_feedback_survives_a_pause_and_ends_with_a_new_output(self):
        done, rejected = {"status": "done"}, {"status": "rejected", "error": "F-x: 違う"}
        text, fixing = atlas_run.retry_feedback([done, rejected, {"status": "paused", "error": "usage_limit"}])
        self.assertIn("F-x: 違う", text)
        self.assertTrue(fixing)
        held = {"status": "held", "error": "3 回合わなかった: F-x: 違う"}
        self.assertEqual(atlas_run.retry_feedback([done, rejected, held])[0].count("F-x: 違う"), 1)
        self.assertEqual(atlas_run.retry_feedback([done, rejected, done]), ("", False))

    def test_high_impact_pass_is_checked_twice(self):
        spec = self.spec()
        claim = output(text="この関数はどこからも呼ばれない")
        claim["claims"][0].update(impact="absence", scope="src/ を grep した")
        os.environ["FAKE_OUTPUT"] = json.dumps(claim)
        self.assertEqual(self.ask(spec)[0], 0)
        n = len(self.calls())
        self.assertEqual(self.verify(spec)[0], 0)
        self.assertEqual(len(self.calls()), n + 2)
        self.assertIn("〔高影響〕の付いた主張だけ", self.calls()[-1]["stdin"])
        states = [r["status"] for r in self.unit_records() if r.get("phase") == "verify"]
        if not states:  # setup の走行の記録
            states = [r["status"] for r in self.records() if r.get("phase") == "verify"]
        self.assertEqual(states, ["checked", "verified"])
        cfg = self.repo / atlas_run.CONFIG_FILE
        self.commit(atlas_run.CONFIG_FILE, cfg.read_text("utf-8").replace("RECHECK=impact", "RECHECK=off"))
        self.assertEqual(self.verify(spec, "--redo")[0], 0)
        self.assertEqual(len(self.calls()), n + 3)

    def three_claims(self, last: str = "") -> list[str]:
        """主張が 3 つの単位を作り、項目に出た事実の ID を主張の順で返す。"""
        out = output(text="一つ目")
        base = out["claims"][0]
        out["claims"] = [{**base, "text": t} for t in ("一つ目", "二つ目")]
        out["claims"].append(
            {**base, "text": last, "impact": "absence", "scope": "src/"} if last else {**base, "text": "三つ目"}
        )
        os.environ["FAKE_OUTPUT"] = json.dumps(out)
        self.assertEqual(self.ask(self.spec())[0], 0)
        facts = [json.loads(x) for x in (self.repo / "facts" / "ledger.jsonl").read_text("utf-8").splitlines()]
        return [next(f["id"] for f in facts if f["claim"] == c["text"]) for c in out["claims"]]

    def fail(self, facts: list[str], checked: list[str]) -> None:  # type: ignore[override]
        problems = [{"fact": f"[[{f}]]", "reason": "根拠と合わない"} for f in facts]
        os.environ["FAKE_VERDICT"] = json.dumps({"verdict": "fail", "problems": problems, "checked": checked})

    def verify_records(self) -> list[dict]:
        records = self.unit_records() or self.records()  # setup の走行では records() の側
        return [r for r in records if r.get("phase") == "verify"]

    def test_only_the_rejected_claim_is_dropped(self):
        ids = self.three_claims()
        self.fail([ids[1]], ids)
        rc, out, err = self.verify(self.spec())
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["dropped"], [ids[1]])
        ledger = (self.repo / "facts" / "ledger.jsonl").read_text("utf-8")
        self.assertIn(ids[0], ledger)
        self.assertNotIn(ids[1], ledger)
        item = next((self.repo / "ai-knowledge" / "items").rglob("*.md")).read_text("utf-8")
        self.assertNotIn("二つ目", item)
        self.assertIn("gp16: true", item)
        record = self.verify_records()[-1]
        self.assertEqual((record["status"], record["dropped"][0]["claim"]), ("verified", "二つ目"))
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertIn("すべての主張を確かめます", self.calls()[-1]["stdin"])

    def test_a_unit_is_redone_when_dropping_is_not_safe(self):
        cases = {
            "確かめていない主張": lambda ids: ([ids[1]], ids[:2]),
            "多すぎます": lambda ids: (ids[:2], ids),
            "1 つの主張の ID ではない": lambda ids: ([ids[1], "summary"], ids),
            "ではない所": lambda ids: ([f"{ids[0]}, {ids[1]} / summary"], ids),
            "項目に無い主張": lambda ids: (["F-net-x"], ids),
        }
        cfg = self.repo / atlas_run.CONFIG_FILE  # 4 回続けて差し戻すので、保留にさせない
        self.commit(atlas_run.CONFIG_FILE, cfg.read_text("utf-8").replace("ATLAS_MAX_TRIES=3", "ATLAS_MAX_TRIES=9"))
        ids = self.three_claims()
        for why, make in cases.items():
            with self.subTest(why):
                self.fail(*make(ids))
                before = (self.repo / "facts" / "ledger.jsonl").read_text("utf-8")
                self.assertEqual(self.verify(self.spec(), "--redo")[0], atlas_run.EXIT_INVALID)
                self.assertIn(why, self.verify_records()[-1]["not_dropped"])
                self.assertEqual((self.repo / "facts" / "ledger.jsonl").read_text("utf-8"), before)

    def test_a_pass_that_lists_unread_claims_is_asked_again_then_stops(self):
        ids = self.three_claims()
        os.environ["FAKE_VERDICT"] = json.dumps({"verdict": "pass", "problems": [], "checked": ids[:2]})
        n = len(self.calls())
        self.assertEqual(self.verify(self.spec())[0], atlas_run.EXIT_PAUSED)
        self.assertEqual(len(self.calls()), n + 2)
        self.assertIn(ids[2], self.calls()[-1]["stdin"].split("前の確認では")[1])
        self.assertEqual([r["status"] for r in self.verify_records()], ["incomplete", "paused"])
        self.assertIn("gp16: false", next((self.repo / "ai-knowledge" / "items").rglob("*.md")).read_text("utf-8"))

    def test_a_redone_unit_is_checked_only_where_it_changed(self):
        ids = self.three_claims()
        self.fail([ids[1]], ids[:2])  # 三つ目は読んでいないので、外さずに作り直す
        self.assertEqual(self.verify(self.spec())[0], atlas_run.EXIT_INVALID)
        self.assertEqual(list(self.verify_records()[-1]["accepted"]), [ids[0]])
        redone = json.loads(os.environ["FAKE_OUTPUT"])
        redone["claims"][1]["text"] = "直した"
        os.environ["FAKE_OUTPUT"] = json.dumps(redone)
        self.assertEqual(self.ask(self.spec())[0], 0)
        checked = [self.fact("直した"), ids[2]]
        os.environ["FAKE_VERDICT"] = json.dumps({"verdict": "pass", "problems": [], "checked": checked})
        self.assertEqual(self.verify(self.spec())[0], 0)
        listed = self.calls()[-1]["stdin"].split("# 今回確かめる主張")[1].split("# 確かめる項目")[0]
        self.assertNotIn(ids[0], listed)
        self.assertIn(ids[2], listed)

    def test_a_rejection_without_a_claim_id_settles_nothing(self):
        ids = self.three_claims()
        problems = [{"fact": "二つ目", "reason": "根拠と合わない"}]
        os.environ["FAKE_VERDICT"] = json.dumps({"verdict": "fail", "problems": problems, "checked": ids})
        self.assertEqual(self.verify(self.spec())[0], atlas_run.EXIT_INVALID)
        record = self.verify_records()[-1]
        self.assertNotIn("accepted", record)
        self.assertIsNone(record["rejected"])

    def test_a_later_rejection_wins_even_when_the_reason_is_cut(self):
        def rejected(**more) -> dict:
            return {"status": "rejected", "input_fingerprint": "x", "error": "F-b-1: 長い理由…", **more}

        now = {"F-a-1": "m", "F-b-1": "m"}
        first = rejected(rejected=["F-b-1"], accepted={"F-a-1": "m"})
        self.assertEqual(atlas_run.settled_claims([first], "x", now), {"F-a-1"})
        self.assertEqual(atlas_run.settled_claims([first, rejected(rejected=["F-b-1", "F-a-1"])], "x", now), set())
        self.assertEqual(atlas_run.settled_claims([first, rejected(rejected=None)], "x", now), set())

    def test_the_second_check_after_a_redo_is_not_narrowed_to_the_changed_claims(self):
        ids = self.three_claims(last="この関数はどこからも呼ばれない")
        self.fail([ids[1]], ids[1:])  # 一つ目は読んでいないので作り直す。高影響の三つ目は確かめてある
        self.assertEqual(self.verify(self.spec())[0], atlas_run.EXIT_INVALID)
        redone = json.loads(os.environ["FAKE_OUTPUT"])
        redone["claims"][1]["text"] = "直した"
        os.environ["FAKE_OUTPUT"] = json.dumps(redone)
        self.assertEqual(self.ask(self.spec())[0], 0)
        checked = [ids[0], self.fact("直した"), ids[2]]
        os.environ["FAKE_VERDICT"] = json.dumps({"verdict": "pass", "problems": [], "checked": checked})
        self.assertEqual(self.verify(self.spec())[0], 0)
        first, second = (c["stdin"] for c in self.calls()[-2:])
        self.assertIn("# 今回確かめる主張", first)
        self.assertNotIn("# 今回確かめる主張", second)

    def fact(self, claim: str) -> str:
        facts = [json.loads(x) for x in (self.repo / "facts" / "ledger.jsonl").read_text("utf-8").splitlines()]
        return next(f["id"] for f in facts if f["claim"] == claim)

    def test_the_floor_counts_what_was_dropped_before(self):
        ids = self.three_claims()
        self.fail([ids[0]], ids)
        self.assertEqual(self.verify(self.spec())[0], 0)
        self.fail([ids[1]], ids[1:])
        self.assertEqual(self.verify(self.spec(), "--redo")[0], atlas_run.EXIT_INVALID)
        self.assertIn("残り 1/3", self.verify_records()[-1]["not_dropped"])

    def test_the_second_check_can_drop_a_high_impact_claim(self):
        ids = self.three_claims(last="この関数はどこからも呼ばれない")
        fake = self.tmp / "fake_claude.py"  # 1 回目は合格、2 回目（高影響だけ）は差し戻し
        fake.write_text(
            fake.read_text("utf-8").replace(
                '"FAKE_VERDICT" if', '("FAKE_SECOND" if "今回の確かめ方" in stdin else "FAKE_VERDICT") if'
            ),
            encoding="utf-8",
        )
        self.fail([ids[2]], [ids[2]])
        os.environ["FAKE_SECOND"] = os.environ["FAKE_VERDICT"]
        self.addCleanup(os.environ.pop, "FAKE_SECOND")
        os.environ["FAKE_VERDICT"] = json.dumps({"verdict": "pass", "problems": [], "checked": ids})
        self.assertEqual(self.verify(self.spec())[0], 0)
        self.assertEqual([r["status"] for r in self.verify_records()], ["checked", "verified"])
        ledger = (self.repo / "facts" / "ledger.jsonl").read_text("utf-8")
        self.assertNotIn(ids[2], ledger)
        self.assertIn(ids[0], ledger)

    def test_an_install_without_the_setting_redoes_the_unit(self):
        cfg = self.repo / atlas_run.CONFIG_FILE
        self.commit(atlas_run.CONFIG_FILE, cfg.read_text("utf-8").replace("ATLAS_VERIFY_REJECT=drop\n", ""))
        ids = self.three_claims()
        self.fail([ids[1]], ids)
        self.assertEqual(self.verify(self.spec())[0], atlas_run.EXIT_INVALID)
        self.assertNotIn('"checked"', " ".join(self.calls()[-1]["argv"]))

    def test_contradicting_verdict_is_not_taken_as_a_result(self):
        self.assertEqual(atlas_run.read_verdict({**REJECT, "verdict": "pass"})[0], "paused")
        self.assertEqual(atlas_run.read_verdict({"verdict": "fail", "problems": []})[0], "paused")
        self.assertEqual(atlas_run.read_verdict(None)[0], "paused")
        long = {"verdict": "fail", "problems": [{"fact": "F-x", "reason": "あ" * 900}] * 2}
        self.assertGreater(len(atlas_run.read_verdict(long)[1]), 1800)  # 理由を 500 字で切らない


class SmallFixesTest(GateCase):
    def test_pending_accepts_the_folder_of_definitions(self):
        spec = self.plan_with_unit()
        rc, out, err = run("units", "pending", "--repo", str(self.repo), "--plan", str(spec.parent))
        self.assertEqual((rc, out), (0, "mod/net\tgenerate\n"), err)
        self.assertEqual(run("units", "pending", "--repo", str(self.repo), "--plan", str(self.tmp / "no"))[0], 2)

    def test_a_run_can_be_started_again_on_the_same_day(self):
        self.plan_with_unit()
        first = self.branch()
        self.assertEqual(self.r("abandon", "--reason", "やり直す")[0], 0)
        rc, _, err = self.r("start", "explore")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.branch(), f"{first}-2")
        self.assertEqual(self.ask(self.repo / "01-plan" / "units" / "mod__net.json")[0], 0)

    def test_failed_finish_leaves_no_commit(self):
        self.plan_with_unit()
        head = sh(self.repo, "git", "rev-parse", "HEAD")
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 2)
        self.assertIn("未消化の単位", err)
        self.assertEqual(sh(self.repo, "git", "rev-parse", "HEAD"), head)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")

    def test_tool_version_names_the_commit(self):
        path = self.tmp / "VERSION"
        path.write_text("codebase-atlas 0.1.0 0123456789abcdef-dirty\n", encoding="utf-8")
        self.assertEqual(atlas_run.tool_label(path), "0.1.0+0123456-dirty")
        self.assertRegex(atlas_run.tool_label(self.repo / "tool" / "VERSION"), r"^\d+\.\d+\.\d+\+[0-9a-f]{7}")

    def test_verify_in_a_shard_stays_in_the_shard(self):
        spec = self.plan_with_unit()
        self.assertEqual(self.ask(spec)[0], 0)
        rc, _, err = run("shard", "add", "--repo", str(self.repo), "a")
        self.assertEqual(rc, 0, err)
        shard = self.repo / atlas_run.SHARD_DIR / "a" / atlas_run.ATLAS_DIR
        rc, _, err = run("verify", "--repo", str(shard), "--unit-file", str(spec))
        self.assertEqual(rc, 0, err)
        self.assertEqual(sh(shard, "git", "status", "--porcelain"), "")  # 書きかけが残らない
        rc, _, err = run("shard", "merge", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        item = next((self.repo / "ai-knowledge" / "items").rglob("*.md"))
        self.assertIn("gp16: true", item.read_text("utf-8"))
        self.assertEqual(atlas_run.unit_state(self.unit_records()).get("verify"), "verified")
        self.assertEqual(self.r("gate", "milestone")[0], 0)


if __name__ == "__main__":
    unittest.main()
