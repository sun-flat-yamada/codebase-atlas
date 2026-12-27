"""人の確認状態の台帳と検証器（#25）・根拠のハッシュ（#24）・監査の規則（#38）・変更からの対応付け（#26）の単体テスト。

合成の題材で、行がずれただけ・コメントだけの変更では確認が無効にならず、中身が変わったときだけ要再確認に戻ること、
台帳の書き換え・削除・ありえない遷移・生成器の越権を検証器が見つけること、変更の行から単位が決定的に出ることを確かめる。
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_review  # noqa: E402
import atlas_run  # noqa: E402
from test_atlas_run import run, sh  # noqa: E402
from test_atlas_unit import NET_C, UnitPipelineCase  # noqa: E402

UNIT = "UNIT-net-review"


class ReviewCase(UnitPipelineCase):
    def setUp(self) -> None:
        super().setUp()
        rc, _, err = self.ask(self.spec())
        self.assertEqual(rc, 0, err)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "--allow-empty", "-m", "unit")

    def rv(self, *argv: str) -> tuple[int, str, str]:
        return run("review", argv[0], "--repo", str(self.repo), *argv[1:])

    def record(self, status: str = "confirmed", *extra: str) -> None:
        rc, _, err = self.rv("record", "--unit", UNIT, "--status", status, "--reviewer", "github:reviewer", *extra)
        self.assertEqual(rc, 0, err)

    def source_commit(self, text: str) -> str:
        (self.source / "src" / "net.c").write_text(text, encoding="utf-8")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "change")
        return sh(self.source, "git", "rev-parse", "HEAD")

    def audit(self, commit: str, *extra: str) -> str:
        rc, out, err = self.rv("audit", "--commit", commit, "--today", "2026-12-19", *extra)
        self.assertEqual(rc, 0, err)
        return out

    def states(self) -> dict:
        return json.loads((self.repo / atlas_run.REVIEW_STATES_JSON).read_text("utf-8"))

    def ledger(self) -> list[dict]:
        return atlas_run.review_statements(self.repo)


class LedgerTest(ReviewCase):
    def test_record_composes_item_state_and_passes_the_gate(self):
        self.record()
        item = atlas_run.make_id("aik", "net", "module:mod/net")
        self.assertEqual(self.states()["units"], {UNIT: "confirmed"})
        self.assertEqual(self.states()["items"], {item: "confirmed"})
        md = (self.repo / "ai-knowledge" / "items" / "net" / f"{item}.md").read_text("utf-8")
        self.assertNotIn("human:", md)  # 状態は項目に書かない（正本は台帳だけ）
        self.assertEqual(self.rv("check")[0], 0)
        self.assertEqual(atlas_run.gate_problems(self.repo, atlas_run.load_config(self.repo), "milestone"), [])

    def test_disputed_item_is_withheld(self):
        self.record("disputed", "--notes", "締め日が違う", "--action", "regenerate")
        self.assertEqual(self.states()["withheld"], [atlas_run.make_id("aik", "net", "module:mod/net")])

    def digest(self) -> str:
        return "".join(atlas_run.digest_on_disk(self.repo).values())

    def test_digest_drops_a_disputed_item(self):
        """全体を見る一覧に、否認した項目の事実を残さない（#253）。"""
        self.assertIn("接続を張る", self.digest())
        self.record("disputed", "--notes", "締め日が違う", "--action", "regenerate")
        self.assertNotIn("接続を張る", self.digest())
        self.assertEqual(atlas_run.digest_problems(self.repo), [])
        self.record("confirmed")
        self.assertIn("接続を張る", self.digest())

    def test_merge_rebuilds_a_digest_that_ignores_a_dispute(self):
        """衝突しない併合でも、本線の否認と合わない一覧を本線に残さない（#253）。"""
        branch, cfg = sh(self.repo, "git", "branch", "--show-current"), atlas_run.load_config(self.repo)
        atlas_run.merge_into_mainline(self.repo, cfg, branch, "milestone")
        stale = atlas_run.digest_on_disk(self.repo)
        self.record("disputed", "--notes", "締め日が違う", "--action", "regenerate")
        atlas_run.write_files(self.repo, stale)
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "review")
        sh(self.repo, "git", "switch", "-q", branch)
        sh(self.repo, "git", "commit", "-q", "--allow-empty", "-m", "more")
        atlas_run.merge_into_mainline(self.repo, cfg, branch, "finish")
        self.assertNotIn("接続を張る", self.digest())
        self.assertEqual(sh(self.repo, "git", "status", "--porcelain"), "")
        self.assertEqual(len(sh(self.repo, "git", "log", "-1", "--format=%P").split()), 2)

    def human(self, name: str) -> str:
        return (self.repo / "human-knowledge" / name).read_text("utf-8")

    def test_human_chapters_show_review_states(self):
        """人間用の章に、項目と事実の確認状態の印と、入口に状態ごとの件数が出る（#113）。"""
        part = self.human("02-partitions/net.md")
        self.assertIn("- 〔未確認〕ネットワーク層", part)
        self.assertIn("</a>〔未確認〕接続を張る", part)
        self.assertIn("項目の確認状態: 未確認 1", self.human("README.md"))
        self.record()
        part = self.human("02-partitions/net.md")
        self.assertIn("- ネットワーク層", part)  # 確認済みは印を付けない
        self.assertNotIn("〔未確認〕", part)
        self.assertIn("項目の確認状態: 確認済み 1", self.human("README.md"))
        self.assertEqual(atlas_run.human_problems(self.repo), [])
        self.record("disputed", "--notes", "締め日が違う", "--action", "regenerate")
        part = self.human("02-partitions/net.md")
        self.assertIn("- 〔否認・使わない〕ネットワーク層", part)  # 否認も載せて、使わないと明示する
        self.assertIn("</a>〔否認・使わない〕接続を張る", part)
        self.assertEqual(atlas_run.human_problems(self.repo), [])
        # 状態と合わない章（印を手で消した）は、人間用の検査が見つける
        path = self.repo / "human-knowledge" / "02-partitions" / "net.md"
        path.write_text(part.replace("〔否認・使わない〕", ""), encoding="utf-8")
        self.assertTrue(atlas_run.human_problems(self.repo))

    def test_fact_state_ignores_disputed_owners_unless_all_are(self):
        items = [{"id": "a", "derived_from": ["F1", "F2"]}, {"id": "b", "derived_from": ["F2"]}]
        self.assertEqual(
            atlas_review.fact_states(items, {"a": "disputed", "b": "stale"}), {"F1": "disputed", "F2": "stale"}
        )

    def test_rewritten_or_removed_statement_fails(self):
        self.record()
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "reviewed")
        path = self.repo / atlas_review.STATUS_FILE
        line = json.loads(path.read_text("utf-8"))
        line["notes"] = "あとから書き足した"
        path.write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
        rc, out, _ = self.rv("check", "--base", "HEAD")
        self.assertEqual(rc, 1)
        self.assertIn("statement_id が中身のハッシュと合いません", out)
        self.assertIn("基準のコミットにあった記録が消えたか書き換わりました", out)
        path.write_text("", encoding="utf-8")
        rc, out, _ = self.rv("check", "--base", "HEAD")
        self.assertIn("消えたか書き換わりました", out)

    def test_rewriting_the_ledger_on_the_mainline_is_caught(self):
        # 本線で台帳を直接書き換えると、本線の上の HEAD と比べても見つからない。本線の履歴で確かめる（#25）。
        self.record()
        path = self.repo / atlas_review.STATUS_FILE
        text = path.read_text("utf-8")  # 正しい記録を 1 行作っておき、本線で人が書き足した形にする
        units = self.repo / atlas_run.UNITS_FILE
        units_text = units.read_text("utf-8")
        sh(self.repo, "git", "stash", "-q", "-u")
        self.assertEqual(run("abandon", "--repo", str(self.repo), "--reason", "test")[0], 0)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "review: unknown unit")
        self.assertIn(
            "review/units.jsonl にありません", run("check-mainline", "--repo", str(self.repo))[1]
        )  # 単位の一覧に無い（#159）
        sh(self.repo, "git", "reset", "-q", "--hard", "HEAD~1")
        units.write_text(units_text, encoding="utf-8")
        path.write_text(text, encoding="utf-8")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "review: confirm")
        self.assertEqual(run("check-mainline", "--repo", str(self.repo))[0], 0)  # 追記は許す
        line = json.loads(path.read_text("utf-8"))
        line["status"] = "disputed"
        path.write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
        sh(self.repo, "git", "commit", "-q", "-am", "review: rewrite")
        rc, out, _ = run("check-mainline", "--repo", str(self.repo))
        self.assertEqual(rc, 1, out)
        self.assertIn("確認台帳", out)
        self.assertIn("消えたか書き換わりました", out)
        rc, out, _ = self.rv("check")  # 本線の上の review check も、コミット済みの書き換えを見つける（#159）
        self.assertEqual(rc, 1, out)
        self.assertIn("消えたか書き換わりました", out)

    def test_review_projections_ride_with_a_review_on_the_mainline(self):
        """確認の記録と同じコミットなら、人間用の印と Skills の作り直しを本線に積める（#113・#117）。"""
        self.record()
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "review")
        rc, _, err = run("milestone", "--repo", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertEqual(run("abandon", "--repo", str(self.repo), "--reason", "test")[0], 0)
        self.record("disputed", "--notes", "締め日が違う", "--action", "regenerate")
        chapter = self.repo / "human-knowledge" / "02-partitions" / "net.md"
        self.assertIn("〔否認・使わない〕", chapter.read_text("utf-8"))
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "review: dispute")
        rc, out, _ = run("check-mainline", "--repo", str(self.repo))
        self.assertEqual(rc, 0, out)
        # Skills を後から有効にしても、有効でなかったころのコミットを不合格にしない
        cfg = self.repo / atlas_run.CONFIG_FILE
        kept = cfg.read_text("utf-8")
        cfg.write_text(kept.replace("ATLAS_SKILLS=off", "ATLAS_SKILLS=on"), encoding="utf-8")
        rc, out, _ = run("check-mainline", "--repo", str(self.repo))
        self.assertEqual(rc, 0, out)
        cfg.write_text(kept, encoding="utf-8")
        # 確認の記録と同じコミットでも、台帳からの投影と合わない手直しは通さない（#159）
        self.record()
        good = chapter.read_text("utf-8")
        chapter.write_text(good + "手で足した行\n", encoding="utf-8")
        sh(self.repo, "git", "commit", "-q", "-am", "review: confirm and edit")
        rc, out, _ = run("check-mainline", "--repo", str(self.repo))
        self.assertEqual(rc, 1, out)
        self.assertIn("本線の投影", out)
        self.assertEqual(len(sh(self.repo, "git", "worktree", "list").splitlines()), 1)  # 一時の作業ツリーを残さない
        sh(self.repo, "git", "reset", "-q", "--hard", "HEAD~1")
        chapter.write_text("確認なしで直した\n", encoding="utf-8")
        sh(self.repo, "git", "commit", "-q", "-am", "edit human")
        rc, out, _ = run("check-mainline", "--repo", str(self.repo))
        self.assertEqual(rc, 1, out)
        self.assertIn("human-knowledge/02-partitions/net.md", out)

    def test_unreadable_base_fails_closed(self):
        self.record()
        rc, out, _ = self.rv("check", "--base", "0" * 40)
        self.assertEqual(rc, 1)
        self.assertIn("基準のコミットが読めない", out)

    def test_statement_rules(self):
        base = {
            "unit": UNIT,
            "reviewer": "github:a",
            "reviewed_at": "2026-12-19T10:00:00+09:00",
            "evidence_hash": "sha256:" + "0" * 64,
            "basis_commit": "a" * 40,
        }

        def problems(*statements: dict) -> list[str]:
            text = "".join(json.dumps(atlas_review.make_statement(**s), ensure_ascii=False) + "\n" for s in statements)
            return atlas_review.ledger_problems(text, "", {UNIT})

        self.assertEqual(problems({**base, "status": "confirmed"}), [])
        self.assertTrue(any("対象外には理由" in p for p in problems({**base, "status": "not_applicable"})))
        self.assertTrue(any("否認には対処" in p for p in problems({**base, "status": "disputed", "notes": "x"})))
        machine = {**base, "reviewer": "bot:audit"}
        self.assertTrue(
            any("生成器は 確認済み を書けません" in p for p in problems({**machine, "status": "confirmed"}))
        )
        self.assertTrue(any("要再確認は確認済み" in p for p in problems({**machine, "status": "stale"})))
        self.assertTrue(any("要再確認は監査が付けます" in p for p in problems({**base, "status": "stale"})))
        self.assertTrue(
            any("時差つき" in p for p in problems({**base, "status": "confirmed", "reviewed_at": "2026-12-19"}))
        )
        ok = [{**base, "status": "confirmed"}, {**machine, "status": "stale", "reviewed_at": "2026-12-20T00:00:00Z"}]
        self.assertEqual(problems(*ok), [])


