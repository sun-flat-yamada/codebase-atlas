"""解析用コンテナ（.devcontainer/）の整合を確かめる単体テスト（標準ライブラリの unittest だけで動く）。

イメージのビルドそのものは CI の「Analysis container」ジョブが行う。ここでは、ビルドしなくても
分かる食い違い（graphify の版のずれ・ユーザー名のずれ・検査スクリプトの置き忘れ）を捕まえる。
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import atlas_graph  # noqa: E402

DEVCONTAINER = ROOT / ".devcontainer"
DOCKERFILE = DEVCONTAINER / "Dockerfile"
CONFIG = DEVCONTAINER / "devcontainer.json"
COMPOSE = DEVCONTAINER / "compose.yaml"
VERIFY = DEVCONTAINER / "verify-tools.sh"


def _arg(name: str) -> str:
    """Dockerfile の `ARG NAME=value` の既定値を返す。"""
    m = re.search(rf"^ARG {re.escape(name)}=(\S+)\s*$", DOCKERFILE.read_text(encoding="utf-8"), re.MULTILINE)
    if not m:
        raise AssertionError(f"Dockerfile に ARG {name}= が無い")
    return m.group(1)


def _load_jsonc(path: Path) -> dict:
    """行頭が // のコメント行だけを除いて JSON として読む（文字列中の // は残す）。"""
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("//")]
    return json.loads("\n".join(lines))


class DevcontainerTest(unittest.TestCase):
    def test_graphify_ref_matches_tested_ref(self) -> None:
        # GP-108 ルール5: 検証済みの graphify に固定する。正本は atlas_graph.GRAPHIFY_TESTED_REF。
        self.assertEqual(_arg("GRAPHIFY_REF"), atlas_graph.GRAPHIFY_TESTED_REF)

    def test_versions_are_pinned(self) -> None:
        for name in (
            "LLVM_VERSION",
            "NODE_VERSION",
            "TYPESCRIPT_VERSION",
            "TS_LANGUAGE_SERVER_VERSION",
            "UV_VERSION",
            "GITLEAKS_VERSION",
        ):
            with self.subTest(name=name):
                value = _arg(name)
                self.assertRegex(value, r"^\d+(\.\d+)*$", f"{name} は版番号で固定する（latest などにしない）")

    def test_remote_user_matches_image_user(self) -> None:
        config = _load_jsonc(CONFIG)
        self.assertEqual(config["remoteUser"], _arg("USERNAME"))

    def _volumes(self) -> list[str]:
        # compose.yaml の volumes の行（"- 元:先[:ro]"）を取り出す。YAML ライブラリを使わずに読める形に保つ。
        lines = COMPOSE.read_text(encoding="utf-8").splitlines()
        return [ln.strip()[2:] for ln in lines if ln.strip().startswith("- ")]

    def test_compose_is_used(self) -> None:
        config = _load_jsonc(CONFIG)
        self.assertEqual(config["dockerComposeFile"], "compose.yaml")
        self.assertIn(f"  {config['service']}:", COMPOSE.read_text(encoding="utf-8"))

    def test_target_is_mounted_read_only(self) -> None:
        # SB-5: 解析対象を変更しない。既定は読み取り専用。調査ワークフローだけが ATLAS_TARGET_MODE=rw で開く（#65）。
        target = [v for v in self._volumes() if ":/workspaces/work/target" in v]
        self.assertEqual(len(target), 1)
        self.assertTrue(target[0].endswith(":${ATLAS_TARGET_MODE:-ro}"))

    def test_target_is_inside_work_folder(self) -> None:
        # init.sh は解析対象の隣に <名前>-spec を作る。隣が書き込み可の作業フォルダでないと、
        # 仕様リポジトリがコンテナの中にでき、作り直したときに消える。
        work = [v for v in self._volumes() if v.endswith(":/workspaces/work")]
        self.assertEqual(len(work), 1)

    def test_default_folders_are_used_when_unset(self) -> None:
        volumes = "\n".join(self._volumes())
        self.assertIn("${ATLAS_WORK:-../.atlas-work}", volumes)
        self.assertIn("${ATLAS_TARGET:-../.atlas-target}", volumes)

    def test_default_mount_folders_exist(self) -> None:
        for name in (".atlas-target", ".atlas-work"):
            with self.subTest(name=name):
                self.assertTrue((ROOT / name / "README.md").is_file(), f"{name}/README.md が無いとマウントが失敗する")

    def test_verify_script_is_copied_and_run(self) -> None:
        self.assertTrue(VERIFY.is_file())
        self.assertIn("COPY verify-tools.sh /usr/local/bin/atlas-verify-tools", DOCKERFILE.read_text(encoding="utf-8"))
        self.assertEqual(_load_jsonc(CONFIG)["postCreateCommand"], "atlas-verify-tools")


if __name__ == "__main__":
    unittest.main()
