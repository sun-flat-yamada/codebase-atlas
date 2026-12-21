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
    log.write(json.dumps({"argv": argv, "stdin": stdin, "cwd": os.getcwd(),
                          "no_mds": os.environ.get("CLAUDE_CODE_DISABLE_CLAUDE_MDS")}) + "\\n")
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


class UnitPipelineCase(RunnerCase):
    net_bytes = (NET_C + "\n").encode("utf-8")

    def setUp(self) -> None:
        super().setUp()
        (self.source / "src" / "net.c").write_bytes(self.net_bytes)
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


class SourceTextTest(unittest.TestCase):
    """解析対象のバイト列を文字列と行にする（#85）。"""

    def test_lines_split_only_on_newline(self):
        self.assertEqual(atlas_unit.source_lines(b"a\x0cb\r\nc\x0bd\n\n"), ["a\x0cb", "c\x0bd", ""])
        self.assertEqual(atlas_unit.source_lines(b""), [])
        self.assertEqual(atlas_unit.source_lines(b"x"), ["x"])

    def test_decode_falls_back_in_order(self):
        sjis = "接続を張る".encode("cp932")
        euc = "接続を張る".encode("euc_jp")
        self.assertEqual(atlas_unit.decode_source(b"\xef\xbb\xbfok"), "ok")
        self.assertEqual(atlas_unit.decode_source(sjis), sjis.decode("utf-8", errors="replace"))  # 既定は UTF-8 だけ
        self.assertEqual(atlas_unit.decode_source(sjis, ("euc_jp", "cp932")), "接続を張る")
        self.assertEqual(atlas_unit.decode_source(euc, ("euc_jp", "cp932")), "接続を張る")
        self.assertEqual(atlas_unit.decode_source(sjis, ()), sjis.decode("utf-8", errors="replace"))


