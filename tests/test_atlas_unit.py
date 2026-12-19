"""単位ごとの文脈・入力指紋・構造化出力の組み立て（tools/atlas_unit.py と atlas_run.py ask --unit-file）の単体テスト。

#17（同じ入力から同じ文脈）・#14（指紋が同じ単位は生成しない。プロンプトの版を上げると該当単位だけ作り直す）・
#15（スキーマに合わない出力はやり直し。組み立てた結果が ID と参照の検査に通る）を、合成の題材で確かめる。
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
from test_atlas_run import RunnerCase, run, sh  # noqa: E402

FAKE = """
import json, os, sys
argv = sys.argv[1:]
stdin = sys.stdin.read()
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": argv, "stdin": stdin}) + "\\n")
out = os.environ.get("FAKE_OUTPUT")
print(json.dumps({"type": "system", "subtype": "init"}))
result = {"type": "result", "subtype": "success", "is_error": False, "result": "",
          "total_cost_usd": 0.02, "usage": {"input_tokens": 10}, "session_id": "s"}
if out is not None:
    result["structured_output"] = json.loads(out)
print(json.dumps(result))
"""

NET_C = "\n".join(
    [
        "#include <net.h>",
        "",
        "int connect_peer(int fd) {",
        "    return fd > 0;",
        "}",
        "",
        "int close_peer(int fd) {",
        "    return 0;",
        "}",
    ]
)


def output(path: str = "src/net.c", start: int = 3, end: int = 5, text: str = "接続を張る") -> dict:
    return {
        "title": "ネットワーク層",
        "summary": "相手との接続を扱う。",
        "claims": [
            {"text": text, "kind": "responsibility", "source_refs": [{"path": path, "start": start, "end": end}]}
        ],
        "relations": [{"target": "mod/core", "kind": "uses"}],
    }


class SourceTextTest(unittest.TestCase):
    """解析対象のバイト列の読み方（#85）。"""

    def test_encodings_are_tried_in_order_and_fall_back_to_replacement(self):
        text = "日本語の注釈"
        self.assertEqual(atlas_unit.decode_source(("\ufeff" + text).encode("utf-8")), text)
        self.assertEqual(atlas_unit.decode_source(text.encode("cp932")), text)
        self.assertEqual(atlas_unit.decode_source(text.encode("euc_jp"), ["euc_jp"]), text)
        self.assertIn("\ufffd", atlas_unit.decode_source(b"\xff\xfe\xfd", []))

    def test_lines_split_on_newline_only(self):
        self.assertEqual(atlas_unit.source_lines("a\x0cb\nc\r\nd\x85e\n"), ["a\x0cb", "c", "d\x85e"])
        self.assertEqual(atlas_unit.source_lines(""), [])
        self.assertEqual(atlas_unit.source_lines("x"), ["x"])

    def test_read_lines_uses_both(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "old.c").write_bytes("/* 注釈 */\n\x0c\nint a;\r\n".encode("cp932"))
            self.assertEqual(atlas_unit.read_lines(root, "old.c"), ["/* 注釈 */", "\x0c", "int a;"])


class SourceTextGitTest(RunnerCase):
    def test_gate_reads_the_same_lines_as_the_generator(self):
        data = "/* 注釈 */\n\x0c\nint a;\r\n".encode("cp932")
        (self.source / "src" / "old.c").write_bytes(data)
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "old")
        commit = sh(self.source, "git", "rev-parse", "HEAD")
        at = atlas_run.source_lines_at(self.source, commit, "src/old.c", {})
        self.assertEqual(at, atlas_unit.read_lines(self.source, "src/old.c"))
        self.assertEqual(at[2], "int a;")  # 改ページの行で数がずれない

    def test_unknown_encoding_in_the_config_is_refused(self):
        self.init()
        cfg = self.repo / atlas_run.CONFIG_FILE
        cfg.write_text(cfg.read_text("utf-8") + "ATLAS_SOURCE_ENCODINGS='cp932 no-such-codec'\n", encoding="utf-8")
        with self.assertRaises(atlas_run.InputError):
            atlas_run.load_config(self.repo)
        atlas_unit.SOURCE_ENCODINGS = ["cp932", "euc_jp"]


