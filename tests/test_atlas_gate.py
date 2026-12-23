"""1 段目の検査と保留（#16）・検証役と 2 層のゲート（#37）・秘密情報の伏せ字（#27）の単体テスト。

合成の題材で、差分更新・節目の取り込み・検証役の読める範囲・埋め込んだ偽の鍵の検出を確かめる。
"""

from __future__ import annotations

import json
import os
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_run  # noqa: E402
import atlas_unit  # noqa: E402
from test_atlas_run import run, sh  # noqa: E402
from test_atlas_unit import NET_C, UnitPipelineCase, output  # noqa: E402

FAKE = """
import json, os, re, sys
argv = sys.argv[1:]
stdin = sys.stdin.read()
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": argv, "stdin": stdin}) + "\\n")
schema = argv[argv.index("--json-schema") + 1] if "--json-schema" in argv else ""
out = os.environ.get("FAKE_VERDICT" if "verdict" in schema else "FAKE_OUTPUT")
print(json.dumps({"type": "system", "subtype": "init"}))
result = {"type": "result", "subtype": "success", "is_error": False, "result": "", "total_cost_usd": 0.01,
          "usage": {"input_tokens": 5}, "session_id": "s"}
if out is not None:
    result["structured_output"] = json.loads(out)
    if '"checked"' in schema:  # 主張ごとの採否: 書いていなければ、項目の全部の主張を確かめたことにする
        result["structured_output"].setdefault("checked", re.findall(r"\\[\\[(F-[^\\]]+)\\]\\]", stdin))
print(json.dumps(result))
"""

FAKE_KEY = "AKIA" + "QWERTYUIOPASDFGH"  # 偽の鍵（検出の型に合う形だけ）

# gitleaks dir の偽物: AKIA で始まる語を探し、見つけたら JSON の報告を書いて 7 で終わる。
FAKE_GITLEAKS = """
import json, os, re, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GITLEAKS_CALLS"], "a", encoding="utf-8") as log:
    log.write(" ".join(args[:1]) + "\\n")
assert args[0] == "dir"
assert "--ignore-gitleaks-allow" in args
root = args[1]
assert not os.path.exists(os.path.join(root, ".gitleaks.toml"))  # あれば本物はそれを設定として読む
report = args[args.index("--report-path") + 1]
found = []
for d, _, files in os.walk(root):
    for name in files:
        path = os.path.join(d, name)
        for n, line in enumerate(open(path, encoding="utf-8"), 1):
            for m in re.finditer(r"AKIA[A-Z0-9]{16}", line):
                found.append({"File": path, "StartLine": n, "RuleID": "aws-access-token", "Secret": m.group(0)})
json.dump(found, open(report, "w", encoding="utf-8"))
sys.exit(7 if found else 0)
"""


class GateCase(UnitPipelineCase):
    def setUp(self) -> None:
        super().setUp()
        (self.tmp / "fake_claude.py").write_text(FAKE, encoding="utf-8")
        os.environ["FAKE_VERDICT"] = json.dumps({"verdict": "pass", "problems": []})

    def plan_with_unit(self) -> Path:
        """setup を終え、計画（単位の定義つき）を承認して、explore を始める。"""
        self.commit(atlas_run.PRESENCE_FILE, json.dumps({"files": {}, "unknown": {}}))  # 構成で変わる行は無い
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        spec = self.spec()
        self.commit("01-plan/units/mod__net.json", spec.read_text("utf-8"))
        self.write_plan()
        self.assertEqual(self.r("approve-plan", "--by", "reviewer")[0], 0)
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "explore")[0], 0)
        return self.repo / "01-plan" / "units" / "mod__net.json"

    def commit_all(self, message: str) -> None:
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "--allow-empty", "-m", message)  # 単位の成果は ask がもうコミットしている

    def unit_records(self) -> list[dict]:
        branch = self.branch().rsplit("/", 1)[-1]
        path = self.repo / "runs" / branch / "units.jsonl"
        return [json.loads(x) for x in path.read_text("utf-8").splitlines()] if path.is_file() else []


class LegacySourceTest(GateCase):
    """Shift_JIS で改ページの行があるソースでも、本文・根拠・ゲートの行番号がそろう（#85）。"""

    net_bytes = ("#include <net.h>\r\n\x0c\r\n// 接続を張る\r\n" + "\r\n".join(NET_C.split("\n")[2:]) + "\r\n").encode(
        "cp932"
    )

    def setUp(self) -> None:
        super().setUp()
        cfg = (self.repo / atlas_run.CONFIG_FILE).read_text(encoding="utf-8")
        self.commit(
            atlas_run.CONFIG_FILE, cfg.replace("ATLAS_SOURCE_ENCODINGS=\n", "ATLAS_SOURCE_ENCODINGS='euc_jp cp932'\n")
        )

    def test_unknown_encoding_stops(self):
        cfg = (self.repo / atlas_run.CONFIG_FILE).read_text(encoding="utf-8")
        (self.repo / atlas_run.CONFIG_FILE).write_text(
            cfg.replace("'euc_jp cp932'", "'no-such-codec'"), encoding="utf-8"
        )
        with self.assertRaises(atlas_run.InputError):
            atlas_run.load_config(self.repo)

    def test_body_and_evidence_use_newline_lines(self):
        spec = self.plan_with_unit()
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=3, end=4))
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, 0, err)
        body = json.loads(self.log.read_text("utf-8").splitlines()[-1])["stdin"]
        self.assertIn("     3| // 接続を張る", body)
        self.assertIn("     4| int connect_peer(int fd) {", body)
        fact = json.loads((self.repo / "facts" / "ledger.jsonl").read_text("utf-8").splitlines()[0])
        want = atlas_unit.sha256_text("// 接続を張る\nint connect_peer(int fd) {")
        self.assertEqual(fact["refs"][0]["sha256"], want)
        self.commit_all("unit")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 0, out)


