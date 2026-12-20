"""人・運用由来の根拠と運用の章（#119）の単体テスト。

人由来の事実がコードの根拠の検査（根拠の実在・ハッシュ）に落ちないこと、運用の章が台帳から決定的に作られること、
期限を過ぎた手順に結ばれた確認済みの単位を監査が要再確認にすること、コードの根拠と食い違う事実が判断待ちに積まれ、
積まれていなければゲートが止めること、形の誤り・生成器の名前・秘密情報らしいものを書かないことを確かめる。
"""

from __future__ import annotations

import datetime as _dt
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_ops  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_review import UNIT, ReviewCase  # noqa: E402
from test_atlas_run import run, sh  # noqa: E402

BASE = {
    "part": "net",
    "kind": "runbook",
    "title": "接続先の切り替え",
    "claim": "障害時は予備の接続先に切り替える。",
    "steps": ["監視で切断を確かめる", "設定の接続先を予備に変える", "再起動する"],
    "by": "user:ops-lead",
    "source_kind": "interview",
    "cite": "2026-12-01 運用担当への聞き取り",
    "verified_on": "2026-01-10",
    "recorded_at": "2026-12-20T00:00:00Z",
}


class FactTest(unittest.TestCase):
    def test_fact_shape_and_versions(self):
        f = atlas_ops.make_fact(**BASE)
        self.assertRegex(f["id"], atlas_ops.ID_RE)
        self.assertEqual(f["id"], atlas_ops.make_fact(**{**BASE, "claim": "別の言い方"})["id"])
        self.assertEqual(atlas_ops.fact_problems(f, "x"), [])
        newer = {**f, "verified_on": "2026-06-01"}
        self.assertEqual(atlas_ops.fold([f, newer])[f["id"]]["verified_on"], "2026-06-01")
        retired = {"id": f["id"], "retired": True, "by": "user:a", "reason": "廃止", "recorded_at": "x"}
        self.assertEqual(atlas_ops.fold([f, retired]), {})

    def test_bad_facts_are_refused(self):
        f = atlas_ops.make_fact(**BASE)
        cases = {
            "生成器": {**f, "source": {**f["source"], "by": "generator:atlas"}},
            "出典": {**f, "source": {**f["source"], "cite": " "}},
            "手順": {**f, "steps": []},
            "YYYY-MM-DD": {**f, "verified_on": "12/1"},
            "refs": {**f, "refs": [{"path": "a.c", "start": 1, "end": 2}]},
            "区画と題": {**f, "title": "別の題"},
        }
        for word, bad in cases.items():
            with self.subTest(word=word):
                self.assertTrue(any(word in p for p in atlas_ops.fact_problems(bad, "x")), word)
        problems = atlas_ops.fact_problems({**f, "unit": "UNIT-x", "contradicts": ["F-y"]}, "x", set(), set())
        self.assertEqual(len(problems), 2)

    def test_expiry_and_chapter_do_not_depend_on_today(self):
        f = atlas_ops.make_fact(**{**BASE, "unit": UNIT, "expires_days": 30})
        facts = atlas_ops.fold([f])
        self.assertEqual(atlas_ops.expires_on(f), _dt.date(2026, 2, 9))
        self.assertEqual(atlas_ops.expired_units(facts, _dt.date(2026, 2, 9)), {})
        self.assertIn(f["id"], atlas_ops.expired_units(facts, _dt.date(2026, 2, 10))[UNIT])
        text = atlas_ops.render_chapter(facts, ["# 運用", ""])
        self.assertIn("1. 監視で切断を確かめる", text)
        self.assertIn("期限: 2026-02-09", text)
        self.assertIn("聞き取り（2026-12-01 運用担当への聞き取り）・user:ops-lead", text)


