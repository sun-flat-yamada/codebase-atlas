"""bench/s0-rocksdb/run_units.sh の終わり方の検査。手順書（docs/investigation/guide.md）が終了コードの意味をここに頼る。

atlas_run.py の代わりに、決めた終了コードを返すだけのスクリプトを置くので、AI は呼ばない。
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bench" / "s0-rocksdb" / "run_units.sh"
STUB = """import os, sys
cmd = sys.argv[1]
if cmd == "units":
    print("0\\ta\\ta.json\\n1\\tb\\tb.json")
    sys.exit(0)
with open(os.environ["CALLS"], "a") as f:
    f.write(cmd + "\\n")
print(os.environ.get(cmd.upper() + "_ERR", ""), file=sys.stderr)
sys.exit(int(os.environ.get(cmd.upper() + "_RC", "0")))
"""


@unittest.skipUnless(shutil.which("bash") and os.name == "posix", "bash が要る")
class RunUnitsTest(unittest.TestCase):
    def run_script(self, **env: str) -> tuple[int, list[str], str]:
        with tempfile.TemporaryDirectory() as d:
            tools = Path(d) / "codebase-atlas" / "tool" / "tools"
            tools.mkdir(parents=True)
            (tools / "atlas_run.py").write_text(STUB, encoding="utf-8")
            subprocess.run(["git", "init", "-q", d], check=True)
            out, calls = Path(d) / "out", Path(d) / "calls"
            out.mkdir()
            calls.touch()
            base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            p = subprocess.run(
                ["bash", str(SCRIPT)],
                env={**base, "TARGET": d, "OUT": str(out), "CALLS": str(calls), **env},
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            log = (out / "run-units.log").read_text(encoding="utf-8")
            return p.returncode, calls.read_text(encoding="utf-8").split(), log

    def test_all_done(self) -> None:
        rc, calls, log = self.run_script()
        self.assertEqual((rc, calls), (0, ["ask", "verify"] * 2))
        self.assertIn("DONE", log)

    def test_refused_stops_at_once(self) -> None:
        rc, calls, log = self.run_script(ASK_RC="3")
        self.assertEqual((rc, calls), (3, ["ask"]))
        self.assertNotIn("DONE", log)

    def test_environment_error_is_not_retried_nor_called_done(self) -> None:
        rc, calls, log = self.run_script(ASK_RC="2")
        self.assertEqual((rc, calls), (1, ["ask", "ask"]))
        self.assertIn("FAILED a b", log)
        self.assertNotIn("DONE", log)

    def test_held_unit_is_not_a_failure(self) -> None:
        rc, calls, _ = self.run_script(ASK_RC="4", ASK_ERR="HELD a")
        self.assertEqual((rc, calls), (0, ["ask", "ask"]))

    def test_invalid_output_is_retried(self) -> None:
        rc, calls, _ = self.run_script(ASK_RC="4")
        self.assertEqual((rc, len(calls)), (1, 12))

    def test_paused(self) -> None:
        rc, calls, _ = self.run_script(VERIFY_RC="75")
        self.assertEqual((rc, calls), (75, ["ask", "verify"]))


if __name__ == "__main__":
    unittest.main()