class UnitPipelineCase(RunnerCase):
    def setUp(self) -> None:
        super().setUp()
        (self.source / "src" / "net.c").write_text(NET_C + "\n", encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "net")
        self.sha7 = sh(self.source, "git", "rev-parse", "--short=7", "HEAD")
        self.init()
        lock = {"configurations": {"cfg-a": {"defines": ["A"]}, "cfg-b": {"defines": ["B"]}}}
        self.commit(atlas_run.LOCK_FILE, json.dumps(lock))
        self.commit("01-plan/prompts/module.md", "モジュールを要約する（版 1）\n")
        self.commit("01-plan/rules/conventions.md", "根拠は path:行 で示す\n")
        self.commit(atlas_run.UNITS_FILE, json.dumps({"id": "UNIT-net-review"}) + "\n")
        fake = self.tmp / "fake_claude.py"
        fake.write_text(FAKE, encoding="utf-8")
        self.log = self.tmp / "calls.jsonl"
        os.environ["ATLAS_CLAUDE_CMD"] = f'"{sys.executable}" "{fake}"'
        os.environ["FAKE_LOG"] = str(self.log)
        os.environ["FAKE_OUTPUT"] = json.dumps(output())
        self.specs = self.tmp / "specs"
        self.specs.mkdir()

    def spec(self, unit: str = "mod/net", **extra) -> Path:
        data = {
            "unit": unit,
            "part": "net",
            "type": "module",
            "key": f"module:{unit}",
            "prefix": ["01-plan/rules/conventions.md"],
            "prompt": "01-plan/prompts/module.md",
            "sources": [{"path": "src/net.c", "start": 1, "end": 9}],
            "presence": "cfg-a || cfg-b",
            "configs": ["cfg-a"],
            "review_units": ["UNIT-net-review"],
        }
        data.update(extra)
        path = self.specs / f"{atlas_unit.slug(unit)}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def ask(self, spec: Path, *extra: str) -> tuple[int, str, str]:
        return self.r("ask", "--unit-file", str(spec), *extra)

    def calls(self) -> list[dict]:
        return [json.loads(x) for x in self.log.read_text("utf-8").splitlines()] if self.log.is_file() else []

    def records(self) -> list[dict]:
        path = self.repo / "runs" / f"setup-20261219-{self.sha7}" / "units.jsonl"
        return [json.loads(x) for x in path.read_text("utf-8").splitlines()] if path.is_file() else []