class MixedSourceTest(GateCase):
    """1 つのファイルに UTF-8・Shift_JIS・EUC-JP の行が混ざる解析対象（#93）。"""

    net_bytes = (
        "#include <net.h>\n// 概要: 相手との接続\n".encode()
        + "// 接続を張る\r\n".encode("cp932")
        + b"int connect_peer(int fd) {\n    return fd > 0;\n}\n"
        + "// 閉じる\n".encode("euc_jp")
        + b"int close_peer(int fd) {\n    return 0;\n}\n"
    )

    def set_encodings(self, value: str, message: str = "encodings") -> None:
        path = self.repo / atlas_run.CONFIG_FILE
        text = path.read_text(encoding="utf-8")
        old = next(x for x in text.splitlines() if x.startswith("ATLAS_SOURCE_ENCODINGS="))
        self.commit(atlas_run.CONFIG_FILE, text.replace(old, f"ATLAS_SOURCE_ENCODINGS={value}"))

    def test_without_setting_evidence_on_unreadable_lines_is_refused(self):
        spec = self.plan_with_unit()
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=3, end=5))
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        self.assertIn("文字コードで読めません", err)
        body = json.loads(self.log.read_text("utf-8").splitlines()[-1])["stdin"]
        self.assertIn("     2| // 概要: 相手との接続", body)  # UTF-8 の行は化けない
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=4, end=6))
        self.assertEqual(self.ask(spec)[0], 0)  # 読めた行だけを根拠にすれば通る

    def test_each_line_is_read_in_its_encoding_and_gate_follows_setting(self):
        self.set_encodings("'euc_jp cp932'")
        spec = self.plan_with_unit()
        os.environ["FAKE_OUTPUT"] = json.dumps(output(start=3, end=7))
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, 0, err)
        body = json.loads(self.log.read_text("utf-8").splitlines()[-1])["stdin"]
        self.assertIn("     3| // 接続を張る", body)
        self.assertIn("     7| // 閉じる", body)
        self.assertNotIn("\ufffd", body)
        fact = json.loads((self.repo / "facts" / "ledger.jsonl").read_text("utf-8").splitlines()[0])
        want = "// 接続を張る\nint connect_peer(int fd) {\n    return fd > 0;\n}\n// 閉じる"
        self.assertEqual(fact["refs"][0]["sha256"], atlas_unit.sha256_text(want))
        self.commit_all("unit")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 0, out)
        # 設定を外すと、根拠の行が置換になるのをゲートが止め、直し方を示す
        self.set_encodings("")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 1)
        self.assertIn("根拠の行を文字コードで読めません", out)
        self.assertIn("ATLAS_SOURCE_ENCODING_MAP", out)

    def test_bad_map_stops(self):
        path = self.repo / atlas_run.CONFIG_FILE
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("ATLAS_SOURCE_ENCODING_MAP=\n", "ATLAS_SOURCE_ENCODING_MAP='src/*.c'\n"), "utf-8")
        with self.assertRaises(atlas_run.InputError):
            atlas_run.load_config(self.repo)
        path.write_text(text.replace("ATLAS_SOURCE_ENCODINGS=\n", "ATLAS_SOURCE_ENCODINGS=utf-16\n"), "utf-8")
        with self.assertRaises(atlas_run.InputError):
            atlas_run.load_config(self.repo)

    def test_encodings_survey(self):
        root = self.tmp / "survey"
        (root / "res").mkdir(parents=True)
        (root / "a.c").write_bytes("// あ\n".encode())
        (root / "sjis.c").write_bytes("// 接続を張る\n".encode("cp932"))
        (root / "mixed.c").write_bytes(self.net_bytes)
        (root / "res" / "app.rc").write_bytes("// 接続\n".encode("utf-16"))
        (root / "blob.bin").write_bytes(b"\x00\x01\x02\xff")
        rc, out, _ = run("encodings", "--repo", str(self.repo), "--root", str(root))
        self.assertEqual(rc, 1, out)
        self.assertIn("置換に落ちたファイル", out)
        self.assertIn("sjis.c: mixed:utf-8 行 1（全体を厳密に読める候補: cp932", out)
        self.assertIn("mixed.c: mixed:utf-8 行 3,7", out)
        self.assertIn("res/app.rc: bom:utf-16-le", out)
        self.assertIn("(binary)", out)
        self.set_encodings("'euc_jp cp932'")
        rc, out, _ = run("encodings", "--repo", str(self.repo), "--root", str(root))
        self.assertEqual(rc, 0, out)
        self.assertIn("sjis.c: cp932", out)
        self.assertIn("mixed.c: mixed:utf-8+euc_jp+cp932", out)


