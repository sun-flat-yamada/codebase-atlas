"""解析対象の入口に貼る数行（atlas_run.py pointer。#12 D21: 正本は調査側、対象に入口だけ）の単体テスト。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_run  # noqa: E402
from test_atlas_run import RunnerCase, run  # noqa: E402
from test_atlas_unit import UnitPipelineCase  # noqa: E402

LOCATION = "https://git.example.invalid/team/legacy-atlas"


class PointerTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        self.init()

    def pointer(self, *extra: str) -> tuple[int, str, str]:
        return run("pointer", "--repo", str(self.repo), *extra)

    def test_pointer_is_short_and_names_the_bundle(self):
        rc, out, err = self.pointer("--location", LOCATION)
        self.assertEqual(rc, 0, err)
        lines = out.strip().splitlines()
        self.assertLessEqual(len(lines), 8)  # 入口は小さく（束の中身は写さない）
        self.assertEqual((lines[0], lines[-1]), (atlas_run.POINTER_BEGIN, atlas_run.POINTER_END))
        self.assertIn(LOCATION, out)
        self.assertIn("review/states.json", out)
        self.assertNotIn(self.sha7, out)  # 断面は入れない（走行のたびに対象を直さなくてよい）

    def test_default_location_is_config_then_repository(self):
        out = self.pointer()[1]
        self.assertIn(f"正本は {atlas_run.ATLAS_DIR} にある", out)  # 既定は同じリポジトリの置き場
        self.assertNotIn(str(self.tmp), out)  # 手元のパスは入れない
        config = self.repo / atlas_run.CONFIG_FILE
        config.write_text(
            config.read_text("utf-8").replace("ATLAS_BUNDLE_LOCATION=", f"ATLAS_BUNDLE_LOCATION={LOCATION}"), "utf-8"
        )
        self.assertIn(LOCATION, self.pointer()[1])

    def test_check_reads_the_target_entry_without_writing(self):
        _, block, _ = self.pointer("--location", LOCATION)
        entry = self.source / "AGENTS.md"
        entry.write_text("# 開発の決まり\n\n" + block + "\n## ほかの決まり\n", encoding="utf-8")
        before = entry.read_text("utf-8")
        self.assertEqual(self.pointer("--location", LOCATION, "--check", str(entry))[0], 0)
        self.assertEqual(entry.read_text("utf-8"), before)
        entry.write_text(before.replace("使わない", "なるべく使わない"), encoding="utf-8")
        rc, out, _ = self.pointer("--location", LOCATION, "--check", str(entry))
        self.assertEqual(rc, 1)
        self.assertIn("古いか、手で直されています", out)
        entry.write_text("# 開発の決まり\n", encoding="utf-8")
        rc, out, _ = self.pointer("--location", LOCATION, "--check", str(entry))
        self.assertEqual(rc, 1)
        self.assertIn("ありません", out)

    def test_agents_md_shadowed_by_claude_md_is_reported(self):
        _, block, _ = self.pointer("--location", LOCATION)
        agents, claude = self.source / "AGENTS.md", self.source / "CLAUDE.md"
        agents.write_text(block + "\n", encoding="utf-8")
        claude.write_text("# Claude の決まり\n", encoding="utf-8")
        rc, out, _ = self.pointer("--location", LOCATION, "--check", str(agents))
        self.assertEqual(rc, 1)
        self.assertIn("Claude Code には届きません", out)
        claude.write_text("# Claude の決まり\n\n@AGENTS.md\n", encoding="utf-8")  # 取り込めば届く
        self.assertEqual(self.pointer("--location", LOCATION, "--check", str(agents))[0], 0)
        claude.write_text("# Claude の決まり\n\n" + block + "\n", encoding="utf-8")  # 同じ数行を貼っても届く
        rc, out, _ = self.pointer("--location", LOCATION, "--check", str(agents), "--check", str(claude))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("ok "), 2)


class BundleEntryTest(UnitPipelineCase):
    def test_entry_is_generated_small_and_outside_the_index(self):
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        entry = (self.repo / "ai-knowledge" / "AGENTS.md").read_text("utf-8")
        self.assertIn("- net: items/net/（1 項目）", entry)
        self.assertIn("../review/states.json", entry)
        self.assertLessEqual(len(entry.splitlines()), 150)
        index = json.loads((self.repo / "ai-knowledge" / "index.json").read_text("utf-8"))
        self.assertNotIn("AGENTS.md", [e["path"] for e in index])


if __name__ == "__main__":
    unittest.main()