class ContextTest(UnitPipelineCase):
    def test_same_input_same_context(self):
        spec = atlas_unit.load_spec(self.spec())
        branch = self.branch()
        cfg = atlas_run.load_config(self.repo)
        a = atlas_run.prepare_unit(self.repo, branch, spec, self.source, "m", cfg)
        b = atlas_run.prepare_unit(self.repo, branch, spec, self.source, "m", cfg)
        self.assertEqual(a["fingerprint"], b["fingerprint"])
        self.assertEqual(a["context_sha256"], b["context_sha256"])
        prefix = a["prefix_path"].read_text("utf-8")
        # 変わらないものが前、単位の抜粋は本文の側
        self.assertLess(prefix.index("conventions.md"), prefix.index("module.md"))
        self.assertLess(prefix.index("module.md"), prefix.index("出力スキーマ"))
        self.assertNotIn("connect_peer", prefix)
        self.assertIn("     3| int connect_peer(int fd) {", a["body"])

    def test_truncation_cuts_at_a_declaration_boundary(self):
        spec = atlas_unit.load_spec(self.spec(budget_tokens=110))
        body, meta = atlas_unit.build_body(spec, self.source, {})
        self.assertTrue(meta["truncated"])
        self.assertLess(meta["sources"][0]["end"], 9)
        self.assertIn(meta["sources"][0]["end"], (2, 6))  # 空行の手前で切る（宣言の途中で切らない）
        self.assertIn("切り詰めた", body)

    def test_lock_subset_keeps_other_units_fingerprints(self):
        spec = atlas_unit.load_spec(self.spec())
        lock1 = {"configurations": {"cfg-a": {"defines": ["A"]}}}
        lock2 = {"configurations": {"cfg-a": {"defines": ["A"]}, "cfg-new": {"defines": ["N"]}}}
        f1, _ = atlas_unit.fingerprint("p", "b", spec, lock1, {}, "m")
        f2, _ = atlas_unit.fingerprint("p", "b", spec, lock2, {}, "m")
        self.assertEqual(f1, f2)
        lock3 = {"configurations": {"cfg-a": {"defines": ["A", "X"]}}}
        self.assertNotEqual(f1, atlas_unit.fingerprint("p", "b", spec, lock3, {}, "m")[0])

    def test_units_order_groups_same_prefix(self):
        self.commit("01-plan/prompts/api.md", "API を要約する\n")
        self.spec("mod/b")
        self.spec("api/x", prompt="01-plan/prompts/api.md")
        self.spec("mod/a")
        rc, out, err = run("units", "order", "--repo", str(self.repo), "--specs", str(self.specs))
        self.assertEqual(rc, 0, err)
        units = [line.split("\t")[1] for line in out.splitlines()]
        mods = [i for i, u in enumerate(units) if u.startswith("mod/")]
        self.assertEqual(mods[1] - mods[0], 1)  # 前置きが同じ単位は続く


class StructuredOutputTest(UnitPipelineCase):
    def test_item_is_assembled_and_passes_checks(self):
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        [call] = self.calls()
        self.assertIn("--append-system-prompt-file", call["argv"])
        self.assertIn("--json-schema", call["argv"])
        item_id = atlas_run.make_id("aik", "net", "module:mod/net")
        md = (self.repo / "ai-knowledge" / "items" / "net" / f"{item_id}.md").read_text("utf-8")
        meta, _ = atlas_run.front_matter(md)
        self.assertEqual(meta["id"], item_id)
        self.assertEqual(meta["presence"], "cfg-a || cfg-b")
        self.assertEqual(meta["units"], ["UNIT-net-review"])
        self.assertEqual(meta["source-paths"], ["src/net.c:3-5"])
        [fact] = [json.loads(x) for x in (self.repo / "facts" / "ledger.jsonl").read_text("utf-8").splitlines()]
        self.assertEqual(meta["derived-from"], [fact["id"]])
        self.assertEqual(fact["refs"][0]["path"], "src/net.c")
        rec = self.records()[-1]
        self.assertEqual((rec["status"], rec["item_id"]), ("done", item_id))
        self.assertTrue(rec["input_fingerprint"])
        self.assertEqual(atlas_run.check_ids(self.repo), [])
        index = json.loads((self.repo / "ai-knowledge" / "index.json").read_text("utf-8"))
        self.assertEqual([e["id"] for e in index], [item_id])

    def test_missing_structured_output_is_invalid(self):
        del os.environ["FAKE_OUTPUT"]
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, atlas_run.EXIT_INVALID, err)
        self.assertEqual(self.records()[-1]["status"], "invalid")
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")

    def test_reference_outside_given_excerpt_is_invalid(self):
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=3, end=50))
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        self.assertIn("渡していない範囲", err)
        os.environ["FAKE_OUTPUT"] = json.dumps(output(path="src/other.c"))
        self.assertEqual(self.ask(self.spec())[0], atlas_run.EXIT_INVALID)

    def test_schema_violation_is_invalid(self):
        bad = output()
        bad["claims"][0]["kind"] = "guess"
        os.environ["FAKE_OUTPUT"] = json.dumps(bad)
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        self.assertIn("guess", err)


