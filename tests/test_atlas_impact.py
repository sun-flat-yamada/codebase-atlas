"""高影響の宣言の独立検証（#47・IV-1）と、調査用の規約の採番・教訓の置き場（#48）の単体テスト。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_run  # noqa: E402
import atlas_unit  # noqa: E402
from test_atlas_gate import GateCase  # noqa: E402
from test_atlas_run import ROOT  # noqa: E402
from test_atlas_unit import output  # noqa: E402


def gate(repo: Path, layer: str) -> list[str]:
    return atlas_run.gate_problems(repo, atlas_run.load_config(repo), layer)


class HighImpactTest(GateCase):
    def set_output(self, **claim: str) -> None:
        out = output(text=claim.pop("text"))
        out["claims"][0].update(claim)
        os.environ["FAKE_OUTPUT"] = json.dumps(out, ensure_ascii=False)

    def test_detected_absence_without_scope_is_sent_back(self):
        self.set_output(text="close_peer はどこからも呼ばれない")
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        # 文から拾った語を示す（やり直しで同じ語に引っかかり続けないように。#34）
        self.assertIn("高影響の主張（不在。文の「どこからも」で判定）に検証範囲（scope）がありません", err)

    def test_scoped_claim_is_a_candidate_until_the_verifier_passes(self):
        self.set_output(text="接続はここだけで張る", impact="unique", scope="src/ 全体で connect を grep した")
        spec = self.spec()
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, 0, err)
        [fact] = atlas_run.read_ledger(self.repo)
        self.assertEqual((fact["impact"], fact["scope"]), ("unique", "src/ 全体で connect を grep した"))
        item = next((self.repo / "ai-knowledge" / "items" / "net").glob("*.md")).read_text("utf-8")
        self.assertIn("〔高影響: 唯一・検証範囲: src/ 全体で connect を grep した〕", item)
        self.assertIn("  gp16: false\n", item)
        human = self.repo / "human-knowledge" / "02-partitions" / "net.md"
        self.assertIn(
            "〔高影響: 唯一・検証範囲: src/ 全体で connect を grep した・未検証（独立検証の前）〕",
            human.read_text("utf-8"),
        )
        self.commit_all("unit")
        self.assertEqual(gate(self.repo, "milestone"), [])
        self.assertTrue(any("独立検証の前" in p and fact["id"] in p for p in gate(self.repo, "finish")))
        item_path = next((self.repo / "ai-knowledge" / "items" / "net").glob("*.md"))
        before = atlas_run.item_version(item_path)
        rc, _, err = self.r("verify", "--unit-file", str(spec))
        self.assertEqual(rc, 0, err)
        self.assertIn("  gp16: true\n", item_path.read_text("utf-8"))  # 項目だけを読む側にも分かる
        self.assertEqual(atlas_run.item_version(item_path), before)  # 人の確認は外れない
        self.assertIn("・独立検証済み〕", human.read_text("utf-8"))
        self.commit_all("verified")
        self.assertFalse(any("G-INDEP" in p for p in gate(self.repo, "finish")))
        self.assertEqual(gate(self.repo, "milestone"), [])

    def test_scope_missing_in_ledger_fails_the_milestone(self):
        self.set_output(text="接続を張る")
        self.assertEqual(self.ask(self.spec())[0], 0)
        ledger = self.repo / "facts" / "ledger.jsonl"
        fact = json.loads(ledger.read_text("utf-8"))
        fact.update(impact="absence", scope="")
        ledger.write_text(json.dumps(fact, ensure_ascii=False) + "\n", encoding="utf-8")
        atlas_run.rebuild_human(self.repo)
        self.assertIn(f"高影響の宣言に検証範囲がありません: {fact['id']}（G-INDEP）", gate(self.repo, "milestone"))

    def test_detection_words(self):
        self.assertEqual(atlas_unit.claim_impact({"text": "This flag is never set"}), "absence")
        self.assertEqual(atlas_unit.claim_impact({"text": "すべての呼び出し元がロックを取る"}), "universal")
        self.assertEqual(atlas_unit.claim_impact({"text": "外部と通信しない"}), "boundary")
        self.assertEqual(atlas_unit.claim_impact({"text": "接続を張る"}), "")
        # コードの名前は言い切りではない。名前の外にあれば拾う
        self.assertEqual(
            atlas_unit.claim_impact({"text": "`failJson` の戻り値の型は `never` で、終了コード 1 で終わる"}), ""
        )
        self.assertEqual(atlas_unit.claim_impact({"text": "`a` は `b` から never called"}), "absence")
        self.assertEqual(atlas_unit.claim_impact({"text": "引用符 ` が 1 つでも never は拾う"}), "absence")
        self.assertEqual(
            atlas_unit.claim_impact({"text": "引用符`がある。すべての呼び出し元が `f` を呼ぶ"}), "universal"
        )
        self.assertEqual(atlas_unit.claim_impact({"text": "接続を張る", "impact": "unique"}), "unique")

    def test_init_writes_lessons_file(self):
        text = (self.repo / atlas_run.LESSONS_FILE).read_text("utf-8")
        self.assertIn("LL-N", text)
        self.assertIn("docs/investigation/rules.md", text)


class RuleNumberingTest(unittest.TestCase):
    def test_next_id_numbers_investigation_rules(self):
        out = subprocess.run(["bash", str(ROOT / "next-id.sh"), "IV"], capture_output=True, text=True, check=True)
        rules = (ROOT / "docs" / "investigation" / "rules.md").read_text("utf-8")
        numbers = [int(x) for x in re.findall(r"^## IV-(\d+):", rules, re.M)]
        self.assertEqual(int(out.stdout.strip()), max(numbers) + 1)
        self.assertIn("<!-- ENTRIES END -->", rules)

    def test_investigation_rule_numbers_are_unique_and_every_reference_resolves(self):
        rules = (ROOT / "docs" / "investigation" / "rules.md").read_text("utf-8")
        numbers = re.findall(r"^## IV-(\d+):", rules, re.M)
        self.assertEqual(len(numbers), len(set(numbers)), "IV の番号が重複しています")
        defined = {f"IV-{n}" for n in numbers}
        tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True)
        missing = set()
        for rel in tracked.stdout.splitlines():
            if not rel.endswith((".md", ".py", ".sh")):
                continue
            text = (ROOT / rel).read_text("utf-8", errors="replace")
            missing |= {(rel, ref) for ref in re.findall(r"\bIV-\d+\b", text) if ref not in defined}
        self.assertEqual(sorted(missing), [])  # 参照の閉包（規約の台帳に無い番号を指さない）

    def test_next_id_fails_closed_without_the_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("next-id.sh", "pipeline.md", "playbook.md"):
                (Path(tmp) / name).write_bytes((ROOT / name).read_bytes())
            proc = subprocess.run(["bash", str(Path(tmp) / "next-id.sh"), "IV"], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proc.stdout.strip(), "")
            gp = subprocess.run(["bash", str(Path(tmp) / "next-id.sh"), "GP"], capture_output=True, text=True)
            self.assertEqual(gp.returncode, 0)  # GP・SB の採番は変えていない


if __name__ == "__main__":
    unittest.main()
