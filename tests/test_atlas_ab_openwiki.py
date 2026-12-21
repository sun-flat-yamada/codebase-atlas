"""OpenWiki を A/B の方式として走らせる包み（tools/atlas_ab_openwiki.py。#142・D27）の単体テスト。

本物の OpenWiki の代わりに、決まった答えを返す偽物のコマンドで、答えの文から題材に実在するファイルと記号を
取り出すこと、atlas_ab.py run の方式としてそのまま使えること、失敗を終了コード 1 で返すことを確かめる。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import atlas_ab_openwiki  # noqa: E402

ANSWER = """接続は `net_connect()` が張ります（src/net.c:12-30）。再試行は ./src/retry.c と `RETRY_MAX` で決まります。
設定は config/app.yaml にもありますが、docs/missing.md は存在しません。`src/net.c` を見てください。
"""


class ParseTest(unittest.TestCase):
    def test_files_and_symbols(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            for rel in ("src/net.c", "src/retry.c", "config/app.yaml"):
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                (repo / rel).write_text("x\n", encoding="utf-8")
            got = atlas_ab_openwiki.parse_answer(ANSWER, repo)
        self.assertEqual(got["files"], ["src/net.c", "src/retry.c", "config/app.yaml"])  # 実在しないものは出さない
        self.assertEqual(got["symbols"], ["net_connect", "RETRY_MAX"])
        self.assertEqual(got["usage"], {})


class ArmTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "subject"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "src" / "net.c").write_text("x\n", encoding="utf-8")
        self.fake = self.root / "fake_openwiki.py"
        self.fake.write_text(
            "import sys\nassert sys.argv[1] == '-p'\nprint('見る所: src/net.c と `net_connect` 問い=' + sys.argv[2])\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def arm(self, cmd: str, payload: dict) -> subprocess.CompletedProcess:
        env = {**os.environ, "OPENWIKI_REPO": str(self.repo), "OPENWIKI_CMD": cmd}
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "atlas_ab_openwiki.py")],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
        )

    def test_answers_through_atlas_ab(self):
        problems = self.root / "problems.json"
        problems.write_text(
            json.dumps(
                {
                    "subject": {"name": "s", "commit": "c"},
                    "k": 5,
                    "questions": [{"id": "Q1", "prompt": "接続は?", "answer": {"files": ["src/net.c"]}}],
                }
            ),
            encoding="utf-8",
        )
        arms = self.root / "arms.json"
        cmd = [sys.executable, str(ROOT / "tools" / "atlas_ab_openwiki.py")]
        env = {"OPENWIKI_REPO": str(self.repo), "OPENWIKI_CMD": f"{sys.executable} {self.fake}"}
        same = {"cmd": cmd, "env": env}  # A と A（物差しの揺れを見る形）で走らせる
        arms.write_text(json.dumps({"arms": {"openwiki": same, "openwiki2": same}}), encoding="utf-8")
        out = self.root / "results.jsonl"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "atlas_ab.py"), "run", "--problems", str(problems)]
            + ["--arms", str(arms), "--out", str(out)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        recs = [json.loads(x) for x in out.read_text("utf-8").splitlines()]
        self.assertEqual(sorted(r["arm"] for r in recs), ["openwiki", "openwiki2"])
        self.assertTrue(all(r["scores"]["files_recall_at_k"] == 1.0 for r in recs), recs)

    def test_failure_is_exit_1(self):
        proc = self.arm(f"{sys.executable} -c 'import sys; sys.exit(3)'", {"prompt": "x"})
        self.assertEqual(proc.returncode, 1)
        proc = self.arm(str(self.root / "no-such-openwiki"), {"prompt": "x"})
        self.assertEqual(proc.returncode, 1)


if __name__ == "__main__":
    unittest.main()
