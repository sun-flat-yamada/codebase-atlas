"""AI 用の項目の OKF v0.3 の束（tools/atlas_okf.py・atlas_run.py okf。#142・D27）の単体テスト。

束の形（index.md の okf_version・概念の type・generated・verified・sources・x- の拡張）と、確認状態の対応
（未確認は draft、確認済みは human: の verified、否認は束に入れない）、同じ入力から同じ束になることを確かめる。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_okf  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_review import ReviewCase  # noqa: E402
from test_atlas_run import run  # noqa: E402

ITEM = {
    "id": "AIK-net-1",
    "part": "net",
    "title": "ネットワーク層",
    "summary": "接続を張って保つ。再試行は 3 回まで。",
    "type": "module",
    "presence": "cfg-a",
    "units": ["U-net"],
    "derived_from": ["F-2", "F-1"],
    "source_paths": ["src/net.c:3-9"],
    "source_commit": "a" * 40,
    "body": "# ネットワーク層\n\n接続を張って保つ。\n",
}


def frontmatter(text: str) -> str:
    return text.split("---\n", 2)[1]


class RenderTest(unittest.TestCase):
    def test_unreviewed_item_is_a_draft_concept(self):
        files = atlas_okf.render([ITEM], {}, {}, {"AIK-net-1": "2026-12-20T10:00:00+09:00"}, "shop")
        self.assertEqual(sorted(files), ["index.md", "net/AIK-net-1.md", "net/index.md"])
        fm = frontmatter(files["net/AIK-net-1.md"])
        self.assertIn('type: "module"', fm)
        self.assertIn('description: "接続を張って保つ。"', fm)
        self.assertIn('generated: { by: "codebase-atlas/atlas_okf-1", at: "2026-12-20T10:00:00+09:00" }', fm)
        self.assertIn("status: draft", fm)
        self.assertNotIn("verified", fm)
        self.assertIn(f'resource: "src/net.c:3-9@{"a" * 40}"', fm)
        self.assertIn('x-codebase-atlas-derived-from: ["F-1", "F-2"]', fm)
        root = files["index.md"]
        self.assertTrue(root.startswith('---\nokf_version: "0.3"\n'))
        self.assertIn("* [net](/net/) - 区画 net の項目（1 件）", root)
        self.assertFalse(files["net/index.md"].startswith("---"))  # 区画の索引に front-matter は付けない
        self.assertIn("* [ネットワーク層](/net/AIK-net-1.md) - 接続を張って保つ。", files["net/index.md"])

    def test_confirmed_item_carries_the_reviewers(self):
        latest = {"U-net": {"reviewer": "github:alice", "reviewed_at": "2026-12-21T09:00:00Z", "status": "confirmed"}}
        fm = frontmatter(atlas_okf.render([ITEM], {"AIK-net-1": "confirmed"}, latest, {}, "shop")["net/AIK-net-1.md"])
        self.assertIn('verified:\n  - by: "human:alice"\n    at: "2026-12-21T09:00:00Z"', fm)
        self.assertNotIn("status:", fm)
        self.assertIn('generated: { by: "codebase-atlas/atlas_okf-1" }', fm)  # 時刻が分からなければ書かない
        self.assertEqual(atlas_okf.actor("bot:ci"), "process:ci")

    def test_disputed_item_is_withheld(self):
        files = atlas_okf.render([ITEM], {"AIK-net-1": "disputed"}, {}, {}, "shop")
        self.assertEqual(sorted(files), ["index.md"])
        self.assertIn("x-codebase-atlas-withheld: 1", files["index.md"])

    def test_deterministic(self):
        items = [ITEM, {**ITEM, "id": "AIK-db-1", "part": "db"}]
        self.assertEqual(atlas_okf.render(items, {}, {}, {}, "x"), atlas_okf.render(items[::-1], {}, {}, {}, "x"))


class CommandTest(ReviewCase):
    def test_okf_command_writes_the_bundle(self):
        rc, out, err = run("okf", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        item_id = atlas_run.make_id("aik", "net", "module:mod/net")
        concept = self.repo / atlas_okf.OKF_DIR / "net" / f"{item_id}.md"
        fm = frontmatter(concept.read_text("utf-8"))
        self.assertIn("status: draft", fm)
        self.assertRegex(fm, r'generated: \{ by: "codebase-atlas/atlas_okf-1", at: "\d{4}-')
        self.record()
        self.assertEqual(run("okf", "--repo", str(self.repo))[0], 0)
        fm = frontmatter(concept.read_text("utf-8"))
        self.assertIn('- by: "human:reviewer"', fm)
        self.record("disputed", "--notes", "前提が違う", "--action", "fix")
        self.assertEqual(run("okf", "--repo", str(self.repo))[0], 0)
        self.assertFalse(concept.exists())  # 否認した項目は消える（束は写し）


if __name__ == "__main__":
    unittest.main()
