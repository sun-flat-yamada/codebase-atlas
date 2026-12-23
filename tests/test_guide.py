"""調査の実施手順（docs/investigation/guide.md）が、いまの道具とずれていないか。

手順書のコマンドはそのまま打たれるので、無くなったサブコマンド・引数と、切れたリンクを止める。
"""

from __future__ import annotations

import contextlib
import io
import re
import shlex
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import atlas_run  # noqa: E402

GUIDE = ROOT / "docs" / "investigation" / "guide.md"
FENCE = re.compile(r"```(\w*)\n(.*?)```", re.S)
PLACEHOLDER = re.compile(r"<[^<>\n]+>")


def commands(text: str) -> list[list[str]]:
    """手順書の `atlas …` の引数（bash の囲みと、文の中のコード）。"""
    blocks = [body.replace("\\\n", " ") for lang, body in FENCE.findall(text) if lang == "bash"]
    lines = [line for body in blocks for line in body.splitlines()]
    lines += re.findall(r"`(atlas [^`\n]+)`", FENCE.sub("", text))
    found = []
    for line in lines:
        line = PLACEHOLDER.sub("X", line).replace('"${SCOPE[@]}"', "").replace("A|B|C", "A").replace("…", "X")
        for part in re.split(r"&&|;", line.split(" #")[0]):
            if part.strip().startswith("atlas ") and "{" not in part:
                found.append(shlex.split(part)[1:])
    return found


def anchor(heading: str) -> str:
    """GitHub の見出しの ID（記号を除き、空白をハイフンに）。"""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


class GuideTest(unittest.TestCase):
    def setUp(self) -> None:
        self.text = GUIDE.read_text(encoding="utf-8")

    def test_commands_exist(self):
        parser, seen = atlas_run.build_parser(), commands(self.text)
        self.assertGreater(len(seen), 40)
        for argv in seen:
            err = io.StringIO()
            with self.subTest(argv=argv), contextlib.redirect_stderr(err):
                try:
                    parser.parse_args(argv)
                except SystemExit:
                    self.fail(f"手順書のコマンドが通りません: atlas {shlex.join(argv)}\n{err.getvalue()}")

    def test_a_wrong_command_is_noticed(self):
        self.assertEqual(commands("```bash\natlas plan gone && atlas finish\n```"), [["plan", "gone"], ["finish"]])

    def test_links_resolve(self):
        for target in re.findall(r"\]\(([^)\s]+)\)", self.text):
            if target.startswith("http"):
                continue
            path, _, frag = target.partition("#")
            file = (GUIDE.parent / path).resolve() if path else GUIDE
            with self.subTest(target=target):
                self.assertTrue(file.exists())
                if frag:
                    body = FENCE.sub("", file.read_text(encoding="utf-8"))
                    heads = {anchor(h) for h in re.findall(r"(?m)^#+ (.+)$", body)}
                    self.assertIn(frag, heads)


if __name__ == "__main__":
    unittest.main()