class FingerprintTest(UnitPipelineCase):
    def test_unchanged_unit_is_skipped_and_prompt_bump_redoes_only_it(self):
        self.commit("01-plan/prompts/api.md", "API を要約する（版 1）\n")
        net = self.spec()
        api = self.spec("api/net", prompt="01-plan/prompts/api.md")
        self.assertEqual(self.ask(net)[0], 0)
        self.assertEqual(self.ask(api)[0], 0)
        self.assertEqual(len(self.calls()), 2)
        rc, out, _ = self.ask(net)
        self.assertEqual(rc, 0)
        self.assertIn("skip mod/net", out)
        self.assertEqual(len(self.calls()), 2)  # 呼んでいない
        self.commit("01-plan/prompts/module.md", "モジュールを要約する（版 2）\n")
        self.assertEqual(self.ask(net)[0], 0)
        rc, out, _ = self.ask(api)
        self.assertIn("skip api/net", out)
        self.assertEqual(len(self.calls()), 3)  # 作り直したのは版を上げた単位だけ

    def test_dependency_output_changes_parent_fingerprint(self):
        core = self.spec("mod/core")
        net = self.spec("mod/net2", depends_on=["mod/core"])
        rc, _, err = self.ask(net)
        self.assertEqual(rc, 2)
        self.assertIn("まだ終わっていません", err)
        self.assertEqual(self.ask(core)[0], 0)
        self.assertEqual(self.ask(net)[0], 0)
        self.assertIn("ネットワーク層 — 相手との接続を扱う。", self.calls()[-1]["stdin"])
        self.assertIn("skip", self.ask(net)[1])
        # 下位の単位の出力（意味のある中身）が変わると、上位も作り直す
        os.environ["FAKE_OUTPUT"] = json.dumps(output(text="接続と切断を扱う"))
        self.assertEqual(self.ask(core, "--redo")[0], 0)
        rc, out, _ = self.ask(net)
        self.assertEqual(rc, 0)
        self.assertNotIn("skip", out)

    def test_regenerated_unit_replaces_its_old_facts(self):
        spec = self.spec()
        self.assertEqual(self.ask(spec)[0], 0)
        os.environ["FAKE_OUTPUT"] = json.dumps(output(text="別の言い方"))
        self.assertEqual(self.ask(spec, "--redo")[0], 0)
        facts = [json.loads(x) for x in (self.repo / "facts" / "ledger.jsonl").read_text("utf-8").splitlines()]
        self.assertEqual([f["claim"] for f in facts], ["別の言い方"])
        self.assertEqual(atlas_run.check_ids(self.repo), [])


class ShardUnitTest(UnitPipelineCase):
    def test_shard_outputs_are_assembled(self):
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.write_plan()
        self.assertEqual(self.r("approve-plan", "--by", "reviewer")[0], 0)
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "explore")[0], 0)
        branch = self.branch()
        self.assertEqual(run("shard", "add", "--repo", str(self.repo), "net")[0], 0)
        wt = self.repo / atlas_run.SHARD_DIR / "net" / atlas_run.ATLAS_DIR
        rc, _, err = run("ask", "--repo", str(wt), "--unit-file", str(self.spec()))
        self.assertEqual(rc, 0, err)
        sh(wt, "git", "add", "-A")
        sh(wt, "git", "commit", "-q", "-m", "unit")
        rc, _, err = run("shard", "merge", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertTrue((self.repo / "runs" / branch.rsplit("/", 1)[-1] / "outputs" / "mod__net.json").is_file())
        self.assertEqual(atlas_run.check_ids(self.repo), [])
        # 取り込んだ後も、同じ単位は指紋で飛ばす
        self.assertIn("skip", self.ask(self.spec())[1])


if __name__ == "__main__":
    unittest.main()
