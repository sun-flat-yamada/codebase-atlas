"""固定の題材で方式 A と B を走らせて比べるハーネス（tools/atlas_ab.py。#30）の単体テスト。

採点が機械で決まること、問題ごとに方式の順番が入れ替わること、走らせ直しで同じ回を重ねないこと、
A と A の差がゼロになること（物差しの揺れ）、失敗した方式を記録して終了コードで返すことを、偽の方式で確かめる。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_ab  # noqa: E402

ARM = """
import json, sys
q = json.load(sys.stdin)
mode = sys.argv[1]
if mode == "fail":
    sys.exit(3)
files = ["src/net.c", "src/x.c"] if mode == "good" else ["src/x.c"]
print(json.dumps({"files": files, "symbols": ["connect_peer"] if mode == "good" else ["other"],
                  "presence": "cfg-a || cfg-b", "gate": mode == "good",
                  "usage": {"input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 0, "cost_usd": 0.01}}))
"""


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = atlas_ab.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class ScoreTest(unittest.TestCase):
    def test_scores_are_mechanical(self):
        answer = {"files": ["a", "b"], "symbols": ["f", "g"], "presence": "A && B"}
        got = {"files": ["c", "a", "b"], "symbols": ["f", "h"], "presence": "A&&B", "gate": True}
        s = atlas_ab.score(answer, got, 2)
        self.assertEqual(s["files_recall_at_k"], 0.5)  # 上位 2 件に入ったのは a だけ
        self.assertEqual(s["symbols_f1"], 0.5)
        self.assertEqual((s["presence_match"], s["gate_pass"]), (1.0, 1.0))

    def test_unasked_items_stay_out_of_the_average(self):
        s = atlas_ab.score({"files": ["a"]}, {"files": []}, 10)
        self.assertEqual(s["files_recall_at_k"], 0.0)
        self.assertIsNone(s["symbols_f1"])
        self.assertIsNone(s["presence_match"])
        self.assertIsNone(s["gate_pass"])

    def test_order_alternates_by_question_and_is_stable(self):
        orders = {tuple(atlas_ab.arm_order(["A", "B"], f"Q{i}", 1, "s")) for i in range(20)}
        self.assertEqual(orders, {("A", "B"), ("B", "A")})
        self.assertEqual(atlas_ab.arm_order(["A", "B"], "Q1", 1, "s"), atlas_ab.arm_order(["B", "A"], "Q1", 1, "s"))


class HarnessTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        arm = self.tmp / "arm.py"
        arm.write_text(ARM, encoding="utf-8")
        answer = {"files": ["src/net.c"], "symbols": ["connect_peer"], "presence": "cfg-a||cfg-b"}
        self.problems = self.tmp / "problems.json"
        self.problems.write_text(
            json.dumps(
                {
                    "subject": {"name": "fixture", "commit": "abc1234"},
                    "k": 1,
                    "questions": [{"id": f"Q{i}", "prompt": "接続を張る関数は？", "answer": answer} for i in range(4)],
                }
            ),
            encoding="utf-8",
        )
        self.arm = [sys.executable, str(arm)]
        self.out = self.tmp / "results.jsonl"

    def arms(self, **modes: str) -> str:
        path = self.tmp / "arms.json"
        path.write_text(json.dumps({"arms": {n: {"cmd": [*self.arm, m]} for n, m in modes.items()}}), encoding="utf-8")
        return str(path)

    def records(self) -> list[dict]:
        return atlas_ab.read_results(self.out)

    def test_a_vs_b_and_rerun_skips_done(self):
        arms = self.arms(A="good", B="bad")
        rc, _, err = run("run", "--problems", str(self.problems), "--arms", arms, "--out", str(self.out))
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.records()), 8)
        self.assertEqual({r["position"] for r in self.records() if r["arm"] == "A"}, {1, 2})  # 先にも後にも走る
        run("run", "--problems", str(self.problems), "--arms", arms, "--out", str(self.out))
        self.assertEqual(len(self.records()), 8)  # 終わった回は走らせ直さない
        rc, out, _ = run("report", "--results", str(self.out), "--format", "json")
        self.assertEqual(rc, 0)
        report = json.loads(out)
        self.assertEqual(report["arms"]["A"]["files_recall_at_k"], 1.0)
        self.assertEqual(report["arms"]["B"]["files_recall_at_k"], 0.0)
        self.assertEqual(report["diff_from_base"]["B"]["symbols_f1"], -1.0)
        rc, md, _ = run("report", "--results", str(self.out))
        self.assertIn("| A | 4 | 0 |", md)

    def test_a_vs_a_measures_no_spread_and_repeats(self):
        arms = self.arms(A="good", A2="good")
        rc, _, err = run(
            "run", "--problems", str(self.problems), "--arms", arms, "--out", str(self.out), "--repeats", "2"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.records()), 16)
        report = json.loads(run("report", "--results", str(self.out), "--format", "json")[1])
        diffs = report["diff_from_base"]["A2"]
        self.assertTrue(all(diffs[k] in (0, 0.0) for k in atlas_ab.SCORES))

    def test_failed_arm_is_recorded_and_retried(self):
        arms = self.arms(A="good", B="fail")
        rc, _, _ = run("run", "--problems", str(self.problems), "--arms", arms, "--out", str(self.out))
        self.assertEqual(rc, 1)
        failed = [r for r in self.records() if r["status"] == "failed"]
        self.assertEqual(len(failed), 4)
        self.assertIn("exit 3", failed[0]["error"])
        run("run", "--problems", str(self.problems), "--arms", arms, "--out", str(self.out))
        self.assertEqual(len(self.records()), 12)  # 失敗した回だけ走らせ直す

    def test_changed_arm_is_run_again_and_not_mixed(self):
        """同じ名前のまま cmd や env を変えた方式に、前の結果を使い回さない（#208）。"""
        argv = ("run", "--problems", str(self.problems), "--out", str(self.out), "--arms")
        run(*argv, self.arms(A="good", B="bad"))
        run(*argv, self.arms(A="good", B="good"))
        self.assertEqual(len(self.records()), 12)  # B だけ走らせ直す
        _, out, err = run("report", "--results", str(self.out), "--format", "json")
        report = json.loads(out)
        self.assertEqual((report["arms"]["B"]["runs"], report["arms"]["B"]["files_recall_at_k"]), (4, 1.0))
        self.assertIn("違う定義で走らせた記録 4 件", err)
        # 定義を元に戻すと、前の結果を使い回して記録は増えない。方式ファイルを渡せば、いまの定義の記録で比べる
        run(*argv, self.arms(A="good", B="bad"))
        self.assertEqual(len(self.records()), 12)
        back = ("report", "--results", str(self.out), "--format", "json", "--arms", str(self.tmp / "arms.json"))
        report = json.loads(run(*back)[1])
        self.assertEqual((report["arms"]["B"]["runs"], report["arms"]["B"]["files_recall_at_k"] < 1.0), (4, True))
        a = {"cmd": ["x"], "env": {"MODEL": "1"}}
        self.assertNotEqual(atlas_ab.arm_sha(a), atlas_ab.arm_sha({**a, "env": {"MODEL": "2"}}))
        # 定義の分からない前の版の記録は、済みとは見なさない
        old = [{k: v for k, v in r.items() if k != "arm_sha256"} for r in self.records() if r["arm"] == "A"]
        self.out.write_text("".join(json.dumps(r) + "\n" for r in old), encoding="utf-8")
        run(*argv, self.arms(A="good", B="bad"))
        self.assertEqual(len(self.records()), len(old) + 8)

    def test_difference_uses_the_pairs_both_answered(self):
        """片方だけが失敗した問題で、失敗した方式が良く見えない（#208）。"""

        def record(arm: str, q: str, cost: float | None) -> dict:
            usage = {"cost_usd": cost} if cost is not None else {}
            status = "failed" if cost is None else "done"
            return {
                "arm": arm,
                "question": q,
                "repeat": 1,
                "position": 1,
                "status": status,
                "scores": {},
                "usage": usage,
                "elapsed_s": 1.0,
                "problems_sha256": "x" * 64,
            }

        rows = [record("A", "easy", 1), record("A", "hard", 9), record("B", "easy", 2), record("B", "hard", None)]
        self.out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        report = json.loads(run("report", "--results", str(self.out), "--format", "json")[1])
        self.assertEqual(report["diff_from_base"]["B"]["cost_usd"], 1.0)  # 平均どうしの差なら 2 − 5 = −3
        self.assertEqual((report["pairs"]["B"]["answered"], report["pairs"]["B"]["cost_usd"]), (1, 1))
        self.assertIn("| B | 1 |", run("report", "--results", str(self.out))[1])

    def test_garbled_output_does_not_stop_the_run(self):
        bad = self.tmp / "bytes.py"
        bad.write_text("import sys\nsys.stdin.read()\nsys.stdout.buffer.write(b'\\xff\\xfe')\n", encoding="utf-8")
        arms = self.tmp / "arms.json"
        cmds = {"A": {"cmd": [*self.arm, "good"]}, "B": {"cmd": [sys.executable, str(bad)]}}
        arms.write_text(json.dumps({"arms": cmds}), encoding="utf-8")
        rc, _, _ = run("run", "--problems", str(self.problems), "--arms", str(arms), "--out", str(self.out))
        self.assertEqual(rc, 1)
        self.assertEqual([r["status"] for r in self.records() if r["arm"] == "B"], ["failed"] * 4)
        self.assertEqual([r["status"] for r in self.records() if r["arm"] == "A"], ["done"] * 4)

    def test_bad_inputs_exit_2(self):
        one = self.tmp / "one.json"
        one.write_text(json.dumps({"arms": {"A": {"cmd": self.arm}}}), encoding="utf-8")
        rc, _, err = run("run", "--problems", str(self.problems), "--arms", str(one), "--out", str(self.out))
        self.assertEqual(rc, 2)
        self.assertIn("2 つ以上", err)
        dup = self.tmp / "dup.json"
        dup.write_text(json.dumps({"questions": [{"id": "Q", "prompt": "", "answer": {}}] * 2}), encoding="utf-8")
        self.assertEqual(run("run", "--problems", str(dup), "--arms", self.arms(A="good", B="bad"), "--out", "x")[0], 2)
        self.assertEqual(run("report", "--results", str(self.tmp / "none.jsonl"))[0], 2)


if __name__ == "__main__":
    unittest.main()
