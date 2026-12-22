"""区画ごとの Agent Skills の投影（tools/atlas_skills.py と atlas_run.py skills。#117・D25）の単体テスト。

既定では作らないこと、on にすると項目と確認状態から決定的に作り、否認の項目を載せないこと、
手で直したり項目とずれたりした Skills をゲートが見つけること、name と description が Skills の形に収まることを確かめる。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_run  # noqa: E402
import atlas_skills  # noqa: E402
from test_atlas_review import ReviewCase  # noqa: E402
from test_atlas_run import run  # noqa: E402


class RenderTest(unittest.TestCase):
    ITEMS = [
        {"id": "aik-b", "part": "net", "title": "送る", "presence": "cfg-a"},
        {"id": "aik-a", "part": "net", "title": "受ける | 閉じる", "presence": ""},
        {"id": "aik-c", "part": "ui", "title": "表示", "presence": ""},
    ]

    def test_render_is_deterministic_and_withholds_disputed(self):
        out = atlas_skills.render("legacy", self.ITEMS, {"aik-c": "disputed", "aik-b": "confirmed"})
        self.assertEqual(list(out), ["ai-knowledge/skills/atlas-net/SKILL.md"])  # ui は否認だけなので作らない
        text = out["ai-knowledge/skills/atlas-net/SKILL.md"]
        self.assertIn("name: atlas-net\n", text)
        self.assertLess(text.index("| aik-a |"), text.index("| aik-b |"))
        self.assertIn("受ける \\| 閉じる", text)
        self.assertIn("| 確認済み | cfg-a | ../../items/net/aik-b.md |", text)
        states = {"aik-c": "disputed", "aik-b": "confirmed"}
        self.assertEqual(out, atlas_skills.render("legacy", list(reversed(self.ITEMS)), states))
        self.assertEqual(atlas_skills.problems(out, out, 200), [])

    def test_description_is_valid_yaml_for_any_title(self):
        """表題の ": "・" #"・引用符で front-matter が壊れない（#169）。"""
        titles = ["foo: bar", "a #if b", '"引用" [x]', "{y}", "back\\slash"]
        items = [{"id": f"aik-{n}", "part": "net", "title": t, "presence": ""} for n, t in enumerate(titles)]
        out = atlas_skills.render("legacy", items, {})
        [text] = out.values()
        line = next(x for x in text.splitlines() if x.startswith("description: "))
        value = json.loads(line.partition(": ")[2])  # JSON の文字列は YAML の二重引用符の文字列でもある
        self.assertTrue(all(t in value for t in titles))
        self.assertEqual(atlas_run.front_matter(text)[0]["description"], value)
        self.assertEqual(atlas_skills.problems(out, out, 200), [])
        self.assertEqual(atlas_skills.one_line("a\x7f\x9b\ufffeb\u2028c"), "ab c")
        broken = {k: v.replace(line, "description: foo: bar") for k, v in out.items()}
        self.assertTrue(any("description を読めません" in p for p in atlas_skills.problems(broken, broken, 200)))

    def test_names_and_descriptions_fit_the_format(self):
        long = atlas_skills.skill_name("atlas", "x" * 100)
        self.assertLessEqual(len(long), atlas_skills.NAME_MAX)
        self.assertRegex(long, atlas_skills.NAME_RE)
        self.assertEqual(long, atlas_skills.skill_name("atlas", "x" * 100))
        desc = atlas_skills.description("legacy", "net", [f"表題{i}" * 10 for i in range(200)])
        self.assertLessEqual(len(desc), atlas_skills.DESCRIPTION_MAX)
        self.assertIn("ほか", desc)

    def test_problems_find_edits_strays_and_size(self):
        want = atlas_skills.render("legacy", self.ITEMS, {})
        rel = "ai-knowledge/skills/atlas-net/SKILL.md"
        edited = dict(want, **{rel: want[rel] + "手で足した\n", "ai-knowledge/skills/old/SKILL.md": "x"})
        problems = atlas_skills.problems(edited, want, 200)
        self.assertTrue(any("項目と合いません" in p for p in problems))
        self.assertTrue(any("作られない" in p for p in problems))
        self.assertTrue(any("行を超えています" in p for p in atlas_skills.problems(want, want, 5)))


class SkillsCommandTest(ReviewCase):
    def set_skills(self, value: str) -> None:
        cfg = self.repo / "atlas.config.env"
        cfg.write_text(cfg.read_text("utf-8").replace("ATLAS_SKILLS=off", f"ATLAS_SKILLS={value}"), encoding="utf-8")

    def skill(self) -> Path:
        return self.repo / atlas_skills.SKILLS_DIR / "atlas-net" / "SKILL.md"

    def test_off_by_default(self):
        self.assertFalse((self.repo / atlas_skills.SKILLS_DIR).exists())
        rc, _, err = run("skills", "--repo", str(self.repo))
        self.assertEqual(rc, 2)
        self.assertIn("ATLAS_SKILLS", err)

    def test_on_writes_skills_follows_review_and_gate_checks(self):
        self.set_skills("on")
        rc, _, err = run("skills", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        item_id = atlas_run.make_id("aik", "net", "module:mod/net")
        self.assertIn(f"| {item_id} |", self.skill().read_text("utf-8"))
        cfg = atlas_run.load_config(self.repo)
        self.assertEqual(atlas_run.skills_problems(self.repo, cfg), [])
        index = (self.repo / "ai-knowledge" / "index.json").read_text("utf-8")
        self.assertNotIn("skills/", index)  # 投影は一覧に入れない
        self.skill().write_text(self.skill().read_text("utf-8") + "手で足した\n", encoding="utf-8")
        self.assertTrue(any("項目と合いません" in p for p in atlas_run.skills_problems(self.repo, cfg)))
        self.record("disputed", "--notes", "前提が違う", "--action", "fix")
        self.assertFalse(self.skill().exists())  # 否認した項目しかない区画の Skills は消える
        self.assertEqual(atlas_run.skills_problems(self.repo, cfg), [])


if __name__ == "__main__":
    unittest.main()
