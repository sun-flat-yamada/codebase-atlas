#!/usr/bin/env python3
"""atlas_run.py — コードベース調査ワークフローの入口（調査ランナー）。

コードベース調査は、仕様生成ワークフロー（init.sh・Phase 0〜4・gates.sh）から独立したワークフローである
（docs/designs/investigation-workflow.md。#12 D16）。このツールはその入口で、解析対象の隣に
調査リポジトリ ``<source>-atlas/`` を作り、解析用ブランチでの走行を始めて、本線へ取り込むまでを受け持つ（#49）。

人を待つのは初期化の 2 段（構成の確定・計画のレビュー）だけで、それぞれの記録も解析用ブランチにコミットする（#40）。
本線（``atlas/<名前>``）に入るのは「解析用ブランチからのマージコミット」と
「許可したパス（既定は ``review/``）だけの変更」に限る。
解析の提供元（Claude Code）は、ランナーが用意した空の作業ディレクトリでだけ呼び、解析対象を作業ディレクトリにしない。

Python 標準ライブラリだけで動く。解析対象は読むだけで、変更しない。

サブコマンド:
  init          調査リポジトリを作り、初期化 1 段目（setup）の解析用ブランチを切る
  start         本線から解析用ブランチを切って走行を始める（setup・plan・explore・update・audit）
  approve-plan  初期化 2 段目: 人が調査計画（01-plan/plan.md）を承認した記録を書く
  milestone     ゲートに合格した分を、解析用ブランチから本線へマージコミットで取り込む（走行は続く）
  finish        走行を終えて本線へ取り込む
  abandon       走行を取りやめる（ブランチは残す）
  status        走行の状態を表示する
  check-mainline 本線に、許可していない直接のコミットが無いかを調べる（あれば exit 1）
  shard         並列の区画を git worktree で割り当てる（add）・統合する（merge）
  ask           Claude Code を非対話で呼ぶ（空の作業ディレクトリ・読み取りの道具だけ）。単位ごとの利用量を記録する
  resume        利用枠や中断で止まった走行を、止まった所から続ける（#51）
  units         単位の進み具合（pending: 終わっていない単位 / report: 利用量 / order: 前置きの同じ単位を続ける）
  queue         判断待ち・未検証のキュー（add・resolve・list。#50）
  id            項目の ID を決定的に作る（同じ入力から同じ ID。#43）
  check-ids     ID の重複と、参照（derived-from・units・[[ID]]）の解決を調べる（あれば exit 1。#43）

終了コード: 0 = 成功 / 1 = 検出あり（check-mainline） / 2 = 入力の不備・前提を満たさない
           3 = 解析の提供元が断った（認証・請求など。待っても直らない） / 4 = 出力が検査に合わない（その単位をやり直す）
           75 = 一時停止（利用枠など。resume で続ける）
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_unit  # noqa: E402
from atlas_graph import native_path, read_gate_config  # noqa: E402

VERSION = "0.1.0"
CONFIG_FILE = "atlas.config.env"
KINDS = ("setup", "plan", "explore", "update", "audit")
LOCK_FILE = "00-setup/configurations.lock.json"
PLAN_FILE = "01-plan/plan.md"
APPROVAL_FILE = "01-plan/plan-approval.json"
SKELETON_DIRS = ("00-setup", "01-plan", "facts", "ai-knowledge", "human-knowledge", "review", "queue", "runs")
SHARD_DIR = ".atlas-shards"
STATE_FILE = "atlas-state.json"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SHARD_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
DEFAULT_MAINLINE_PATHS = "review/ queue/"
DEFAULT_ALLOWED_TOOLS = "Read Grep Glob"
MERGE_MESSAGE_RE = re.compile(r"^atlas: (milestone|finish) run/[a-z0-9-]+/")
UNIT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
EXIT_REFUSED = 3
EXIT_INVALID = 4  # 出力がスキーマや根拠の検査に合わない。その単位をやり直す
EXIT_PAUSED = 75  # sysexits の EX_TEMPFAIL。待てば続けられる
DEFAULT_RESUME_INTERVAL_S = 1800
# 待っても直らない提供元の拒否（API の再試行イベントの error。公式文書 headless の「Handle API retries」）
FATAL_ERRORS = {
    "authentication_failed",
    "oauth_org_not_allowed",
    "account_on_hold",
    "billing_error",
    "invalid_request",
    "model_not_found",
    "cloud_credential_error",
}
QUEUE_FILES = {"decision": "queue/decisions.jsonl", "verification": "queue/verifications.jsonl"}
# 項目の ID（#43）。<種類>-<区画>-<ハッシュ 10 桁>。区画は #23 の安定した区画名（分けないときは all）。
# 種類と区画を含めるので、並列の区画どうしでぶつからず、同じ入力（種類・区画・鍵）からは同じ ID になる。
ID_KINDS = {"fact": "F", "aik": "AIK", "human": "HK", "unit": "UNIT"}
ID_RE = re.compile(r"^(F|AIK|HK|UNIT)-[a-z0-9][a-z0-9.-]*$")
UNITS_FILE = "review/units.jsonl"
REF_RE = re.compile(r"\[\[([A-Z]+-[a-z0-9][a-z0-9.-]*)\]\]")
QUEUE_PREFIX = {"decision": "DQ", "verification": "VQ"}


class InputError(Exception):
    """入力の不備・前提を満たさない（exit 2）。"""


# ---- git ---------------------------------------------------------------------


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8")
    if check and proc.returncode != 0:
        raise InputError(f"git {' '.join(args)} が失敗しました: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout.strip()


def git_ok(repo: Path, *args: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True).returncode == 0


def current_branch(repo: Path) -> str:
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD")


def require_clean(repo: Path) -> None:
    if git(repo, "status", "--porcelain"):
        raise InputError(f"作業ツリーに未コミットの変更があります: {repo}（コミットするか片付けてから）")


def source_snapshot(source: Path) -> str:
    """解析対象の断面（HEAD のコミット）。未コミットの変更があれば始めない（同じ断面から同じ結果を作るため）。"""
    if not git_ok(source, "rev-parse", "HEAD"):
        raise InputError(f"解析対象が git の作業ツリーではありません: {source}")
    if git(source, "status", "--porcelain", "--untracked-files=no"):
        raise InputError(f"解析対象に未コミットの変更があります: {source}（断面が決まらないので始めません）")
    return git(source, "rev-parse", "HEAD")


# ---- 調査リポジトリ ------------------------------------------------------------


def find_repo(start: Path) -> Path:
    top = Path(git(start, "rev-parse", "--show-toplevel"))
    if not (top / CONFIG_FILE).is_file():
        raise InputError(f"調査リポジトリではありません（{CONFIG_FILE} が無い）: {top}")
    return top


def load_config(repo: Path) -> dict[str, str]:
    cfg = read_gate_config(repo / CONFIG_FILE)
    for key in ("ATLAS_NAME", "SOURCE_PATH"):
        if not cfg.get(key):
            raise InputError(f"{CONFIG_FILE} に {key} がありません")
    return cfg


def mainline(cfg: dict[str, str]) -> str:
    return f"atlas/{cfg['ATLAS_NAME']}"


def today() -> str:
    # テストで日付を固定できるようにする（ATLAS_TODAY=YYYYMMDD）。
    fixed = os.environ.get("ATLAS_TODAY", "")
    if fixed:
        if not re.fullmatch(r"\d{8}", fixed):
            raise InputError("ATLAS_TODAY は YYYYMMDD で指定してください")
        return fixed
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d")


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def dumps_line(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


# ---- 状態ファイル（走行ごとの状態。版管理しない。git の共通ディレクトリに置き、worktree で共有する） ----


def state_path(repo: Path) -> Path:
    common = Path(git(repo, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = (repo / common).resolve()
    return common / STATE_FILE


def load_state(repo: Path) -> dict:
    p = state_path(repo)
    if not p.is_file():
        return {"runs": {}}
    return json.loads(p.read_text(encoding="utf-8"))


def save_state(repo: Path, state: dict) -> None:
    write_json(state_path(repo), state)


def open_runs(state: dict) -> list[str]:
    return sorted(b for b, r in state["runs"].items() if r["status"] in ("active", "paused"))


def active_run(repo: Path, state: dict) -> tuple[str, dict]:
    """いまの解析用ブランチと、その状態。本線や区画のブランチにいたら始めない。"""
    branch = current_branch(repo)
    run = state["runs"].get(branch)
    if run is None or run["status"] not in ("active", "paused"):
        raise InputError(f"いまのブランチ {branch} は進行中の解析用ブランチではありません（本線では作業しません）")
    return branch, run


def working_run(repo: Path, state: dict) -> str:
    """解析用ブランチか、その区画のブランチにいること（本線では解析の提供元を呼ばない）。"""
    branch = current_branch(repo)
    parts = branch.split("/")
    if len(parts) == 4 and parts[0] == "shard":
        run = f"run/{parts[1]}/{parts[2]}"
        if state["runs"].get(run, {}).get("status") in ("active", "paused"):
            return run
    return active_run(repo, state)[0]


def run_id(branch: str) -> str:
    return branch.rsplit("/", 1)[-1]


# ---- 前提（初期化の 2 段） ------------------------------------------------------


def plan_approved(repo: Path) -> bool:
    approval = repo / APPROVAL_FILE
    if not approval.is_file():
        return False
    data = json.loads(approval.read_text(encoding="utf-8"))
    return bool(data.get("approved_by")) and data.get("plan_sha256") == sha256_file(repo / PLAN_FILE)


def check_prerequisites(repo: Path, kind: str) -> None:
    """kind を始めてよいかを、本線の記録で決める（初期化 1 段目 → 2 段目 → 走行の順）。"""
    if kind == "setup":
        return
    if not (repo / LOCK_FILE).is_file():
        raise InputError(f"構成が確定していません（本線に {LOCK_FILE} が無い）。先に setup を終えてください")
    if kind == "plan":
        return
    if not plan_approved(repo):
        raise InputError(
            f"調査計画が承認されていません（{APPROVAL_FILE} が無いか、{PLAN_FILE} と合わない）。"
            "先に plan を終えてください"
        )


def check_completion(repo: Path, kind: str) -> None:
    """走行を終える前に、その種類の成果がそろっているか。"""
    if kind == "setup":
        lock = repo / LOCK_FILE
        if not lock.is_file():
            raise InputError(f"構成の確定（{LOCK_FILE}）がまだありません。人が確定してからコミットしてください")
        try:
            json.loads(lock.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise InputError(f"{LOCK_FILE} が JSON として読めません: {e}") from e
    if kind == "plan" and not plan_approved(repo):
        raise InputError(
            f"調査計画の承認（{APPROVAL_FILE}）がまだありません。人が approve-plan してからコミットしてください"
        )


def run_gate(repo: Path, cfg: dict[str, str], layer: str) -> None:
    """調査用のゲート（#37）。atlas.config.env の ATLAS_GATE_CMD があれば走らせ、失敗なら取り込まない。"""
    cmd = cfg.get("ATLAS_GATE_CMD", "")
    if not cmd:
        print(f"note: ATLAS_GATE_CMD が未設定のため、{layer} のゲートは走らせていません", file=sys.stderr)
        return
    env = dict(os.environ, ATLAS_GATE_LAYER=layer, ATLAS_REPO=str(repo))
    rc = subprocess.run(shlex.split(cmd), cwd=str(repo), env=env).returncode
    if rc != 0:
        raise InputError(f"{layer} のゲートに合格しませんでした（exit {rc}）。本線へは取り込みません")


