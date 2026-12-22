#!/usr/bin/env bash
# 解析用コンテナの外向き通信が、許可した宛先だけに絞られているかを確かめる（#39）。
# 使い方: atlas-check-egress           … 結果を表示。許可していない宛先へ出られたら exit 1
#         atlas-check-egress --quiet   … 失敗と警告だけ表示
# ATLAS_EGRESS_STRICT=1 のときは、許可した宛先へ届かないことも失敗にする（CI 用）。
# 宛先の一覧は .devcontainer/egress/allowed-hosts.txt。中継は compose.yaml の egress。
set -u

QUIET=0
[ "${1:-}" = "--quiet" ] && QUIET=1
FAIL=0
say()  { [ "$QUIET" -eq 1 ] || printf '%s\n' "$*"; }
ng()   { printf 'NG  %s\n' "$*" >&2; FAIL=1; }
warn() { printf 'WARN %s\n' "$*" >&2; }

ALLOWED="${ATLAS_EGRESS_ALLOWED_PROBE:-https://api.anthropic.com/}"
# IP アドレスの直指定は、どの IP でも断る（中継が通せば CONNECT の応答が 200、断れば 403 になる）
BLOCKED_IP="${ATLAS_EGRESS_BLOCKED_IP_PROBE:-https://1.1.1.1/}"
BLOCKED="${ATLAS_EGRESS_BLOCKED_PROBE:-https://example.com/}"

if [ -z "${HTTPS_PROXY:-${https_proxy:-}}" ]; then
  warn "HTTPS_PROXY が無い。外向き通信は絞られていない（compose.yaml の atlas として開いていない）"
  exit 0
fi

# 1. 許可していない宛先は、中継が断る。
if curl -sS -o /dev/null --max-time 15 "$BLOCKED" 2>/dev/null; then
  ng "許可していない宛先へ出られた: $BLOCKED"
else
  say "ok  許可していない宛先は中継が断る（$BLOCKED）"
fi

# 1b. IP アドレスの直指定も断る（#216）。逆引きで許可した名前を名乗る IP までは試せない。
# それを塞ぐのは squid.conf の dstdomain -n で、tests/test_devcontainer.py が設定を検査する。
connect="$(curl -sS -o /dev/null -w '%{http_connect}' --max-time 15 "$BLOCKED_IP" 2>/dev/null)" || true
if [ "$connect" = "200" ]; then
  ng "IP アドレスの直指定で外へ出られた: $BLOCKED_IP"
elif [ "$connect" = "403" ]; then
  say "ok  IP アドレスの直指定は中継が断る（$BLOCKED_IP）"
elif [ "${ATLAS_EGRESS_STRICT:-0}" = "1" ]; then
  ng "IP アドレスの直指定を中継が断ったことを確かめられない: $BLOCKED_IP（CONNECT の応答 ${connect:-なし}）"
else
  warn "IP アドレスの直指定を中継が断ったことを確かめられない: $BLOCKED_IP（egress が止まっている）"
fi

# 2. 中継を通らずに外へ出ることもできない（atlas は外へ直接出られないネットワークにだけつながる）。
if curl -sS -o /dev/null --max-time 10 --noproxy '*' "$BLOCKED" 2>/dev/null; then
  ng "中継を通らずに外へ出られた: $BLOCKED"
else
  say "ok  中継を通らずには外へ出られない"
fi

# 3. 許可した宛先へは届く（HTTP の応答が返れば、状態コードは問わない）。
code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 15 "$ALLOWED" 2>/dev/null)" || code=""
if [ -n "$code" ] && [ "$code" != "000" ]; then
  say "ok  許可した宛先へ届く（$ALLOWED → HTTP $code）"
elif [ "${ATLAS_EGRESS_STRICT:-0}" = "1" ]; then
  ng "許可した宛先へ届かない: $ALLOWED"
else
  warn "許可した宛先へ届かない: $ALLOWED（ホストがオフラインか、egress が止まっている）"
fi

exit "$FAIL"
