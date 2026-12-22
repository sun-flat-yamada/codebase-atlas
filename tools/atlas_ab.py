#!/usr/bin/env python3
"""atlas_ab.py — 新しい手法の取り込みを、固定の題材で A/B を走らせて比べる（#30。採点の形は #34 の軸 3 と共有）。

題材の断面・問題の集合・採点を固定したファイル（問題ファイル）にし、方式 A と B を同じ条件で走らせて表を出す。
方式は「問題 1 つを標準入力の JSON で受け取り、答えを標準出力の JSON で返すコマンド」で、このツールは
モデルを呼ばない（呼ぶのは方式のコマンド。たとえば atlas_run.py ask や claude -p を包んだもの）。

採点は機械で採れる指標を主にする（LLM の採点は方式の外で補助に足す）:
  files_recall_at_k   正解の変更対象ファイルのうち、答えの上位 K 件に入った割合
  symbols_f1          正解の記号と答えの記号の F1
  presence_match      構成の条件（presence）が一致したか（空白を詰めて比べる）
  gate_pass           方式が報告したゲートの結果（無ければ数えない）
利用量（入力・出力・キャッシュの読み書きのトークン、費用の見積もり、所要時間）は方式の答えの usage から取る。

キャッシュで後に走らせた方が有利にならないよう、問題ごとの方式の順番は種から決まる並べ替えで入れ替え、
キャッシュから読んだトークンは別に集計する。A と A（同じ方式を 2 つの名前で）を走らせると物差しの揺れが分かる。

問題ファイル（JSON）:
  {"subject": {"name": "...", "commit": "<断面>"}, "k": 10,
   "questions": [{"id": "Q1", "prompt": "...", "answer": {"files": [...], "symbols": [...], "presence": "..."}}]}
方式ファイル（JSON）:
  {"arms": {"A": {"cmd": ["python3", "arm_a.py"]}, "B": {"cmd": [...], "env": {"X": "1"}}}}
方式のコマンドが受け取るもの: {"id", "prompt", "subject", "arm", "repeat"}（正解は渡さない）
方式のコマンドが返すもの: {"files": [...順位順...], "symbols": [...], "presence": "...", "gate": true|false,
                         "usage": {"input_tokens", "output_tokens", "cache_read_input_tokens",
                                   "cache_creation_input_tokens", "cost_usd"}}

サブコマンド:
  run     問題ファイルと方式ファイルで走らせ、結果を results.jsonl に追記する（同じ問題・方式・回は走らせ直さない。
          方式の cmd か env を変えたら、別の方式として走らせ直す）
  report  results.jsonl から方式ごとの平均と差の表（Markdown か JSON）を出す

終了コード: 0 = 問題なし / 1 = 失敗した走行がある / 2 = 入力の不備
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_unit  # noqa: E402

SCORES = ("files_recall_at_k", "symbols_f1", "presence_match", "gate_pass")
USAGE = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "cost_usd")


class InputError(Exception):
    pass


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise InputError(f"{path} を読めません: {e}") from e


def load_problems(path: Path) -> dict:
    data = load_json(path)
    qs = data.get("questions")
    if not isinstance(qs, list) or not qs:
        raise InputError(f"{path}: questions が空です")
    seen: set[str] = set()
    for q in qs:
        if not {"id", "prompt", "answer"} <= set(q):
            raise InputError(f"{path}: 問題には id・prompt・answer が要ります: {q.get('id', q)}")
        if q["id"] in seen:
            raise InputError(f"{path}: 問題の id が重複しています: {q['id']}")
        seen.add(q["id"])
    if int(data.get("k", 10)) < 1:
        raise InputError(f"{path}: k は 1 以上です")
    return data


def load_arms(path: Path) -> dict[str, dict]:
    arms = load_json(path).get("arms")
    if not isinstance(arms, dict) or len(arms) < 2:
        raise InputError(f"{path}: arms に方式を 2 つ以上書いてください（A と A でもよい）")
    for name, arm in arms.items():
        if not isinstance(arm.get("cmd"), list) or not arm["cmd"]:
            raise InputError(f"{path}: 方式 {name} の cmd は引数のリストです")
    return arms


def problems_sha(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def arm_sha(arm: dict) -> str:
    """方式の定義（cmd と env）のハッシュ。名前が同じでも、定義を変えたら別の方式として扱う（#208）。

    方式のスクリプトの中身は見ない。中身を変えたら、cmd の引数か env に版を書いて区別する。
    """
    env = {str(k): str(v) for k, v in (arm.get("env") or {}).items()}
    text = json.dumps({"cmd": arm["cmd"], "env": env}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def arm_order(arms: list[str], qid: str, repeat: int, seed: str) -> list[str]:
    """問題と回ごとに、種から決まる順番。同じ入力なら同じ順番で、問題によって先に走る方式が変わる。"""
    return sorted(arms, key=lambda a: hashlib.sha256(f"{seed}\0{qid}\0{repeat}\0{a}".encode()).hexdigest())


def norm_presence(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def score(answer: dict, got: dict, k: int) -> dict:
    """1 問の採点。正解に無い項目（たとえば presence を問わない問題）は None にして平均から外す。"""
    out: dict = dict.fromkeys(SCORES)
    want_files = list(dict.fromkeys(answer.get("files") or []))
    if want_files:
        top = set(list(dict.fromkeys(got.get("files") or []))[:k])
        out["files_recall_at_k"] = sum(f in top for f in want_files) / len(want_files)
    want_syms = set(answer.get("symbols") or [])
    if want_syms:
        got_syms = set(got.get("symbols") or [])
        hit = len(want_syms & got_syms)
        p = hit / len(got_syms) if got_syms else 0.0
        r = hit / len(want_syms)
        out["symbols_f1"] = 2 * p * r / (p + r) if p + r else 0.0
    if "presence" in answer:
        out["presence_match"] = 1.0 if norm_presence(answer["presence"]) == norm_presence(got.get("presence")) else 0.0
    if isinstance(got.get("gate"), bool):
        out["gate_pass"] = 1.0 if got["gate"] else 0.0
    return out


def read_results(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def run_arm(arm: dict, payload: dict, timeout: float) -> tuple[dict | None, str, float]:
    env = {**os.environ, **{str(k): str(v) for k, v in (arm.get("env") or {}).items()}}
    start = time.monotonic()
    try:
        proc = subprocess.run(
            arm["cmd"],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",  # 1 バイトの文字化けで、走行全体を止めない
            env=env,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"{type(e).__name__}: {e}", time.monotonic() - start
    elapsed = time.monotonic() - start
    if proc.returncode != 0:
        return None, f"exit {proc.returncode}: {proc.stderr.strip()[-500:]}", elapsed
    try:
        got = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        return None, f"答えが JSON ではありません: {e}", elapsed
    if not isinstance(got, dict):
        return None, "答えは JSON のオブジェクトです", elapsed
    return got, "", elapsed


def cmd_run(args: argparse.Namespace) -> int:
    problems = load_problems(Path(args.problems))
    arms = load_arms(Path(args.arms))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sha = problems_sha(problems)
    done = {
        (r["question"], r["arm"], r["repeat"], r.get("arm_sha256"))  # 定義の分からない前の版の記録は使い回さない
        for r in read_results(out)
        if r.get("problems_sha256") == sha and r.get("status") == "done"
    }
    shas = {name: arm_sha(arm) for name, arm in arms.items()}
    k = int(problems.get("k", 10))
    failed = 0
    with out.open("a", encoding="utf-8", newline="\n") as log:
        for repeat in range(1, args.repeats + 1):
            for q in problems["questions"]:
                for position, name in enumerate(arm_order(list(arms), q["id"], repeat, args.seed), 1):
                    if (q["id"], name, repeat, shas[name]) in done:
                        continue
                    payload = {
                        "id": q["id"],
                        "prompt": q["prompt"],
                        "subject": problems.get("subject", {}),
                        "arm": name,
                        "repeat": repeat,
                    }
                    got, error, elapsed = run_arm(arms[name], payload, args.timeout)
                    usage = (got or {}).get("usage") or {}
                    record = {
                        "question": q["id"],
                        "arm": name,
                        "repeat": repeat,
                        "position": position,  # その問題で何番目に走らせたか（キャッシュの影響を見る）
                        "status": "done" if got is not None else "failed",
                        "error": error,
                        "scores": score(q["answer"], got, k) if got is not None else dict.fromkeys(SCORES),
                        "usage": {u: usage.get(u) for u in USAGE},
                        "elapsed_s": round(elapsed, 3),
                        "problems_sha256": sha,
                        "arm_sha256": shas[name],
                        "seed": args.seed,
                    }
                    failed += got is None
                    log.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
                    log.flush()
                    print(f"{record['status']}\t{q['id']}\t{name}\t#{repeat}", file=sys.stderr)
    return 1 if failed else 0


def mean(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


def summarize(records: list[dict]) -> dict:
    """方式ごとの平均。採点は答えた問題だけ、利用量は報告があった回だけで平均する。"""
    arms: dict[str, dict] = {}
    for name in sorted({r["arm"] for r in records}):
        mine = [r for r in records if r["arm"] == name]
        ok = [r for r in mine if r["status"] == "done"]
        row: dict = {"runs": len(mine), "failed": len(mine) - len(ok)}
        for s in SCORES:
            row[s] = mean([r["scores"].get(s) for r in ok])
        for u in USAGE:
            row[u] = mean([r["usage"].get(u) for r in ok])
        row["elapsed_s"] = mean([r["elapsed_s"] for r in ok])
        # 先に走らせた回と後に走らせた回のキャッシュ読み込みの差（順番の影響の目安）
        row["cache_read_first"] = mean([r["usage"].get("cache_read_input_tokens") for r in ok if r["position"] == 1])
        row["cache_read_later"] = mean([r["usage"].get("cache_read_input_tokens") for r in ok if r["position"] > 1])
        arms[name] = row
    return arms


def current_arms(records: list[dict], arms: dict[str, dict] | None = None) -> tuple[list[dict], dict[str, int]]:
    """方式ごとに、1 つの定義の記録だけを残す。(残した記録, 方式 → 外した記録の数)

    arms があればその定義、無ければ最後に記録した定義。定義を元に戻したときは、前の結果を使い回して記録が増えないので、
    最後の記録はいまの定義とは限らない。いまの方式ファイルを渡せば間違えない。
    """
    if arms is None:
        latest = {r["arm"]: r.get("arm_sha256") for r in records}
    else:
        latest = {name: arm_sha(arm) for name, arm in arms.items()}
    kept = [r for r in records if r["arm"] in latest and r.get("arm_sha256") == latest[r["arm"]]]
    dropped: dict[str, int] = {}
    for r in records:
        if r["arm"] not in latest or r.get("arm_sha256") != latest[r["arm"]]:
            dropped[r["arm"]] = dropped.get(r["arm"], 0) + 1
    return kept, dropped


def value_of(record: dict, key: str) -> float | None:
    if key == "elapsed_s":
        return record["elapsed_s"]
    return record["scores"].get(key) if key in SCORES else record["usage"].get(key)


def diff(records: list[dict], a: str, b: str) -> tuple[dict, dict]:
    """(b − a の平均, 比べた組の数)。両方の方式が答えた同じ問題・同じ回だけで比べる（#208）。

    方式ごとの平均どうしを引くと、難しい問題で失敗した方式が良く見える。A と A の差は物差しの揺れの大きさ。
    """
    by = {
        n: {(r["question"], r["repeat"]): r for r in records if r["arm"] == n and r["status"] == "done"} for n in (a, b)
    }
    both = sorted(set(by[a]) & set(by[b]))
    out, pairs = {}, {"answered": len(both)}
    for key in (*SCORES, *USAGE, "elapsed_s"):
        rows = [(value_of(by[a][q], key), value_of(by[b][q], key)) for q in both]
        gaps = [y - x for x, y in rows if x is not None and y is not None]
        out[key], pairs[key] = mean(gaps), len(gaps)
    return out, pairs


def fmt(v: object) -> str:
    return "—" if v is None else str(v)


def gap(value: object, pairs: dict[str, int], key: str) -> str:
    """差の欄。値を返した組が、両方が答えた組より少なければ、その数も書く。"""
    return fmt(value) + (f"（{pairs[key]} 組）" if value is not None and pairs[key] != pairs["answered"] else "")


def cmd_report(args: argparse.Namespace) -> int:
    records = read_results(Path(args.results))
    if args.problems_sha256:
        records = [r for r in records if r.get("problems_sha256") == args.problems_sha256]
    if not records:
        raise InputError(f"{args.results} に結果がありません")
    shas = sorted({r.get("problems_sha256") for r in records})
    if len(shas) > 1:
        raise InputError(f"問題ファイルの版が混ざっています（--problems-sha256 で選ぶ）: {', '.join(shas)}")
    records, dropped = current_arms(records, load_arms(Path(args.arms)) if args.arms else None)
    which = "--arms" if args.arms else "最後の記録（いまの定義を使うなら --arms を渡す）"
    for name, n in sorted(dropped.items()):
        print(f"方式 {name} の、{which} と違う定義で走らせた記録 {n} 件は使いません", file=sys.stderr)
    if not records:
        raise InputError(f"{args.arms} の定義で走らせた結果がありません")
    summary = summarize(records)
    names = list(summary)
    base = args.base or names[0]
    if base not in summary:
        raise InputError(f"方式 {base} の結果がありません")
    compared = {n: diff(records, base, n) for n in names if n != base}
    diffs = {n: d for n, (d, _) in compared.items()}
    pairs = {n: p for n, (_, p) in compared.items()}
    if args.format == "json":
        report = {"problems_sha256": shas[0], "base": base, "arms": summary, "diff_from_base": diffs, "pairs": pairs}
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    cols = ["runs", "failed", *SCORES, *USAGE, "elapsed_s", "cache_read_first", "cache_read_later"]
    lines = [f"問題ファイル: `{shas[0][:12]}`　基準: {base}", "", "| 方式 | " + " | ".join(cols) + " |"]
    lines.append("|" + "---|" * (len(cols) + 1))
    lines += [f"| {n} | " + " | ".join(fmt(summary[n][c]) for c in cols) + " |" for n in names]
    if diffs:
        dcols = [*SCORES, *USAGE, "elapsed_s"]
        lines += [
            "",
            f"基準（{base}）との差（両方が答えた同じ問題・同じ回の組で比べる）",
            "",
            "| 方式 | 組 | " + " | ".join(dcols) + " |",
        ]
        lines.append("|" + "---|" * (len(dcols) + 2))
        lines += [
            f"| {n} | {pairs[n]['answered']} | " + " | ".join(gap(d[c], pairs[n], c) for c in dcols) + " |"
            for n, d in diffs.items()
        ]
    print("\n".join(lines))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="固定の題材で方式を走らせ、結果を追記する")
    r.add_argument("--problems", required=True, help="問題ファイル（JSON）")
    r.add_argument("--arms", required=True, help="方式ファイル（JSON）")
    r.add_argument("--out", required=True, help="結果（JSON Lines。追記）")
    r.add_argument("--repeats", type=int, default=1, help="同じ問題を走らせる回数")
    r.add_argument("--seed", default="atlas-ab", help="方式の順番を決める種")
    r.add_argument("--timeout", type=float, default=3600.0, help="1 回の上限（秒）")
    r.set_defaults(func=cmd_run)
    rp = sub.add_parser("report", help="方式ごとの平均と差の表")
    rp.add_argument("--results", required=True)
    rp.add_argument("--arms", help="方式ファイル（JSON）。この定義で走らせた記録を使う（既定は最後に記録した定義）")
    rp.add_argument("--base", help="差の基準にする方式（既定は名前順の最初）")
    rp.add_argument("--problems-sha256", help="この版の問題ファイルの結果だけを使う")
    rp.add_argument("--format", choices=("md", "json"), default="md")
    rp.set_defaults(func=cmd_report)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "repeats", 1) < 1:
        print("--repeats は 1 以上です", file=sys.stderr)
        return 2
    try:
        return args.func(args)
    except InputError as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    atlas_unit.utf8_stdio()
    sys.exit(main())
