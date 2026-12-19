# Proposal: 条件コンパイルの多いコードで、指定した構成のソースを確定する（構成ビュー）

**状態**: 提案（道具は解析用コンテナに同梱済み。生成器・ゲートは未実装）
**対象言語**: C・C++ が主。TypeScript のビルド時定数にも同じ考え方を使う
**関連する規約**: GP-2（コードグラフ）・GP-4（トレーサビリティ）・GP-5（UNKNOWN）・GP-7（スコープ）・GP-9（機械可読）・GP-108（決定的な検算）・SB-1（裏取り）・SB-5（非破壊）
**ワークフロー**: 既存の仕様生成パイプライン（`init.sh`・Phase 0〜4・`gates.sh`）とは独立したコードベース調査ワークフローとして動かす（2026-12-19 決定。[investigation-workflow.md](investigation-workflow.md)）。ここに出てくる GP・SB は考え方を借りる元で、既存のゲートや規約をこのために書き換えない。
**全体の設計**: [knowledge-atlas-method.md](knowledge-atlas-method.md)

---

## 結論

**構成ごとに、コンパイラ自身に「通る行・通らない行」を判定させ、元のファイルの行番号を保ったまま
通らない行を空白に置き換えた「構成ビュー」を作る。** ナレッジの各項目には、その項目が成り立つ構成の条件
（presence condition）を付ける。

- 判定は**決定的なプログラム**（clang のプリプロセッサだけを動かす）で行い、LLM に任せない。
  LLM に構成ごとの違いを答えさせた評価では、構成レベルの再現率が 52% にとどまった（arXiv 2601.16755）。
- 行番号を変えないので、仕様の根拠 `path:line`（`GP-4`）は**解析対象の原典の行**をそのまま指す。
  展開後のコード（`clang -E` の出力）を正本にしない。マクロ展開で行が変わり、根拠が原典に戻れないため。