# ---- 本線の検査 -----------------------------------------------------------------


def mainline_violations(repo: Path, cfg: dict[str, str]) -> list[str]:
    """本線の first-parent の履歴のうち、許していないコミットを返す。"""
    allowed = cfg.get("ATLAS_MAINLINE_PATHS", DEFAULT_MAINLINE_PATHS).split()
    out = git(repo, "rev-list", "--first-parent", "--parents", mainline(cfg))
    problems: list[str] = []
    for line in out.splitlines():
        sha, *parents = line.split()
        subject = git(repo, "log", "-1", "--format=%s", sha)
        if not parents:
            continue  # 最初のコミット（init が作る骨組み）
        if len(parents) >= 2:
            if not MERGE_MESSAGE_RE.match(subject):
                problems.append(f"{sha[:7]} 解析用ブランチ以外からのマージ: {subject}")
            continue
        files = git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha).splitlines()
        bad = [f for f in files if not any(f.startswith(p) for p in allowed)]
        if bad:
            problems.append(f"{sha[:7]} 本線への直接のコミット（{', '.join(bad[:5])}）: {subject}")
    return problems


def require_mainline_intact(repo: Path, cfg: dict[str, str]) -> None:
    problems = mainline_violations(repo, cfg)
    if problems:
        raise InputError(
            "本線に許していないコミットがあります（check-mainline で確かめる）:\n  " + "\n  ".join(problems)
        )


# ---- コマンド ---------------------------------------------------------------------


README = """# {name}（コードベース調査リポジトリ）

`codebase-atlas` の調査ランナー（`tools/atlas_run.py`）が作った、コードベース調査ワークフローのリポジトリです。
解析対象は `{source}` で、このリポジトリから読むだけです（変更しない）。

- 本線は `atlas/{name}`。解析は `run/{name}/<種類>-<日付>-<断面>` のブランチで行い、
  ゲートに合格した分をマージコミットで取り込みます。
- 本線に直接コミットしてよいのは `review/`（確認台帳）と `queue/`（判断の記入）だけです。
  `atlas_run.py check-mainline` が検査します。
- 人を待つのは初期化の 2 段（`00-setup/` の構成の確定、`01-plan/` の計画のレビュー）だけです。

| 置き場 | 中身 |
|--------|------|
| `00-setup/` | 断面・構成の候補と確定（`configurations.lock.json`） |
| `01-plan/` | 調査計画（`plan.md`）と承認の記録（`plan-approval.json`） |
| `facts/` | 事実の台帳（2 系統の正本） |
| `ai-knowledge/` | AI 用のナレッジ（`index.json` は統合のときに決定的に組み立てる） |
| `human-knowledge/` | 人間用のナレッジ |
| `review/` | 確認台帳（追記だけ） |
| `queue/` | 判断待ち・未検証のキュー（追記だけ。一覧は `atlas_run.py queue list` が `queue/README.md` に作る） |
| `runs/` | 走行ごとの記録（`run.json`・単位ごとの利用量 `units.jsonl`・節目） |
"""

CONFIG_TEMPLATE = """# コードベース調査リポジトリの設定（tools/atlas_run.py が読む）
ATLAS_NAME={name}
SOURCE_PATH='{source}'
# 解析の提供元（Claude Code）の使い方: subscription（Pro・Team・Enterprise のプラン）か api（商用 API）。
# subscription のときは --bare を使わず、ANTHROPIC_API_KEY を渡さない。
ATLAS_AUTH=subscription
# 使うモデル（空ならプランの既定）。実行記録に残す。
ATLAS_MODEL=
# 解析の提供元に許す道具（読み取りだけ）。
ATLAS_ALLOWED_TOOLS='{tools}'
# 節目と完了のゲート（#37）。空なら走らせない。ATLAS_GATE_LAYER=milestone|finish が渡る。
ATLAS_GATE_CMD=
# 本線に直接コミットしてよいパス（空白区切り。前方一致）。
ATLAS_MAINLINE_PATHS='{mainline_paths}'
# 利用枠が戻るのを 1 回の呼び出しで待つ上限（ミリ秒）。これより先なら一時停止し、resume で続ける。
ATLAS_USAGE_LIMIT_WAIT_MS=900000
# 混雑（429・529）を 1 回の呼び出しで待つ上限（ミリ秒）。
ATLAS_CAPACITY_WAIT_MS=1800000
# 利用枠の戻る時刻が分からないときに、resume が次に試すまでの間隔（秒）。
ATLAS_RESUME_INTERVAL_S=1800
"""


def tool_versions() -> dict[str, str]:
    versions = {"atlas_run": VERSION, "python": platform.python_version(), "git": git(Path.cwd(), "--version")}
    for name, cmd in (("graphify", ["graphify", "--version"]), ("clang", ["clang", "--version"])):
        if shutil.which(cmd[0]):
            out = subprocess.run(cmd, capture_output=True, text=True).stdout.strip().splitlines()
            versions[name] = out[0] if out else ""
    return versions


