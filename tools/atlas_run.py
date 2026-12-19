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
  ask           Claude Code を非対話で呼ぶ（空の作業ディレクトリ・読み取りの道具だけ）

終了コード: 0 = 成功 / 1 = 検出あり（check-mainline） / 2 = 入力の不備・前提を満たさない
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
from atlas_graph import native_path, read_gate_config  # noqa: E402

VERSION = "0.1.0"
CONFIG_FILE = "atlas.config.env"
KINDS = ("setup", "plan", "explore", "update", "audit")
LOCK_FILE = "00-setup/configurations.lock.json"
PLAN_FILE = "01-plan/plan.md"
APPROVAL_FILE = "01-plan/plan-approval.json"
SKELETON_DIRS = ("00-setup", "01-plan", "facts", "ai-knowledge", "human-knowledge", "review", "runs")
SHARD_DIR = ".atlas-shards"
STATE_FILE = "atlas-state.json"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SHARD_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
DEFAULT_MAINLINE_PATHS = "review/"
DEFAULT_ALLOWED_TOOLS = "Read Grep Glob"
MERGE_MESSAGE_RE = re.compile(r"^atlas: (milestone|finish) run/[a-z0-9-]+/")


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
- 本線に直接コミットしてよいのは `review/`（確認台帳）だけです。`atlas_run.py check-mainline` が検査します。
- 人を待つのは初期化の 2 段（`00-setup/` の構成の確定、`01-plan/` の計画のレビュー）だけです。

| 置き場 | 中身 |
|--------|------|
| `00-setup/` | 断面・構成の候補と確定（`configurations.lock.json`） |
| `01-plan/` | 調査計画（`plan.md`）と承認の記録（`plan-approval.json`） |
| `facts/` | 事実の台帳（2 系統の正本） |
| `ai-knowledge/` | AI 用のナレッジ（`index.json` は統合のときに決定的に組み立てる） |
| `human-knowledge/` | 人間用のナレッジ |
| `review/` | 確認台帳（追記だけ） |
| `runs/` | 走行ごとの記録 |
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
    (repo / ".gitignore").write_text(f"/{SHARD_DIR}/\n/.atlas-work/\n", encoding="utf-8", newline="\n")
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


def assemble(repo: Path) -> list[str]:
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
    ai_root = repo / "ai-knowledge"
    index = [
        {"path": p.relative_to(ai_root).as_posix(), "sha256": sha256_file(p)}
        for p in sorted(ai_root.rglob("*"))
        if p.is_file() and p.name not in ("index.json", ".gitkeep")
    ]
    write_json(ai_root / "index.json", index)
    shutil.rmtree(shards_root)
    return shards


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
    merged = assemble(repo)
    git(repo, "add", "-A", "facts", "ai-knowledge", "shards")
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
    argv = [*exe, "-p", "--output-format", "json", "--permission-mode", "dontAsk"]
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


def cmd_ask(args: argparse.Namespace) -> int:
    repo = find_repo(Path.cwd() if args.repo is None else Path(args.repo))
    cfg = load_config(repo)
    working_run(repo, load_state(repo))  # 本線では呼ばない
    prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    source = Path(native_path(cfg["SOURCE_PATH"])).resolve()
    add_dirs = [source, repo, *(Path(d).resolve() for d in args.add_dir)]
    for d in add_dirs:
        reason = unsafe_reason(d)
        if reason:
            raise InputError(f"{reason}。確認なしに走りうるので、ここを読ませて呼びません")
    env = dict(os.environ)
    if cfg.get("ATLAS_AUTH", "subscription") != "api":
        env.pop("ANTHROPIC_API_KEY", None)  # プランで動かすときに、API キーへ黙って切り替わらないように
    with tempfile.TemporaryDirectory(prefix="atlas-session-") as workdir:
        proc = subprocess.run(
            claude_argv(cfg, add_dirs, args.model or ""),
            cwd=workdir,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
    sys.stdout.write(proc.stdout)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
    return proc.returncode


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
    k.add_argument("--prompt-file", required=True)
    k.add_argument("--add-dir", action="append", default=[], help="ほかに読ませるディレクトリ（構成ビューなど）")
    k.add_argument("--model")
    k.set_defaults(func=cmd_ask)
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
