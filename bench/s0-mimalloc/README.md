# S0: mimalloc で調査ワークフローを一気通貫で通す（#34 の第一段階）

#34 のテスト計画は Chromium の 3 段（S1〜S3）だが、その前に数万行の C の題材で 1 回通す（#34 の見解の「追加 1」）。
題材は microsoft/mimalloc（MIT。C11・CMake）。結果と見つけたことは
[docs/evaluations/2026-12-21-s0-mimalloc.md](../../docs/evaluations/2026-12-21-s0-mimalloc.md)、名前の分母（#151）を入れた後の
測り直しは [2026-12-21-s0-surface.md](../../docs/evaluations/2026-12-21-s0-surface.md)。

このフォルダは**手順と採点の道具だけ**を置く。調査の成果（台帳・項目・走行の記録）は解析対象のリポジトリの
`codebase-atlas/` に残り、ここには入れない（#65）。

## 固定したもの

| もの | 値 |
|------|----|
| 断面 | `a959ed113802407dfc01bc6a53a5a60fc6ec6f54`（v3.7.2-5） |
| 解析対象に入れるもの | `src/` `include/` `test/` `cmake/` `CMakeLists.txt` `mimalloc.pc.in` `LICENSE` `.gitattributes` `.gitignore` `azure-pipelines.yml` |
| 隔離（Holdout）するもの | `readme.md` `doc/` `docs/` `SECURITY.md` と、解析対象の中のすべての `readme.md`（12 件） |
| 構成 | `rel`（`-DCMAKE_BUILD_TYPE=Release`）・`dbg-secure`（`-DCMAKE_BUILD_TYPE=Debug -DMI_SECURE=ON`）。clang 18・Ninja |
| 単位 | `src/`・`include/` の、`dbg-secure` でビルドに入る `.c`・`.h` を 1 ファイル 1 単位（78）。依存は `#include` |
| 採点の表 | `concepts.json`（隔離した文書の見出しから作った 36 の概念と、その語） |

## 手順

```bash
WORK=/path/to/work
bash bench/s0-mimalloc/prepare.sh "$WORK"                     # target/ と answer-key/ を作る
python3 tools/atlas_run.py init "$WORK/target" mimalloc --playbook c-cpp
cd "$WORK/target"; A="python3 codebase-atlas/tool/tools/atlas_run.py"; W=.git/atlas-work
# 初期化 1 段目: 構成ビューと presence（断面の写しは start のときに .git/atlas-work/source/<断面>/ にできる）
for c in "rel:-DCMAKE_BUILD_TYPE=Release" "dbg-secure:-DCMAKE_BUILD_TYPE=Debug -DMI_SECURE=ON"; do
  cmake -S $W/source/<断面> -B $W/build/${c%%:*} -G Ninja -DCMAKE_C_COMPILER=clang -DCMAKE_EXPORT_COMPILE_COMMANDS=ON ${c#*:}
  python3 codebase-atlas/tool/tools/atlas_view.py build --compile-commands $W/build/${c%%:*} \
    --source $W/source/<断面> --config ${c%%:*} --out $W/views --materialize
done
python3 codebase-atlas/tool/tools/atlas_view.py presence --out $W/views --configs rel dbg-secure > codebase-atlas/00-setup/presence.json
# configurations.md と configurations.lock.json を書いてコミット → $A finish
# 初期化 2 段目
$A start plan
python3 codebase-atlas/tool/tools/atlas_graph.py build --source $W/source/<断面> --out $W/graph
$A plan init --graph $W/graph/graphify-out/graph.json --depth 2
# 01-plan/rules/conventions.md と 01-plan/prompts/module.md を書く（報告書の付録）
python3 -I bench/s0-mimalloc/make_units.py $W/source/<断面> codebase-atlas dbg-secure --write --deps
$A plan sync-units; $A plan sample --graph …; $A plan render --graph …
# コミット → $A approve-plan --by <人> → $A finish
# 自律走行
$A start explore
TARGET="$WORK/target" OUT="$WORK" OVERRIDES="$WORK/overrides.txt" bash bench/s0-mimalloc/run_units.sh gen
TARGET="$WORK/target" OUT="$WORK" bash bench/s0-mimalloc/run_units.sh verify
# 00-setup/decisions.md に ADR（どの構成でも通らない範囲）→ $A finish
# 採点
python3 -I bench/s0-mimalloc/score.py "$WORK/target" "$WORK/answer-key" $W/source/<断面> --json score.json
```