def begin_run(repo: Path, cfg: dict[str, str], kind: str, model: str) -> str:
    """本線から解析用ブランチを切り、最初のコミットに走行の前提を記録する。"""
    state = load_state(repo)
    busy = open_runs(state)
    if busy:
        raise InputError(f"進行中の走行があります: {', '.join(busy)}（finish・abandon するか、続きから走らせる）")
    if current_branch(repo) != mainline(cfg):
        raise InputError(f"走行は本線 {mainline(cfg)} から始めます（いまは {current_branch(repo)}）")
    require_clean(repo)
    require_mainline_intact(repo, cfg)
    check_prerequisites(repo, kind)
    source = Path(native_path(cfg["SOURCE_PATH"]))
    commit = source_snapshot(source)
    branch = f"run/{cfg['ATLAS_NAME']}/{kind}-{today()}-{commit[:7]}"
    if git_ok(repo, "rev-parse", "--verify", f"refs/heads/{branch}"):
        raise InputError(f"同じ名前の解析用ブランチがもうあります: {branch}")
    git(repo, "switch", "-c", branch)
    record = {
        "branch": branch,
        "kind": kind,
        "name": cfg["ATLAS_NAME"],
        "source_path": str(source),
        "source_commit": commit,
        "configurations_lock_sha256": sha256_file(repo / LOCK_FILE),
        "plan_sha256": sha256_file(repo / PLAN_FILE),
        "model": model or cfg.get("ATLAS_MODEL", ""),
        "auth": cfg.get("ATLAS_AUTH", "subscription"),
        "tools": tool_versions(),
        "started_at": now_iso(),
    }
    write_json(repo / "runs" / run_id(branch) / "run.json", record)
    git(repo, "add", "runs")
    git(repo, "commit", "-q", "-m", f"atlas: start {branch}")
    state["runs"][branch] = {"status": "active", "kind": kind, "started_at": record["started_at"], "milestones": 0}
    save_state(repo, state)
    print(f"started {branch}")
    return branch


def cmd_init(args: argparse.Namespace) -> int:
    if not NAME_RE.match(args.name):
        raise InputError("名前は英小文字・数字・ハイフンにしてください（例: order-system）")
    source = Path(native_path(args.source)).resolve()
    if not source.is_dir():
        raise InputError(f"解析対象のディレクトリがありません: {source}")
    source_snapshot(source)
    repo = Path(native_path(args.repo)).resolve() if args.repo else source.parent / f"{source.name}-atlas"
    for a, b in ((repo, source), (source, repo)):
        try:
            a.relative_to(b)
            raise InputError(f"調査リポジトリと解析対象を入れ子にしません: {repo} / {source}")
        except ValueError:
            pass
    if repo.exists() and any(repo.iterdir()):
        raise InputError(f"置き場が空ではありません: {repo}")
    repo.mkdir(parents=True, exist_ok=True)
    name = args.name
    git(repo, "init", "-q", "-b", f"atlas/{name}")
    (repo / CONFIG_FILE).write_text(
        CONFIG_TEMPLATE.format(
            name=name, source=source, tools=DEFAULT_ALLOWED_TOOLS, mainline_paths=DEFAULT_MAINLINE_PATHS
        ),
        encoding="utf-8",
        newline="\n",
    )
    (repo / "README.md").write_text(README.format(name=name, source=source), encoding="utf-8", newline="\n")
    # 生成する一覧（queue/README.md）は版管理しない。追記だけの記録は、両方の追記を残す union で併合する。
    ignore = f"/{SHARD_DIR}/\n/.atlas-work/\n/queue/README.md\n"
    (repo / ".gitignore").write_text(ignore, encoding="utf-8", newline="\n")
    (repo / ".gitattributes").write_text("*.jsonl merge=union\n", encoding="utf-8", newline="\n")
    for d in SKELETON_DIRS:
        (repo / d).mkdir(exist_ok=True)
        (repo / d / ".gitkeep").write_text("", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"atlas: init {name}")
    print(f"created {repo} (mainline atlas/{name})")
    # 初期化 1 段目（構成の確定）の記録も解析用ブランチに置く（#40）。
    begin_run(repo, load_config(repo), "setup", args.model or "")
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    begin_run(repo, load_config(repo), args.kind, args.model or "")
    return 0


