#!/usr/bin/env bash
# 使い方: TARGET=<解析対象> OUT=<記録の置き場> BUDGET=<ドル> [ONLY=<単位の名前の正規表現>] bash run_units.sh
# 計画の単位を依存の順に、1 つずつ「生成（ask）→ 検証（verify）」まで進める。差し戻し・1 段目の不合格は作り直す（上限は
# atlas.config.env の ATLAS_MAX_TRIES。超えたら保留）。この走行の見積もりの費用が BUDGET を超えたら、次の単位を始めずに止まる。
# mimalloc の S0 は生成を全部終えてから検証した。ここで 1 単位ずつ進めるのは、下位の単位の要約を検証後のもので渡すためと、
# 予算で止まったときに検証まで終わった単位が残るため。
# 終了コード: 0 = 全部の単位が終わったか保留 / 1 = 終わらなかった単位がある（一覧を出す） / 3 = 認証・請求で断られた（すぐ止まる）
#             75 = 利用枠などの一時停止 / 76 = BUDGET を超えた
set -uo pipefail
cd "${TARGET:?解析対象のリポジトリ}/codebase-atlas"
A="python3 tool/tools/atlas_run.py"
OUT=${OUT:?記録の置き場}
LOG=$OUT/run-units.log
cost() { cat "runs/$RUN/units.jsonl" 2>/dev/null | python3 -c 'import json,sys; print(round(sum(json.loads(x).get("cost_usd") or 0 for x in sys.stdin if x.strip()), 2))'; }
RUN=$(git branch --show-current | sed 's|.*/||')
step() { # $1 = gen|verify、残り = 命令
  local kind=$1 s; shift; s=$(date +%s)
  "$@" > "$OUT/last.out" 2> "$OUT/last.err"; rc=$?
  printf '%s\t%s\t%s\trc=%s\t%ss\t%s\n' "$(date -u +%FT%TZ)" "$kind" "$unit" "$rc" "$(( $(date +%s) - s ))" "$(tail -c 300 "$OUT/last.err" | tr '\n' ' ')" >> "$LOG"
}
$A units order --specs 01-plan/units > "$OUT/order.all" || exit 1
awk -F"\t" -v only="${ONLY:-.}" '$2 ~ only' "$OUT/order.all" > "$OUT/order.txt" || exit 1
[ -s "$OUT/order.txt" ] || { echo "ONLY に当たる単位がありません: ${ONLY:-}" >&2; exit 1; }  # 書き間違いを、終わった走行に見せない
refused() { echo "refused" >> "$LOG"; tail -n 3 "$OUT/last.err" >&2; exit 3; }   # 待っても直らないので、残りの単位を試さない
failed=()
while IFS=$'\t' read -r _ unit spec; do
  ok=
  c=$(cost)
  if python3 -c "import sys; sys.exit(0 if $c >= ${BUDGET:-40} else 1)"; then echo "BUDGET $c" >> "$LOG"; exit 76; fi
  for _ in 1 2 3 4 5 6; do   # 1 段目の不合格と差し戻しは別々に数えるので、合わせて多めに回す。保留になれば rc が変わらず抜ける
    step gen $A ask --unit-file "$spec" --unit "$unit" < /dev/null
    [ $rc -eq 75 ] && { echo "paused" >> "$LOG"; exit 75; }
    [ $rc -eq 3 ] && refused
    grep -qE 'HELD|保留' "$OUT/last.err" && { ok=1; break; }
    [ $rc -eq 2 ] && break   # 入力や環境の誤り（検査器が無いなど）。同じ命令を繰り返しても変わらない
    [ $rc -eq 0 ] || continue
    step verify $A verify --unit-file "$spec" < /dev/null
    [ $rc -eq 75 ] && { echo "paused" >> "$LOG"; exit 75; }
    [ $rc -eq 3 ] && refused
    { [ $rc -eq 0 ] || grep -qE 'HELD|保留' "$OUT/last.err"; } && { ok=1; break; }
    [ $rc -eq 2 ] && break
  done
  [ -n "$ok" ] || { failed+=("$unit"); tail -n 1 "$OUT/last.err" >&2; }
done < "$OUT/order.txt"
if [ ${#failed[@]} -gt 0 ]; then
  echo "FAILED ${failed[*]}" | tee -a "$LOG" >&2
  exit 1
fi
echo "DONE $(cost)" >> "$LOG"