class EvidenceTest(ReviewCase):
    def test_shift_and_comment_changes_keep_the_review(self):
        self.record()
        shifted = "/* 説明を足した */\n\n" + NET_C.replace("    return fd > 0;", "    return fd > 0; // 正なら接続済み")
        out = self.audit(self.source_commit(shifted + "\n"))
        self.assertIn("changed 0", out)
        self.assertEqual(self.states()["units"][UNIT], "confirmed")

    def test_body_change_makes_it_stale(self):
        self.record()
        self.audit(self.source_commit(NET_C.replace("fd > 0", "fd >= 0") + "\n"))
        last = self.ledger()[-1]
        self.assertEqual((last["status"], last["reviewer"]), ("stale", atlas_review.GENERATOR_REVIEWER))
        self.assertEqual(last["previous"], self.ledger()[0]["statement_id"])
        self.assertEqual(self.rv("check", "--base", "HEAD")[0], 0)  # 生成器の要再確認は許される遷移

    def test_removed_evidence_is_gone(self):
        self.record()
        commit = self.source_commit("int other(void) { return 1; }\n")
        facts = atlas_run.read_ledger(self.repo)
        _, trace = atlas_review.evidence_hash(facts, atlas_run.source_reader(atlas_run.load_config(self.repo)), commit)
        self.assertEqual(trace[0]["state"], atlas_review.GONE)
        self.audit(commit)
        self.assertEqual(self.states()["units"][UNIT], "stale")

    def test_regenerated_item_is_unreviewed_with_previous(self):
        self.record()
        item = next((self.repo / "ai-knowledge" / "items" / "net").glob("*.md"))
        item.write_text(item.read_text("utf-8").replace("接続を張る", "接続を張って保つ"), encoding="utf-8")
        self.audit(sh(self.source, "git", "rev-parse", "HEAD"))
        last = self.ledger()[-1]
        self.assertEqual(last["status"], "unreviewed")
        self.assertEqual(last["previous"], self.ledger()[0]["statement_id"])

    def test_locate_and_license_header(self):
        old = ["int f(void) {", "  return 1;", "}"]
        new = ["/* Copyright 2026 Example */", "", "int f(void) {", "  return 1; /* ok */", "}"]
        self.assertEqual(atlas_review.locate(old, 1, new), ("moved", 3, 5))
        self.assertEqual(atlas_review.locate(old, 1, ["int f(void) {", "  return 2;", "}"])[0], "changed")
        self.assertEqual(atlas_review.token_hash(new, 1), atlas_review.token_hash(old, 1))