class MixedEncodingTest(unittest.TestCase):
    """文字コードが混在する解析対象（#93）: ファイルごと・ファイルの中の行ごと・BOM・UTF-16・パスの決め打ち。"""

    def tearDown(self) -> None:
        atlas_unit.SOURCE_ENCODINGS = ()
        atlas_unit.SOURCE_ENCODING_MAP = ()

    JP = ("euc_jp", "cp932")
    MIXED = (
        "// 概要\n".encode()
        + "// 接続を張る\r\n".encode("cp932")
        + b"int a;\x0c\n"
        + "// 閉じる\n".encode("euc_jp")
        + b"int b;\n"
    )

    def test_lines_in_one_file_use_their_own_encoding(self):
        got = atlas_unit.inspect_source(self.MIXED, self.JP)
        self.assertEqual(got.lines, ["// 概要", "// 接続を張る", "int a;\x0c", "// 閉じる", "int b;"])
        self.assertEqual(got.encoding, "mixed:utf-8+euc_jp+cp932")
        self.assertEqual(got.lossy, ())
        self.assertEqual(atlas_unit.inspect_source(self.MIXED, self.JP), got)  # 決定的

    def test_unreadable_lines_are_replaced_and_reported_alone(self):
        got = atlas_unit.inspect_source(self.MIXED)
        self.assertEqual(got.lossy, (2, 4))
        self.assertEqual(got.lines[0], "// 概要")
        self.assertEqual(got.lines[2:5:2], ["int a;\x0c", "int b;"])
        self.assertIn("\ufffd", got.lines[1])
        # 置換した行も以前（ファイル全体を UTF-8 の置換で読んだとき）と同じ文字列になる
        self.assertEqual(got.lines, atlas_unit.source_lines(self.MIXED.replace(b"\r\n", b"\n"))[:1] + got.lines[1:])
        self.assertEqual(atlas_unit.inspect_source(b"ok\n\xff\n").lossy, (2,))
        self.assertEqual(atlas_unit.inspect_source(b"ok\n\xff").lossy, (2,))

    def test_utf8_line_is_not_swallowed_by_a_legacy_whole_file_read(self):
        # cp932 はこのファイル全体をエラー無しに読めてしまうが、1 行目は UTF-8 の日本語
        data = "// 設定を読む\n".encode() + "あ\n".encode("cp932")
        self.assertIsNotNone(atlas_unit.strict_decode(data, "cp932"))
        got = atlas_unit.inspect_source(data, self.JP)
        self.assertEqual((got.lines, got.encoding, got.lossy), (["// 設定を読む", "あ"], "mixed:utf-8+cp932", ()))

    def test_whole_file_encodings_still_win(self):
        for enc in ("cp932", "euc_jp"):
            got = atlas_unit.inspect_source("接続\n張る\n".encode(enc), self.JP)
            self.assertEqual((got.lines, got.encoding, got.lossy), (["接続", "張る"], enc, ()))
        self.assertEqual(atlas_unit.inspect_source("あ\n".encode()).encoding, "utf-8")
        got = atlas_unit.inspect_source(b"\xef\xbb\xbf" + "あ\n".encode())
        self.assertEqual((got.lines, got.encoding), (["あ"], "bom:utf-8"))

    def test_utf16_and_utf32(self):
        text = "x\r\n接続\x0c\ny\n"
        want = ["x", "接続\x0c", "y"]
        for enc, label in (
            ("utf-16", "bom:utf-16-le"),
            ("utf-32", "bom:utf-32-le"),
            ("utf-16-le", "utf-16-le"),
            ("utf-16-be", "utf-16-be"),
        ):
            got = atlas_unit.inspect_source(text.encode(enc), self.JP)
            self.assertEqual((got.lines, got.encoding, got.lossy), (want, label, ()), enc)
        for enc in ("utf-16-le", "utf-16-be"):  # ASCII の少ない UTF-16 は改行の形で見分ける
            got = atlas_unit.inspect_source("日本語の仕様書\r\n設定値\n".encode(enc), ("cp932",))
            self.assertEqual((got.lines, got.encoding), (["日本語の仕様書", "設定値"], enc))
        data = b"\xfe\xff" + "a\nb\n".encode("utf-16-be")
        self.assertEqual(atlas_unit.inspect_source(data).lines, ["a", "b"])
        broken = b"\xff\xfe" + "a\nb\n".encode("utf-16-le") + b"\x00\xd8"  # 対にならないサロゲート
        self.assertEqual(atlas_unit.inspect_source(broken).lossy, (3,))
        self.assertIsNone(atlas_unit.utf16_without_bom(b"ab\x00"))
        self.assertIsNone(atlas_unit.utf16_without_bom("接続".encode()))
        self.assertIsNone(atlas_unit.utf16_without_bom(b"\x00\x01\x02\xff" * 8))  # バイナリ

    def test_path_map_overrides_the_order(self):
        atlas_unit.SOURCE_ENCODING_MAP = atlas_unit.parse_encoding_map("vendor/*.c=cp1252 res/*.rc=utf-16-le")
        latin = b"caf\xe9s\n"
        self.assertEqual(atlas_unit.source_lines(latin, ("cp932",), rel="src/a.c"), ["caf駸"])  # 既定の順は誤読する
        got = atlas_unit.inspect_source(latin, ("cp932",), rel="./vendor/x/a.c")
        self.assertEqual((got.lines, got.encoding), (["cafés"], "map:cp1252"))
        got = atlas_unit.inspect_source("a\nb\n".encode("utf-16-le"), rel="res/app.rc")
        self.assertEqual((got.lines, got.encoding), (["a", "b"], "map:utf-16-le"))
        atlas_unit.SOURCE_ENCODING_MAP = atlas_unit.parse_encoding_map("src/**/*.c=cp1252 **/*.rc=utf-16-le")
        self.assertEqual(
            [atlas_unit.mapped_encoding(p) for p in ("src/a.c", "src/x/y/a.c", "a.rc", "d/a.rc", "srcx/a.c")],
            ["cp1252", "cp1252", "utf-16-le", "utf-16-le", None],
        )
        atlas_unit.SOURCE_ENCODING_MAP = atlas_unit.parse_encoding_map("vendor/*.c=cp1252")
        got = atlas_unit.inspect_source(b"ok\n\x81\n", rel="vendor/b.c")  # cp1252 で読めない 0x81 だけを置換
        self.assertEqual((got.lines[0], got.lossy), ("ok", (2,)))

    def test_settings_are_checked(self):
        for bad in ("nocodec", "*.c=", "=cp932", "*.c=no-such-codec"):
            with self.assertRaises(ValueError, msg=bad):
                atlas_unit.parse_encoding_map(bad)
        self.assertEqual(atlas_unit.parse_encoding_map(" a=b=cp932 "), (("a=b", "cp932"),))
        self.assertTrue(atlas_unit.ascii_compatible("cp932"))
        self.assertFalse(atlas_unit.ascii_compatible("utf-16"))
        self.assertFalse(atlas_unit.ascii_compatible("no-such-codec"))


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

    def test_units_order_reports_duplicate_names(self):
        rows = [("a", "mod/x", Path("x1.json"), []), ("a", "mod/x", Path("x2.json"), [])]
        with self.assertRaisesRegex(atlas_run.InputError, "同じ名前の単位"):
            atlas_run.dependency_order(rows)

    def test_units_order_puts_dependencies_first(self):
        """下位の単位（depends_on）を先に並べる。前置きの順だけだと ask が「まだ終わっていない」で止まる（#34）。"""
        self.commit("01-plan/prompts/api.md", "API を要約する\n")
        self.spec("mod/a", depends_on=["api/z"])  # 前置きの順では先に来る
        self.spec("api/z", prompt="01-plan/prompts/api.md", depends_on=["mod/b"])
        self.spec("mod/b", depends_on=["gone/x"])  # 並べる単位の外の依存先は数えない
        self.spec("mod/c")
        rc, out, err = run("units", "order", "--repo", str(self.repo), "--specs", str(self.specs))
        self.assertEqual(rc, 0, err)
        units = [line.split("\t")[1] for line in out.splitlines()]
        self.assertLess(units.index("mod/b"), units.index("api/z"))
        self.assertLess(units.index("api/z"), units.index("mod/a"))
        self.spec("mod/b", depends_on=["mod/a"])  # 輪
        rc, _, err = run("units", "order", "--repo", str(self.repo), "--specs", str(self.specs))
        self.assertEqual(rc, 2)
        self.assertIn("輪", err)


