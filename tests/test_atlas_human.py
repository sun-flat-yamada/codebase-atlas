"""人間用ナレッジの投影と検査（#42）・分母を縮める判断の ADR（#44）・Playbook の呼び方（#45）の単体テスト。

合成の題材で、台帳から human-knowledge/ が作られて G-AIK-COVER と人間用の検査が通ること、
壊した題材（章の欠落・台帳に無い事実・AI 用が使っていない事実・空の図）で FAIL すること、
構成を外したのに ADR が無いと完了のゲートが FAIL し、ADR を足すと通ること、
Playbook の数え方が仕様生成ワークフローと同じ呼び方で数えた値と一致することを確かめる。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_human  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_run import ROOT, RunnerCase, run, sh  # noqa: E402
from test_atlas_unit import UnitPipelineCase  # noqa: E402


def gate(repo: Path, layer: str = "milestone") -> list[str]:
    return atlas_run.gate_problems(repo, atlas_run.load_config(repo), layer)


class HumanProjectionTest(UnitPipelineCase):
    def setUp(self) -> None:
        super().setUp()
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "--allow-empty", "-m", "unit")
        self.item_id = atlas_run.make_id("aik", "net", "module:mod/net")
        self.fact_id = atlas_run.read_ledger(self.repo)[0]["id"]

    def chapter(self, rel: str) -> Path:
        return self.repo / rel

    def test_chapters_are_projected_from_the_ledger(self):
        for rel in (
            atlas_human.ENTRY,
            atlas_human.OVERVIEW,
            f"{atlas_human.PARTITIONS_DIR}/net.md",
            atlas_human.DOMAIN,
            atlas_human.BEHAVIOR,
            atlas_human.BOUNDARIES,
            atlas_human.CONFIGURATIONS,
        ):
            self.assertTrue(self.chapter(rel).is_file(), rel)
        part = self.chapter(f"{atlas_human.PARTITIONS_DIR}/net.md").read_text("utf-8")
        self.assertIn(f"[[{self.item_id}]]", part)
        self.assertIn(f"[[{self.fact_id}]]", part)
        self.assertIn("src/net.c:3-5", part)
        configs = self.chapter(atlas_human.CONFIGURATIONS).read_text("utf-8")
        self.assertIn("| cfg-a | 1 |", configs)
        self.assertIn("〔cfg-a || cfg-b〕", configs)
        self.assertEqual(gate(self.repo), [])
        # 同じ台帳から同じ章（作り直しても差分が出ない）
        rc, _, err = run("human", "render", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")

    def test_missing_chapter_fails(self):
        self.chapter(atlas_human.BEHAVIOR).unlink()
        self.assertIn(f"章がありません: {atlas_human.BEHAVIOR}（G-HK-CHAPTER）", gate(self.repo))

    def test_fact_not_in_ledger_fails(self):
        path = self.chapter(f"{atlas_human.PARTITIONS_DIR}/net.md")
        ghost = atlas_run.make_id("fact", "net", "誰も書いていない主張")
        path.write_text(path.read_text("utf-8") + f"- 台帳に無い主張 [[{ghost}]]\n", encoding="utf-8")
        problems = gate(self.repo)
        self.assertTrue(any("台帳に無い事実を載せています" in p and ghost in p for p in problems), problems)
        self.assertTrue(any("台帳からの投影と合いません" in p for p in problems), problems)

    def test_fact_without_ai_item_fails_even_when_rendered(self):
        ledger = self.repo / "facts" / "ledger.jsonl"
        orphan = {
            "id": atlas_run.make_id("fact", "net", "AI 用に無い主張"),
            "kind": "note",
            "claim": "孤立",
            "refs": [],
        }
        ledger.write_text(ledger.read_text("utf-8") + json.dumps(orphan, ensure_ascii=False) + "\n", "utf-8")
        atlas_run.rebuild_human(self.repo)  # 人間用には載る。AI 用が使っていないことを見つける（逆向き）
        self.assertIn(f"AI 用の項目が使っていない事実: {orphan['id']}（G-AIK-COVER）", gate(self.repo))

    def test_ai_item_missing_from_human_side_fails(self):
        path = self.chapter(f"{atlas_human.PARTITIONS_DIR}/net.md")
        path.write_text(path.read_text("utf-8").replace(f"[[{self.item_id}]]", ""), encoding="utf-8")
        self.assertIn(f"人間用に載っていない AI 用の項目: {self.item_id}（G-AIK-COVER）", gate(self.repo))

    def test_hand_written_chapter_outside_notes_fails_but_notes_pass(self):
        self.commit("human-knowledge/notes/memo.md", "# 注記\n\n人が足した説明。\n")
        self.assertEqual(gate(self.repo), [])
        self.commit("human-knowledge/extra.md", "# 片方だけの説明\n")
        self.assertTrue(any("台帳から作っていない章" in p for p in gate(self.repo)))

    def test_empty_diagram_fails(self):
        rendered = {atlas_human.ENTRY: "# 入口\n\n```mermaid\nflowchart LR\n```\n"}
        problems = atlas_human.human_problems(rendered, rendered, [], [{"id": "AIK-a-0000000000"}])
        self.assertTrue(any("図が空です" in p for p in problems), problems)

    def test_domain_and_dependency_diagrams_come_from_the_plan(self):
        facts = atlas_run.read_ledger(self.repo)
        items = atlas_run.read_items(self.repo)
        model = {
            "partitions": [{"id": "net", "summary": "通信"}],
            "domain": {"concepts": [{"name": "接続"}], "relations": []},
            "boundaries": [{"id": "peer", "kind": "tcp"}],
        }
        out = atlas_human.render(facts, items, model, ["cfg-a"], Counter({("net", "core"): 3}), atlas_run.make_id)
        self.assertIn("classDiagram", out[atlas_human.DOMAIN])
        self.assertIn("-->|3|", out[atlas_human.OVERVIEW])
        self.assertIn("peer（tcp）", out[atlas_human.BOUNDARIES])
        self.assertEqual(
            out, atlas_human.render(facts, items, model, ["cfg-a"], Counter({("net", "core"): 3}), atlas_run.make_id)
        )

    def test_presence_all_is_not_a_condition(self):
        facts = [dict(f) for f in atlas_run.read_ledger(self.repo)]
        facts[0]["presence"] = "all"
        extra = {**facts[0], "id": facts[0]["id"][:-1] + "x", "presence": "cfg-a || cfg-b"}
        out = atlas_human.render(
            facts + [extra], atlas_run.read_items(self.repo), None, ["cfg-a"], Counter(), atlas_run.make_id
        )
        conf = out[atlas_human.CONFIGURATIONS]
        self.assertNotIn("〔all〕", conf)
        self.assertIn("| cfg-a | 1 |", conf)
        self.assertIn("すべての構成で成り立つ事実（presence: all）: 1 件", conf)


class DenominatorAdrTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        self.init()

    def test_dropping_a_configuration_needs_an_adr(self):
        self.assertTrue((self.repo / atlas_run.DECISIONS_FILE).is_file())
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": ["a", "b"]}))
        self.assertEqual(self.r("finish")[0], 0)
        first = json.loads(
            (self.repo / "runs" / f"setup-20261219-{self.sha7}" / atlas_run.DENOMINATOR_FILE).read_text("utf-8")
        )
        self.assertEqual(first["configurations"], ["a", "b"])
        with mock.patch.dict(os.environ, {"ATLAS_TODAY": "20261220"}):
            self.assertEqual(self.r("start", "setup")[0], 0)
            self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": ["a"]}))
            rc, _, err = self.r("finish")
            self.assertEqual(rc, 2)
            self.assertIn("config:b", err)
            adr = (
                "\n## ADR-1: 構成 b を外す\n\n- **判断日**: 2026-12-20\n- **背景**: 出荷していない\n"
                "- **選択肢**: (1) 残す (2) 外す\n- **決定**: (2)\n- **理由**: 使われていない\n"
                "- **影響**: b だけの知識は作らない\n- **分母から外す**: config:b\n"
            )
            decisions = self.repo / atlas_run.DECISIONS_FILE
            self.commit(atlas_run.DECISIONS_FILE, decisions.read_text("utf-8") + adr)
            rc, _, err = self.r("finish")
            self.assertEqual(rc, 0, err)

    def test_example_inside_the_comment_does_not_count(self):
        drops, problems = atlas_run.adr_drops(atlas_run.DECISIONS_TEMPLATE)
        self.assertEqual((drops, problems), (set(), []))

    def test_example_inside_a_code_block_does_not_count(self):
        text = (
            "## ADR-1: a\n- **分母から外す**: unit:x\n\n書き方の例:\n\n```markdown\n## ADR-9: 例\n"
            "- **分母から外す**: config:example\n```\n~~~\n- **分母から外す**: unit:y\n~~~\n"
        )
        drops, problems = atlas_run.adr_drops(text)
        self.assertEqual((drops, problems), ({"unit:x"}, []))

    def test_duplicate_adr_numbers_are_reported(self):
        text = "## ADR-1: a\n- **分母から外す**: unit:x\n## ADR-1: b\n- **分母から外す**: partition:y、config:z\n"
        drops, problems = atlas_run.adr_drops(text)
        self.assertEqual(drops, {"unit:x", "partition:y", "config:z"})
        self.assertTrue(any("重複" in p for p in problems))


JAVA = {
    "pom.xml": "<project><modules>\n<module>api</module>\n<module>core</module>\n</modules></project>\n",
    "api/src/main/java/shop/OrderResource.java": '@Path("/orders")\npublic class OrderResource {}\n',
    "api/src/main/java/shop/ItemResource.java": '@Path("/items")\npublic class ItemResource {}\n',
    "core/src/main/java/shop/Order.java": '@Entity\n@Table(name = "ORDERS")\npublic class Order {}\n',
    "core/src/test/java/shop/FakeResource.java": '@Path("/fake")\npublic class FakeResource {}\n',
}


class PlaybookTest(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        for rel, text in JAVA.items():
            path = self.source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "java")
        self.sha7 = sh(self.source, "git", "rev-parse", "--short=7", "HEAD")

    def direct(self, sub: str) -> str:
        script = ROOT / "playbooks" / "java-jaxrs-jpa" / "gate-snippets.sh"
        return subprocess.run(
            ["bash", str(script), sub, str(self.source)], capture_output=True, text=True, check=True
        ).stdout.strip()

    def test_counts_match_the_spec_workflow_call(self):
        expected = {sub: self.direct(sub) for sub in ("ep", "bnd", "mod")}  # 置き場を入れる前の解析対象で数える
        rc, _, err = run("init", str(self.source), "legacy", "--playbook", "java-jaxrs-jpa")
        self.assertEqual(rc, 0, err)
        self.assertIn("ATLAS_PLAYBOOK=java-jaxrs-jpa", (self.repo / "atlas.config.env").read_text("utf-8"))
        record = json.loads((self.repo / "runs" / f"setup-20261219-{self.sha7}" / "run.json").read_text("utf-8"))
        playbook = record["playbook"]
        self.assertEqual(playbook["name"], "java-jaxrs-jpa")
        self.assertEqual(len(playbook["sha256"]), 64)
        self.assertEqual(playbook["counts"], expected)  # 置き場（ツールの写し）は数えない
        self.assertEqual(playbook["counts"], {"ep": "2", "bnd": "1", "mod": "2"})  # テストコードは数えない
        listed = atlas_run.playbook_list(atlas_run.load_config(self.repo), "list-ep")
        self.assertEqual(listed, sorted(listed))
        self.assertEqual(len(listed), 2)
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": ["default"]}))
        self.assertEqual(self.r("finish")[0], 0)
        den = json.loads(
            (self.repo / "runs" / f"setup-20261219-{self.sha7}" / atlas_run.DENOMINATOR_FILE).read_text("utf-8")
        )
        self.assertEqual(den["playbook_counts"], playbook["counts"])

    def test_tab_separated_lists_and_settings_reach_the_playbook(self):
        # 一覧が「種類<TAB>名前<TAB>path:行」の Playbook でも入口のパスが取れ、除外の設定が渡る（#21）
        pb = self.tmp / "pb"
        pb.mkdir()
        (pb / "gate-snippets.sh").write_text(
            "#!/bin/bash\n"
            'case "$1" in\n'
            '  list-ep) printf "screen\\tLogin\\t%s:12\\n" "$(cd "$2" && find . -name "*.java" | sort | head -1)";'
            ' printf "note\\tno path here\\n" ;;\n'
            '  ep) echo "${SCAN_EXCLUDE:-none}" ;;\n'
            "esac\n",
            encoding="utf-8",
        )
        self.assertEqual(run("init", str(self.source), "legacy")[0], 0)
        config = self.repo / "atlas.config.env"
        text = config.read_text("utf-8").replace("ATLAS_PLAYBOOK=", f"ATLAS_PLAYBOOK={pb}")
        config.write_text(text + "PLAYBOOK_SCAN_EXCLUDE='/generated/'\n", encoding="utf-8")
        cfg = atlas_run.load_config(self.repo)
        listed = atlas_run.playbook_list(cfg, "list-ep")
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0].endswith(".java") and not listed[0].startswith("./") and ":" not in listed[0])
        self.assertEqual(atlas_run.playbook_count(cfg, "ep"), "/generated/")
        self.assertEqual(atlas_run.playbook_record(cfg)["settings"], {"PLAYBOOK_SCAN_EXCLUDE": "/generated/"})
        self.assertEqual(
            atlas_run.denominator(self.repo, cfg)["playbook_settings"], {"PLAYBOOK_SCAN_EXCLUDE": "/generated/"}
        )

    def test_listed_paths_stay_inside_the_target(self):
        """途中の .. やリンクで解析対象の外を指すパスは使わず、同じ行の次の列を見る（#161）。"""
        pb = self.tmp / "pb"
        pb.mkdir()
        inside = next(p for p in self.source.rglob("*.java")).relative_to(self.source).as_posix()
        top = inside.split("/")[0]
        up = f"{top}/../../outside.java"
        (pb / "gate-snippets.sh").write_text(
            f'printf "a\\t{up}:1\\t{inside}:2\\n"\nprintf "link.java\\n"\nprintf "b\\t..name\\n"\n', encoding="utf-8"
        )
        self.assertEqual(run("init", str(self.source), "legacy")[0], 0)
        cfg = {**atlas_run.load_config(self.repo), "ATLAS_PLAYBOOK": str(pb)}
        source = atlas_run.source_dir(cfg)
        (source.parent / "outside.java").write_text("x", encoding="utf-8")
        (source / "link.java").symlink_to(source.parent / "outside.java")
        self.assertTrue((source / up).is_file() and (source / "link.java").is_file())
        self.assertEqual(atlas_run.playbook_list(cfg, "list-ep"), [inside])
        (pb / "gate-snippets.sh").write_text(f'printf "{top}/../{inside}:3\\n{inside}\\n"\n', encoding="utf-8")
        self.assertEqual(atlas_run.playbook_list(cfg, "list-ep"), [inside])  # .. を通っても中なら使う

    def fake_playbook(self, name: str, body: str) -> Path:
        pb = self.tmp / name
        pb.mkdir()
        (pb / "gate-snippets.sh").write_text(f'#!/bin/bash\ncase "$1" in\n{body}\nesac\n', encoding="utf-8")
        return pb

    def test_two_playbooks_keep_their_entries_and_counts_apart(self):
        """並べた Playbook の入口と数は、足し合わせずに Playbook ごとに残る（#186）。"""
        rc, _, err = run(
            "init", str(self.source), "legacy", "--playbook", "java-jaxrs-jpa", "--playbook", "angular-typescript"
        )
        self.assertEqual(rc, 0, err)
        self.assertIn(
            "ATLAS_PLAYBOOK='java-jaxrs-jpa angular-typescript'\n", (self.repo / "atlas.config.env").read_text("utf-8")
        )
        for name in ("java-jaxrs-jpa", "angular-typescript"):
            self.assertTrue((self.repo / "tool" / "playbooks" / name / "gate-snippets.sh").is_file())
        record = json.loads((self.repo / "runs" / f"setup-20261219-{self.sha7}" / "run.json").read_text("utf-8"))
        self.assertNotIn("playbook", record)
        by_name = {p["name"]: p for p in record["playbooks"]}
        self.assertEqual(list(by_name), ["java-jaxrs-jpa", "angular-typescript"])
        self.assertEqual(by_name["java-jaxrs-jpa"]["counts"], {"ep": "2", "bnd": "1", "mod": "2"})
        self.assertNotEqual(by_name["java-jaxrs-jpa"]["sha256"], by_name["angular-typescript"]["sha256"])
        den = atlas_run.denominator(self.repo, atlas_run.load_config(self.repo))
        self.assertNotIn("playbook_counts", den)
        self.assertEqual(den["playbook_counts_by_name"], {n: p["counts"] for n, p in by_name.items()})

    def test_sample_records_the_entries_of_each_playbook(self):
        java = "api/src/main/java/shop/OrderResource.java"
        item = "api/src/main/java/shop/ItemResource.java"
        a = self.fake_playbook("pb-a", f'  list-ep) printf "{java}\\n{item}\\n" ;;')
        b = self.fake_playbook("pb-b", f'  list-ep) printf "screen\\tx\\t{java}:1\\n" ;;')
        self.assertEqual(run("init", str(self.source), "legacy")[0], 0)
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": ["default"]}))
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        config = self.repo / "atlas.config.env"
        base = config.read_text("utf-8")
        config.write_text(base.replace("ATLAS_PLAYBOOK=\n", f"ATLAS_PLAYBOOK='{a} {b}'\n"), encoding="utf-8")
        graph = self.tmp / "graph.json"
        nodes = [{"id": f, "label": Path(f).name, "file_type": "code", "source_file": f} for f in (java, item)]
        graph.write_text(json.dumps({"nodes": nodes, "links": []}), encoding="utf-8")
        self.assertEqual(run("plan", "init", "--graph", str(graph), "--repo", str(self.repo))[0], 0)
        rc, _, err = run("plan", "sample", "--graph", str(graph), "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        entries = self.repo / "01-plan" / "plan" / "entries.tsv"
        self.assertEqual(
            entries.read_text("utf-8").splitlines(),
            ["playbook\tfile", f"pb-a\t{java}", f"pb-a\t{item}", f"pb-b\t{java}"],
        )
        # 入口を手で渡したときは、前の一覧を残さない
        given = self.tmp / "entries.txt"
        given.write_text(java + "\n", encoding="utf-8")
        self.assertEqual(
            run("plan", "sample", "--graph", str(graph), "--entries", str(given), "--repo", str(self.repo))[0], 0
        )
        self.assertFalse(entries.exists())

    def test_surface_of_several_playbooks(self):
        """list-surface を持つものだけをつなぎ、持たないものは知らせる。持つのに失敗したら止める（#186）。"""
        self.assertEqual(run("init", str(self.source), "legacy")[0], 0)
        a = self.fake_playbook("pb-a", '  list-surface) printf "api\\tf\\ta.h:1\\tdecl" ;;')
        b = self.fake_playbook("pb-b", '  list-surface) printf "option\\tg\\tb.ts:2\\tdecl\\n" ;;')
        none = self.fake_playbook("pb-none", "  ep) echo 1 ;;")
        broken = self.fake_playbook("pb-broken", "  list-surface) exit 3 ;;")
        cfg = atlas_run.load_config(self.repo)

        def surface(*books: Path) -> tuple[str, str]:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                text = atlas_run.playbook_surface({**cfg, "ATLAS_PLAYBOOK": " ".join(map(str, books))})
            return text, err.getvalue()

        text, err = surface(a, none, b)
        self.assertEqual(text, "api\tf\ta.h:1\tdecl\noption\tg\tb.ts:2\tdecl\n")
        self.assertIn("pb-none", err)
        with self.assertRaises(atlas_run.InputError):
            surface(a, broken)
        with self.assertRaises(atlas_run.InputError):
            surface(none, self.fake_playbook("pb-none2", "  ep) echo 1 ;;"))

    def test_playbook_names_are_checked_when_several_are_listed(self):
        cases = {
            ("java-jaxrs-jpa", "no-such-playbook"): "no-such-playbook",
            ("java-jaxrs-jpa", "java-jaxrs-jpa"): "重なって",
        }
        for names, message in cases.items():
            flags = [x for n in names for x in ("--playbook", n)]
            rc, _, err = run("init", str(self.source), "legacy", *flags)
            self.assertEqual(rc, 2)
            self.assertIn(message, err)
            self.assertFalse(self.repo.exists())
            with self.assertRaises(atlas_run.InputError):
                atlas_run.playbook_cfgs({"ATLAS_PLAYBOOK": " ".join(names)})
        spaced = self.fake_playbook("my book", "  ep) echo 1 ;;")  # 空白を含む 1 つのパスは、区切らない
        cfg = {"ATLAS_PLAYBOOK": str(spaced)}
        self.assertEqual(atlas_run.playbook_cfgs(cfg), [cfg])
        rc, _, err = run("init", str(self.source), "legacy", "--playbook", "java-jaxrs-jpa", "--playbook", str(spaced))
        self.assertEqual(rc, 2)
        self.assertIn("空白", err)
        rc, _, err = run("init", str(self.source), "legacy", "--playbook", str(spaced))
        self.assertEqual(rc, 0, err)
        cfg = atlas_run.load_config(self.repo)
        self.assertEqual(cfg["ATLAS_PLAYBOOK"], "my book")
        self.assertEqual(atlas_run.playbook_cfgs(cfg), [cfg])  # 写しの中の、空白を含む 1 つの名前

    def test_playbooks_from_outside_the_framework_survive_an_upgrade(self):
        """本体に無い Playbook を並べても、走行の数と upgrade-tool が写しを使う（#186）。"""
        books = [self.fake_playbook(n, f"  ep) echo {i} ;;") for i, n in enumerate(("pb-a", "pb-b"), 1)]
        flags = [x for b in books for x in ("--playbook", str(b))]
        rc, _, err = run("init", str(self.source), "legacy", *flags)
        self.assertEqual(rc, 0, err)
        record = json.loads((self.repo / "runs" / f"setup-20261219-{self.sha7}" / "run.json").read_text("utf-8"))
        self.assertEqual({p["name"]: p["counts"]["ep"] for p in record["playbooks"]}, {"pb-a": "1", "pb-b": "2"})
        self.commit(atlas_run.LOCK_FILE, json.dumps({"configurations": ["default"]}))
        self.assertEqual(self.r("finish")[0], 0)
        rc, _, err = run("upgrade-tool", str(self.source))
        self.assertEqual(rc, 0, err)
        for name in ("pb-a", "pb-b"):
            self.assertTrue((self.repo / "tool" / "playbooks" / name / "gate-snippets.sh").is_file())
        self.assertEqual(atlas_run.tool_problems(self.repo), [])
        # 綴り違いは、写しもブランチも変えずに止まる
        config = self.repo / "atlas.config.env"
        config.write_text(config.read_text("utf-8").replace("'pb-a pb-b'", "'pb-a pb-x'"), encoding="utf-8")
        sh(self.source, "git", "commit", "-qam", "typo")
        rc, _, err = run("upgrade-tool", str(self.source))
        self.assertEqual(rc, 2)
        self.assertIn("pb-x", err)
        with self.assertRaises(atlas_run.InputError):
            atlas_run.begin_run(self.repo, atlas_run.load_config(self.repo), "plan", "")
        self.assertEqual(sh(self.source, "git", "branch", "--show-current"), "atlas/legacy")
        self.assertTrue((self.repo / "tool" / "playbooks" / "pb-b").is_dir())

    def test_unknown_playbook_is_refused(self):
        rc, _, err = run("init", str(self.source), "legacy", "--playbook", "no-such-playbook")
        self.assertEqual(rc, 2)
        self.assertIn("java-jaxrs-jpa", err)
        self.assertFalse(self.repo.exists())


if __name__ == "__main__":
    unittest.main()