class SecretTest(GateCase):
    def test_fake_key_in_context_is_redacted_before_sending(self):
        # 構成ビュー（解析対象の写し）に鍵が埋まっている場合
        view = self.tmp / "view-a"
        (view / "src").mkdir(parents=True)
        lines = (self.source / "src" / "net.c").read_text("utf-8").splitlines()
        lines[3] = f'    const char *k = "{FAKE_KEY}"; return fd > 0;'
        (view / "src" / "net.c").write_text("\n".join(lines) + "\n", encoding="utf-8")
        rc, _, err = self.ask(self.spec(view_root=str(view)))
        self.assertEqual(rc, 0, err)
        [call] = self.calls()
        self.assertNotIn(FAKE_KEY, call["stdin"])
        self.assertIn("[REDACTED:", call["stdin"])
        rec = self.records()[-1]
        self.assertEqual(rec["redactions"][0]["source"], "src/net.c:4")

    def test_verifier_reason_is_redacted_before_the_redo(self):
        """差し戻しの理由は検証役の文で、伏せた行を引き写すことがある。やり直しの前に伏せる（#27・#34）。"""
        spec = self.spec()
        self.assertEqual(self.ask(spec)[0], 0)
        os.environ["FAKE_VERDICT"] = json.dumps(
            {"verdict": "fail", "problems": [{"fact": "F-net-x", "reason": f'4 行目は "{FAKE_KEY}" を返す'}]}
        )
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], atlas_run.EXIT_INVALID)
        self.assertEqual(self.ask(spec)[0], 0)
        last = self.calls()[-1]
        self.assertIn("検証役が差し戻した理由", last["stdin"])
        self.assertNotIn(FAKE_KEY, last["stdin"])

    def test_redaction_keeps_lines_and_records_position(self):
        text = f'line1\nkey = "{FAKE_KEY}"\nline3'
        findings = atlas_run.scan_text({"ATLAS_SECRET_SCANNER": "builtin"}, text)
        redacted, red = atlas_run.atlas_unit.redact(text, findings)
        self.assertNotIn(FAKE_KEY, redacted)
        self.assertEqual(redacted.count("\n"), text.count("\n"))
        self.assertEqual(red[0]["line"], 2)
        body = "### src/net.c:1-3\n```\n     1| a\n     2| b\n```\n"
        self.assertEqual(atlas_run.body_source(body, 4), "src/net.c:2")

    def test_moved_source_is_refused(self):
        (self.source / "src" / "main.c").write_text("int main(void) { return 3; }\n", encoding="utf-8")
        sh(self.source, "git", "commit", "-q", "-am", "moved")
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 2)
        self.assertIn("走行の断面", err)

    def test_missing_scanner_stops_before_sending(self):
        os.environ["ATLAS_SECRET_SCANNER"] = "no-such-gitleaks-binary"
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 2)
        self.assertIn("検査器が見つかりません", err)
        self.assertEqual(self.calls(), [])

    def test_redaction_stays_on_the_reported_line(self):
        text = "a = 1\ntoken = 'ab12cd'\nname_ab12cd_x = 2"
        redacted, _ = atlas_run.atlas_unit.redact(text, [{"rule": "r", "secret": "ab12cd", "line": 2}])
        self.assertEqual(redacted, "a = 1\ntoken = '[REDACTED:r]'\nname_ab12cd_x = 2")
        # 示された行に無いときは、送らないことを優先して全体から伏せる
        redacted, _ = atlas_run.atlas_unit.redact(text, [{"rule": "r", "secret": "ab12cd", "line": 1}])
        self.assertNotIn("ab12cd", redacted)
        self.assertEqual(redacted.count("\n"), 2)

    def test_every_committed_output_is_scanned_except_the_tool_copy(self):
        for rel in ("runs/x/outputs/u.json", "queue/decisions.jsonl", "01-plan/prompts/p.md", "review/notes.md"):
            path = self.repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'{{"k": "{FAKE_KEY}"}}\n', encoding="utf-8")
        tool = self.repo / atlas_run.TOOL_DIR / "tests" / "fixture.txt"
        tool.parent.mkdir(parents=True, exist_ok=True)
        tool.write_text(FAKE_KEY + "\n", encoding="utf-8")
        problems = [p for p in atlas_run.gate_problems(self.repo, atlas_run.load_config(self.repo), "milestone")]
        found = sorted(p.split(":")[1].strip() for p in problems if p.startswith("秘密情報の疑い"))
        self.assertEqual(
            found, ["01-plan/prompts/p.md", "queue/decisions.jsonl", "review/notes.md", "runs/x/outputs/u.json"]
        )

    def test_gitleaks_scans_a_copy_of_the_files_in_one_call(self):
        fake = self.tmp / "fake_gitleaks.py"
        fake.write_text(FAKE_GITLEAKS, encoding="utf-8")
        calls = self.tmp / "gitleaks-calls.txt"
        os.environ["FAKE_GITLEAKS_CALLS"] = str(calls)
        for rel in ("facts/a.jsonl", "queue/b.jsonl", "facts/clean.jsonl"):
            path = self.repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("ok\n" + (FAKE_KEY if "clean" not in rel else "") + "\n", encoding="utf-8")
        cfg = {"ATLAS_SECRET_SCANNER": f"{sys.executable} {fake}"}
        old = os.environ.pop("ATLAS_SECRET_SCANNER")
        try:
            found = atlas_run.scan_files(cfg, self.repo, ["facts/a.jsonl", "facts/clean.jsonl", "queue/b.jsonl"])
        finally:
            os.environ["ATLAS_SECRET_SCANNER"] = old
        self.assertEqual([(rel, f["line"]) for rel, f in found], [("facts/a.jsonl", 2), ("queue/b.jsonl", 2)])
        self.assertEqual(len(calls.read_text("utf-8").splitlines()), 1)  # ファイルごとに起動しない

    def test_the_targets_gitleaks_settings_do_not_weaken_the_scan(self):
        """解析対象の .gitleaks.toml を検査器に設定として読ませない（中身は検査する。#153）。"""
        fake = self.tmp / "fake_gitleaks.py"
        fake.write_text(FAKE_GITLEAKS, encoding="utf-8")
        os.environ["FAKE_GITLEAKS_CALLS"] = str(self.tmp / "calls.txt")
        root = self.tmp / "tree"
        root.mkdir()
        (root / ".gitleaks.toml").write_text(f"# {FAKE_KEY}\n", encoding="utf-8")
        with unittest.mock.patch.dict(os.environ):
            del os.environ["ATLAS_SECRET_SCANNER"]
            found = atlas_run.scan_files({"ATLAS_SECRET_SCANNER": f"{sys.executable} {fake}"}, root, [".gitleaks.toml"])
        self.assertEqual([(rel, f["line"]) for rel, f in found], [(".gitleaks.toml", 1)])

    def test_secret_in_bundle_fails_the_gate(self):
        self.commit("ai-knowledge/items/net/leak.md", f"token: '{FAKE_KEY}'\n")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 1)
        self.assertIn("秘密情報の疑い: ai-knowledge/items/net/leak.md:1", out)


