"""解析用コンテナ（.devcontainer/）の整合を確かめる単体テスト（標準ライブラリの unittest だけで動く）。

イメージのビルドそのものは CI の「Analysis container」ジョブが行う。ここでは、ビルドしなくても
分かる食い違い（graphify の版のずれ・ユーザー名のずれ・検査スクリプトの置き忘れ）を捕まえる。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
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
EGRESS = DEVCONTAINER / "egress"
CHECK_EGRESS = DEVCONTAINER / "check-egress.sh"
PUBLISH = ROOT / ".github" / "workflows" / "publish-image.yml"
IMAGE = "ghcr.io/sun-flat-yamada/codebase-atlas-analysis"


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
            "CLANGD_INDEXER_VERSION",
        ):
            with self.subTest(name=name):
                value = _arg(name)
                self.assertRegex(value, r"^\d+(\.\d+)*$", f"{name} は版番号で固定する（latest などにしない）")

    def test_clangd_indexer_matches_llvm_and_is_checked(self) -> None:
        # #36: 索引の形式は clangd の版に依る。clangd と同じ主版の clangd-indexer を、チェックサムで固定する。
        self.assertEqual(_arg("CLANGD_INDEXER_VERSION").split(".")[0], _arg("LLVM_VERSION"))
        self.assertRegex(_arg("CLANGD_INDEXER_SHA256"), r"^[0-9a-f]{64}$")
        text = DOCKERFILE.read_text(encoding="utf-8")
        self.assertIn("sha256sum -c -", text.split("CLANGD_INDEXER_SHA256}", 1)[1].split("\n\n", 1)[0])
        self.assertNotIn("/usr/local/bin/clangd-index-server", text)  # 常駐サーバーは入れない
        verify = VERIFY.read_text(encoding="utf-8")
        self.assertIn("clangd-indexer", verify)
        self.assertIn("--index-file=", verify)

    def test_remote_user_matches_image_user(self) -> None:
        config = _load_jsonc(CONFIG)
        self.assertEqual(config["remoteUser"], _arg("USERNAME"))

    def _volumes(self) -> list[str]:
        # compose.yaml の解析用コンテナ（atlas）の volumes の行（"- 元:先[:ro]"）を取り出す。
        # YAML ライブラリを使わずに読める形に保つ。ビルド用の atlas-build の行は含めない。
        lines = COMPOSE.read_text(encoding="utf-8").split("  atlas-build:", 1)[0].splitlines()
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

    def test_repository_is_read_only_by_default(self) -> None:
        # #39: 解析のあいだはフレームワークのリポジトリも書き換えられないようにする。
        repo = [v for v in self._volumes() if v.startswith("..:/workspaces/codebase-atlas")]
        self.assertEqual(repo, ["..:/workspaces/codebase-atlas:${ATLAS_REPO_MODE:-ro}"])

    def test_user_cannot_become_root(self) -> None:
        # #39: 作業ユーザーに sudo の権限を与えない。土台の sudo は外す。
        text = DOCKERFILE.read_text(encoding="utf-8")
        self.assertNotIn("NOPASSWD", text)
        self.assertIn("rm -f /etc/sudoers.d/*", text)
        self.assertIn("SUDO_FORCE_REMOVE=yes apt-get purge -y sudo", text)
        self.assertIn("sudo -n true", VERIFY.read_text(encoding="utf-8"))

    def test_nonessential_traffic_is_disabled(self) -> None:
        # #39: Claude Code の必須でない外向き通信を止める。
        text = DOCKERFILE.read_text(encoding="utf-8")
        for name in (
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
            "DISABLE_TELEMETRY",
            "DISABLE_ERROR_REPORTING",
            "DISABLE_FEEDBACK_COMMAND",
        ):
            with self.subTest(name=name):
                self.assertRegex(text, rf"\b{name}=1\b")

    def test_build_service_has_no_network(self) -> None:
        # #39: 解析対象のビルドスクリプトは、ネットワークの無いコンテナで走らせる。
        text = COMPOSE.read_text(encoding="utf-8")
        block = text.split("  atlas-build:", 1)
        self.assertEqual(len(block), 2, "compose.yaml に atlas-build が無い")
        build = block[1].split("  egress:", 1)[0]
        self.assertIn("network_mode: none", build)
        self.assertIn('profiles: ["build"]', build)
        self.assertIn("/workspaces/work/target:ro", build)
        self.assertNotIn("/workspaces/codebase-atlas", build)
        self.assertNotIn("environment:", build)

    def _service(self, name: str) -> str:
        # compose.yaml の services の 1 つ分（行頭が 2 文字下げの「name:」から次のサービスか networks: まで）。
        text = COMPOSE.read_text(encoding="utf-8").split("\nnetworks:", 1)[0]
        parts = re.split(r"^  (?=[a-z][a-z0-9-]*:\s*$)", text, flags=re.MULTILINE)
        for part in parts:
            if part.startswith(f"{name}:"):
                return part
        raise AssertionError(f"compose.yaml に {name} が無い")

    def test_atlas_goes_out_only_through_egress(self) -> None:
        # #39: 解析用コンテナは外へ直接出られないネットワークにだけつながり、外へは中継を通る。
        atlas = self._service("atlas")
        self.assertIn("networks: [atlas-internal]", atlas)
        self.assertIn("HTTPS_PROXY: http://egress:3128", atlas)
        self.assertIn("depends_on: [egress]", atlas)
        networks = COMPOSE.read_text(encoding="utf-8").split("\nnetworks:", 1)[1]
        self.assertRegex(networks, r"atlas-internal:\s*\n\s*internal: true")
        egress = self._service("egress")
        self.assertIn("networks: [atlas-internal, atlas-outside]", egress)
        self.assertIn("./egress/allowed-hosts.txt:/etc/squid/allowed-hosts.txt:ro", egress)

    def test_egress_allows_only_listed_https(self) -> None:
        # #39: 中継は一覧にある宛先への HTTPS（443 への CONNECT）だけを通し、ほかは断る。
        conf = [
            ln.strip()
            for ln in (EGRESS / "squid.conf").read_text(encoding="utf-8").splitlines()
            if ln.strip().startswith("http_access")
        ]
        self.assertEqual(
            conf,
            [
                "http_access deny !CONNECT",
                "http_access deny CONNECT !SSL_ports",
                "http_access allow CONNECT allowed_hosts",
                "http_access deny all",
            ],
        )
        hosts = [
            ln.strip()
            for ln in (EGRESS / "allowed-hosts.txt").read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        self.assertIn("api.anthropic.com", hosts)
        for host in hosts:
            with self.subTest(host=host):
                # 「.」だけや「.com」のような広すぎる指定を入れない。
                self.assertRegex(host, r"^\.?[a-z0-9-]+(\.[a-z0-9-]+)+$")

    def test_egress_does_not_match_addresses_by_reverse_lookup(self) -> None:
        # #216: -n が無いと、squid は IP アドレスで指定された宛先を、持ち主が自由に決められる逆引きの名前で照合する。
        conf = (EGRESS / "squid.conf").read_text(encoding="utf-8")
        acls = [ln.split() for ln in conf.splitlines() if ln.startswith("acl ") and " dstdomain " in ln]
        self.assertEqual([a[:4] for a in acls], [["acl", "allowed_hosts", "dstdomain", "-n"]])
        self.assertIn("%{http_connect}", CHECK_EGRESS.read_text(encoding="utf-8"))

    def test_egress_check_reads_the_answer_to_an_address(self) -> None:
        # #216: 偽の curl で、IP アドレスへの CONNECT が 200（通した）・403（断った）・応答なしのときの結果を見る。
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "curl"
            fake.write_text(
                "#!/bin/sh\n"
                'case "$*" in\n'
                "  *http_connect*) printf '%s' \"$FAKE_CONNECT\"; exit 56 ;;\n"
                "  *http_code*) printf 200 ;;\n"
                "  *) exit 56 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            for connect, strict, code in (("403", "1", 0), ("200", "0", 1), ("000", "0", 0), ("000", "1", 1)):
                env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "HTTPS_PROXY": "http://egress:3128"}
                env |= {"FAKE_CONNECT": connect, "ATLAS_EGRESS_STRICT": strict}
                with self.subTest(connect=connect, strict=strict):
                    proc = subprocess.run(["bash", str(CHECK_EGRESS)], env=env, capture_output=True)
                    self.assertEqual(proc.returncode, code, proc.stderr.decode("utf-8"))

    def test_egress_check_is_copied_and_run(self) -> None:
        self.assertTrue(CHECK_EGRESS.is_file())
        self.assertIn("COPY check-egress.sh /usr/local/bin/atlas-check-egress", DOCKERFILE.read_text(encoding="utf-8"))
        self.assertIn("atlas-check-egress", VERIFY.read_text(encoding="utf-8"))

    def test_image_is_published_only_from_public_main_after_checks(self) -> None:
        # 無料で済む間だけ公開する（#12 D20）: 公開リポジトリの main からだけ、道具の検査を通してから push する。
        text = PUBLISH.read_text(encoding="utf-8")
        self.assertIn("branches: [main]", text)
        self.assertIn("github.event.repository.private == false", text)
        self.assertIn("packages: write", text)
        self.assertNotIn("pull_request", text)
        check = text.index("atlas-verify-tools")
        self.assertLess(check, text.index("docker push"), "検査の前に push している")
        self.assertIn(f"IMAGE: {IMAGE}", text)
        self.assertIn("org.opencontainers.image.source", text)
        self.assertIn("BUILDKIT_INLINE_CACHE=1", text)

    def test_compose_reuses_published_layers(self) -> None:
        self.assertIn(f"- {IMAGE}:latest", self._service("atlas"))


if __name__ == "__main__":
    unittest.main()