def cmd_approve_plan(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    state = load_state(repo)
    branch, run = active_run(repo, state)
    if run["kind"] != "plan":
        raise InputError(f"計画の承認は plan の走行で行います（いまは {run['kind']}）")
    plan = repo / PLAN_FILE
    if not plan.is_file():
        raise InputError(f"調査計画がありません: {PLAN_FILE}")
    require_clean(repo)
    write_json(
        repo / APPROVAL_FILE,
        {"approved_by": args.by, "approved_at": now_iso(), "plan_sha256": sha256_file(plan), "branch": branch},
    )
    git(repo, "add", APPROVAL_FILE)
    git(repo, "commit", "-q", "-m", f"atlas: approve plan ({args.by})")
    print(f"approved {PLAN_FILE} by {args.by}")
    return 0


def merge_into_mainline(repo: Path, cfg: dict[str, str], branch: str, what: str) -> None:
    main = mainline(cfg)
    git(repo, "switch", "-q", main)
    proc = subprocess.run(
        ["git", "-C", str(repo), "merge", "--no-ff", "-q", "-m", f"atlas: {what} {branch}", branch],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        git(repo, "merge", "--abort", check=False)
        git(repo, "switch", "-q", branch)
        raise InputError(f"本線へ取り込めませんでした（衝突）: {proc.stdout.strip()} {proc.stderr.strip()}")


def cmd_milestone(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    cfg = load_config(repo)
    state = load_state(repo)
    branch, run = active_run(repo, state)
    require_clean(repo)
    require_mainline_intact(repo, cfg)
    run_gate(repo, cfg, "milestone")
    run["milestones"] = run.get("milestones", 0) + 1
    log = repo / "runs" / run_id(branch) / "milestones.jsonl"
    with log.open("a", encoding="utf-8", newline="\n") as f:
        f.write(dumps_line({"n": run["milestones"], "at": now_iso(), "note": args.note or ""}) + "\n")
    git(repo, "add", str(log.relative_to(repo)))
    git(repo, "commit", "-q", "-m", f"atlas: milestone {run['milestones']} on {branch}")
    merge_into_mainline(repo, cfg, branch, "milestone")
    git(repo, "switch", "-q", branch)
    save_state(repo, state)
    print(f"merged milestone {run['milestones']} of {branch} into {mainline(cfg)}")
    return 0


def cmd_finish(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    cfg = load_config(repo)
    state = load_state(repo)
    branch, run = active_run(repo, state)
    require_clean(repo)
    require_mainline_intact(repo, cfg)
    check_completion(repo, run["kind"])
    run_gate(repo, cfg, "finish")
    merge_into_mainline(repo, cfg, branch, "finish")
    run["status"] = "merged"
    run["finished_at"] = now_iso()
    save_state(repo, state)
    print(f"finished {branch} (now on {mainline(cfg)})")
    return 0


def cmd_abandon(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    cfg = load_config(repo)
    state = load_state(repo)
    branch, run = active_run(repo, state)
    require_clean(repo)
    git(repo, "switch", "-q", mainline(cfg))
    run["status"] = "abandoned"
    run["abandoned_at"] = now_iso()
    run["reason"] = args.reason
    save_state(repo, state)
    print(f"abandoned {branch} (branch kept)")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    state = load_state(repo)
    for branch in sorted(state["runs"]):
        r = state["runs"][branch]
        print(f"{r['status']:<9} {branch}  milestones={r.get('milestones', 0)}")
    return 0


def cmd_check_mainline(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    problems = mainline_violations(repo, load_config(repo))
    for p in problems:
        print(p)
    if not problems:
        print("ok 本線は解析用ブランチからのマージと許可したパスの変更だけ")
    return 1 if problems else 0


# ---- 並列の区画（#49 改善案 4・#37 改善案 4） ------------------------------------------


def shard_branch(cfg: dict[str, str], branch: str, shard: str) -> str:
    return f"shard/{cfg['ATLAS_NAME']}/{run_id(branch)}/{shard}"


def cmd_shard_add(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    cfg = load_config(repo)
    branch, _ = active_run(repo, load_state(repo))
    require_clean(repo)
    for shard in args.shards:
        if not SHARD_RE.match(shard):
            raise InputError(f"区画の名前は英小文字・数字・. _ - にしてください: {shard}")
        path = repo / SHARD_DIR / shard
        git(repo, "worktree", "add", "-q", "-b", shard_branch(cfg, branch, shard), str(path), branch)
        print(f"shard {shard}: {path}（書いてよいのは shards/{shard}/ だけ）")
    return 0


def shard_names(repo: Path, cfg: dict[str, str], branch: str) -> list[str]:
    prefix = f"refs/heads/{shard_branch(cfg, branch, '')}"
    refs = git(repo, "for-each-ref", "--format=%(refname)", prefix).splitlines()
    return sorted(r[len(prefix) :] for r in refs if r)


def assemble(repo: Path, branch: str) -> list[str]:
    """区画の成果を、共有の台帳と index.json に決定的に組み立てる（同じ区画の成果から同じ結果）。"""
    shards_root = repo / "shards"
    if not shards_root.is_dir():
        return []
    shards = sorted(p.name for p in shards_root.iterdir() if p.is_dir())
    # 事実の台帳: 区画の facts/*.jsonl を id で並べる。区画どうしで id がぶつかったら止める。
    ledger_path = repo / "facts" / "ledger.jsonl"
    ledger: dict[str, dict] = {}
    if ledger_path.is_file():
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                ledger[obj["id"]] = obj
    # 区画が作り直した単位の古い事実は外す（主張が変わると ID も変わるので、置き換えだけでは残る）。
    redone = {
        json.loads(line).get("unit")
        for shard in shards
        for f in (shards_root / shard / "facts").glob("*.jsonl")
        for line in f.read_text(encoding="utf-8").splitlines()
        if line.strip()
    } - {None, ""}
    ledger = {k: v for k, v in ledger.items() if v.get("unit") not in redone}
    seen: dict[str, str] = {}
    for shard in shards:
        for f in sorted((shards_root / shard / "facts").glob("*.jsonl")):
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                obj = json.loads(line)
                fid = obj.get("id")
                if not fid:
                    raise InputError(f"id の無い事実があります: {f.relative_to(repo)}:{n}")
                if fid in seen:
                    raise InputError(f"区画 {seen[fid]} と {shard} で事実の id がぶつかりました: {fid}")
                seen[fid] = shard
                ledger[fid] = obj  # 作り直した単位は区画の成果で置き換える
    ledger_path.parent.mkdir(exist_ok=True)
    ledger_path.write_text(
        "".join(dumps_line(ledger[k]) + "\n" for k in sorted(ledger)), encoding="utf-8", newline="\n"
    )
    # AI 用の項目: 区画の ai-knowledge/ を本体へ写す。区画どうしで同じパスなら止める。
    placed: dict[str, str] = {}
    for shard in shards:
        src = shards_root / shard / "ai-knowledge"
        for f in sorted(p for p in src.rglob("*") if p.is_file()):
            rel = f.relative_to(src).as_posix()
            if rel in placed:
                raise InputError(f"区画 {placed[rel]} と {shard} で同じ AI 用の項目を書いています: {rel}")
            placed[rel] = shard
            dest = repo / "ai-knowledge" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dest)
    # キュー: 区画が積んだ追記を、区画の名前の順に本体へ足す（同じ ID は 1 回だけ）。
    for kind, rel in QUEUE_FILES.items():
        known = {e["id"] for e in queue_events(repo, kind) if e["op"] == "add"}
        for shard in shards:
            f = shards_root / shard / rel
            if not f.is_file():
                continue
            for line in f.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                event = json.loads(line)
                if event["op"] == "add" and event["id"] in known:
                    continue
                known.add(event["id"])
                append_event(repo, kind, event)
    # 単位の記録: 区画の units.jsonl を、区画の名前の順に走行の記録へ足す。
    run_units = repo / "runs" / run_id(branch) / "units.jsonl"
    for shard in shards:
        f = shards_root / shard / "units.jsonl"
        if f.is_file():
            run_units.parent.mkdir(parents=True, exist_ok=True)
            with run_units.open("a", encoding="utf-8", newline="\n") as out:
                out.write("".join(x + "\n" for x in f.read_text(encoding="utf-8").splitlines() if x.strip()))
    # 単位の出力（構造化出力）: 区画の outputs/ を走行の記録へ写す。
    for shard in shards:
        for f in sorted((shards_root / shard / "outputs").glob("*.json")):
            dest = repo / "runs" / run_id(branch) / "outputs" / f.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dest)
    rebuild_index(repo)
    shutil.rmtree(shards_root)
    return shards


def rebuild_index(repo: Path) -> None:
    """ai-knowledge/index.json を、置いてある項目から決定的に作る。"""
    ai_root = repo / "ai-knowledge"
    index = []
    for p in sorted(ai_root.rglob("*")):
        if not p.is_file() or p.name in ("index.json", ".gitkeep"):
            continue
        entry: dict[str, object] = {"path": p.relative_to(ai_root).as_posix(), "sha256": sha256_file(p)}
        if p.suffix == ".md":
            meta, _ = front_matter(p.read_text(encoding="utf-8"))
            for key in ("id", "type", "presence"):
                if meta.get(key):
                    entry[key] = meta[key]
        index.append(entry)
    write_json(ai_root / "index.json", index)


def cmd_shard_merge(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    cfg = load_config(repo)
    branch, _ = active_run(repo, load_state(repo))
    require_clean(repo)
    names = shard_names(repo, cfg, branch)
    if not names:
        raise InputError("統合する区画がありません")
    # 先に全部の区画を確かめる（1 つでも外に書いていたら、どれも取り込まない）。
    for shard in names:
        sb = shard_branch(cfg, branch, shard)
        base = git(repo, "merge-base", branch, sb)
        changed = git(repo, "diff", "--name-only", base, sb).splitlines()
        outside = [f for f in changed if not f.startswith(f"shards/{shard}/")]
        if outside:
            raise InputError(f"区画 {shard} が shards/{shard}/ の外に書いています: {', '.join(outside[:5])}")
    for shard in names:
        sb = shard_branch(cfg, branch, shard)
        git(repo, "merge", "--no-ff", "-q", "-m", f"atlas: merge shard {shard}", sb)
    merged = assemble(repo, branch)
    git(repo, "add", "-A", "facts", "ai-knowledge", "queue", "runs", "shards")
    git(repo, "commit", "-q", "-m", f"atlas: assemble shards ({', '.join(merged)})")
    for shard in names:
        git(repo, "worktree", "remove", "--force", str(repo / SHARD_DIR / shard), check=False)
        git(repo, "branch", "-q", "-D", shard_branch(cfg, branch, shard))
    print(f"assembled {len(names)} shards into {branch}")
    return 0


# ---- 解析の提供元を呼ぶ層（#49 改善案 5） -------------------------------------------------


def unsafe_reason(directory: Path) -> str:
    """Claude Code に読ませる場所に、確認なしに走りうる設定（hook・MCP）があれば理由を返す。"""
    for name in (".claude", ".mcp.json"):
        if (directory / name).exists():
            return f"{directory} に {name} があります"
    return ""


def claude_argv(cfg: dict[str, str], add_dirs: list[Path], model: str) -> list[str]:
    exe = shlex.split(os.environ.get("ATLAS_CLAUDE_CMD", "claude"))
    # stream-json は API の再試行イベント（system/api_retry。error の種類と利用枠の戻る時刻）を受け取るため。
    argv = [*exe, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "dontAsk"]
    if cfg.get("ATLAS_AUTH", "subscription") == "api":
        argv.append("--bare")  # 商用 API のときだけ。購読プランは --bare では認証できない（#15）
    model = model or cfg.get("ATLAS_MODEL", "")
    if model:
        argv += ["--model", model]
    for d in add_dirs:
        argv += ["--add-dir", str(d)]
    # 公式文書の書き方（"Read,Grep,Glob"）で 1 つの引数にまとめる。
    argv += ["--allowedTools", ",".join(cfg.get("ATLAS_ALLOWED_TOOLS", DEFAULT_ALLOWED_TOOLS).split())]
    return argv


def claude_env(cfg: dict[str, str]) -> dict[str, str]:
    env = dict(os.environ)
    if cfg.get("ATLAS_AUTH", "subscription") != "api":
        env.pop("ANTHROPIC_API_KEY", None)  # プランで動かすときに、API キーへ黙って切り替わらないように
    # 待てば戻る混雑・利用枠は Claude Code 自身に待たせ、上限を越える待ちは一時停止にする（#19・#51）。
    env.setdefault("CLAUDE_CODE_RETRY_WATCHDOG", "1")
    env.setdefault("CLAUDE_CODE_RETRY_WATCHDOG_MAX_USAGE_LIMIT_WAIT_MS", cfg.get("ATLAS_USAGE_LIMIT_WAIT_MS", "900000"))
    env.setdefault("CLAUDE_CODE_RETRY_WATCHDOG_MAX_WAIT_MS", cfg.get("ATLAS_CAPACITY_WAIT_MS", "1800000"))
    return env


def parse_stream(text: str) -> tuple[dict | None, list[dict]]:
    """stream-json の出力から、最後の result と API の再試行イベントを取り出す。"""
    result: dict | None = None
    retries: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("type") == "result":
            result = msg
        elif msg.get("type") == "system" and msg.get("subtype") == "api_retry":
            retries.append(msg)
    return result, retries


def classify(result: dict | None, retries: list[dict], returncode: int) -> tuple[str, str, int | None]:
    """呼び出しの結末を done・paused（待てば続けられる）・failed（待っても直らない）に分ける。"""
    resets = [r["usage_limit"]["resets_at"] for r in retries if isinstance(r.get("usage_limit"), dict)]
    resets_at = max(int(x) for x in resets) if resets else None
    error = retries[-1].get("error", "") if retries else ""
    if result is not None and not result.get("is_error") and returncode == 0:
        return "done", "", None
    if resets_at is not None:
        return "paused", "usage_limit", resets_at
    text = str((result or {}).get("result", ""))
    if re.search(r"hit your .*limit", text, re.IGNORECASE):
        return "paused", "usage_limit", None
    if error in FATAL_ERRORS:
        return "failed", error, None
    if error or returncode in (143, 130) or result is None:
        return "paused", error or f"exit {returncode}", None  # 混雑・中断・途中で切れた
    return "failed", "is_error", None


def own_dir(repo: Path) -> Path:
    """書いてよい場所。区画のブランチでは shards/<区画>/ だけ（#49 改善案 4）、それ以外はリポジトリ全体。"""
    parts = current_branch(repo).split("/")
    if len(parts) == 4 and parts[0] == "shard":
        return repo / "shards" / parts[3]
    return repo


def units_path(repo: Path, branch: str) -> Path:
    base = own_dir(repo)
    return base / "units.jsonl" if base != repo else repo / "runs" / run_id(branch) / "units.jsonl"


def unit_records(repo: Path, branch: str) -> list[dict]:
    records: list[dict] = []
    for path in dict.fromkeys((repo / "runs" / run_id(branch) / "units.jsonl", units_path(repo, branch))):
        if path.is_file():
            records += [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return records


def unit_status(records: list[dict]) -> dict[str, str]:
    """単位ごとの最後の状態（追記だけの記録を畳む）。"""
    status: dict[str, str] = {}
    for r in records:
        status[r["unit"]] = r["status"]
    return status


def append_unit(repo: Path, branch: str, record: dict) -> Path:
    path = units_path(repo, branch)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(dumps_line(record) + "\n")
    return path


def discard_partial(repo: Path) -> None:
    """単位の途中で止まったときの書きかけを捨てる（コミット済みの成果は残る。#19・#51）。"""
    git(repo, "reset", "-q", "--hard", "HEAD")
    git(repo, "clean", "-q", "-fd")


def all_unit_records(repo: Path, unit: str) -> list[dict]:
    """これまでの走行すべてと、いまの区画の記録から、ある単位の記録を集める。"""
    paths = sorted(repo.glob("runs/*/units.jsonl"))
    own = own_dir(repo) / "units.jsonl"
    if own.is_file() and own not in paths:
        paths.append(own)
    out: list[dict] = []
    for path in paths:
        out += [r for r in (json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip())]
    return [r for r in out if r.get("unit") == unit]


def find_output(repo: Path, branch: str, unit: str) -> dict | None:
    """単位の最新の構造化出力（いまの区画 → いまの走行 → 過去の走行の新しい順）。"""
    name = f"{atlas_unit.slug(unit)}.json"
    candidates = [own_dir(repo) / "outputs" / name, repo / "runs" / run_id(branch) / "outputs" / name]
    candidates += sorted(repo.glob(f"runs/*/outputs/{name}"), key=lambda p: p.parent.parent.name.split("-", 1)[-1])[
        ::-1
    ]
    for path in candidates:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return None


def prepare_unit(repo: Path, branch: str, spec: dict, view_root: Path, model: str) -> dict:
    """単位の文脈（前置きと本文）と入力指紋を決定的に作り、.atlas-work/ に置く（#17・#14）。"""
    prefix = atlas_unit.build_prefix(repo, spec)
    summaries: dict[str, dict] = {}
    dep_hashes: dict[str, str] = {}
    for dep in spec.get("depends_on", []):
        out = find_output(repo, branch, dep)
        if out is None:
            raise InputError(f"下位の単位 {dep} がまだ終わっていません（先に作る）")
        summaries[dep] = {"title": out.get("title", ""), "summary": out.get("summary", "")}
        dep_hashes[dep] = atlas_unit.sha256_text(atlas_unit.canonical(out))
    body, meta = atlas_unit.build_body(spec, view_root, summaries)
    lock_path = repo / LOCK_FILE
    lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.is_file() else None
    fp, parts = atlas_unit.fingerprint(prefix, body, spec, lock, dep_hashes, model)
    work = repo / ".atlas-work" / run_id(branch) / atlas_unit.slug(spec["unit"])
    work.mkdir(parents=True, exist_ok=True)
    (work / "prefix.md").write_text(prefix, encoding="utf-8", newline="\n")
    (work / "body.md").write_text(body, encoding="utf-8", newline="\n")
    context_sha = atlas_unit.sha256_text(prefix + "\n" + body)
    write_json(work / "context.json", {"fingerprint": fp, "parts": parts, "context_sha256": context_sha, **meta})
    return {
        "prefix_path": work / "prefix.md",
        "body": body,
        "meta": meta,
        "fingerprint": fp,
        "context_sha256": context_sha,
    }


def write_unit_outputs(repo: Path, branch: str, spec: dict, output: dict, view_root: Path, model: str) -> str:
    """構造化出力から、事実と AI 用の項目をスクリプトで組み立てて置く（#15）。項目の ID を返す。"""
    base = own_dir(repo)
    in_shard = base != repo
    name = atlas_unit.slug(spec["unit"])
    run_dir = repo / "runs" / run_id(branch)
    source_commit = json.loads((run_dir / "run.json").read_text(encoding="utf-8")).get("source_commit", "")
    out_path = (base / "outputs" if in_shard else run_dir / "outputs") / f"{name}.json"
    write_json(out_path, output)
    facts = atlas_unit.build_facts(output, spec, view_root, source_commit, make_id)
    if in_shard:
        f = base / "facts" / f"{name}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("".join(dumps_line(x) + "\n" for x in facts), encoding="utf-8", newline="\n")
    else:
        ledger_path = repo / "facts" / "ledger.jsonl"
        ledger = {}
        if ledger_path.is_file():
            ledger = {
                o["id"]: o
                for o in (json.loads(x) for x in ledger_path.read_text(encoding="utf-8").splitlines() if x.strip())
                if o.get("unit") != spec["unit"]
            }
        ledger.update({x["id"]: x for x in facts})
        ledger_path.parent.mkdir(exist_ok=True)
        ledger_path.write_text("".join(dumps_line(ledger[k]) + "\n" for k in sorted(ledger)), encoding="utf-8")
    item_id = make_id("aik", spec["part"], spec["key"])
    prompt_sha = (
        atlas_unit.sha256_text((repo / spec["prompt"]).read_text(encoding="utf-8"))[:12] if spec.get("prompt") else "-"
    )
    generated_by = f"{atlas_unit.GENERATOR} model={model or 'default'} prompt={prompt_sha}"
    md = atlas_unit.render_item(item_id, spec, output, facts, source_commit, generated_by)
    item = base / "ai-knowledge" / "items" / spec["part"] / f"{item_id}.md"
    item.parent.mkdir(parents=True, exist_ok=True)
    item.write_text(md, encoding="utf-8", newline="\n")
    if not in_shard:
        rebuild_index(repo)
    return item_id


def cmd_ask(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    cfg = load_config(repo)
    state = load_state(repo)
    branch = working_run(repo, state)  # 本線では呼ばない
    spec = None
    if args.unit_file:
        try:
            spec = atlas_unit.load_spec(Path(args.unit_file))
        except (atlas_unit.UnitError, json.JSONDecodeError) as e:
            raise InputError(str(e)) from e
    unit = spec["unit"] if spec else (args.unit or "")
    if unit and not UNIT_RE.match(unit):
        raise InputError(f"単位の名前に使えない文字があります: {unit}")
    if not spec and not args.prompt_file:
        raise InputError("--prompt-file か --unit-file のどちらかを渡してください")
    if unit and not spec and unit_status(unit_records(repo, branch)).get(unit) == "done" and not args.redo:
        raise InputError(f"単位 {unit} はもう終わっています（作り直すときは --redo）")
    source = Path(native_path(cfg["SOURCE_PATH"])).resolve()
    view_root = Path(native_path(spec["view_root"])).resolve() if spec and spec.get("view_root") else source
    add_dirs = list(dict.fromkeys([source, view_root, repo, *(Path(d).resolve() for d in args.add_dir)]))
    for d in add_dirs:
        reason = unsafe_reason(d)
        if reason:
            raise InputError(f"{reason}。確認なしに走りうるので、ここを読ませて呼びません")
    model = args.model or cfg.get("ATLAS_MODEL", "")
    prompt = Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else ""
    extra: list[str] = []
    ctx: dict = {}
    if spec:
        try:
            ctx = prepare_unit(repo, branch, spec, view_root, model)
        except atlas_unit.UnitError as e:
            raise InputError(str(e)) from e
        same = [r for r in all_unit_records(repo, unit) if r.get("status") == "done"]
        if not args.redo and same and same[-1].get("input_fingerprint") == ctx["fingerprint"]:
            print(f"skip {unit}（入力指紋が前回と同じ: {ctx['fingerprint'][:12]}）")
            return 0
        extra = ["--append-system-prompt-file", str(ctx["prefix_path"])]
        extra += ["--json-schema", atlas_unit.canonical(atlas_unit.ITEM_SCHEMA)]
        prompt = (prompt + "\n\n" if prompt else "") + ctx["body"]
    with tempfile.TemporaryDirectory(prefix="atlas-session-") as workdir:
        proc = subprocess.run(
            [*claude_argv(cfg, add_dirs, model), *extra],
            cwd=workdir,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=claude_env(cfg),
        )
    result, retries = parse_stream(proc.stdout)
    status, error, resets_at = classify(result, retries, proc.returncode)
    output = (result or {}).get("structured_output")
    if spec and status == "done":
        problems = (
            ["structured_output がありません"]
            if output is None
            else atlas_unit.validate(output, atlas_unit.ITEM_SCHEMA)
        )
        if not problems:
            problems = atlas_unit.check_refs(output, ctx["meta"]["sources"], view_root)
        if problems:
            status, error = "invalid", "; ".join(problems[:5])
    record = {
        "unit": unit,
        "status": status,
        "error": error,
        "resets_at": resets_at,
        "model": model,
        "cost_usd": (result or {}).get("total_cost_usd"),  # 手元の見積もり（請求額と違いうる）
        "usage": (result or {}).get("usage"),
        "num_turns": (result or {}).get("num_turns"),
        "duration_ms": (result or {}).get("duration_ms"),
        "session_id": (result or {}).get("session_id", ""),
        "context_sha256": ctx.get("context_sha256") or args.context_sha256 or "",
        "input_fingerprint": ctx.get("fingerprint") or args.input_fingerprint or "",
        "truncated": bool(ctx.get("meta", {}).get("truncated")),
        "at": now_iso(),
    }
    if status == "done":
        if spec:
            record["item_id"] = write_unit_outputs(repo, branch, spec, output, view_root, model)
            record["output_sha256"] = atlas_unit.sha256_text(atlas_unit.canonical(output))
        if unit:
            append_unit(repo, branch, record)  # 単位の成果と一緒にコミットする
        print(json.dumps(result, ensure_ascii=False))
        return 0
    # 止まった・合わなかった: 書きかけを捨て、その記録だけをコミットする。
    discard_partial(repo)
    path = append_unit(repo, branch, record)
    git(repo, "add", str(path.relative_to(repo)))
    git(repo, "commit", "-q", "-m", f"atlas: {status} at unit {unit or '-'} ({error[:60]})")
    if status == "invalid":
        print(f"INVALID 単位 {unit} の出力が検査に合いません（やり直す）: {error}", file=sys.stderr)
        return EXIT_INVALID
    run = state["runs"][branch]
    if status == "paused":
        run.update(status="paused", paused_at=now_iso(), resets_at=resets_at, reason=error, unit=unit)
        save_state(repo, state)
        when = _dt.datetime.fromtimestamp(resets_at, _dt.timezone.utc).isoformat() if resets_at else "不明"
        print(
            f"PAUSED {error}: 単位 {unit or '-'} は未完了。利用枠が戻る時刻: {when}。resume で続ける", file=sys.stderr
        )
        return EXIT_PAUSED
    print(f"FAILED {error}: 解析の提供元が断りました（待っても直らない）。設定を確かめてください", file=sys.stderr)
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    return EXIT_REFUSED


def cmd_units_order(args: argparse.Namespace) -> int:
    """前置きが同じ単位を続けて並べる（プロンプトキャッシュの 5 分の間に続けて使う。#17）。"""
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    rows = []
    for path in sorted(Path(args.specs).glob("*.json")):
        try:
            spec = atlas_unit.load_spec(path)
            prefix = atlas_unit.build_prefix(repo, spec)
        except (atlas_unit.UnitError, json.JSONDecodeError) as e:
            raise InputError(f"{path}: {e}") from e
        rows.append((atlas_unit.sha256_text(prefix), spec["unit"], path))
    for prefix_sha, unit, path in sorted(rows):
        print(f"{prefix_sha[:12]}\t{unit}\t{path}")
    return 0


# ---- 再開（#51） -----------------------------------------------------------------------------


def resume_time(run: dict, cfg: dict[str, str]) -> _dt.datetime | None:
    if run.get("status") != "paused":
        return None
    if run.get("resets_at"):
        return _dt.datetime.fromtimestamp(int(run["resets_at"]), _dt.timezone.utc)
    paused = _dt.datetime.fromisoformat(run.get("paused_at") or now_iso())
    interval = int(cfg.get("ATLAS_RESUME_INTERVAL_S", str(DEFAULT_RESUME_INTERVAL_S)))
    return paused + _dt.timedelta(seconds=interval)


def utcnow() -> _dt.datetime:
    fixed = os.environ.get("ATLAS_NOW", "")  # テストで時刻を固定する（ISO 8601）
    return _dt.datetime.fromisoformat(fixed) if fixed else _dt.datetime.now(_dt.timezone.utc)


def cmd_resume(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    cfg = load_config(repo)
    state = load_state(repo)
    candidates = open_runs(state)  # 取り込み済み・取りやめた走行は選ばない
    if not candidates:
        raise InputError("続きから走らせる走行がありません（start で始める）")
    if len(candidates) > 1:
        raise InputError(f"進行中の走行が複数あります: {', '.join(candidates)}（abandon で整理する）")
    branch = candidates[0]
    run = state["runs"][branch]
    if not git_ok(repo, "rev-parse", "--verify", f"refs/heads/{branch}"):
        raise InputError(f"解析用ブランチがありません: {branch}")
    when = resume_time(run, cfg)
    if when is not None and utcnow() < when and not args.now:
        print(f"WAIT {branch} は {when.isoformat()} 以降に続けます（{run.get('reason', '')}）", file=sys.stderr)
        return EXIT_PAUSED
    if current_branch(repo) != branch:
        if git(repo, "status", "--porcelain"):
            discard_partial(repo)
        git(repo, "switch", "-q", branch)
    elif git(repo, "status", "--porcelain"):
        print("note: 書きかけの変更を捨てて続けます", file=sys.stderr)
        discard_partial(repo)
    run_gate(repo, cfg, "resume")  # 壊れていないことを確かめてから次の単位へ
    run.update(status="active", resumed_at=now_iso())
    for key in ("resets_at", "reason"):
        run.pop(key, None)
    save_state(repo, state)
    pending = sorted(u for u, st in unit_status(unit_records(repo, branch)).items() if st != "done")
    print(f"resumed {branch}")
    for u in pending:
        print(f"pending {u}")
    return 0


def cmd_units_pending(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    branch = working_run(repo, load_state(repo))
    done = {u for u, st in unit_status(unit_records(repo, branch)).items() if st == "done"}
    planned = [x.strip() for x in Path(args.plan).read_text(encoding="utf-8").splitlines()]
    seen: set[str] = set()
    for u in planned:
        if u and not u.startswith("#") and u not in done and u not in seen:
            seen.add(u)
            print(u)
    return 0


def cmd_units_report(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    branch = working_run(repo, load_state(repo))
    records = unit_records(repo, branch)
    status = unit_status(records)
    counts: dict[str, int] = {}
    for st in status.values():
        counts[st] = counts.get(st, 0) + 1
    tokens: dict[str, int] = {}
    cost = 0.0
    for r in records:
        cost += float(r.get("cost_usd") or 0)
        for k, v in (r.get("usage") or {}).items():
            if isinstance(v, int):
                tokens[k] = tokens.get(k, 0) + v
    report = {
        "branch": branch,
        "units": counts,
        "calls": len(records),
        "cost_usd_estimate": round(cost, 6),
        "tokens": dict(sorted(tokens.items())),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


# ---- 判断待ち・未検証のキュー（#50） ---------------------------------------------------------------


def queue_events(repo: Path, kind: str, base: Path | None = None) -> list[dict]:
    events: list[dict] = []
    for path in dict.fromkeys((repo / QUEUE_FILES[kind], (base or repo) / QUEUE_FILES[kind])):
        if path.is_file():
            events += [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return events


def queue_items(events: list[dict]) -> dict[str, dict]:
    """追記だけの記録を畳んで、項目ごとのいまの姿にする。"""
    # 併合（union）で行の順が入れ替わっても同じ姿になるよう、追加を先に、決着を後に畳む。
    items: dict[str, dict] = {}
    for e in events:
        if e["op"] == "add" and e["id"] not in items:
            items[e["id"]] = {**e, "resolution": None}
    for e in events:
        if e["op"] == "resolve" and e["id"] in items and items[e["id"]]["resolution"] is None:
            items[e["id"]]["resolution"] = e
    return items


def queue_id(kind: str, subject: str, unit: str) -> str:
    digest = hashlib.sha256(f"{kind}\n{unit}\n{subject}".encode()).hexdigest()[:10]
    return f"{QUEUE_PREFIX[kind]}-{digest}"


def append_event(base: Path, kind: str, event: dict) -> None:
    path = base / QUEUE_FILES[kind]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(dumps_line(event) + "\n")


def render_queue(repo: Path) -> str:
    """キューの一覧（人が読む）。同じ記録から同じ一覧を作る（時刻は記録にあるものだけを使う）。"""
    lines = ["# 判断待ち・未検証のキュー", "", "`atlas_run.py queue list` が `queue/*.jsonl` から作る。", ""]
    for kind, title in (("decision", "判断待ち（Decision Queue）"), ("verification", "未検証（Verification Queue）")):
        items = queue_items(queue_events(repo, kind))
        open_ = [i for k, i in sorted(items.items()) if i["resolution"] is None]
        closed = [i for k, i in sorted(items.items()) if i["resolution"] is not None]
        lines += [f"## {title}: 未決 {len(open_)} 件 / 決着 {len(closed)} 件", ""]
        if open_:
            lines += ["| ID | 決めること | 候補 | おすすめ | 根拠 | 単位 |", "|---|---|---|---|---|---|"]
            for i in open_:
                candidates = " / ".join(i.get("candidates") or [])
                evidence = "<br>".join(i.get("evidence") or [])
                lines.append(
                    f"| {i['id']} | {i['subject']} | {candidates} | {i.get('recommendation') or ''} | "
                    f"{evidence} | {i.get('unit') or ''} |"
                )
            lines.append("")
        if closed:
            lines += ["| ID | 決めること | 決めた内容 | 決めた人 |", "|---|---|---|---|"]
            for i in closed:
                r = i["resolution"]
                lines.append(f"| {i['id']} | {i['subject']} | {r.get('choice', '')} | {r.get('by', '')} |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_queue_list(repo: Path) -> Path:
    path = repo / "queue" / "README.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_queue(repo), encoding="utf-8", newline="\n")
    return path


def cmd_queue_add(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    branch = working_run(repo, load_state(repo))  # 走行のあいだに積む（本線では積まない）
    base = own_dir(repo)
    qid = queue_id(args.kind, args.subject, args.unit or "")
    if qid in queue_items(queue_events(repo, args.kind, base)):
        print(f"exists {qid}")
        return 0
    if args.kind == "decision" and not args.candidate:
        raise InputError("判断待ちには候補（--candidate）を 1 つ以上つけてください")
    event = {
        "op": "add",
        "id": qid,
        "kind": args.kind,
        "subject": args.subject,
        "candidates": args.candidate,
        "recommendation": args.recommend or "",
        "evidence": args.evidence,
        "unit": args.unit or "",
        "run": branch,
        "at": now_iso(),
    }
    append_event(base, args.kind, event)
    print(qid)
    return 0


def cmd_queue_resolve(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    kind = next((k for k, pre in QUEUE_PREFIX.items() if args.id.startswith(pre + "-")), "")
    if not kind:
        raise InputError(f"キューの ID ではありません: {args.id}")
    base = own_dir(repo)
    items = queue_items(queue_events(repo, kind, base))
    if args.id not in items:
        raise InputError(f"キューにありません: {args.id}")
    if items[args.id]["resolution"] is not None:
        raise InputError(f"もう決着しています: {args.id}")
    append_event(base, kind, {"op": "resolve", "id": args.id, "choice": args.choice, "by": args.by, "at": now_iso()})
    print(f"resolved {args.id}")
    return 0


def cmd_queue_list(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    path = write_queue_list(repo)
    print(f"wrote {path.relative_to(repo)}")
    return 0


# ---- 項目の ID と参照の解決（#43） ---------------------------------------------------------------


def make_id(kind: str, part: str, key: str) -> str:
    if kind not in ID_KINDS:
        raise InputError(f"ID の種類は {', '.join(sorted(ID_KINDS))} のどれかです: {kind}")
    if not NAME_RE.match(part):
        raise InputError(f"区画の名前は英小文字・数字・ハイフンにしてください: {part}")
    norm = " ".join(key.split())  # 空白の揺れで ID が変わらないように
    if not norm:
        raise InputError("ID の鍵が空です")
    digest = hashlib.sha256(f"{kind}\n{part}\n{norm}".encode()).hexdigest()[:10]
    return f"{ID_KINDS[kind]}-{part}-{digest}"


def front_matter(text: str) -> tuple[dict[str, object], int]:
    """Markdown の先頭の front-matter（--- で囲んだ部分）から、平らな key: value と一覧だけを読む。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, 0
    data: dict[str, object] = {}
    key = ""
    for n, line in enumerate(lines[1:], 2):
        if line.strip() == "---":
            return data, n
        m = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):\s*(.*)$", line)
        if m:
            key, value = m.group(1), m.group(2).split(" #", 1)[0].strip()
            if value.startswith("[") and value.endswith("]"):
                data[key] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
            elif value:
                data[key] = value.strip("'\"")
            else:
                data[key] = []
            continue
        m = re.match(r"^\s+-\s+(.*)$", line)
        if m and key and isinstance(data.get(key), list):
            data[key].append(m.group(1).split(" #", 1)[0].strip().strip("'\""))  # type: ignore[union-attr]
    return {}, 0


def as_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)] if value else []


def check_ids(repo: Path) -> list[str]:
    """ID の形・重複・参照の解決を調べ、問題を `場所: 内容` で返す（G-AIK-DERIVED を広げたもの）。"""
    problems: list[str] = []
    defined: dict[str, str] = {}

    def define(ident: str, where: str) -> None:
        if not ID_RE.match(ident):
            problems.append(f"{where}: ID の形が違います: {ident}")
        if ident in defined:
            problems.append(f"{where}: ID が {defined[ident]} と重複しています: {ident}")
        else:
            defined[ident] = where

    facts: set[str] = set()
    ledger = repo / "facts" / "ledger.jsonl"
    if ledger.is_file():
        for n, line in enumerate(ledger.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                ident = str(json.loads(line).get("id", ""))
                define(ident, f"facts/ledger.jsonl:{n}")
                facts.add(ident)
    units: set[str] = set()
    units_file = repo / UNITS_FILE
    if units_file.is_file():
        for n, line in enumerate(units_file.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                ident = str(json.loads(line).get("id", ""))
                define(ident, f"{UNITS_FILE}:{n}")
                units.add(ident)
    docs: list[tuple[str, dict[str, object], str]] = []
    for folder in ("ai-knowledge", "human-knowledge"):
        for path in sorted((repo / folder).rglob("*.md")):
            rel = path.relative_to(repo).as_posix()
            text = path.read_text(encoding="utf-8")
            meta, _ = front_matter(text)
            if meta.get("id"):
                define(str(meta["id"]), rel)
            docs.append((rel, meta, text))
    for rel, meta, text in docs:
        for ref in as_list(meta.get("derived-from")):
            if ref not in facts:
                problems.append(f"{rel}: derived-from の事実が台帳にありません: {ref}")
        for ref in as_list(meta.get("units")):
            if ref not in units:
                problems.append(f"{rel}: 確認の単位が {UNITS_FILE} にありません: {ref}")
        for n, line in enumerate(text.splitlines(), 1):
            for ref in REF_RE.findall(line):
                if ref not in defined:
                    problems.append(f"{rel}:{n}: [[{ref}]] の参照先がありません")
    for path in sorted((repo / "review").glob("*.jsonl")):
        if path.name == Path(UNITS_FILE).name:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            unit = json.loads(line).get("unit") if line.strip() else None
            if unit and unit not in units:
                problems.append(f"review/{path.name}:{n}: 確認の単位が {UNITS_FILE} にありません: {unit}")
    return problems


def cmd_id(args: argparse.Namespace) -> int:
    print(make_id(args.kind, args.part, args.key))
    return 0


def cmd_check_ids(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    problems = check_ids(repo)
    for p in problems:
        print(p)
    if not problems:
        print("ok ID は一意で、参照はすべて解決する")
    return 1 if problems else 0


# ---- 引数 -----------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="atlas_run.py", description="コードベース調査ワークフローの入口（調査ランナー）")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    def with_repo(sp: argparse.ArgumentParser) -> argparse.ArgumentParser:
        sp.add_argument("--repo", help="調査リポジトリ（既定: いまのディレクトリ）")
        return sp

    i = sub.add_parser("init", help="調査リポジトリを作り、初期化 1 段目の解析用ブランチを切る")
    i.add_argument("source", help="解析対象（git の作業ツリー。読むだけ）")
    i.add_argument("name", help="名前（英小文字・数字・ハイフン）")
    i.add_argument("--repo", help="調査リポジトリの置き場（既定: 解析対象の隣の <source>-atlas）")
    i.add_argument("--model", help="使うモデル（実行記録に残す）")
    i.set_defaults(func=cmd_init)

    s = with_repo(sub.add_parser("start", help="本線から解析用ブランチを切って走行を始める"))
    s.add_argument("kind", choices=KINDS)
    s.add_argument("--model")
    s.set_defaults(func=cmd_start)

    a = with_repo(sub.add_parser("approve-plan", help="人が調査計画を承認した記録を書く（plan の走行で）"))
    a.add_argument("--by", required=True, help="承認した人")
    a.set_defaults(func=cmd_approve_plan)

    m = with_repo(sub.add_parser("milestone", help="ゲートに合格した分を本線へ取り込む"))
    m.add_argument("--note")
    m.set_defaults(func=cmd_milestone)

    with_repo(sub.add_parser("finish", help="走行を終えて本線へ取り込む")).set_defaults(func=cmd_finish)

    ab = with_repo(sub.add_parser("abandon", help="走行を取りやめる（ブランチは残す）"))
    ab.add_argument("--reason", required=True)
    ab.set_defaults(func=cmd_abandon)

    with_repo(sub.add_parser("status", help="走行の状態")).set_defaults(func=cmd_status)
    with_repo(sub.add_parser("check-mainline", help="本線に許していないコミットが無いか")).set_defaults(
        func=cmd_check_mainline
    )

    sh = sub.add_parser("shard", help="並列の区画")
    shs = sh.add_subparsers(dest="shard_cmd", required=True)
    sa = with_repo(shs.add_parser("add", help="区画ごとに git worktree を割り当てる"))
    sa.add_argument("shards", nargs="+")
    sa.set_defaults(func=cmd_shard_add)
    with_repo(shs.add_parser("merge", help="区画を取り込み、台帳と index.json を組み立てる")).set_defaults(
        func=cmd_shard_merge
    )

    k = with_repo(sub.add_parser("ask", help="Claude Code を非対話で呼ぶ（読み取りの道具だけ）"))
    k.add_argument("--prompt-file", help="渡す指示（--unit-file のときは本文の前に置く）")
    k.add_argument(
        "--unit-file", help="単位の定義（JSON）。文脈・入力指紋・構造化出力・項目の組み立てを行う（#14・#15・#17）"
    )
    k.add_argument("--add-dir", action="append", default=[], help="ほかに読ませるディレクトリ（構成ビューなど）")
    k.add_argument("--model")
    k.add_argument("--unit", help="単位の名前（利用量を runs/<走行>/units.jsonl に記録し、二重に作らない）")
    k.add_argument("--redo", action="store_true", help="終わった単位を作り直す")
    k.add_argument("--context-sha256", help="渡した文脈のハッシュ（#17）")
    k.add_argument("--input-fingerprint", help="単位の入力指紋（#14）")
    k.set_defaults(func=cmd_ask)

    rs = with_repo(sub.add_parser("resume", help="止まった走行を続きから"))
    rs.add_argument("--now", action="store_true", help="利用枠の戻る時刻を待たずに試す")
    rs.set_defaults(func=cmd_resume)

    un = sub.add_parser("units", help="単位の進み具合")
    uns = un.add_subparsers(dest="units_cmd", required=True)
    up = with_repo(uns.add_parser("pending", help="計画した単位のうち、終わっていないもの"))
    up.add_argument("--plan", required=True, help="単位の名前を 1 行に 1 つ書いたファイル")
    up.set_defaults(func=cmd_units_pending)
    with_repo(uns.add_parser("report", help="単位の数と利用量の集計")).set_defaults(func=cmd_units_report)
    uo = with_repo(uns.add_parser("order", help="前置きが同じ単位を続けて並べる"))
    uo.add_argument("--specs", required=True, help="単位の定義（*.json）を置いたディレクトリ")
    uo.set_defaults(func=cmd_units_order)

    q = sub.add_parser("queue", help="判断待ち・未検証のキュー")
    qs = q.add_subparsers(dest="queue_cmd", required=True)
    qa = with_repo(qs.add_parser("add", help="項目を積む（走行のあいだに）"))
    qa.add_argument("kind", choices=sorted(QUEUE_FILES))
    qa.add_argument("--subject", required=True, help="決めること・確かめること")
    qa.add_argument("--candidate", action="append", default=[], help="候補（判断待ちは 1 つ以上）")
    qa.add_argument("--recommend", help="おすすめ")
    qa.add_argument("--evidence", action="append", default=[], help="根拠（path:line など）")
    qa.add_argument("--unit")
    qa.set_defaults(func=cmd_queue_add)
    qr = with_repo(qs.add_parser("resolve", help="人が決めた内容を記録する"))
    qr.add_argument("id")
    qr.add_argument("--choice", required=True)
    qr.add_argument("--by", required=True)
    qr.set_defaults(func=cmd_queue_resolve)
    with_repo(qs.add_parser("list", help="一覧を queue/README.md に作る")).set_defaults(func=cmd_queue_list)

    ident = sub.add_parser("id", help="項目の ID を決定的に作る")
    ident.add_argument("kind", choices=sorted(ID_KINDS))
    ident.add_argument("--part", default="all", help="区画（#23 の安定した区画名。分けないときは all）")
    ident.add_argument("--key", required=True, help="鍵（例: module:src/pay、fact:src/pay/charge.c:charge）")
    ident.set_defaults(func=cmd_id)
    with_repo(sub.add_parser("check-ids", help="ID の重複と参照の解決")).set_defaults(func=cmd_check_ids)
    return p


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        return args.func(args)
    except InputError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
