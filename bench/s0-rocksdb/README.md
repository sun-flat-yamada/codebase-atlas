# S0 の 2 つ目: RocksDB の書き込みの経路で調査ワークフローを通す（#34）

mimalloc（C・129 ファイル）の次に、C++ の大きい題材で同じ手順を通す。題材は facebook/rocksdb（GPL-2.0 と Apache-2.0 の二重ライセンス。C++20・CMake）。
結果と見つけたことは [docs/evaluations/2026-12-22-s0-rocksdb.md](../../docs/evaluations/2026-12-22-s0-rocksdb.md)。

このフォルダは**手順と採点の道具だけ**を置く。調査の成果（台帳・項目・走行の記録）は解析対象のリポジトリの
`codebase-atlas/` に残り、ここには入れない（#65）。

## 固定したもの

| もの | 値 |
|------|----|
| 断面 | `886be2417a8c4e1382f543f1d61ddfd8aaa67b1d` |
| 解析対象に入れないもの | `java/` `.github/` `buckifier/` など（`prepare.sh`） |
| 隔離（Holdout）するもの | `docs/` `wiki/` `claude_md/` `unreleased_history/` と、すべての `.md`・`README*` |
| 範囲 | 書き込みの経路の 39 ファイル（`files.txt`）。計画では、大きい 5 ファイルが分かれて 45 単位 |
| 名前の分母 | 公開ヘッダ 6 つの 6 クラスの公開メンバ関数と自由関数（151）、設定の構造体 4 つのメンバ（226）。計画では 22 単位 |
| 構成 | `rel`（Release）・`dbg-asc`（Debug＋`ASSERT_STATUS_CHECKED`）。clang 18・Ninja。静的ライブラリだけ |
| 採点の表 | `propositions.json`（隔離した `docs/components/write_flow/` の 8 つの章から選んだ 50 の要点と、手がかりの語） |

## 手順

```bash
WORK=/path/to/work
bash bench/s0-rocksdb/prepare.sh "$WORK"                      # target/ と answer-key/ を作る
python3 tools/atlas_run.py init "$WORK/target" rocksdb --playbook c-cpp
cd "$WORK/target"; A="python3 codebase-atlas/tool/tools/atlas_run.py"; W=.git/atlas-work; SNAP=$W/source/<断面>
export ATLAS_PP_TRACE=pp-trace-18                             # pp-trace が版の番号つきの名前で入っているとき
# 初期化 1 段目: 構成ビューと presence（1 構成に 20 秒前後。4 コア。S0 のときは範囲を絞れず 6 分前後）
SCOPE="$(sed 's/^/--include /' <このフォルダ>/files.txt) $(printf -- '--include include/rocksdb/%s.h ' write_batch write_batch_base write_buffer_manager memtablerep options advanced_options)"
for c in "rel:-DCMAKE_BUILD_TYPE=Release" "dbg-asc:-DCMAKE_BUILD_TYPE=Debug -DASSERT_STATUS_CHECKED=ON"; do
  cmake -S $SNAP -B $W/build/${c%%:*} -G Ninja -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
    -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DROCKSDB_BUILD_SHARED=OFF -DWITH_GFLAGS=OFF -DWITH_TESTS=OFF -DWITH_BENCHMARK_TOOLS=OFF ${c#*:}
  python3 codebase-atlas/tool/tools/atlas_view.py build --compile-commands $W/build/${c%%:*} --source $SNAP --config ${c%%:*} --out $W/views --materialize $SCOPE
done
python3 codebase-atlas/tool/tools/atlas_view.py presence --out $W/views --configs rel dbg-asc > codebase-atlas/00-setup/presence.json
# configurations.md・configurations.lock.json・decisions.md（範囲の ADR と、どの構成でも通らない範囲の ADR）を書いてコミット → $A finish
# 初期化 2 段目（atlas.config.env に ATLAS_MODEL と PLAYBOOK_*。値は報告書の付録）
$A start plan
python3 codebase-atlas/tool/tools/atlas_graph.py build --source $SNAP --out $W/graph
$A plan init --graph $W/graph/graphify-out/graph.json
$A plan units --view rel --view dbg-asc $(sed 's/^/--include /' <このフォルダ>/files.txt)
$A plan surface --view rel --view dbg-asc
$A plan sample --graph …; $A plan render --graph …          # コミット → $A approve-plan --by <人> → $A finish
# 自律走行（生成 → 検証を 1 単位ずつ。BUDGET ドルを超えたら次の単位を始めない）
$A start explore
TARGET="$WORK/target" OUT="$WORK/run" BUDGET=38 bash <このフォルダ>/run_units.sh
# 採点
bash playbooks/c-cpp/gate-snippets.sh list-surface $SNAP > surface.tsv   # PUBLIC_HEADERS・API_CLASSES・OPTION_STRUCTS を渡す
python3 -I bench/s0-rocksdb/score.py "$WORK/target" "$WORK/answer-key" $SNAP --surface surface.tsv --candidates cand.md --json score.json
```

採点の軸は `score.py` の冒頭にある。要点（P）は語の一致だけでは決めない。`--candidates` が並べた事実を読んで、人が合否を付け、
`grades.json` の形（判定と、使った事実の ID）に残して `--grades` で集計する。抜き取りは `--sample <件数> --seed <種>` で選ぶ。
`grades.json`・`review-sample.json` は S0 の記録。