class SymbolEvidenceTest(unittest.TestCase):
    """記号（clangd の SymbolID）を鍵に根拠を探す（#24）。同じ宣言の行が 2 つある static 関数で確かめる。"""

    OLD = [
        "#ifdef A",
        "static int helper(void) {",
        "  return 1;",
        "}",
        "#else",
        "static int helper(void) {",
        "  return 2;",
        "}",
        "#endif",
    ]
    TABLE = [
        {"id": "AAAA", "name": "helper", "def": {"path": "h.c", "line": 2}},
        {"id": "BBBB", "name": "helper", "def": {"path": "h.c", "line": 6}},
    ]

    def facts(self) -> list[dict]:
        refs = atlas_review.attach_symbols([{"path": "h.c", "start": 6, "end": 8}], self.TABLE)
        return [{"id": "f1", "refs": refs, "source_commit": "old", "presence": "!A"}]

    def run_hash(self, new: list[str] | None, symbols: list[dict] | None):
        files = {"old": self.OLD, "new": new}
        table = None if symbols is None else {s["id"]: s for s in symbols}
        return atlas_review.evidence_hash(self.facts(), lambda c, _p: files[c], "new", table)

    def test_attach_picks_the_symbol_defined_in_the_range(self):
        self.assertEqual(
            self.facts()[0]["refs"], [{"path": "h.c", "start": 6, "end": 8, "symbol": "BBBB", "symbol_line": 6}]
        )
        self.assertEqual(
            atlas_review.attach_symbols([{"path": "h.c", "start": 3, "end": 4}], self.TABLE)[0].keys(),
            {"path", "start", "end"},
        )

    def test_line_shift_keeps_the_hash(self):
        new = ["// note", ""] + self.OLD
        moved = [
            dict(self.TABLE[0], **{"def": {"path": "h.c", "line": 4}}),
            dict(self.TABLE[1], **{"def": {"path": "h.c", "line": 8}}),
        ]
        digest, trace = self.run_hash(new, moved)
        self.assertEqual((trace[0]["state"], trace[0]["start"]), ("moved", 8))
        self.assertEqual(digest, self.run_hash(self.OLD, self.TABLE)[0])

    def test_whitespace_only_change_keeps_the_hash(self):
        new = [ln.replace("  return 2;", "    return 2;  ") for ln in self.OLD]
        self.assertEqual(self.run_hash(new, self.TABLE)[0], self.run_hash(self.OLD, self.TABLE)[0])

    def test_body_change_is_found_by_symbol_even_with_a_twin_declaration(self):
        new = [ln.replace("return 2;", "return 3;") for ln in self.OLD]
        _, without = self.run_hash(new, None)
        self.assertEqual(without[0]["state"], atlas_review.GONE)  # 宣言の行が 2 つあるので、行だけでは決められない
        digest, trace = self.run_hash(new, self.TABLE)
        self.assertEqual((trace[0]["state"], trace[0]["start"], trace[0]["end"]), ("changed", 6, 8))
        self.assertNotEqual(digest, self.run_hash(self.OLD, self.TABLE)[0])

    def test_a_shorter_definition_at_the_end_is_changed_not_gone(self):
        """ファイルの末尾の定義が短くなっても、記号があれば「変わった」（#167）。"""
        new = [*self.OLD[:4], "static int helper(void) {", "}"]
        moved = [dict(self.TABLE[1], **{"def": {"path": "h.c", "line": 5}})]
        _, trace = self.run_hash(new, moved)
        self.assertEqual((trace[0]["state"], trace[0]["start"], trace[0]["end"]), ("changed", 5, 6))

    def test_removed_symbol_is_gone(self):
        new = self.OLD[:4] + ["#else", "static int helper2(void) {", "  return 3;", "}", "#endif"]
        _, trace = self.run_hash(new, self.TABLE[:1])
        self.assertEqual(trace[0]["state"], atlas_review.GONE)

    def test_unchanged_content_wins_over_a_stale_index(self):
        stale = [dict(self.TABLE[1], **{"def": {"path": "h.c", "line": 1}})]
        _, trace = self.run_hash(self.OLD, stale)
        self.assertEqual(trace[0]["state"], "same")


