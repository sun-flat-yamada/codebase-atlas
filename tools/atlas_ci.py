"""atlas_ci.py — 解析対象の CI に置く雛形のための、決定的な部品（#114・#115）。

- PR のコメント: ``review map`` の結果から、PR に貼るコメントを作る（同じ差分と台帳から同じコメント）。
- PR のコメントでの確認: レビュー担当が PR に書いた ``/atlas-review <単位> <状態> ...`` の行を読み取る。
  ボットの書いたコメントは読まない。記録は確認した人の名前（``github:<login>``）で、``via`` に ``pr:#<番号>`` を書く。
- 確認・否認の率: 台帳の人の記録を、どこで確認したか（via の種類）ごとに数える（生成の改善に戻す材料）。

LLM は呼ばない。CI の雛形（ci-templates/）は、ここと atlas_run.py のコマンドだけを使う。
"""

from __future__ import annotations

import json
import re

import atlas_review

COMMENT_MARKER = "<!-- codebase-atlas:review-map -->"
# PR の head がいつからそのコミットかの印（ジョブがコメントに足す）。後から積まれたコミットを見分ける（#174）
HEAD_RE = re.compile(r"^<!-- codebase-atlas:head (?P<sha>[0-9a-f]{40}) since (?P<since>[0-9TZ:-]+) -->$", re.M)
COMMAND = "/atlas-review"
COMMAND_RE = re.compile(r"^\s*/atlas-review(?:\s+(?P<rest>.*))?$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
LOGIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*$")
PERSON_STATUSES = ("confirmed", "corrected", "disputed", "not_applicable")
# 確認を受け付ける書き手（GitHub の author_association）。公開リポジトリでは誰でもコメントできるため
TRUSTED_ASSOCIATIONS = ("OWNER", "MEMBER", "COLLABORATOR")
TEMPLATE_NAME_PLACEHOLDER = "__ATLAS_NAME__"
TEMPLATE_BRANCH_PLACEHOLDER = "__ATLAS_MAINLINE__"


def render_map_comment(result: dict) -> str:
    """``review map`` の結果を、PR に貼るコメントにする。印（COMMENT_MARKER）で前のコメントを見つけて置き換える。"""
    lines = [
        COMMENT_MARKER,
        "## codebase-atlas: この変更で確認をお願いしたい単位",
        "",
        atlas_review.render_map(result).rstrip("\n"),
        "",
    ]
    if result["units"]:
        lines += [
            "確認したら、この PR にコメントで 1 行ずつ書いてください。"
            "マージのときに確認の台帳へ、あなたの名前で記録します:",
            "",
            "```",
            f"{COMMAND} <単位> confirmed [一言]",
            f"{COMMAND} <単位> corrected <どう直したか>",
            f"{COMMAND} <単位> disputed <{'|'.join(atlas_review.ACTIONS)}> <理由>",
            f"{COMMAND} <単位> not_applicable <{'|'.join(atlas_review.JUSTIFICATIONS)}> [一言]",
            "```",
            "",
        ]
    return "\n".join(lines)


def is_bot(comment: dict) -> bool:
    user = comment.get("user") or {}
    login = str(user.get("login", ""))
    return user.get("type") == "Bot" or login.endswith("[bot]")


def parse_command(rest: str) -> tuple[dict | None, str]:
    """``/atlas-review`` の後ろ（単位・状態・残り）を、record の欄にする。合わなければ (None, 理由)。"""
    words = rest.split()
    if len(words) < 2:
        return None, f"{COMMAND} <単位> <状態> ... の形で書きます"
    unit, status, tail = words[0], words[1], words[2:]
    if status not in PERSON_STATUSES:
        return None, f"状態は {'・'.join(PERSON_STATUSES)} のどれかです: {status}"
    fields: dict = {"unit": unit, "status": status, "justification": None, "notes": None, "action": None}
    if status == "disputed":
        if not tail or tail[0] not in atlas_review.ACTIONS:
            return None, f"否認には対処（{'|'.join(atlas_review.ACTIONS)}）と理由を書きます"
        fields["action"], tail = tail[0], tail[1:]
        if not tail:
            return None, "否認には理由を書きます"
    if status == "not_applicable":
        if not tail or tail[0] not in atlas_review.JUSTIFICATIONS:
            return None, f"対象外には理由（{'|'.join(atlas_review.JUSTIFICATIONS)}）を書きます"
        fields["justification"], tail = tail[0], tail[1:]
    if status == "corrected" and not tail:
        return None, "修正して確認には、どう直したかを書きます"
    fields["notes"] = " ".join(tail) or None
    return fields, ""


def load_comments(text: str) -> list[dict]:
    """コメントの JSON。配列 1 つのほか、``gh api --paginate`` が出す配列の連なりや、1 行 1 件の形も読む。"""
    decoder = json.JSONDecoder()
    out: list[dict] = []
    pos = 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            return out
        value, pos = decoder.raw_decode(text, pos)
        values = value if isinstance(value, list) else [value]
        if not all(isinstance(v, dict) for v in values):
            raise ValueError("コメントは JSON のオブジェクトです")
        out += values


def head_since(comments: list[dict], head: str) -> str:
    """マージした head が PR に積まれた時刻（ジョブがボットのコメントに残した印）。無ければ空。"""
    for c in comments:
        body = str(c.get("body") or "")
        if is_bot(c) and body.startswith(COMMENT_MARKER):
            for m in HEAD_RE.finditer(body):
                if m.group("sha") == head:
                    return m.group("since")
    return ""


def written_at(comment: dict) -> str:
    """書いた時刻。PR のレビュー（pulls/<番号>/reviews）は created_at の代わりに submitted_at を持つ。"""
    return str(comment.get("created_at") or comment.get("submitted_at") or "")


def saw_head(comment: dict, head: str, since: str) -> bool:
    """コメントがマージした head を見て書かれたか。レビューは見たコミット（commit_id）を、ほかは時刻を比べる。"""
    if comment.get("commit_id"):
        return comment["commit_id"] == head
    return bool(since) and written_at(comment) >= since


def parse_comments(
    comments: list[dict],
    pr: int,
    trusted: tuple[str, ...] | None = TRUSTED_ASSOCIATIONS,
    head: str = "",
    merged_at: str = "",
) -> tuple[list[dict], list[str], dict[str, int]]:
    """PR のコメント（GitHub の issue comments と、PR のレビューの JSON）から確認の行を取り出す。

    head: マージした PR の head。渡すと、そのコミットが積まれる前に書かれた行は記録しない（見ていない変更を確認した
    ことにしない。#174）。マージ（merged_at）の後に書いた行は、マージされた中身を見たものとして受け付ける。

    trusted: 受け付ける author_association。None ならすべて。
    返り値: (記録する欄の list, 読めなかった行, 読み飛ばしたコメントの数 {"bot", "untrusted"})。
    欄には reviewer（github:<login>）・at（コメントを書いた時刻）・via（pr:#<番号>）を添える。
    コメントの時刻・ID の順、コメントの中は行の順。コードブロックの中の行は読まない（書き方の例を拾わない）。
    """
    out: list[dict] = []
    problems: list[str] = []
    stale: list[tuple[str, str, str]] = []  # (書いた人, 単位, 知らせ)
    ignored = {"bot": 0, "untrusted": 0}
    since = head_since(comments, head) if head else ""
    for c in sorted(comments, key=lambda c: (written_at(c), int(c.get("id") or 0))):
        if c.get("state") in ("PENDING", "DISMISSED"):  # 出していないレビュー・取り下げられたレビュー
            continue
        if is_bot(c):
            ignored["bot"] += 1
            continue
        if trusted is not None and c.get("author_association") not in trusted:
            if any(COMMAND_RE.match(x) for x in str(c.get("body") or "").splitlines()):
                ignored["untrusted"] += 1
            continue
        login = str((c.get("user") or {}).get("login", ""))
        where = f"コメント {c.get('id', '?')}（{login or '名前なし'}）"
        fenced = False
        for n, line in enumerate(str(c.get("body") or "").splitlines(), 1):
            if FENCE_RE.match(line):
                fenced = not fenced
                continue
            m = None if fenced else COMMAND_RE.match(line)
            if not m:
                continue
            if not LOGIN_RE.match(login):
                problems.append(f"{where} {n} 行目: 書いた人の名前が読めません")
                continue
            fields, why = parse_command(m.group("rest") or "")
            if fields is None:
                problems.append(f"{where} {n} 行目: {why}")
                continue
            after_merge = bool(merged_at) and written_at(c) >= merged_at
            if head and not after_merge and not saw_head(c, head, since):
                why = (
                    f"{where} {n} 行目: マージしたコミット {head[:7]} が積まれた後に書かれたと確かめられません"
                    "（マージした中身を見て、もう一度コメントする）"
                )
                stale.append((f"github:{login}", fields["unit"], why))
                continue
            fields.update(reviewer=f"github:{login}", at=written_at(c), via=f"pr:#{pr}")
            out.append(fields)
    # 同じ人が同じ単位を後で確認し直していれば、古い行は知らせない（直しようのない不合格を残さない）
    renewed = {(f["reviewer"], f["unit"]) for f in out}
    problems += [why for who, unit, why in stale if (who, unit) not in renewed]
    return out, problems, ignored


def already_recorded(statements: list[dict], fields: dict) -> bool:
    """同じ人が同じ PR の同じ時刻に同じ単位へ書いた記録が台帳にあるか（マージの CI をやり直しても重ねない）。"""
    via = {"kind": "pr", "ref": fields["via"].partition(":")[2]}
    return any(
        s.get("unit") == fields["unit"]
        and s.get("reviewer") == fields["reviewer"]
        and s.get("reviewed_at") == fields["at"]
        and s.get("via") == via
        for s in statements
    )


def review_stats(statements: list[dict]) -> dict:
    """人の確認の記録を、どこで確認したか（via の種類。無ければ direct）ごとに状態で数える。"""
    by: dict[str, dict[str, int]] = {}
    for s in statements:
        if atlas_review.is_machine(str(s.get("reviewer", ""))):
            continue
        kind = str((s.get("via") or {}).get("kind") or "direct")
        row = by.setdefault(kind, dict.fromkeys(PERSON_STATUSES, 0))
        row[s["status"]] = row.get(s["status"], 0) + 1
    out = {}
    for kind, row in sorted(by.items()):
        total = sum(row.values())
        out[kind] = {**row, "total": total, "disputed_rate": round(row["disputed"] / total, 4) if total else 0.0}
    return out


def render_stats(stats: dict) -> str:
    head = ["どこで", *(atlas_review.LABEL[s] for s in PERSON_STATUSES), "計", "否認の率"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for kind, row in stats.items():
        cells = [kind, *(str(row[s]) for s in PERSON_STATUSES), str(row["total"]), f"{row['disputed_rate']:.1%}"]
        lines.append("| " + " | ".join(cells) + " |")
    if not stats:
        lines.append("| （人の記録はまだありません） |" + " |" * (len(head) - 1))
    return "\n".join(lines) + "\n"


def fill_template(text: str, name: str, mainline: str) -> str:
    """雛形の置き換え（解析の名前と本線のブランチ）。ほかは変えない。"""
    return text.replace(TEMPLATE_NAME_PLACEHOLDER, name).replace(TEMPLATE_BRANCH_PLACEHOLDER, mainline)
