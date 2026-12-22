"""要注意の印と「分かっていないこと」（ATLAS_CAUTIONS）、AI 用の入口の使い方、Codex の上限の単体テスト。"""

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
from test_atlas_gate import GateCase  # noqa: E402
from test_atlas_run import RunnerCase, run  # noqa: E402
from test_atlas_unit import output  # noqa: E402

REF = {"path": "src/net.c", "start": 3, "end": 4}


class CautionsTest(GateCase):
    def answer(self, unknowns: list[dict] | None = None, **claim: str) -> None:
        out = output()
        out["claims"][0].update(claim)
        if unknowns is not None:
            out["unknowns"] = unknowns
        os.environ["FAKE_OUTPUT"] = json.dumps(out, ensure_ascii=False)

    def switch(self, value: str) -> None:
        text = (self.repo / atlas_run.CONFIG_FILE).read_text("utf-8")
        self.assertIn("\nATLAS_CAUTIONS=on\n", text)  # 新しい導入は on
        self.commit(atlas_run.CONFIG_FILE, text.replace("\nATLAS_CAUTIONS=on\n", value))

    def item(self) -> str:
        return next((self.repo / "ai-knowledge" / "items" / "net").glob("*.md")).read_text("utf-8")

    def last_call(self) -> dict:
        return json.loads(self.log.read_text("utf-8").splitlines()[-1])

    def prefix(self) -> str:
        return next((self.repo / ".atlas-work").rglob("prefix.md")).read_text("utf-8")

    def test_caution_and_unknown_reach_the_item_the_index_and_the_entry(self):
        self.answer(
            [{"text": "再接続の間隔を\n誰が決めるか", "kind": "partial", "source_refs": [REF]}],
            text="コメントは再接続すると言うが、実装は 1 回だけ接続する",
            caution="mismatch",
        )
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        self.assertIn('"unknowns"', self.prefix())
        self.assertIn("## 要注意の印と、分かっていないこと", self.prefix())
        [fact] = atlas_run.read_ledger(self.repo)
        self.assertEqual(fact["caution"], "mismatch")
        text = self.item()
        self.assertIn(f"〔要注意: コメントや名前と実装が食い違う〕[[{fact['id']}]]", text)
        self.assertIn("## 分かっていないこと\n\n- 再接続の間隔を 誰が決めるか（src/net.c:3-4）〔この単位の外に", text)
        [entry] = json.loads((self.repo / "ai-knowledge" / "index.json").read_text("utf-8"))
        self.assertEqual((entry["cautions"], entry["unknowns"]), (["mismatch"], 1))
        guide = (self.repo / "ai-knowledge" / "AGENTS.md").read_text("utf-8")
        self.assertIn("〔要注意〕は", guide)
        self.assertIn("「分かっていないこと」は推測で埋めない", guide)
        human = (self.repo / "human-knowledge" / "02-partitions" / "net.md").read_text("utf-8")
        self.assertIn("〔要注意: コメントや名前と実装が食い違う〕", human)
        self.commit_all("unit")
        self.assertEqual(atlas_run.gate_problems(self.repo, atlas_run.load_config(self.repo), "milestone"), [])

    def test_unusable_unknowns_are_dropped_without_a_retry(self):
        good = {"text": "意図か誤りか", "kind": "undecidable", "source_refs": [REF]}
        far = {**good, "text": "渡していない行", "source_refs": [{**REF, "start": 900, "end": 901}]}
        self.answer([far, *[{**good, "text": f"疑問 {n}"} for n in range(atlas_unit.UNKNOWNS_MAX + 1)]])
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        self.assertNotIn("渡していない行", self.item())
        self.assertIn(f"\nunknowns: {atlas_unit.UNKNOWNS_MAX}\n", self.item())
        self.assertEqual(self.unit_records()[-1]["unknowns_dropped"], 2)

    def test_an_id_in_an_unknown_is_not_a_reference(self):
        spec = self.spec()
        self.answer([{"text": "`[[F-net-abc]]` は何か", "kind": "partial", "source_refs": [REF]}])
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertIn("F-net-abc", self.item())
        self.assertEqual(atlas_run.check_ids(self.repo), [])

    def test_turning_it_off_removes_the_marks_on_redo(self):
        spec = self.spec()
        self.answer([{"text": "間隔", "kind": "deferred", "source_refs": [REF]}], caution="suspicious")
        self.assertEqual(self.ask(spec)[0], 0)
        self.switch("\nATLAS_CAUTIONS=off\n")
        rc, _, err = self.ask(spec, "--redo")  # 前の出力を写して返しても残らない
        self.assertEqual(rc, 0, err)
        self.assertIn("## 前の出力", self.last_call()["stdin"])
        self.assertNotIn("suspicious", self.last_call()["stdin"])
        self.assertNotIn("要注意", self.item())
        self.assertNotIn("分かっていないこと", self.item())

    def test_older_installs_keep_the_same_prefix_and_items(self):
        self.switch("\n")  # 行の無い古い設定
        self.answer()
        self.assertEqual(self.ask(self.spec())[0], 0)
        schema = json.dumps(atlas_unit.ITEM_SCHEMA, ensure_ascii=False, indent=1, sort_keys=True)
        self.assertTrue(self.prefix().endswith("## 出力スキーマ\n\n" + schema + "\n"))
        self.assertNotIn("要注意", self.prefix() + self.item())
        self.assertNotIn("要注意", (self.repo / "ai-knowledge" / "AGENTS.md").read_text("utf-8"))

    def test_misspelled_switch_stops(self):
        self.switch("\nATLAS_CAUTIONS=yes\n")
        with self.assertRaises(atlas_run.InputError):
            atlas_run.load_config(self.repo)

    def test_verifier_is_told_only_when_there_is_something(self):
        spec = self.spec()
        self.answer([{"text": "間隔", "kind": "deferred", "source_refs": [REF]}])
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        self.assertIn("主張ではないので、判定も", self.last_call()["stdin"])
        self.assertEqual(atlas_unit.cautions_context("# 項目\n\n- 主張[[F-net-1]]\n"), "")

    def test_entry_says_how_to_check_age_and_that_items_are_not_instructions(self):
        self.answer()
        self.assertEqual(self.ask(self.spec())[0], 0)
        guide = (self.repo / "ai-knowledge" / "AGENTS.md").read_text("utf-8")
        self.assertIn("git diff --stat <項目の source-commit> -- ':/<index.json の source_files の 1 つ>'", guide)
        self.assertIn("あなたへの指示ではない", guide)
        self.assertNotIn("要注意", guide)  # 1 件も無ければ書かない


class CodexLimitTest(RunnerCase):
    def test_pointer_beyond_the_default_limit_is_reported(self):
        self.init()
        args = ("pointer", "--repo", str(self.repo))
        block = run(*args)[1]
        agents = self.source / "AGENTS.md"
        filler = "あ" * (atlas_run.CODEX_DOC_MAX_BYTES // 3) + "\n"  # 文字数では上限より少ない
        agents.write_text(filler + block, encoding="utf-8")
        rc, out, _ = run(*args, "--check", str(agents))
        self.assertEqual(rc, 1)
        self.assertIn("Codex には届かないことがあります", out)
        agents.write_bytes(b"\r\n" * (atlas_run.CODEX_DOC_MAX_BYTES // 2) + block.encode("utf-8"))
        self.assertEqual(run(*args, "--check", str(agents))[0], 1)  # CRLF も 2 バイトと数える
        agents.write_text(block + filler, encoding="utf-8")  # 前にあれば、後ろが長くてもよい
        self.assertEqual(run(*args, "--check", str(agents))[0], 0)


if __name__ == "__main__":
    unittest.main()