class TokenStyleTest(unittest.TestCase):
    """コメントの書き方を言語で分ける（#24）。"""

    def h(self, lines: list[str], path: str) -> str:
        return atlas_review.token_hash(lines, 2, path)

    def test_preprocessor_lines_are_code_in_c(self):
        self.assertNotEqual(self.h(["#define MAX_RETRY 3"], "a.c"), self.h(["#define MAX_RETRY 4"], "a.c"))
        self.assertNotEqual(self.h(["#if defined(A)"], "a.h"), self.h(["#if defined(B)"], "a.h"))
        self.assertEqual(self.h(["int x; // one"], "a.cc"), self.h(["int x; /* two */"], "a.cc"))

    def test_double_slash_is_code_in_python(self):
        self.assertEqual(atlas_review.comment_style("tools/x.py"), "pound")
        self.assertNotEqual(self.h(["x = a // b"], "x.py"), self.h(["x = a // c"], "x.py"))
        self.assertEqual(self.h(["x = 1  # one"], "x.py"), self.h(["x = 1  # two"], "x.py"))
        self.assertNotEqual(self.h(["echo ${#a}"], "run.sh"), self.h(["echo ${#b}"], "run.sh"))
        self.assertEqual(atlas_review.comment_style("src/CMakeLists.txt"), "cmake")

    def test_comments_on_directives_and_without_a_space(self):
        """コメントだけの変更でハッシュを変えない。文字列や引数の中の印は消さない（#158）。"""
        for path, one, two, same in (
            ("a.c", "#define X 1 // old", "#define X 1 /* new */", True),
            ("a.c", '#define U "http://a" // x', '#define U "http://b" // x', False),
            ("a.py", "x = 1#old", "x = 1#new", True),
            ("a.py", 'x = "a#b"#old', 'x = "a#c"#old', False),
            ("CMakeLists.txt", "set(A 1)#old", "set(A 1)#new", True),
            ("run.sh", "echo ${x#a}", "echo ${x#b}", False),  # シェルの # はコメントとは限らない
            ("a.yaml", "k: a#b", "k: a#c", False),
        ):
            with self.subTest(one=one):
                self.assertEqual(self.h([one], path) == self.h([two], path), same)
        self.assertNotEqual(self.h(['"""', "a#b", '"""'], "a.py"), self.h(['"""', "a#c", '"""'], "a.py"))

    def test_lines_inside_a_block_comment_are_empty(self):
        lines = ["/* start", "middle", "end */ int g;", "int f() {}", "#define A /* x", " y */ 2", "int h;"]
        got = atlas_review.line_tokens(lines, "a.c")
        self.assertEqual(got, ["", "", "int g ;", "int f ( ) { }", "#define A", "2", "int h ;"])

    def test_multi_line_strings_keep_their_content(self):
        """複数行の文字列・正規表現・生の文字列の中の印は、コメントではない（#158）。"""
        for path, text in (
            ("CMakeLists.txt", 'set(X "\n  https://e/x#one\n")'),
            ("a.cmake", "set(X [[\nurl#one\n]])"),
            ("a.nix", "x = ''\n  nix run .#one\n'';"),
            ("a.tf", "x = <<E\nurl#one\nE"),
            ("a.ts", "return this.#u.replace(/https?:\\/\\//, 'one')"),
            ("a.ts", "class A {\n  #accept = `image/*`;\n  f() { return one }\n  /** doc */\n}"),
            ("a.ts", "const u = `https://a/one`;"),
            ("a.go", "var u = `\nhttps://a/one\n`"),
            ("a.kt", 'val u = """\nhttps://a/one\n"""'),
            ("a.cpp", 'auto s = R"x(\n#foo //one\n)x";'),
            ("a.rs", "#[derive(One)] // hi\nstruct one;"),
        ):
            with self.subTest(text=text):
                self.assertNotEqual(
                    self.h(text.split("\n"), path), self.h(text.replace("one", "two").split("\n"), path)
                )
        self.assertEqual(self.h(["#[[ a", "b ]] set(A 1)"], "a.cmake"), self.h(["", "set(A 1) # c"], "a.cmake"))
        self.assertEqual(self.h(["#[derive(A)] // hi"], "a.rs"), self.h(["#[derive(A)]"], "a.rs"))
        start = time.monotonic()
        atlas_review.tokens('#define S "' + '\\"' * 40000, "c")
        self.assertLess(time.monotonic() - start, 5)

    def test_ranges_that_start_inside_a_comment_or_string(self):
        """範囲がコメントや文字列の途中から始まっても、行のずれを追い、文字列の中身の変化は見つける（#158）。"""
        files = (
            ("a.c", ["/* one", " old text", "*/", "int f();"], 2, 4, "same"),
            ("a.c", ["int x; /* the", "one */", "int y;"], 1, 1, "same"),
            ("a.py", ['s = """doc', "  one", '"""', "x = 1"], 2, 4, "changed"),
        )
        for path, lines, start, end, after in files:
            with self.subTest(lines=lines):

                def digest(now: list[str], path=path, lines=lines, start=start, end=end) -> tuple[str, str]:
                    fact = {"id": "F-a-1", "source_commit": "o", "refs": [{"path": path, "start": start, "end": end}]}
                    value, trace = atlas_review.evidence_hash([fact], lambda c, _p: lines if c == "o" else now, "n")
                    return value, trace[0]["state"]

                base = digest(lines)[0]
                self.assertEqual(digest(["", *lines]), (base, "moved"))
                edited = digest([x.replace("one", "two").replace("old", "new") for x in lines])
                self.assertEqual(edited[0] == base, after == "same")

    def test_records_made_with_the_old_tokens_still_match(self):
        lines = ["#define X 1 // note", "int f(void) { return X; }"]
        facts = [{"id": "F-a-1", "source_commit": "o", "refs": [{"path": "a.c", "start": 1, "end": 2}]}]
        old = atlas_review.evidence_hash(facts, lambda c, p: lines, "n", legacy="ids")[0]
        digest = hashlib.sha256("\x1f".join(atlas_review.tokens("\n".join(lines), "c", True)).encode()).hexdigest()
        row = f"F-a-1\ta.c\t{digest}\t"
        self.assertEqual(old, "sha256:" + hashlib.sha256(row.encode()).hexdigest())
        without_id = atlas_review.evidence_hash(facts, lambda c, p: lines, "n", legacy="tokens")[0]
        self.assertEqual(without_id, "sha256:" + hashlib.sha256(row[len("F-a-1\t") :].encode()).hexdigest())
        now = {"evidence_hash": "x", "evidence_hash_legacy": [old, without_id]}
        self.assertFalse(atlas_review.evidence_changed(old, now) or atlas_review.evidence_changed(without_id, now))
        self.assertIn("#define X 1 // note", atlas_review.tokens(lines[0], "c", True))

    def test_unknown_formats_drop_nothing(self):
        self.assertEqual(atlas_review.comment_style("data/a.json"), "plain")
        self.assertNotEqual(self.h(['{"u": "http://a"}'], "a.json"), self.h(['{"u": "http://b"}'], "a.json"))
        self.assertNotEqual(self.h(["# a"], "notes.txt"), self.h(["# b"], "notes.txt"))

    def test_license_header_in_hash_style(self):
        old = ["#!/bin/sh", "# Copyright 2026 Example", "# SPDX-License-Identifier: MIT", "echo hi"]
        self.assertEqual(atlas_review.token_hash(old, 1, "a.sh"), atlas_review.token_hash(["echo hi"], 1, "a.sh"))

    def test_moved_block_in_a_large_file_is_found_quickly(self):
        old = ["int target(void) {", "  return 42;", "}"]
        filler = [f"int f{i}(void) {{ return {i}; }}" for i in range(20000)]
        new = filler[:15000] + old + filler[15000:]
        began = time.monotonic()
        self.assertEqual(atlas_review.locate(old, 10, new, "big.c"), ("moved", 15001, 15003))
        self.assertLess(time.monotonic() - began, 5.0)  # 宣言の行が同じ所だけを比べる