class Stage1Test(GateCase):
    def test_three_failures_hold_the_unit(self):
        spec = self.spec()
        del os.environ["FAKE_OUTPUT"]
        self.assertEqual(self.ask(spec)[0], atlas_run.EXIT_INVALID)
        bad = output()
        bad["claims"][0]["kind"] = "guess"
        os.environ["FAKE_OUTPUT"] = json.dumps(bad)
        self.assertEqual(self.ask(spec)[0], atlas_run.EXIT_INVALID)
        os.environ["FAKE_OUTPUT"] = json.dumps(output(end=99))
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        self.assertIn("HELD", err)
        queue = atlas_run.queue_items(atlas_run.queue_events(self.repo, "verification"))
        self.assertEqual([i["unit"] for i in queue.values()], ["mod/net"])
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, 2)
        self.assertIn("保留", err)
        self.assertEqual(len(self.calls()), 3)  # 保留の後は呼ばない
        os.environ["FAKE_OUTPUT"] = json.dumps(output())
        self.assertEqual(self.ask(spec, "--redo")[0], 0)

    def test_same_error_twice_holds_at_once(self):
        spec = self.spec()
        del os.environ["FAKE_OUTPUT"]
        self.assertEqual(self.ask(spec)[0], atlas_run.EXIT_INVALID)
        rc, _, err = self.ask(spec)
        self.assertIn("同じ誤りが続いた", err)

    def test_citing_a_skipped_branch_is_invalid(self):
        (self.tmp / "skipped.json").write_text(
            json.dumps([{"path": "src/net.c", "start": 2, "end": 6}]), encoding="utf-8"
        )
        rc, _, err = self.ask(self.spec(skipped=str(self.tmp / "skipped.json")))
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        self.assertIn("通らない行だけ", err)

    def test_check_unit_writes_nothing(self):
        spec = self.spec()
        self.assertEqual(self.ask(spec)[0], 0)
        self.commit_all("unit")
        rc, out, _ = run("check-unit", "--repo", str(self.repo), "--unit-file", str(spec))
        self.assertEqual((rc, out.strip()), (0, "ok mod/net は 1 段目の検査に合格"))
        bad = self.tmp / "bad.json"
        bad.write_text(json.dumps(output(path="src/nope.c")), encoding="utf-8")
        rc, out, _ = run("check-unit", "--repo", str(self.repo), "--unit-file", str(spec), "--output", str(bad))
        self.assertEqual(rc, 1)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")


class VerifierTest(GateCase):
    def test_verifier_runs_only_after_stage1_and_reads_only_source(self):
        spec = self.spec()
        rc, _, err = self.r("verify", "--unit-file", str(spec))
        self.assertEqual(rc, 2)
        self.assertIn("1 段目に合格していない", err)
        self.assertEqual(self.ask(spec)[0], 0)
        rc, out, err = self.r("verify", "--unit-file", str(spec))
        self.assertEqual(rc, 0, err)
        call = self.calls()[-1]
        dirs = [call["argv"][i + 1] for i, a in enumerate(call["argv"]) if a == "--add-dir"]
        self.assertEqual(len(dirs), 1)
        export = Path(dirs[0])
        self.assertNotEqual(export.resolve(), self.source.resolve())  # 作業ツリーそのものは渡さない
        self.assertTrue((export / "src" / "net.c").is_file())
        self.assertFalse((export / atlas_run.ATLAS_DIR).exists())  # 調査の置き場（以前の成果）は読ませない
        self.assertIn("確かめる項目", call["stdin"])
        self.assertEqual(atlas_run.unit_state(self.unit_records()).get("verify"), "verified")
        verify = [r for r in self.unit_records() if r.get("phase") == "verify"][-1]
        self.assertEqual(verify["metrics"]["input_tokens"], 5)  # 検証役の利用量も同じ形で残る（#18）
        self.assertTrue(verify["metrics"]["usage_reported"])
        # 合格はすぐコミットする（次の ask が書きかけを捨てるときに消えない。#34 S0）
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertIn("skip", self.r("verify", "--unit-file", str(spec))[1])

    def test_rejection_sends_the_unit_back(self):
        spec = self.spec()
        self.assertEqual(self.ask(spec)[0], 0)
        os.environ["FAKE_VERDICT"] = json.dumps(
            {"verdict": "fail", "problems": [{"fact": "F-net-x", "reason": "根拠に無い"}]}
        )
        rc, _, _ = self.r("verify", "--unit-file", str(spec))
        self.assertEqual(rc, atlas_run.EXIT_INVALID)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertNotIn("skip", self.ask(spec)[1])  # 差し戻した単位は、指紋が同じでも作り直す