- ビルドの仕組み（CMake・Make・Kconfig・独自）と構成の一覧は、**対象のセットアップ時に機構が調べて候補を出し、
  人が確認して確定し、記録する**（2026-12-18 決定。[セットアップ時の調査と確定](#セットアップ時の調査と確定)）。
  確定したものは `00-ingestion/` に固定する。どの構成を対象にするかは分母を決める判断なので、
  後から縮めるのは HOLD-1（`GP-106`）に当たる。

## 調べてわかったこと

| 方式 | 何をするか | 長所 | 短所 |
|------|-----------|------|------|
| 展開後のコード（`clang -E`） | マクロ・`#include` まで全部展開する | 構成の確定が完全 | 行が変わり原典に戻れない。ファイルが巨大になる |
| **構成ビュー（提案）** | 通らない範囲だけ空白にする | 原典の行のまま。差分も見やすい | マクロの中身は展開しない（読むときは clangd で補う） |
| unifdef・coan | 指定したマクロだけで `#if` を部分評価 | ビルドが動かなくても使える | `#include` を追わない。ビルドで決まる定義を知らない |
| 条件付き解析（TypeChef 系・PatchLens） | 全構成を 1 回で解析し、要素ごとに条件を持つ | 構成の数に依存しない | 道具が研究段階。PatchLens はパッチ単位の判定（Linux で約 89% 成功・1 件 約 47 ms） |

- pp-trace（clang-tools）は `#if`/`#elif` の評価結果（`ConditionValue`）と、通らなかった範囲（`SourceRangeSkipped`）を
  **元のファイルの行・桁**で出す。解析用コンテナの `atlas-verify-tools` がこれを毎回確かめている。
- clangd は**最も近い 1 つの** `compile_commands.json` しか使わない。構成を切り替えるには、構成ごとに
  別のフォルダへ置いてそこを指す。
- `compile_commands.json` は CMake なら `-DCMAKE_EXPORT_COMPILE_COMMANDS=ON`、Make 系なら bear で作る
  （手順は [analysis-devcontainer.md](../analysis-devcontainer.md)）。

## 処理の流れ

```mermaid
flowchart TB
  S["⓪ セットアップ時に調べる<br/>ビルドの仕組みと構成の候補（決定的な走査）"] --> A
  A["① 人が確認して確定・記録<br/>configurations.md・configurations.lock.json"] --> B
  B["② 構成ごとに compile_commands.json を作る<br/>CMake / bear（作業フォルダで）"] --> C
  C["③ 翻訳単位ごとに pp-trace を動かす<br/>If / Elif / Else / Endif / SourceRangeSkipped"] --> D
  D["④ 通らなかった範囲を元の行で記録<br/>views/構成名/skipped.json"] --> E
  E["⑤ 構成ビューを作る<br/>通らない行を空白に置き換え・行数は同じ"] --> F
  F["⑥ 条件の表を作る<br/>行の範囲 → 成り立つ構成の集合"] --> G
  G["⑦ 索引と分析に使う<br/>graphify・clangd・AI の読解は構成ビューを読む"]
  H["ビルドが動かない"] -. 代わりに .-> U["unifdef で指定マクロだけ評価<br/>（#include は追わない旨を記録）"]
  U -.-> E
```

1. **構成の一覧を確定する。** セットアップ時の調査（次の節）で出た候補を人が確認し、
   `00-setup/configurations.md` に、構成名・ビルドのオプション（`-D`・CMake の変数・Kconfig の `.config`）・
   その構成が表す製品や用途を書く。断面のコミット（`scope.md`）と対にする。
2. **構成ごとに `compile_commands.json` を作る。** 置き場は作業フォルダ（解析対象の外。`SB-5`）。
3. **翻訳単位ごとに pp-trace を動かす。** `compile_commands.json` の各項目のコマンドで
   `pp-trace --callbacks=If,Elif,Else,Endif,SourceRangeSkipped <file> -- <フラグ>` を実行する。
   ヘッダの中の範囲も、そのヘッダのパスと行で出てくる。
4. **通らなかった範囲を記録する。** 同じヘッダが複数の翻訳単位から読まれ、通る範囲が翻訳単位で違うことがある。
   そのときは「どの翻訳単位でも通らない行」だけを空白にし、食い違いは `include-variance.json` に残す
   （ヘッダの扱いが翻訳単位で変わること自体が、仕様に書くべき事実になりうる）。
5. **構成ビューを作る。** 通らない行を空白に置き換えたコピーを `views/<構成>/` に置く。`#if` 行は残し、
   行数・行の位置は原典と同じにする。翻訳単位に一度も現れないファイル（ビルドに入らないファイル）は
   `unbuilt.txt` に列挙する。
6. **条件の表を作る。** 全構成の結果を重ね、行の範囲ごとに「成り立つ構成の集合」を持つ `presence.json` を作る。
   ナレッジの項目はこの表から presence condition を引く。
7. **索引と分析に使う。** graphify は構成ビューに対して動かす（構成ごとの分母）。clangd は構成ごとの
   `compile_commands.json` を指す。AI が読むのも構成ビューで、根拠は原典の `path:line` で書く。

### 置き場とファイルの形（案）

```
<作業フォルダ>/views/
  configurations.lock.json          # 構成名 → ビルドのオプション・断面コミット・道具の版
  <構成名>/
    compile_commands.json
    skipped.json                    # { "<相対パス>": [[開始行, 終了行], ...] }
    include-variance.json           # ヘッダの範囲が翻訳単位で食い違うもの
    unbuilt.txt                     # どの翻訳単位にも現れないソース
    src/...                         # 構成ビュー（原典と同じ相対パス・同じ行数）
  presence.json                     # { "<相対パス>": [{"lines": [a, b], "configs": ["cfgA", "cfgB"]}] }
```

`presence.json` と `configurations.lock.json` は小さいので調査リポジトリ（`00-setup/`）に入れる。構成ビュー本体は作り直せる
派生物なので git 管理外にする（`GP-108` の `graphify-out` と同じ扱い）。

## ナレッジ項目の条件の書き方

人間用（`human-knowledge/`）にも AI 用（`ai-knowledge/`）にも、構成で変わる記述には条件を付ける。

```yaml
presence: "cfg-standard || cfg-enterprise"      # 成り立つ構成の集合（configurations.md の名前）
presence-source: views/presence.json             # 判定の出所（手で書かない）
```

- 全構成で成り立つものは `presence: all` と書く（省略しない。省略を「全構成」と読ませると、付け忘れが見えなくなる）。
- 判定できなかった範囲（マクロが外部から渡され値が分からない等）は `🔍 UNKNOWN`（`GP-5`）にし、条件を推測で書かない。

## 構成が多すぎるとき

数百以上の組み合わせがあるとき（Kconfig など）は、全組み合わせを作らない。

1. **製品として出している構成**（リリースの定義・CI のマトリクス）をまず全部取る。これが分母の基本になる。
2. それ以外のオプションは、`#if` に現れるマクロの一覧（pp-trace の If/Elif から機械的に集める）と照らし、
   **どの構成でも一度も通らない範囲**を `never-built` として列挙する。これは「どの製品にも入らないコード」で、
   仕様に書くか、対象外として ADR で外すかを決める（HOLD-1）。
3. 両方の値が意味を持つオプションは、`allyesconfig`・`allnoconfig` に相当する両端の構成を 1 つずつ足し、
   範囲の取りこぼしを減らす。

## ビルドが動かないとき

依存ライブラリが無い・古いコンパイラ専用などで `compile_commands.json` が作れないときは、unifdef で
**指定したマクロだけ**を評価して構成ビューを作る。この場合は次を記録する。

- `#include` を追っていないこと（ヘッダで定義されるマクロの影響が反映されない）。
- 評価に使ったマクロの一覧と、値を決められなかったマクロの一覧（残った `#if` は両方の可能性として扱う）。

## TypeScript への広げ方

TypeScript には `#if` が無いが、ビルド時に値が決まる定数（Vite・webpack の `define`、Bun の `--define`、
Angular の `environment.*.ts` の差し替え、Vue のコンパイル時フラグ）で同じことが起きる。
構成ごとにビルドの設定から定数の値を取り出し、`if (FEATURE_X)` の到達できない枝を同じ形式の
`skipped.json` に書き出す。言語ごとの取り出し方は Playbook（`GP-105`）の `practices.md` に置く。


## セットアップ時の調査と確定

決めたことと作業の一覧は Issue [#12](https://github.com/sun-flat-yamada/codebase-atlas/issues/12) で追う。

対象のビルドの仕組みと構成の数は、プロジェクトごとに違い、事前には決めない（2026-12-18 決定）。
**セットアップ時に機構が調べて候補を出し、人に確認を依頼し、確定したものを記録する。** 自律走行に入る前の
初期化の 1 段目で、走行中には聞かない（[scale-and-autonomous-run.md](scale-and-autonomous-run.md) の
「人が関わる場所」の初期化）。初期化は 2 段に分ける（2026-12-19 決定）。1 段目がこの構成の確定で、
2 段目は構成ビュー・索引・観点サンプリングの後に行う調査計画のレビュー（[planned-exploration.md](planned-exploration.md#計画レビュー)）。
計画は構成ビューと索引の上で作るので、構成の確定と同じ場ではできないため。

```mermaid
sequenceDiagram
  participant M as 機構（決定的な走査）
  participant H as 人
  participant R as 調査リポジトリ
  M->>M: ビルドの仕組みを見分ける（ファイルの有無と中身）
  M->>M: 構成の候補を集める（プリセット・defconfig・CI の行列など）
  M->>R: 候補を書く<br/>00-setup/configurations.candidates.md
  M->>H: 確認を依頼（見分けた根拠・候補・おすすめ・決めること）
  H->>R: 採否・名前・意味を返す
  M->>R: 確定を記録<br/>configurations.md・configurations.lock.json・ADR
  Note over M,R: ここから先は自律走行。構成を減らすのは HOLD-1
```

### 調べること

調査は解析対象を読むだけで、ビルドは走らせない（`SB-5`）。結果には見つけたファイルの `path:line` を根拠として付ける。

| 見分けるもの | 手がかり | 候補の取り方 |
|-------------|---------|-------------|
| CMake | `CMakeLists.txt`・`CMakePresets.json` | プリセットの `configurePresets`、`option()` と `CMAKE_BUILD_TYPE` の値 |
| Kconfig | `Kconfig`・`*_defconfig`・`.config` | `configs/` などにある defconfig の一覧 |
| Make 系 | `Makefile`・`*.mk`・`configure.ac` | `ifeq`/`ifdef` で切り替わる変数、`configure` の `--enable-*` |
| その他のビルド | `meson.build`・`BUILD`/`BUILD.bazel`・`SConstruct`・独自のスクリプト | 見分けられたものだけ記録し、独自のものは人に聞く |
| TypeScript | `tsconfig*.json`・`package.json` の `scripts` | 複数の `tsconfig` や環境変数での切り替え |
| CI | `.github/workflows/*`・`.gitlab-ci.yml`・`Jenkinsfile` | ビルドの行列（`matrix`）に並ぶ構成 |
| 条件の多さ | `#if`/`#ifdef` に出てくるマクロ | よく出るマクロの上位と、どの候補で値が決まるか |

### 人に確認を依頼すること

- 見分けたビルドの仕組み（複数あればどれが正本か）。
- 構成の候補のうち、どれを対象にするか。候補ごとに、見つけた根拠・おおよその翻訳単位の数・おすすめを添える。
- 各構成の名前と、表す製品や用途。
- 候補に無い構成（社内の手順書にだけある、など）があれば、そのビルドのオプション。

聞き方は Decision Queue と同じ形（候補・おすすめ・根拠・決めること）にする。人が答えるまで、調査で
確かなこと（ビルドの仕組みの判別、候補の一覧）は先に進め、構成ごとの処理（② 以降）だけを待たせる。

### 記録すること

| ファイル | 中身 |
|---------|------|
| `00-setup/configurations.candidates.md` | 調査の結果（候補と根拠）。確定後も残し、何を見て決めたかを追えるようにする |
| `00-setup/configurations.md` | 確定した構成の一覧（名前・ビルドのオプション・意味）。人が読む正本 |
| `00-setup/configurations.lock.json` | 機械が読む形。構成名 → ビルドのオプション・断面コミット・道具の版 |
| ADR | 対象から外した候補と、その理由（後から足すときの手がかり） |

確定した一覧から構成を減らすのは分母を縮める判断なので HOLD-1（`GP-106`）として扱う。足すのは
次の自律走行で取り込む（差分更新の対象が増えるだけで、既存の結果は変わらない）。

### セットアップ手順への組み込み

- 調査は段階 2 の構成ビュー生成器と同じ道具（`tools/`、Python 標準ライブラリ）に `survey` として置く予定。
- 調査ワークフローの入口（[investigation-workflow.md](investigation-workflow.md)）が、初期化の 1 段目として調査と確認を行う。
  既存の `init.sh` と Phase 0 の手順書は変えない（2026-12-19 決定）。
- 道具ができるまでは、解析用コンテナの手順（[analysis-devcontainer.md](../analysis-devcontainer.md) の
  「ビルドの仕組みと構成を確定する」）にある手作業で同じ流れを踏む。

## 既存の仕組みから借りるもの

調査ワークフローの中での扱いを書く。既存の仕様生成パイプライン（`scope.md`・`gates.sh` の `G-GRAPHIFY` など）は変えない（2026-12-19 決定）。

| 借りる仕組み | 調査ワークフローでの扱い |
|--------------|-----------|
| 断面（既存の `scope.md` の考え方） | 調査リポジトリの `00-setup/` に、断面・構成の一覧（`configurations.md`）・調査の結果（`configurations.candidates.md`）を置く |
| `GP-108` graphify | 構成ビューに対して動かし、構成ごとの分母を作る。調査用のゲートでは「どれかの構成で通るファイル」を分母にする（既存の `G-GRAPHIFY` は変えない） |
| `GP-2` コードグラフ | ノードに「成り立つ構成」の列を足す（全構成なら `all`） |
| `GP-4` 根拠 `path:line` | 原典の行のまま（構成ビューは行が同じなのでそのまま書ける） |
| ゲート（案。調査用） | `G-PRESENCE`: 構成で変わる範囲を根拠に持つ記述に `presence` があるか。`G-NEVER-BUILT`: どの構成でも通らない範囲が人間用のナレッジか ADR のどちらかで扱われているか |

## 決めておきたいこと

- ~~対象のビルドの仕組み（CMake・Make・Kconfig・独自）と、名前の付いた構成の数。~~ **決定済み（2026-12-18）:** セットアップ時に調べて人が確認し、確定・記録する（[セットアップ時の調査と確定](#セットアップ時の調査と確定)）。
- ~~構成ビュー生成器を codebase-atlas に同梱するか。~~ **決定済み（2026-12-19）:** `tools/` に Python 標準ライブラリで置く。CLAUDE.md の「Python は 2 つに限る」の記述は #49 で変える。

## 出典

- pp-trace: https://clang.llvm.org/extra/pp-trace.html
- clangd の compile_commands.json の探し方: https://clangd.llvm.org/design/compile-commands
- PatchLens（FSE 2026）: https://arxiv.org/abs/2606.25863
- SuperC（全構成の C を一度に解析）: https://paulgazzillo.com/papers/pldi12.pdf
- LLM の構成レベルの再現率: https://arxiv.org/abs/2601.16755
- unifdef: https://dotat.at/prog/unifdef3/unifdef.html
- coan: https://coan2.sourceforge.net/coan_man_1.html
- Bun の --define: https://bun.com/docs/guides/runtime/build-time-constants
- bear: https://github.com/rizsotto/Bear