class DefinitionAuditTest(ReviewCase):
    def test_changed_definition_makes_the_unit_stale_only_when_on(self):
        self.record()
        unrelated = self.source_commit(NET_C + "\n#define UNRELATED 1\n")
        self.assertNotIn("stale", self.audit(unrelated))
        used = self.source_commit(NET_C + "\n#define UNRELATED 1\n#define fd peer_fd\n")
        cfg = self.repo / atlas_run.CONFIG_FILE
        text = cfg.read_text("utf-8")
        cfg.write_text(text.replace("ATLAS_HASH_DEFINITIONS=on", "ATLAS_HASH_DEFINITIONS=off"), encoding="utf-8")
        self.assertNotIn("stale", self.audit(used))
        cfg.write_text(text, encoding="utf-8")
        self.assertIn(f"{UNIT}\tstale", self.audit(used))


class AuditRuleTest(ReviewCase):
    def write_units(self, *units: dict) -> None:
        (self.repo / atlas_run.UNITS_FILE).write_text(
            "".join(json.dumps(u, ensure_ascii=False) + "\n" for u in units), encoding="utf-8"
        )

    def test_expiry_only_for_interface_and_operation_units(self):
        self.write_units({"id": UNIT, "kind": "interface", "important": True}, {"id": "UNIT-code", "kind": "module"})
        old = "2026-08-01T00:00:00+09:00"
        self.record("confirmed", "--at", old)
        rc, _, err = self.rv(
            "record", "--unit", "UNIT-code", "--status", "confirmed", "--reviewer", "github:r", "--at", old
        )
        self.assertEqual(rc, 0, err)
        self.audit(sh(self.source, "git", "rev-parse", "HEAD"))
        self.assertEqual(self.states()["units"], {UNIT: "stale", "UNIT-code": "confirmed"})

    def test_dispute_cascades_to_units_built_on_it(self):
        self.write_units({"id": UNIT}, {"id": "UNIT-mid", "inputs": [UNIT]}, {"id": "UNIT-top", "inputs": ["UNIT-mid"]})
        for unit in ("UNIT-mid", "UNIT-top"):
            rc, _, err = self.rv("record", "--unit", unit, "--status", "confirmed", "--reviewer", "github:r")
            self.assertEqual(rc, 0, err)
        self.record("disputed", "--notes", "前提が違う", "--action", "fix")
        out = self.audit(sh(self.source, "git", "rev-parse", "HEAD"))
        self.assertIn(f"入力の単位 {UNIT} が否認された", out)
        self.assertEqual(self.states()["units"], {UNIT: "disputed", "UNIT-mid": "stale", "UNIT-top": "stale"})