class GateTest(GateCase):
    def test_configuration_view_is_named_not_a_machine_path(self):
        spec = self.plan_with_unit()
        data = json.loads(spec.read_text("utf-8"))
        rc, _, err = self.ask(self.spec(view="cfg-a"))
        self.assertEqual(rc, 2)
        self.assertIn("構成ビュー cfg-a がこの機械にありません", err)
        # atlas_view.py build --materialize と同じ置き場（views/<構成>/view/）。記録（skipped.json）だけでは読まない
        (atlas_run.views_root(self.repo) / "cfg-a").mkdir(parents=True)
        self.assertEqual(self.ask(self.spec(view="cfg-a"))[0], 2)
        view = atlas_run.view_dir(self.repo, "cfg-a")
        (view / "src").mkdir(parents=True)
        (view / "src" / "net.c").write_text((self.source / "src" / "net.c").read_text("utf-8"), encoding="utf-8")
        data.update(view="cfg-a", presence="cfg-a")
        spec.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.commit_all("view")
        rc, _, err = self.ask(spec)
        self.assertEqual(rc, 0, err)
        self.commit_all("unit")
        facts = (self.repo / "facts" / "ledger.jsonl").read_text("utf-8")
        self.assertIn('"view":"cfg-a"', facts)
        self.assertNotIn(str(view), facts)  # 台帳に機械のパスを残さない
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 0, out)
        # 別の機械（構成ビューを作っていない CI など）では、断面と presence.json から作り直して確かめる（#163）
        view.rename(view.with_name("moved"))
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 0, out)
        # presence.json も無ければ、根拠の捏造ではなく、ビューが無いと知らせる
        (self.repo / atlas_run.PRESENCE_FILE).unlink()
        self.commit_all("no presence")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 1)
        self.assertIn("構成ビュー cfg-a がこの機械にありません", out)
        self.assertNotIn("根拠が実在しません", out)
        self.assertEqual(self.ask(self.spec(view="../x"))[0], 2)

    def test_milestone_and_finish_layers(self):
        spec = self.plan_with_unit()
        rc, out, _ = self.r("gate", "finish")
        self.assertEqual(rc, 1)
        self.assertIn("未消化の単位: mod/net（未生成）", out)
        self.assertEqual(self.ask(spec)[0], 0)
        self.commit_all("unit")
        self.assertEqual(self.r("gate", "milestone")[0], 0)
        self.assertIn("未消化の単位: mod/net（done）", self.r("gate", "finish")[1])  # 検証役がまだ
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        self.commit_all("verified")
        rc, _, _ = run("queue", "add", "--repo", str(self.repo), "decision", "--subject", "s", "--candidate", "a")
        self.commit_all("queue")
        self.assertIn("判断待ちが 1 件", self.r("gate", "finish")[1])
        qid = atlas_run.queue_id("decision", "s", "")
        run("queue", "resolve", "--repo", str(self.repo), qid, "--choice", "a", "--by", "reviewer")
        self.commit_all("resolve")
        rc, out, _ = self.r("gate", "finish")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.r("finish")[0], 0)

    def test_optional_verification_still_requires_impact_claims_to_be_verified(self):
        """検証が任意でも、高影響の宣言を持つ単位は検証まで終わっていないと数える（完了のゲートと同じ。#164）。"""
        cfg = {"ATLAS_VERIFY": "optional"}
        self.assertTrue(atlas_run.unit_finished({"gen": "done"}, cfg, False))
        self.assertFalse(atlas_run.unit_finished({"gen": "done"}, cfg, True))
        self.assertTrue(atlas_run.unit_finished({"gen": "done", "verify": "verified"}, cfg, True))
        spec = self.plan_with_unit()
        self.assertEqual(self.ask(spec)[0], 0)
        conf = self.repo / "atlas.config.env"
        conf.write_text(conf.read_text("utf-8").replace("ATLAS_VERIFY=required", "ATLAS_VERIFY=optional"), "utf-8")
        ledger = self.repo / "facts" / "ledger.jsonl"
        facts = [json.loads(x) for x in ledger.read_text("utf-8").splitlines()]
        self.commit_all("optional")
        plan = str(self.repo / "01-plan" / "units")
        self.assertEqual(run("units", "pending", "--repo", str(self.repo), "--plan", plan)[1], "")
        facts[0].update(impact="absence", scope="src/")
        ledger.write_text("".join(json.dumps(f, ensure_ascii=False) + "\n" for f in facts), encoding="utf-8")
        self.commit_all("impact")
        self.assertIn("mod/net\tverify", run("units", "pending", "--repo", str(self.repo), "--plan", plan)[1])

    def test_tampered_evidence_fails(self):
        spec = self.plan_with_unit()
        self.assertEqual(self.ask(spec)[0], 0)
        ledger = self.repo / "facts" / "ledger.jsonl"
        fact = json.loads(ledger.read_text("utf-8").splitlines()[0])
        fact["refs"][0]["sha256"] = "0" * 64
        ledger.write_text(json.dumps(fact) + "\n", encoding="utf-8")
        self.commit_all("tamper")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 1)
        self.assertIn("根拠の中身が変わりました", out)
        rc, _, err = self.r("milestone")
        self.assertEqual(rc, 2)

    def test_differential_update(self):
        spec = self.plan_with_unit()
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        self.commit_all("unit")
        self.assertEqual(self.r("finish")[0], 0)
        # 根拠に関係の無いファイルだけが変わった断面: 作り直さずに取り込める
        self.team_commit("src/main.c", "int main(void) { return 2; }\n")
        os.environ["ATLAS_TODAY"] = "20261220"
        self.assertEqual(self.r("start", "update")[0], 0)
        calls = len(self.calls())
        self.assertIn("skip", self.ask(spec)[1])
        self.assertEqual(len(self.calls()), calls)
        self.assertEqual(self.r("gate", "milestone")[0], 0)
        self.assertEqual(self.r("abandon", "--reason", "next")[0], 0)
        # 根拠の行が変わった断面: 作り直すまで取り込めない
        text = (self.source / "src" / "net.c").read_text("utf-8").replace("return fd > 0;", "return fd >= 0;")
        self.team_commit("src/net.c", text)
        os.environ["ATLAS_TODAY"] = "20261221"
        self.assertEqual(self.r("start", "update")[0], 0)
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 1)
        self.assertIn("根拠の中身が変わりました", out)
        self.assertNotIn("skip", self.ask(spec)[1])
        self.commit_all("redo")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 0, out)

    def shift_lines(self, text: str | None = None) -> Path:
        """調査を終えたあと、根拠の行が 1 行ずれるコミットを sync した状態にする（#245）。"""
        spec = self.plan_with_unit()
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        self.commit_all("unit")
        self.assertEqual(self.r("finish")[0], 0)
        old = (self.source / "src" / "net.c").read_text("utf-8")
        self.team_commit("src/net.c", text if text is not None else "// 足した行\n" + old)
        os.environ["ATLAS_TODAY"] = "20261220"
        return spec

    def test_plan_run_finishes_before_the_units_are_regenerated(self):
        """計画の走行は、作り直しを待つ事実では止まらない。作り直しは update の finish が求める（#245）。"""
        spec = self.shift_lines()
        self.assertEqual(self.r("start", "plan")[0], 0)
        # 新しい断面の表とは、前の行番号の事実を突き合わせない
        rows = [{"lines": [1, 200], "configs": ["cfg-a"]}]
        table = {"files": {"src/net.c": rows}, "unknown": {}}
        self.commit(atlas_run.PRESENCE_FILE, json.dumps(table))
        rc, out, err = self.r("gate", "finish")
        self.assertEqual(rc, 0, out)
        self.assertIn("根拠のコードが変わった事実が", err)
        self.commit(atlas_run.PRESENCE_FILE, json.dumps({"files": {}, "unknown": {}}))
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.r("start", "update")[0], 0)
        for layer in ("milestone", "finish"):
            rc, out, _ = self.r("gate", layer)
            self.assertEqual(rc, 1)
            self.assertIn("根拠の中身が変わりました", out)
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("根拠のコードが変わった事実が", err)

    def test_plan_run_still_stops_on_facts_it_changed(self):
        """見逃すのは本線の台帳のままの事実だけ。走行で書き換えた事実は、種類を問わず止める（#245）。"""
        self.shift_lines()
        self.assertEqual(self.r("start", "plan")[0], 0)
        ledger = self.repo / "facts" / "ledger.jsonl"
        facts = [json.loads(x) for x in ledger.read_text("utf-8").splitlines()]
        facts[0]["refs"][0]["sha256"] = "0" * 64
        ledger.write_text("".join(atlas_run.dumps_line(f) + "\n" for f in facts), encoding="utf-8")
        self.commit_all("tamper")
        rc, out, _ = self.r("gate", "finish")
        self.assertEqual(rc, 1)
        self.assertIn(f"根拠の中身が変わりました（作り直す）: {facts[0]['id']}", out)
        self.assertEqual(self.r("gate", "resume")[0], 1)

    def test_plan_run_waits_when_the_cited_lines_are_gone(self):
        """根拠のファイルが短くなり、引いた行が無くなったときも、計画の走行は止めない（#245）。"""
        self.shift_lines("int x;\n")
        self.assertEqual(self.r("start", "plan")[0], 0)
        rc, out, _ = self.r("gate", "finish")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.r("abandon", "--reason", "next")[0], 0)
        self.assertEqual(self.r("start", "update")[0], 0)
        self.assertIn("根拠が実在しません", self.r("gate", "milestone")[1])

    def test_evidence_mismatch_without_a_source_change_is_not_waived(self):
        """解析対象が動いていないのに合わない根拠（設定の誤り・台帳の改変）は、計画の走行でも止める（#245）。"""
        ref = {"path": "src/net.c", "start": 1, "end": 2}
        sh(self.source, "git", "switch", "-q", "main")
        head = sh(self.source, "git", "rev-parse", "HEAD")
        self.commit("src/other.c", "int y;\n", where=self.source)
        now = sh(self.source, "git", "rev-parse", "HEAD")
        for fact, moved in (
            ({"source_commit": head}, False),  # 引いたファイルは同じ
            ({"source_commit": now, "view": "cfg-a"}, False),  # 断面が同じ
            ({"source_commit": head, "view": "cfg-a"}, True),  # ビューの行は、ほかのファイルの変更でも変わる
            ({"source_commit": "0" * 40}, False),
            ({}, False),
        ):
            self.assertEqual(atlas_run.source_moved(self.source, fact, ref, now), moved, fact)

    def test_paused_update_resumes_with_facts_waiting(self):
        """update の途中で一時停止しても、まだ作り直していない事実を理由に resume を断らない（#245）。"""
        self.shift_lines()
        self.assertEqual(self.r("start", "update")[0], 0)
        state = atlas_run.load_state(self.repo)
        state["runs"][self.branch()].update(status="paused", paused_at="2026-12-01T00:00:00+00:00")
        atlas_run.save_state(self.repo, state)
        rc, out, err = self.r("resume")
        self.assertEqual(rc, 0, err)
        self.assertIn("pending mod/net\tgenerate", out)
        self.assertIn("根拠のコードが変わった事実が", err)

    def drop_unit(self, spec: Path) -> tuple[int, str, str]:
        """計画の走行で単位を計画から消し、ADR を書いて finish する（#247）。"""
        self.assertEqual(self.r("start", "plan")[0], 0)
        spec.unlink()
        self.write_plan()
        self.assertIn("分母から unit:mod/net が減りました", self.r("finish")[2] + self.approve())
        decisions = self.repo / atlas_run.DECISIONS_FILE
        adr = "\n## ADR-1: ファイルが無くなった\n\n- **分母から外す**: unit:mod/net\n"
        decisions.write_text(decisions.read_text("utf-8") + adr, encoding="utf-8")
        self.commit_all("adr")
        return self.r("finish")

    def approve(self) -> str:
        self.assertEqual(self.r("approve-plan", "--by", "reviewer")[0], 0)
        return self.r("finish")[2]

    def remove_source(self) -> None:
        sh(self.source, "git", "switch", "-q", "main")
        sh(self.source, "git", "rm", "-q", "src/net.c")
        sh(self.source, "git", "commit", "-q", "-m", "rm")
        sh(self.source, "git", "switch", "-q", "atlas/legacy")
        self.assertEqual(run("sync", "--repo", str(self.repo))[0], 0)

    def test_facts_of_a_dropped_unit_are_retired_at_start(self):
        """ファイルが消えて計画から無くなった単位の事実と項目は、次のナレッジを作る走行の最初に外れる（#247）。"""
        spec = self.shift_lines()
        definition = spec.read_text("utf-8")
        [fact] = atlas_run.read_ledger(self.repo)
        self.remove_source()
        rc, _, err = self.drop_unit(spec)
        self.assertEqual(rc, 0, err)
        self.assertIn("計画から無くなった単位の事実が残っています: mod/net", err)
        self.assertNotIn("根拠のコードが変わった事実が", err)
        rc, out, err = self.r("start", "update")
        self.assertEqual(rc, 0, err)
        self.assertIn("計画から無くなった単位の事実を外しました: mod/net（事実 1 件・項目 1 件）", out)
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertEqual(atlas_run.read_ledger(self.repo), [])
        self.assertEqual(list((self.repo / "ai-knowledge" / "items").glob("*/*.md")), [])
        self.assertNotIn(fact["claim"], "".join(atlas_run.human_on_disk(self.repo).values()))
        record = json.loads(next(self.repo.glob("runs/update-*/retired.json")).read_text("utf-8"))
        self.assertEqual(record["units"], [{"unit": "mod/net", "facts": [fact["id"]]}])
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 0, err)
        # ファイルと単位が元に戻ったら、入力が前と同じでも作り直す（事実は台帳に無い）
        self.team_commit("src/net.c", NET_C)
        os.environ["ATLAS_TODAY"] = "20261221"
        self.assertEqual(self.r("start", "plan")[0], 0)
        self.commit("01-plan/units/mod__net.json", definition)
        self.write_plan()
        self.assertEqual(self.approve(), "")
        self.assertEqual(self.r("start", "update")[0], 0)
        self.assertIn("未消化の単位: mod/net", self.r("gate", "finish")[1])
        self.assertNotIn("skip", self.ask(spec)[1])
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(atlas_run.read_ledger(self.repo)), 1)

    def test_only_the_dropped_unit_is_retired(self):
        """残る単位の事実・項目・章はそのまま。定義のファイル名を人が変えた単位も外れる（#247）。"""
        self.commit(atlas_run.PRESENCE_FILE, json.dumps({"files": {}, "unknown": {}}))
        self.assertEqual(self.r("finish")[0], 0)
        self.assertEqual(self.r("start", "plan")[0], 0)
        units = self.repo / "01-plan" / "units"
        self.commit("01-plan/units/network.json", self.spec().read_text("utf-8"))
        self.commit("01-plan/units/mod__keep.json", self.spec("mod/keep").read_text("utf-8"))
        self.write_plan()
        self.assertEqual(self.approve(), "")
        self.assertEqual(self.r("start", "explore")[0], 0)
        for name in ("network", "mod__keep"):
            path = units / f"{name}.json"
            self.assertEqual(self.ask(path)[0], 0)
            self.assertEqual(self.r("verify", "--unit-file", str(path))[0], 0)
        facts = {f["unit"]: f for f in atlas_run.read_ledger(self.repo)}
        items = {i["derived_from"][0]: i["path"] for i in atlas_run.read_items(self.repo)}
        gone, keep = facts["mod/net"]["id"], facts["mod/keep"]
        self.commit("human-knowledge/notes/memo.md", f"[[{gone}]]\n")
        self.assertEqual(self.r("finish")[0], 0)
        os.environ["ATLAS_TODAY"] = "20261220"
        rc, _, err = self.drop_unit(units / "network.json")
        self.assertEqual(rc, 0, err)
        with unittest.mock.patch.object(atlas_run, "rebuild_index", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.r("start", "explore")
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertEqual(self.branch(), "atlas/legacy")
        rc, _, err = self.r("start", "explore")
        self.assertEqual(rc, 0, err)
        self.assertIn(f"notes/memo.md:1: [[{gone}]]", err)
        self.assertEqual(atlas_run.read_ledger(self.repo), [keep])
        self.assertEqual([i["path"] for i in atlas_run.read_items(self.repo)], [items[keep["id"]]])
        self.assertIn(keep["claim"], "".join(atlas_run.human_on_disk(self.repo).values()))
        self.commit("human-knowledge/notes/memo.md", "memo\n")
        rc, _, err = self.r("finish")
        self.assertEqual(rc, 0, err)

    def test_records_before_a_retirement_do_not_count(self):
        def rec(unit: str, at: str, run: str) -> dict:
            return {"unit": unit, "at": at, "run": run}

        retired = {"a": ("2026-12-20T00:00:05+00:00", "update-2")}
        keep = [
            rec("a", "2026-12-20T00:00:05+00:00", "update-2"),  # 同じ秒でも、外した走行の記録は後のもの
            rec("a", "2026-12-20T00:00:05+00:00", ""),  # 区画の記録は、いまの走行のもの
            rec("a", "2026-12-20T00:00:06+00:00", "update-3"),
            rec("b", "", "explore-1"),
        ]
        drop = [rec("a", "2026-12-20T00:00:05+00:00", "explore-1"), rec("a", "2026-12-20T00:00:04+00:00", "update-2")]
        self.assertEqual(atlas_run.after_retirement([*drop, *keep], retired), keep)

    def test_facts_of_a_unit_never_planned_are_kept(self):
        """計画に入ったことの無い単位の事実は、外すと決めた人がいないので残す（#247）。"""
        self.shift_lines()
        ledger = self.repo / "facts" / "ledger.jsonl"
        [fact] = atlas_run.read_ledger(self.repo)
        self.assertEqual(atlas_run.dropped_units(self.repo), [])
        ledger.write_text(atlas_run.dumps_line({**fact, "unit": "by/hand"}) + "\n", encoding="utf-8")
        self.assertEqual(atlas_run.dropped_units(self.repo), [])

    def test_worklist_lists_only_units_whose_evidence_changed(self):
        """差分更新の作業リスト（#112）: 根拠に関係の無い変更では空、根拠の行の変更ではその単位だけが出る。"""
        spec = self.plan_with_unit()
        self.assertEqual(self.ask(spec)[0], 0)
        self.assertEqual(self.r("verify", "--unit-file", str(spec))[0], 0)
        self.commit_all("unit")
        self.assertEqual(self.r("finish")[0], 0)
        worklist = self.repo / "01-plan" / "update" / "worklist.txt"
        self.team_commit("src/main.c", "int main(void) { return 2; }\n")
        os.environ["ATLAS_TODAY"] = "20261220"
        self.assertEqual(self.r("start", "update")[0], 0)
        rc, _, err = run("units", "worklist", "--repo", str(self.repo), "--head", "main")
        self.assertEqual(rc, 0, err)
        self.assertEqual([x for x in worklist.read_text("utf-8").splitlines() if not x.startswith("#")], [])
        self.commit_all("worklist")
        self.assertEqual(self.r("abandon", "--reason", "next")[0], 0)
        text = (self.source / "src" / "net.c").read_text("utf-8").replace("return fd > 0;", "return fd >= 0;")
        self.team_commit("src/net.c", text)
        self.team_commit("src/new.c", "int added(void) { return 1; }\n")
        os.environ["ATLAS_TODAY"] = "20261221"
        self.assertEqual(self.r("start", "update")[0], 0)
        rc, _, err = run("units", "worklist", "--repo", str(self.repo), "--head", "main")
        self.assertEqual(rc, 0, err)
        self.assertEqual([x for x in worklist.read_text("utf-8").splitlines() if not x.startswith("#")], ["mod/net"])
        detail = json.loads(worklist.with_suffix(".json").read_text("utf-8"))
        self.assertIn("範囲が変わった: src/net.c:1-9", detail["units"][0]["reasons"])
        self.assertEqual(detail["not_in_bundle"], ["src/new.c"])
        # 作業リストの単位を作り直すと、節目のゲートに通る
        self.assertNotIn("skip", self.ask(spec)[1])
        self.commit_all("redo")
        rc, out, _ = self.r("gate", "milestone")
        self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main()