class StructuredOutputTest(UnitPipelineCase):
    def test_item_is_assembled_and_passes_checks(self):
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        [call] = self.calls()
        self.assertIn("--append-system-prompt-file", call["argv"])
        self.assertIn("--json-schema", call["argv"])
        # 生成役は組み立てた文脈だけで答える: 道具も読ませる場所も渡さない（#15・#27・#37）
        self.assertEqual(call["argv"][call["argv"].index("--tools") + 1], "")
        self.assertNotIn("--add-dir", call["argv"])
        self.assertNotIn("--allowedTools", call["argv"])
        self.assertEqual(call["no_mds"], "1")
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")  # 終わった単位はすぐコミットする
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

    def test_empty_claims_are_invalid(self):
        """主張が無い出力（例: 「dummy」）は検証役に回さない（#34 S0）。"""
        empty = output()
        empty["claims"] = []
        os.environ["FAKE_OUTPUT"] = json.dumps(empty)
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        self.assertIn("claims が空", err)

    def test_skipped_lines_are_marked_in_the_view_excerpt(self):
        """構成ビューで空白にした行は印を付けて渡し、その行を根拠にした主張は落とす（#34 S0）。"""
        views = self.tmp / "views" / "cfg-a"
        view = views / "view"
        (view / "src").mkdir(parents=True)
        lines = (self.source / "src" / "net.c").read_text("utf-8").splitlines()
        lines[3] = ""  # 4 行目を「この構成では通らない」にする
        (view / "src" / "net.c").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (views / "skipped.json").write_text(json.dumps([{"path": "src/net.c", "start": 4, "end": 4}]), "utf-8")
        spec = atlas_unit.load_spec(self.spec(view="cfg-a"))
        body, _ = atlas_unit.build_body(spec, view, {})
        self.assertIn("     4| " + atlas_unit.SKIPPED_MARK, body)
        self.assertNotIn("     3| " + atlas_unit.SKIPPED_MARK, body)
        self.assertEqual(atlas_unit.load_skipped(spec, self.source), [])  # ビューでなければ印は付けない
        given = [{"path": "src/net.c", "start": 1, "end": 9}]
        # 通る行と通らない行をまたぐ根拠は通す。通らない行だけの根拠は落とす
        self.assertEqual(atlas_unit.stage1_problems(output(start=3, end=5), spec, given, view), [])
        problems = atlas_unit.stage1_problems(output(start=4, end=4), spec, given, view)
        self.assertTrue(any("通らない行だけ" in p for p in problems), problems)

    def test_retry_gets_the_reason_of_the_last_failure(self):
        """やり直しでは、前の試行の 1 段目の理由を本文に足す。指紋は変えない（#34）。"""
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=3, end=50))
        self.assertEqual(self.ask(self.spec())[0], atlas_run.EXIT_INVALID)
        os.environ["FAKE_OUTPUT"] = json.dumps(output())
        self.assertEqual(self.ask(self.spec())[0], 0)
        first, second = self.calls()
        self.assertNotIn("前の出力が 1 段目の検査に落ちた理由", first["stdin"])
        self.assertIn("前の出力が 1 段目の検査に落ちた理由", second["stdin"])
        self.assertIn("渡していない範囲", second["stdin"])
        invalid, done = self.records()[-2:]
        self.assertEqual(invalid["input_fingerprint"], done["input_fingerprint"])
        self.assertEqual(atlas_run.retry_feedback([done]), ("", False))
        rejected = {"status": "rejected", "error": "F-x: 根拠と逆"}
        self.assertIn("検証役が差し戻した理由", atlas_run.retry_feedback([done, rejected])[0])
        self.assertIn("F-x: 根拠と逆", atlas_run.retry_feedback([done, rejected])[0])
        held = {"status": "held", "error": "3 回合わなかった: F-x: 根拠と逆"}
        self.assertIn("保留になった理由", atlas_run.retry_feedback([done, held])[0])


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
        # 下位の単位の主張の言い回しが変わっただけでは、上位を作り直さない（#14）
        os.environ["FAKE_OUTPUT"] = json.dumps(output(text="接続と切断を扱う"))
        self.assertEqual(self.ask(core, "--redo")[0], 0)
        self.assertIn("skip", self.ask(net)[1])
        # 上位が読む要約や、高影響の宣言が変わると、上位も作り直す
        changed = output(text="接続と切断を扱う")
        changed["summary"] = "相手との接続と切断を扱う。"
        os.environ["FAKE_OUTPUT"] = json.dumps(changed)
        self.assertEqual(self.ask(core, "--redo")[0], 0)
        rc, out, _ = self.ask(net)
        self.assertEqual(rc, 0)
        self.assertNotIn("skip", out)

    def test_dependency_view_keeps_what_the_parent_relies_on(self):
        base = output()
        reworded = output(text="別の言い方")
        self.assertEqual(atlas_unit.dependency_view(base), atlas_unit.dependency_view(reworded))
        high = output()
        high["claims"][0].update(impact="unique", scope="src/ を grep した")
        self.assertNotEqual(atlas_unit.dependency_view(base), atlas_unit.dependency_view(high))
        moved = json.loads(json.dumps(high))
        moved["claims"][0]["source_refs"][0]["start"] = 4
        self.assertNotEqual(atlas_unit.dependency_view(high), atlas_unit.dependency_view(moved))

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
        sh(wt, "git", "commit", "-q", "--allow-empty", "-m", "unit")
        rc, _, err = run("shard", "merge", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertTrue((self.repo / "runs" / branch.rsplit("/", 1)[-1] / "outputs" / "mod__net.json").is_file())
        self.assertEqual(atlas_run.check_ids(self.repo), [])
        # 取り込んだ後も、同じ単位は指紋で飛ばす
        self.assertIn("skip", self.ask(self.spec())[1])


if __name__ == "__main__":
    unittest.main()


class ModelRoutingTest(UnitPipelineCase):
    """単位の種類と大きさでモデルと effort を規則で割り振り、走行記録に残す（#29）。"""

    def set_config(self, **values: str) -> None:
        cfg = self.repo / "atlas.config.env"
        text = cfg.read_text("utf-8")
        for key, value in values.items():
            text = text.replace(f"\n{key}=\n", f"\n{key}={value}\n")
        cfg.write_text(text, encoding="utf-8")

    def test_rules_are_parsed_and_first_match_wins(self):
        rules = atlas_unit.parse_model_rules("module<=5=haiku/low module=sonnet *=/high")
        spec = {"type": "module", "sources": [{"path": "a", "start": 1, "end": 9}]}
        self.assertEqual(atlas_unit.requested_lines(spec), 9)
        self.assertEqual(atlas_unit.route_model(spec, rules)["model"], "sonnet")
        spec["sources"][0]["end"] = 5
        self.assertEqual(atlas_unit.route_model(spec, rules)["rule"], "module<=5=haiku/low")
        other = atlas_unit.route_model({"type": "api", "sources": []}, rules)
        self.assertEqual((other["model"], other["effort"]), ("", "high"))
        self.assertIsNone(atlas_unit.route_model({"type": "api", "sources": []}, rules[:2]))
        for bad in ("module", "module=opus/fast", "mod ule=opus"):
            with self.assertRaises(atlas_unit.UnitError):
                atlas_unit.parse_model_rules(bad)

    def test_rule_picks_model_and_effort_and_is_recorded(self):
        self.set_config(ATLAS_MODEL_RULES="'module<=20=haiku/low *=opus'", ATLAS_EFFORT="medium")
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        argv = self.calls()[-1]["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "haiku")
        self.assertEqual(argv[argv.index("--effort") + 1], "low")
        rec = self.records()[-1]
        self.assertEqual((rec["model"], rec["effort"], rec["model_rule"]), ("haiku", "low", "module<=20=haiku/low"))
        rc, out, err = run("units", "report", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["by_model"]["haiku/low"]["calls"], 1)

    def test_explicit_arguments_win_over_the_rules(self):
        self.set_config(ATLAS_MODEL_RULES="'*=haiku/low'")
        rc, _, err = self.ask(self.spec(), "--model", "opus", "--effort", "max")
        self.assertEqual(rc, 0, err)
        argv = self.calls()[-1]["argv"]
        self.assertEqual((argv[argv.index("--model") + 1], argv[argv.index("--effort") + 1]), ("opus", "max"))
        self.assertEqual(self.records()[-1]["model_rule"], "")

    def test_without_effort_the_fingerprint_is_unchanged(self):
        args = ("p", "b", {"presence": "", "configs": []}, None, {}, "m")
        self.assertEqual(atlas_unit.fingerprint(*args)[0], atlas_unit.fingerprint(*args, "")[0])
        self.assertNotEqual(atlas_unit.fingerprint(*args)[0], atlas_unit.fingerprint(*args, "high")[0])
        self.assertNotIn("--effort", atlas_run.claude_argv({}, [], "", ""))

    def test_bad_rule_stops_before_calling(self):
        self.set_config(ATLAS_MODEL_RULES="'module'")
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 2)
        self.assertIn("ATLAS_MODEL_RULES", err)
        self.assertEqual(self.calls(), [])