DIFF = """diff --git a/src/net.c b/src/net.c
--- a/src/net.c
+++ b/src/net.c
@@ -4 +4 @@ int connect_peer(int fd) {
-    return fd > 0;
+    return fd >= 0;
diff --git a/src/new.c b/src/new.c
new file mode 100644
--- /dev/null
+++ b/src/new.c
@@ -0,0 +1 @@
+int fresh(void) { return 0; }
"""


class DefinitionHashTest(unittest.TestCase):
    """引用範囲が参照するマクロと型の定義を根拠のハッシュに入れる（#125）。"""

    SRC = [
        '#include "conf.h"',
        "#define LIMIT 10",
        "#define UNUSED 1",
        "int send_all(conn_t *c) {",
        "    return c->n < LIMIT;",
        "}",
    ]
    HDR = ["typedef struct {", "    int n; /* } は数えない */", "} conn_t;", "struct other { int z; };"]

    def digest(self, src: list[str], hdr: list[str], **kw) -> str:
        files = {"src/net.c": src, "src/conf.h": hdr}
        fact = {"id": "F-net-0123456789", "source_commit": "old", "refs": [{"path": "src/net.c", "start": 4, "end": 6}]}
        return atlas_review.evidence_hash([fact], lambda _c, p: files.get(p), "new", None, **kw)[0]

    def test_used_definitions_count_and_others_do_not(self):
        base = self.digest(self.SRC, self.HDR, with_definitions=True)
        self.assertNotEqual(base, self.digest(self.SRC, self.HDR))
        changed_macro = [*self.SRC[:1], "#define LIMIT 20", *self.SRC[2:]]
        self.assertNotEqual(base, self.digest(changed_macro, self.HDR, with_definitions=True))
        changed_type = [self.HDR[0], "    long n;", *self.HDR[2:]]
        self.assertNotEqual(base, self.digest(self.SRC, changed_type, with_definitions=True))
        unrelated = [*self.SRC[:2], "#define UNUSED 2", *self.SRC[3:]]
        self.assertEqual(base, self.digest(unrelated, self.HDR, with_definitions=True))
        other = [*self.HDR[:3], "struct other { long z; };"]
        self.assertEqual(base, self.digest(self.SRC, other, with_definitions=True))
        comment = [*self.SRC[:1], "#define LIMIT 10 /* 上限 */", *self.SRC[2:]]
        self.assertEqual(base, self.digest(comment, self.HDR, with_definitions=True))

    def test_definitions_and_includes(self):
        lines = ["#define WIDE(x) \\", "  ((x) * 2)", "struct peer {", "  int fd;", "};", "enum mode { A, B };"]
        self.assertEqual(
            dict(atlas_review.definitions(lines, "a.c")), {"WIDE": [(0, 1)], "peer": [(2, 4)], "mode": [(5, 5)]}
        )
        self.assertEqual(
            atlas_review.include_paths("src/a/x.c", ['#include "../inc/y.h"', "#include <z.h>", '#include "w.h"']),
            ["src/inc/y.h", "src/a/w.h"],
        )
        for path, text, names in (
            ("a.h", "struct a\n{\n  int x;\n};\nstruct fwd;\nstruct a make(void) {\n}\nstruct a v = { 1 };", ["a"]),
            (
                "a.h",
                "typedef int my_int;\ntypedef int (*cb_t)(void *p);\ntypedef struct s_ { int y; } s_t, *s_p;",
                None,
            ),
            ("a.hpp", "enum class E : int { A };\nusing V = std::vector<int>;\nusing namespace std;", ["E", "V"]),
            ("a.hpp", "template <class T> class API Box final : public ns::Base<T> {\n};\nclass Fwd;", ["Box"]),
            ("a.hpp", "struct __attribute__((packed)) P { int a; };\nstruct alignas(8) Q { int a; };", ["P", "Q"]),
            (
                "a.ts",
                "export interface I<T> extends J {\n  a: T;\n}\ntype U =\n  | A\n  | B\nconst type = 1;",
                ["I", "U"],
            ),
        ):
            with self.subTest(text=text):
                got = atlas_review.definitions(text.split("\n"), path)
                self.assertEqual(sorted(got), sorted(names or ["my_int", "cb_t", "s_", "s_t", "s_p"]))
        for path, text, names in (
            (
                "a.h",
                "typedef void (WINAPI *CB)(int);\ntypedef int (*arr[3])(void);\ntypedef int F(int *p);",
                "CB arr F",
            ),
            ("a.ts", 'type A = Pick<\n  Foo,\n  "a"\n>;\ninterface P<T = any> {\n}\nclass C<T = {}> {\n}', "A P C"),
            (
                "a.hpp",
                "template <typename T,\n  typename U>\nstruct S {\n};\ntemplate <class T,\n class U> struct V {\n};",
                "S V",
            ),
            ("a.cs", "class B<T> where T : C {\n}", "B"),
        ):
            with self.subTest(text=text):
                self.assertEqual(sorted(atlas_review.definitions(text.split("\n"), path)), sorted(names.split()))
        alias = atlas_review.definitions(["type A = Pick<", "  Foo,", '  "a"', ">", "let x"], "a.ts")
        self.assertEqual(dict(alias), {"A": [(0, 3)]})
        got = atlas_review.definitions(["type U =", "  | A", "  | B", "const x = 1;"], "a.ts")
        self.assertEqual(dict(got), {"U": [(0, 2)]})
        self.assertEqual(atlas_review.definition_digest("build.py", ["LIMIT = 1"], 1, 1, lambda *_: None, "c"), "")

    def test_headers_on_the_include_path_and_behind_other_headers(self):
        """-I で取り込むヘッダと、その先のヘッダの定義も数える（#177）。"""
        files = {
            "src/net.c": ['#include "lib/api.h"', "int f(void) {", "  return LIMIT + sizeof(node_t);", "}"],
            "include/lib/api.h": ['#include "types.h"', '#define URL "https://a"'],
            "include/lib/types.h": ["#define LIMIT 1", "typedef struct node", "{", "  int a;", "} node_t;"],
        }

        def digest(**change: list[str]) -> str:
            now = {**files, **{k.replace("__", "/") + ".h": v for k, v in change.items()}}
            return atlas_review.definition_digest(
                "src/net.c", now["src/net.c"], 2, 4, lambda _c, p: now.get(p), "c", lambda _c: list(now)
            )

        base, types = digest(), files["include/lib/types.h"]
        self.assertTrue(base)
        self.assertNotEqual(base, digest(include__lib__types=["#define LIMIT 2", *types[1:]]))
        self.assertNotEqual(base, digest(include__lib__types=[*types[:3], "  long a;", types[4]]))
        self.assertEqual(base, digest(include__lib__api=[files["include/lib/api.h"][0], '#define URL "https://b"']))

    def test_urls_in_macros_are_not_comments(self):
        src = ['#define URL "https://a.example"', "const char *f(void) { return URL; }"]
        other = [src[0].replace("a.example", "b.example"), src[1]]
        a, b = (atlas_review.definition_digest("a.c", s, 2, 2, lambda *_: None, "c") for s in (src, other))
        self.assertNotEqual(a, b)


