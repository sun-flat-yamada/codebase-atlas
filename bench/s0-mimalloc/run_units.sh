#!/bin/bash
# 使い方: TARGET=<解析対象> OUT=<記録の置き場> bash run_units.sh gen|verify
# S0: 計画の単位を依存の順に生成し（ask）、続けて検証役（verify）に回す。結果は log に 1 行ずつ。
cd "${TARGET:?解析対象のリポジトリ}/codebase-atlas"
A="python3 tool/tools/atlas_run.py"
LOG=${OUT:-/tmp}/run-units.log
mode=${1:-gen}
$A units order --specs 01-plan/units > ${OUT:-/tmp}/order.txt
while IFS=$'\t' read -r _ unit spec; do
  for try in 1 2 3; do
    s=$(date +%s)
    # 保留を Opus で通した単位は、次の周でも同じモデルで（モデルは入力指紋に入るので、変えると作り直しになる）
    over=(); grep -qxF "$unit" "${OVERRIDES:-/dev/null}" 2>/dev/null && over=(--model opus)
    if [ "$mode" = gen ]; then
      $A ask --unit-file "$spec" --unit "$unit" "${over[@]}" > ${OUT:-/tmp}/last.out 2> ${OUT:-/tmp}/last.err; rc=$?
    else
      # 検証役が差し戻した単位は、同じ出力を検証し直さず、作り直して（ask は差し戻しを見て作り直す）から検証する
      [ "$try" -gt 1 ] && $A ask --unit-file "$spec" --unit "$unit" "${over[@]}" > ${OUT:-/tmp}/last.out 2> ${OUT:-/tmp}/last.err
      $A verify --unit-file "$spec" > ${OUT:-/tmp}/last.out 2> ${OUT:-/tmp}/last.err; rc=$?
    fi
    echo -e "$(date -u +%FT%TZ)\t$mode\t$unit\ttry=$try\trc=$rc\t$(( $(date +%s)-s ))s\t$(tail -c 300 ${OUT:-/tmp}/last.err | tr '\n' ' ')" >> $LOG
    [ $rc -eq 4 ] || break
  done
  [ $rc -eq 75 ] && { echo "paused" >> $LOG; exit 75; }
done < ${OUT:-/tmp}/order.txt
echo "DONE $mode" >> $LOG