`run_units.sh` は依存の順（`units order`）に `ask` を呼び、1 段目に落ちたら 3 回までやり直す。保留（held）になった単位は
キューで「作り直す」に決めてから `--redo` で作り直す（S0 では Opus で通し、`OVERRIDES` に名前を書いて次の周も Opus にした）。

S0 の後に、`make_units.py` の役は本体の `atlas_run.py plan units --view dbg-secure --include 'src/*.[ch]' --include 'include/*.[ch]'`
に移した（同じ 78 単位。依存は `make_units.py` が落としていた分を含む 381 辺）。保留の単位のモデルは `OVERRIDES` でなく
`atlas_run.py units set-model` で計画に書く。このフォルダのスクリプトは、S0 の結果を再現するために残す。

## 採点（`score.py`。LLM を使わない）

| 軸 | 何を数えるか | 正解の出所 |
|----|--------------|-----------|
| A. オプション | `MIMALLOC_<名前>` の再現率（ナレッジに `mi_option_<名前>` か `<名前>` が出るか） | 隔離した `readme.md` |
| B. 公開 API | 文書が説明し、断面の公開ヘッダにも宣言のある `mi_` 関数の再現率 | 隔離した `doc/mimalloc-doc.h` |
| C. 概念 | `concepts.json` の 36 の概念の再現率 | 隔離した文書の見出し |
| D. 依存 | 生成役の `relations`（includes）の適合率と、実際の `#include` の再現率 | 断面のコード |
| A2. 実行時オプション | A から、実行時オプションではない 3 件（`NOT_OPTIONS`。ビルド用の変数・断面に無いもの・旧名）を除いた再現率 | 隔離した `readme.md` |
| E. 隔離 | 根拠に `.md` が無いこと、根拠のパスが断面に実在すること | 断面 |
| F. コードの分母 | Playbook の `list-surface` の名前（公開 API・設定項目）が、根拠を持つ事実の文に出てくるか（`--surface <一覧>`。#151） | 断面のコード |

語の一致で数えるので、概念の再現率は上振れしやすい（語が出ても正しく説明しているとは限らない）。中身の正しさは
検証役（`verify`）と、報告書の抜き取りの確認で見る。

## 用語・A/A・モデルの測定（#28・#30・#29）

結果は [docs/evaluations/2026-12-22-determinism-measurements.md](../../docs/evaluations/2026-12-22-determinism-measurements.md)。

```bash
B=bench/s0-mimalloc
# 用語の候補: 決定的（det）・LLM だけ（llm）・決定的な候補に LLM が名付け（name）
python3 $B/terms/llm_terms.py det <graph.json> det200.json --top 200
python3 $B/terms/llm_terms.py llm "$WORK/target" llm-1.json
python3 $B/terms/llm_terms.py name det200.json name-1.json
python3 -I $B/terms/score_terms.py $B/terms/terms_key.json "$WORK/answer-key" det=det200.json llm=llm-1.json name=name-1.json
# A/A: 同じ設定を 2 つの名前で書く
cat > arms.json <<'JSON'
{"arms": {
  "knowledge-1": {"cmd": ["python3", "-I", "bench/s0-mimalloc/ab/arm_claude.py"], "env": {"AB_KNOWLEDGE": "on"}},
  "knowledge-2": {"cmd": ["python3", "-I", "bench/s0-mimalloc/ab/arm_claude.py"], "env": {"AB_KNOWLEDGE": "on"}},
  "code-only": {"cmd": ["python3", "-I", "bench/s0-mimalloc/ab/arm_claude.py"], "env": {"AB_KNOWLEDGE": "off"}}
}}
JSON
AB_TARGET="$WORK/target" AB_WORK="$WORK/ab" python3 tools/atlas_ab.py run --problems $B/ab/problems.json --arms arms.json --repeats 2 --out results.jsonl
python3 tools/atlas_ab.py report --results results.jsonl --base knowledge-1
# モデル: 合格済みの単位を、写しごとに作り直して確かめる
#   ask --unit-file <定義> --unit <単位> --redo --model <モデル> → verify --unit-file <定義> --model sonnet
```