class MapTest(ReviewCase):
    def test_quoted_and_spaced_paths(self):
        """git の C 形式の引用符・空白のあるパス・バイナリ・名前の変更と行の変更の重なり（#166）。"""
        text = (
            'diff --git "a/\\346\\227\\245.c" "b/\\346\\227\\245 \\"x\\".c"\n'
            'similarity index 90%\nrename from "\\346\\227\\245.c"\nrename to "\\346\\227\\245 \\"x\\".c"\n'
            '--- "a/\\346\\227\\245.c"\n+++ "b/\\346\\227\\245 \\"x\\".c"\n@@ -2 +2 @@\n-a\x0cb\n+c\n'
            "diff --git a/my dir/f.c b/my dir/f.c\n--- a/my dir/f.c\t\n+++ b/my dir/f.c\t\n@@ -5 +5 @@\n-a\n+c\n"
            "Binary files a/x and y.bin and b/x and y.bin differ\nBinary files /dev/null and b/n w.bin differ\n"
        )
        changed, added, renames = atlas_review.parse_diff_full(text)
        whole = {atlas_review.WHOLE_FILE}
        self.assertEqual(changed, {"日.c": {2}, "my dir/f.c": {5}, "x and y.bin": whole})
        self.assertEqual(added, ["n w.bin", "x and y.bin"])
        self.assertEqual(renames, [("日.c", '日 "x".c')])

    def test_rename_with_edits_reports_both(self):
        facts, items = atlas_run.read_ledger(self.repo), atlas_run.read_items(self.repo)
        renames = [("src/net.c", "src/conn.c")]
        result = atlas_review.map_changes({"src/net.c": {4}}, [], facts, items, {}, None, renames)
        self.assertEqual(result["units"][0]["via"], ["直接", "移動"])
        got = atlas_review.update_worklist({"src/net.c": {4}}, [], renames, facts, [])
        self.assertEqual(len(got["units"][0]["reasons"]), 2)

    def test_non_ascii_paths_from_git(self):
        old = sh(self.source, "git", "rev-parse", "HEAD")
        (self.source / "src" / "日本 語.c").write_text("int a;\n", encoding="utf-8")
        sh(self.source, "git", "config", "diff.noprefix", "true")
        sh(self.source, "git", "add", "-A")
        sh(self.source, "git", "commit", "-q", "-m", "ja")
        rc, out, err = self.rv("map", "--base", old, "--head", "HEAD", "--json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["not_in_bundle"], ["src/日本 語.c"])

    def test_diff_lines_map_to_units(self):
        diff = self.tmp / "change.diff"
        diff.write_text(DIFF, encoding="utf-8")
        rc, out, err = self.rv("map", "--diff", str(diff), "--json")
        self.assertEqual(rc, 0, err)
        result = json.loads(out)
        [entry] = result["units"]
        self.assertEqual((entry["unit"], entry["via"], entry["where"]), (UNIT, ["直接"], ["src/net.c:3-5"]))
        self.assertEqual(entry["presence"], ["cfg-a || cfg-b"])
        self.assertEqual(result["not_in_bundle"], ["src/new.c"])
        rc, text, _ = self.rv("map", "--diff", str(diff))
        self.assertIn(f"- [ ] {UNIT}（未確認・直接）〔cfg-a || cfg-b〕: src/net.c:3-5", text)

    def test_binary_diff_is_reviewed_as_a_whole_file(self):
        # --text を付けない差分の UTF-16 などは行の差分が無い（#93）
        diff = "diff --git a/res/app.rc b/res/app.rc\nBinary files a/res/app.rc and b/res/app.rc differ\n"
        self.assertEqual(atlas_review.parse_diff(diff), ({"res/app.rc": {atlas_review.WHOLE_FILE}}, ["res/app.rc"]))
        gone = "Binary files a/res/old.rc and /dev/null differ\n"
        self.assertEqual(atlas_review.parse_diff(gone), ({"res/old.rc": {atlas_review.WHOLE_FILE}}, []))

    def test_untouched_range_and_referrers(self):
        changed, added = atlas_review.parse_diff("--- a/src/net.c\n+++ b/src/net.c\n@@ -8 +8 @@\n-x\n+y\n")
        facts, items = atlas_run.read_ledger(self.repo), atlas_run.read_items(self.repo)
        self.assertEqual(atlas_review.map_changes(changed, added, facts, items, {})["units"], [])
        changed, _ = atlas_review.parse_diff("--- a/include/net.h\n+++ b/include/net.h\n@@ -1 +1 @@\n-a\n+b\n")
        result = atlas_review.map_changes(changed, [], facts, items, {}, {"include/net.h": {"src/net.c"}})
        self.assertEqual(result["units"][0]["via"], ["被参照"])
        self.assertEqual(
            result, atlas_review.map_changes(changed, [], facts, items, {}, {"include/net.h": {"src/net.c"}})
        )

    def test_context_lines_do_not_count(self):
        # 既定の -U3 の差分: 根拠（3-5 行目）は文脈に出るだけで、変わったのは 8 行目
        text = (
            "diff --git a/src/net.c b/src/net.c\n--- a/src/net.c\n+++ b/src/net.c\n"
            "@@ -5,6 +5,6 @@\n c5\n c6\n c7\n-x\n+y\n c9\n c10\n c11\n"
        )
        changed, _ = atlas_review.parse_diff(text)
        self.assertEqual(changed, {"src/net.c": {8}})
        facts, items = atlas_run.read_ledger(self.repo), atlas_run.read_items(self.repo)
        self.assertEqual(atlas_review.map_changes(changed, [], facts, items, {})["units"], [])
        # 足しただけの行は前後の行に、消した "-- " の行は見出しと取り違えない
        text = "--- a/q.sql\n+++ b/q.sql\n@@ -2,2 +2,3 @@\n a\n+new\n b\n@@ -9 +10,0 @@\n--- old comment\n"
        changed, added = atlas_review.parse_diff(text)
        self.assertEqual((changed, added), ({"q.sql": {2, 3, 9}}, []))

    def test_renamed_file_is_reported_as_moved(self):
        text = (
            "diff --git a/src/net.c b/src/conn.c\nsimilarity index 100%\nrename from src/net.c\nrename to src/conn.c\n"
        )
        changed, added, renames = atlas_review.parse_diff_full(text)
        self.assertEqual((changed, added, renames), ({}, [], [("src/net.c", "src/conn.c")]))
        facts, items = atlas_run.read_ledger(self.repo), atlas_run.read_items(self.repo)
        result = atlas_review.map_changes(changed, ["src/conn.c"], facts, items, {}, None, renames)
        [entry] = result["units"]
        self.assertEqual((entry["via"], entry["where"]), (["移動"], ["src/net.c:3-5 → src/conn.c"]))
        self.assertEqual(result["not_in_bundle"], [])


if __name__ == "__main__":
    unittest.main()


class WorklistTest(unittest.TestCase):
    """差分更新の作業リスト（#112）: 変わった行・名前の変更・被参照・下位の単位の作り直しから、決定的に出す。"""

    SPECS = [
        {"unit": "mod/a", "sources": [{"path": "a.c", "start": 1, "end": 10}]},
        {"unit": "mod/b", "sources": [{"path": "b.c", "start": 1, "end": 10}]},
        {"unit": "sys", "sources": [], "depends_on": ["mod/a"]},
        {"unit": "top", "sources": [], "depends_on": ["sys"]},
    ]
    FACTS = [{"id": "F1", "unit": "mod/b", "refs": [{"path": "b.c", "start": 3, "end": 4}]}]

    def test_one_file_changed_lists_only_its_units_and_their_parents(self):
        got = atlas_review.update_worklist({"a.c": {5}}, [], [], self.FACTS, self.SPECS)
        self.assertEqual([u["unit"] for u in got["units"]], ["mod/a", "sys", "top"])
        self.assertEqual(got["units"][2]["reasons"], ["下位の単位を作り直す: sys"])
        self.assertEqual(
            got, atlas_review.update_worklist({"a.c": {5}}, [], [], self.FACTS, list(reversed(self.SPECS)))
        )

    def test_outside_lines_moves_referrers_and_new_files(self):
        self.assertEqual(atlas_review.update_worklist({"a.c": {11}}, [], [], self.FACTS, self.SPECS)["units"], [])
        moved = atlas_review.update_worklist({}, ["b2.c"], [("b.c", "b2.c")], self.FACTS, self.SPECS)
        self.assertEqual([u["unit"] for u in moved["units"]], ["mod/b"])
        self.assertEqual(moved["not_in_bundle"], [])
        near = atlas_review.update_worklist({"x.c": {1}}, ["y.c"], [], self.FACTS, self.SPECS, {"x.c": {"b.c"}})
        self.assertEqual([u["unit"] for u in near["units"]], ["mod/b"])
        self.assertEqual(near["not_in_bundle"], ["y.c"])
