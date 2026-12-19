#!/usr/bin/env bash
# 解析用コンテナの道具がそろっているかを確かめる（docs/analysis-devcontainer.md）。
# 使い方: atlas-verify-tools        … 版の一覧と動作確認。1 つでも欠けたら exit 1
#         atlas-verify-tools --quiet … 失敗だけ表示
set -u

QUIET=0
[ "${1:-}" = "--quiet" ] && QUIET=1
FAIL=0

say() { [ "$QUIET" -eq 1 ] || printf '%s\n' "$*"; }
ng()  { printf 'NG  %s\n' "$*" >&2; FAIL=1; }

# 道具ごとに「版を表示するコマンド」を 1 つ持つ。
check_tool() {
  local name="$1"; shift
  local out
  if ! command -v "$name" >/dev/null 2>&1; then
    ng "$name が見つからない"
    return
  fi
  out="$("$@" 2>&1 | head -1)" || true
  say "ok  $(printf '%-28s' "$name") $out"
}

say "== 解析用ツール =="
check_tool clang                  clang --version
check_tool clang++                clang++ --version
check_tool clangd                 clangd --version
check_tool clang-tidy             clang-tidy --version
check_tool clang-check            clang-check --version
check_tool clang-scan-deps        clang-scan-deps --version
check_tool pp-trace               pp-trace --version
check_tool bear                   bear --version
check_tool cmake                  cmake --version
check_tool ninja                  ninja --version
check_tool make                   make --version
check_tool unifdef                unifdef -V
check_tool ctags                  ctags --version
check_tool rg                     rg --version
check_tool jq                     jq --version
check_tool gitleaks               gitleaks version
check_tool git                    git --version
check_tool python3                python3 --version
check_tool node                   node --version
check_tool tsc                    tsc --version
check_tool typescript-language-server typescript-language-server --version
check_tool uv                     uv --version
check_tool graphify               graphify --version

# 安全の前提（#39）: 作業ユーザーが root になれないこと。
say ""
say "== 安全の前提 =="
if command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1; then
  ng "作業ユーザーが sudo で root になれる（Dockerfile で sudo を外す）"
else
  say "ok  作業ユーザーは root になれない"
fi
# 外向き通信が許可した宛先だけに絞られているか（compose.yaml の egress を通るとき）。
if [ -n "${HTTPS_PROXY:-${https_proxy:-}}" ]; then
  if [ "$QUIET" -eq 1 ]; then atlas-check-egress --quiet || FAIL=1; else atlas-check-egress || FAIL=1; fi
else
  say "--  外向き通信は絞られていない（compose.yaml の atlas として開くと、許可した宛先だけになる）"
fi
# 解析対象に Claude Code の設定（hook・MCP）があれば知らせる。解析対象を作業ディレクトリにして
# claude -p を呼ぶと、その hook と MCP が確認なしに走りうる（#18・#49）。
target="${ATLAS_TARGET_DIR:-/workspaces/work/target}"
if [ -d "$target/.claude" ] || [ -f "$target/.mcp.json" ]; then
  printf 'WARN 解析対象に .claude/ か .mcp.json がある。解析対象を作業ディレクトリにして claude -p を呼ばないこと\n' >&2
fi

# 動作確認: 条件コンパイルの「通らなかった範囲」を pp-trace が元のファイルの行で報告できるか。
# 構成ビュー（docs/designs/configuration-views.md）の前提なので、版を上げたときにここで壊れていないかを見る。
say ""
say "== 動作確認（構成ビューの前提） =="
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/probe.c" <<'C'
#ifdef FEATURE_A
int only_a(void) { return 1; }
#else
int only_b(void) { return 2; }
#endif
C
if command -v pp-trace >/dev/null 2>&1; then
  a_out="$(pp-trace --callbacks=SourceRangeSkipped "$tmp/probe.c" -- -DFEATURE_A 2>/dev/null)"
  b_out="$(pp-trace --callbacks=SourceRangeSkipped "$tmp/probe.c" -- 2>/dev/null)"
  if printf '%s\n' "$a_out" | grep -q 'probe.c:3:' && printf '%s\n' "$b_out" | grep -q 'probe.c:1:'; then
    say "ok  pp-trace が構成ごとに通らなかった範囲を元の行番号で報告する"
  else
    ng "pp-trace の SourceRangeSkipped が期待どおり出ない（出力: ${a_out:-なし} / ${b_out:-なし}）"
  fi
fi
if command -v clang >/dev/null 2>&1; then
  if clang -fsyntax-only -DFEATURE_A "$tmp/probe.c" && clang -fsyntax-only "$tmp/probe.c"; then
    say "ok  clang が両方の構成で probe.c を解析できる"
  else
    ng "clang が probe.c を解析できない"
  fi
fi

# 動作確認: 調査ランナーが使う呼び方（gitleaks stdin）で、偽の鍵を見つけられるか（#27）。
# 偽の鍵はこのファイルに 1 つの文字列として書かない（リポジトリの秘密情報の検査に掛からないように）。
if command -v gitleaks >/dev/null 2>&1; then
  k="AKIA"; k="${k}QWERTYUIOPASDFGH"
  gl_rc=0
  printf 'aws_key = "%s"\n' "$k" | gitleaks stdin --no-banner --report-format json \
    --report-path "$tmp/gitleaks.json" --exit-code 7 >/dev/null 2>&1 || gl_rc=$?
  if [ "$gl_rc" -eq 7 ] && grep -q '"RuleID"' "$tmp/gitleaks.json" 2>/dev/null; then
    say "ok  gitleaks が標準入力の偽の鍵を見つける（調査ランナーの呼び方）"
  else
    ng "gitleaks stdin が偽の鍵を見つけない（exit ${gl_rc}）"
  fi
fi

if [ "$FAIL" -eq 0 ]; then
  say ""
  say "すべてそろっています。"
fi
exit "$FAIL"