class OpsFlowTest(ReviewCase):
    def ops(self, *argv: str) -> tuple[int, str, str]:
        return run("ops", argv[0], "--repo", str(self.repo), *argv[1:])

    def add(self, *extra: str) -> str:
        argv = ["add", "--part", "net", "--kind", "runbook", "--title", BASE["title"], "--claim", BASE["claim"]]
        argv += [x for s in BASE["steps"] for x in ("--step", s)]
        argv += ["--by", BASE["by"], "--source-kind", "interview", "--cite", BASE["cite"]]
        rc, out, err = self.ops(*argv, *extra)
        self.assertEqual(rc, 0, err)
        return out.split()[1]

    def test_human_facts_pass_the_code_evidence_gate(self):
        before = [p for p in atlas_run.gate_problems(self.repo, atlas_run.load_config(self.repo), "milestone")]
        fid = self.add("--verified-on", "2026-12-01", "--unit", UNIT)
        chapter = self.repo / atlas_ops.CHAPTER
        self.assertIn(fid, chapter.read_text("utf-8"))
        self.assertIn("07-operations.md", (self.repo / "human-knowledge" / "README.md").read_text("utf-8"))
        after = atlas_run.gate_problems(self.repo, atlas_run.load_config(self.repo), "milestone")
        self.assertEqual([p for p in after if p not in before], [])
        rc, out, _ = self.ops("list", "--today", "2026-12-20")
        self.assertIn("有効", out)

    def test_expired_runbook_makes_the_unit_stale(self):
        fid = self.add("--verified-on", "2026-01-01", "--expires-days", "90", "--unit", UNIT)
        self.record()
        commit = sh(self.source, "git", "rev-parse", "HEAD")
        out = self.audit(commit)
        self.assertIn(f"{UNIT}\tstale", out)
        self.assertEqual(self.states()["units"][UNIT], "stale")
        reports = sorted((self.repo / "review" / "audit").glob("*.md"))
        self.assertIn(fid, reports[-1].read_text("utf-8"))
        rc, _, err = self.ops("verify", "--id", fid, "--by", "user:ops-lead", "--verified-on", "2026-12-18")
        self.assertEqual(rc, 0, err)
        self.record()
        self.assertNotIn(f"{UNIT}\tstale", self.audit(commit))

    def test_contradiction_is_queued_and_checked(self):
        code_fact = atlas_run.read_ledger(self.repo)[0]["id"]
        fid = self.add("--contradicts", code_fact)
        cfg = atlas_run.load_config(self.repo)
        self.assertFalse([p for p in atlas_run.ops_problems(self.repo) if fid in p])
        rc, _, err = run("queue", "list", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertIn(fid, (self.repo / "queue" / "README.md").read_text("utf-8"))
        # キューを経ずに書いた食い違いはゲートが止める
        path = self.repo / atlas_ops.OPS_FILE
        other = atlas_ops.make_fact(**{**BASE, "title": "別の手順", "contradicts": [code_fact]})
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(other, ensure_ascii=False) + "\n")
        self.assertTrue(any(other["id"] in p for p in atlas_run.gate_problems(self.repo, cfg, "milestone")))

    def test_machines_and_secrets_are_refused(self):
        rc, _, err = self.ops(
            "add", "--part", "net", "--kind", "operation", "--title", "t", "--claim", "c",
            "--by", "generator:x", "--source-kind", "other", "--cite", "c",
        )  # fmt: skip
        self.assertEqual(rc, 2, err)
        rc, _, err = self.ops(
            "add", "--part", "net", "--kind", "operation", "--title", "鍵", "--cite", "設定",
            "--claim", "接続キーは AKIA" + "ABCDEFGHIJKLMNOP",
            "--by", "user:a", "--source-kind", "config-value",
        )  # fmt: skip
        self.assertEqual(rc, 2, err)
        self.assertIn("秘密情報", err)
        self.assertFalse((self.repo / atlas_ops.OPS_FILE).exists())


if __name__ == "__main__":
    unittest.main()
