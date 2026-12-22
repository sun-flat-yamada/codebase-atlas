# Proposal: 条件コンパイルの多いコードで、指定した構成のソースを確定する（構成ビュー）

**状態**: 生成器（`tools/atlas_view.py`。#35）とゲート（`G-PRESENCE`・`G-NEVER-BUILT`。`atlas_run.py gate`。#140）は実装済み。TypeScript のビルド時定数（`tools/atlas_tsconst.py`・`atlas_view.py ts-build`。#145）も実装済み
**対象言語**: C・C++ が主。TypeScript のビルド時定数にも同じ考え方を使う
**関連する規約**: GP-2（コードグラフ）・GP-4（トレーサビリティ）・GP-5（UNKNOWN）・GP-7（スコープ）・GP-9（機械可読）・GP-108（決定的な検算）・SB-1（裏取り）・SB-5（非破壊）
**ワークフロー**: 既存の仕様生成パイプライン（`init.sh`・Phase 0〜4・`gates.sh`）とは独立したコードベース調査ワークフローとして動かす（2026-12-19 決定。[investigation-workflow.md](investigation-workflow.md)）。ここに出てくる GP・SB は考え方を借りる元で、既存のゲートや規約をこのために書き換えない。
**全体の設計**: [knowledge-atlas-method.md](knowledge-atlas-method.md)

---

## 結論

**構成ごとに、コンパイラ自身に「通る行・通らない行」を判定させ、元のファイルの行番号を保ったまま
通らない行を空白に置き換えた「構成ビュー」を作る。** ナレッジの各項目には、その項目が成り立つ構成の条件
（presence condition）を付ける。

- 判定は**決定的なプログラム**（clang の pp-trace。前処理の結果をコンパイラ自身が報告する）で行い、LLM に任せない。
  pp-trace はプリプロセッサだけでなく AST まで作る（LLVM 18 の `PPTraceAction` は `ASTFrontendAction`）。方式の比較は下の「[方式の比較（#35）](#方式の比較35)」。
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
- `compile_commands.json` は CMake なら `-DCMAKE_EXPORT_COMPILE_COMMANDS=ON`、Make 系ならドライランの解析（`make -n` の出力を
  `compiledb` などで変換）を第一にし、bear は最後の手段にする（bear は実際にコンパイルした翻訳単位しか記録しないので、
  フルビルドが要る）。手順は [analysis-devcontainer.md](../analysis-devcontainer.md)。

### 方式の比較（#35）

通らない行を出す方式を 2 つ比べた（2026-12-20。Ubuntu 24.04・LLVM 18.1.3。題材は公開の C ライブラリ zlib の 15 翻訳単位。
`compile_commands.json` は手で書き、ビルドは走らせていない）。

| 方式 | 時間（3 回の最短） | 通らない行の判定 |
|------|------------------|------------------|
| pp-trace（`FileChanged,SourceRangeSkipped`）| 0.57 秒 | 基準（コンパイラ自身が範囲を報告する） |
| (a) `clang -E -dD -C` の行マーカーから推定 | 0.41 秒 | 本体のファイルで通らない 2,272 行のうち取りこぼし 0、**通る 48 行を通らないと誤判定** |
| 参考: `clang -fsyntax-only` | 0.53 秒 | （判定しない。AST を作る費用の目安） |

- (a) は、複数行にわたるマクロの呼び出し（`Assert(…,` の続きの行など）を、展開した結果が 1 行目に寄るため「出力されなかった行」
  と区別できない。通る行を空白にすると、動くコードが束から消える（誤りの向きが危ない）ので、(a) は採らない。
- (b) `PPCallbacks` だけを載せた小さな道具は、pp-trace から AST の分を除いたものに当たる。C では AST の費用は前処理の
  1.4 倍程度（上の表）で、作る・保守する費用に見合わないので、今は作らない。**#34 の最初の C++ の題材で、pp-trace の時間が
  前処理（`clang -E`）の数倍を超えたら作る**（C++ はテンプレートで AST が重い）。
- **C++ では (b) の分を、道具を足さずに省いた（2026-12-22。#34 の RocksDB）。** 1 翻訳単位で pp-trace は約 3.6 秒、前処理だけなら
  約 0.2 秒だった。翻訳単位を、知らない属性の引数（`[[atlas::scan(` と `)]];` の間の `#include`）として読ませると、clang は括弧の対応だけを
  見て中身を読み飛ばすので、構文木を作らず前処理の報告だけが出る。RocksDB の 405 翻訳単位 × 2 構成で、`skipped.json`・
  `include-variance.json`・`unbuilt.txt` が元の結果と一致した。包んだ実行が失敗したら（2 分で終わらないときも）、包まずに動かし直した結果を使う。
  主ファイルや `#include` の段数を見るマクロ（`__INCLUDE_LEVEL__`・`__BASE_FILE__`）とモジュールは、包むと結果が変わるので包まない。
  **前処理は通るが構文に誤りがある翻訳単位は、UNKNOWN でなく確定になる**（通る行の判定に構文は関わらないため）。
- 採った方式: pp-trace。生成器は `tools/atlas_view.py`（標準ライブラリだけ）。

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
3. **翻訳単位ごとに pp-trace を動かす。** `compile_commands.json` の各項目のフラグ（出力・依存ファイルの引数を除く）で
   `pp-trace --callbacks=FileChanged,SourceRangeSkipped <file> -- <フラグ>` を実行する（`atlas_view.py build`）。
   構文木を作らせない包み越しに読ませる（上の「方式の比較」）。
   ヘッダの中の範囲も、そのヘッダのパスと行で出てくる。生成ヘッダ（CMake の生成ターゲット・Kconfig の `make prepare` で
   作るもの）は先に作っておく。
   - **確定できない翻訳単位は使わない（fail-closed）。** 終了コードが 0 でない翻訳単位（`#include` の解決に 1 件でも
     失敗したものを含む）の結果は捨て、`unknown.json` に理由を書く。それらが読んだファイルと、`#include` の字句で届くファイル（途中で止まって
     読めなかったもの）は、成功した翻訳単位からも見える
     共有ヘッダを含めて UNKNOWN（`GP-5`。失敗した翻訳単位で通る行を「通らない」と言わないため。#168）で、
     空白にもしないし「ビルドに入らない」ともしない。生成ヘッダが無いまま空白にすると、本当は動くコードが消えるため。
   - **ビルドの clang が pp-trace の clang より新しいとき（#34）。** 警告の指定（`-W…`。`-Wno-…` は残す）は渡さない。
     pp-trace の clang が知らないフラグは、前処理に関わらないと分かっている系統（診断・最適化の抑止など。`SOFT_FLAG_RE`）と、
     `-fsanitize=` の知らない値だけを外し、外したものを `unknown.json` の `dropped` と stderr に残す。外した `-fsanitize=` の値を
     読んだファイルの `#if` などが尋ねているとき（`__has_feature(alloc_token)` など）と、ほかの知らないフラグ（`-m…`・`-std=…`）が
     あるときは、その翻訳単位を UNKNOWN にする。pp-trace は知らない引数があっても終了コード 0 で終わるので、エラーの文で見分ける。
   - **clang の中へ渡す引数と応答ファイルも効かせる（#226）。** `-Xclang <引数>` は渡し、`@応答ファイル` は中身（入れ子も）に
     開いてから渡す。捨てると、中の `-D` が効かないまま逆の枝を「通る」と記録する。外すのは、前処理に関わらないと分かっている
     もの（プラグイン・`-mllvm`・デバッグ情報など）だけ。読めない応答ファイルと、pp-trace の clang が知らない `-Xclang` の値が
     あれば、その翻訳単位を UNKNOWN にする。
   - **ディレクティブの行は残す。** pp-trace の範囲は両端の `#elif`・`#else`・`#endif` の行を含むが、ディレクティブの行
     （`\` で続く行を含む）は通らない行に数えない。
   - **調査の範囲だけに絞れる（`--include <glob>`。#34）。** 範囲の中の通らない行は、全部を動かしたときと同じにする。範囲のファイルを読みうる
     翻訳単位を、`#include` の字句から多めに選んで（`#if` は見ない。マクロで名前を作る `#include`・応答ファイル `@…` があれば、
     読みうるとする）全部動かす。条件の枝の無いヘッダ（二重に読まないための囲みだけのもの）は、読まれればすべての行が
     通るので、読む翻訳単位が 1 つ見つかれば足りる（ほかに失敗する翻訳単位があっても UNKNOWN にならないことがある。
     全部を動かしたときとの違いはこれだけ）。範囲の外のファイルのことは何も言わない: 結果にも構成ビューにも入れず、
     `scope.json` と `presence.json` の `scope` に範囲を残す。範囲の外を単位にしようとすると `plan units`・`plan surface` が止め、
     範囲の外を根拠にした事実は `G-PRESENCE` が落とす。広く読まれる公開ヘッダに枝があると、選ぶ翻訳単位はあまり減らない。
4. **通らなかった範囲を記録する。** 同じヘッダが複数の翻訳単位から読まれ、通る範囲が翻訳単位で違うことがある。
   そのときは「どの翻訳単位でも通らない行」だけを空白にし、食い違いは `include-variance.json` に残す
   （ヘッダの扱いが翻訳単位で変わること自体が、仕様に書くべき事実になりうる）。1 つの翻訳単位で同じヘッダを 2 回読んだ
   ときは、2 回とも通らなかった行だけを、その翻訳単位で通らない行とする。
5. **構成ビューを作る（必要なときだけ）。** 正本は `skipped.json`（と `presence.json`）で、通らない行を空白に置き換えた
   写しは `--materialize` を付けたときだけ `views/<構成>/view/` に作る（構成の数だけ原典を複製しない）。`#if` 行は残し、
   行数・行の位置は原典と同じにする。翻訳単位に一度も現れないファイル（ビルドに入らないファイル）は
   `unbuilt.txt` に、読んだファイルは `built.txt` に列挙する。
6. **条件の表を作る。** 全構成の結果を重ね、行の範囲ごとに「成り立つ構成の集合」を持つ `presence.json` を作る
   （`atlas_view.py presence`）。どれかの構成で UNKNOWN のファイルは `unknown` に構成の名前を残す。
   `posix.c`・`win.c` のようにファイルごと分かれる条件と、一部の構成でしか読まないヘッダは、`unbuilt` に
   「ビルドに入らない構成」を残す（#200。`files` の行の `configs` にも、その構成は入れない）。C/C++ と TypeScript の構成を
   1 つの表に重ねられるように、構成の種類を `kinds` に残し、ファイルが構成で分かれるかは同じ種類の中で比べる。
   失敗した翻訳単位のある構成で読まれなかったヘッダは、「入らない」と言わず `unknown` に入れる。
   ナレッジの項目はこの表から presence condition を引く。
7. **索引と分析に使う。** graphify は構成ビューに対して動かす（構成ごとの分母）。clangd は構成ごとの
   `compile_commands.json` を指す。AI が読むのも構成ビューで、根拠は原典の `path:line` で書く。

### 置き場とファイルの形（案）

```
<作業フォルダ>/views/
  configurations.lock.json          # 構成名 → ビルドのオプション・断面コミット・道具の版
  <構成名>/
    compile_commands.json
    skipped.json                    # [{"path": "<相対パス>", "start": 開始行, "end": 終了行}, ...]（正本）
    include-variance.json           # { "<相対パス>": [[開始行, 終了行], ...] } 翻訳単位で食い違う行
    unknown.json                    # {"tus": [{"tu", "exit", "reason"}], "files": [UNKNOWN のファイル],
                                    #  "dropped": [外したフラグ。あれば]}
    built.txt                       # この構成で読んだファイル
    unbuilt.txt                     # どの翻訳単位にも現れないソース
    view.json                       # {"kind": "c" か "ts"}
    scope.json                      # --include で絞ったときだけ: 範囲の glob と、動かした翻訳単位の数
    view/...                        # 構成ビュー（--materialize のときだけ。原典と同じ相対パス・同じ行数）
  presence.json                     # {"files": { "<相対パス>": [{"lines": [a, b], "configs": [...]}] }, "unknown": { "<相対パス>": [構成] }, "unbuilt": { "<相対パス>": [ビルドに入らない構成] }（あるときだけ）, "kinds": { "<構成>": "c" か "ts" }, "scope": [glob]（絞ったときだけ）}
```

`presence.json` と `configurations.lock.json` は小さいので調査の置き場（`00-setup/`）に入れる。構成ビュー本体は作り直せる
派生物なので git 管理外にする（`GP-108` の `graphify-out` と同じ扱い）。

## ナレッジ項目の条件の書き方

人間用（`human-knowledge/`）にも AI 用（`ai-knowledge/`）にも、構成で変わる記述には条件を付ける。

```yaml
presence: "cfg-standard || cfg-enterprise"      # 成り立つ構成の集合（configurations.md の名前）
presence-source: views/presence.json             # 判定の出所（手で書かない）
```

- `plan units` の単位は 1 つの構成のビューを読むので、`presence` は「確かめるのに読んだ構成」になる。人間用の章・Skills・納品物・
  `index.json` では、`presence.json` から決めた「根拠の行が同じに通る構成」（`applies`。`all` か構成の並び）を見せる（#228）。
  台帳の `presence` は変えない。`applies` が言うのは行の通り方が同じことだけで、マクロの値の違いまでは見ない。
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

実装（#145）は 2 段に分ける。どちらも標準ライブラリだけで、同じ入力から同じ結果を出す。

```bash
# 1. 構成ごとに、ビルドの設定から定数の表を作る（根拠の path:line つき）
python3 tools/atlas_tsconst.py extract --source <断面の写し> --vite <断面の写し>/vite.config.ts > views/pro.defines.json
python3 tools/atlas_tsconst.py extract --source <断面の写し> --angular <断面の写し>/angular.json \
    --project app --configuration production > views/production.defines.json
# 2. 表で if の条件を決め、C・C++ と同じ形の正本を作る。presence はそのまま重ねる
python3 tools/atlas_view.py ts-build --defines views/pro.defines.json --source <断面の写し> --config pro --out views
python3 tools/atlas_view.py presence --out views --configs pro lite > 00-setup/presence.json
```

| 入力 | 読むもの | 表のどこに入るか |
|------|---------|-----------------|
| Vite | `define: { ... }` のオブジェクトのリテラル | `values`（文字列の値はコードとして読む。`'"pro"'` は文字列 pro） |
| webpack | `new DefinePlugin({ ... })` | `values` |
| Bun | `package.json` の `scripts` のコマンドの `--define K=V` | `values` |
| Angular | `angular.json` の `fileReplacements` と、差し替え先の `export const X = { ... }`。差し替えの無い構成では、ほかの構成の差し替え元と `<sourceRoot>/environments/environment.ts` をそのまま読む（#201）。`architect` と `targets` のどちらの書き方も読む | `imports`（`import { X } from` と `import { X as Y } from` で結び付いたファイルだけに効く。`import * as N` の `N.X` は決めない＝UNKNOWN） |
| 手で渡す | `--define K=V` | `values` |

決め方の決まり:

- 決めるのは**リテラルの比較と真偽だけ**（`||`・`??`・`&&`・`!`・`typeof`・`===`・`!==`・`==`・`!=`・大小比較）。
  値が式で書かれた定数は表の `unknown` に入れ、その定数に左右される条件は決めない。
  `{ A: 'false', ...overrides }` の `A` のように、後ろのスプレッドが上書きできるキーも `unknown` に入れる（#202）。
- 定数に左右されるのに決められない条件（`unknown` の定数・同じ名前のローカルの宣言や引数・扱わない書き方・型の変換を伴う比較・
  次の行へ続く波括弧の無い枝）があるファイルは、その構成では `unknown.json` の `files` に入る（`GP-5`。fail-closed）。
  理由は `unknown.json` の `conditions` に行つきで残る。
- 定数に関係しない条件（`user.admin` など実行時の値）は、どちらの枝も残す。`実行時の値 && 偽` のように定数だけで決まるものは決める。
- 空白にするのは**波括弧の中の行だけ**で、`if` の行・`} else {` の行・閉じ括弧の行は残す（ディレクティブの行と同じ扱い）。
  三項演算子・JSX の `&&` による出し分けは空白にしない（言わないだけで、誤った主張はしない）。
  `if (偽) f();` のように 1 行に収まる枝も、空白にする行が無いので言わない。
- `.tsx`・`.jsx`・`.js`・`.mjs`・`.cjs` は JSX として字句にする（地の文のアポストロフィや閉じタグを文字列・正規表現と読まない。#179）。
- 定数の名前が出てこないファイルは字句にしない。`*.d.ts` は見ない。
- `node_modules`・`.git`・`.angular` は読まない。`dist`・`build`・`out`・`coverage` は、断面のルートか、`package.json`・
  `angular.json`・`tsconfig.json` と並んでいるときだけ出力の置き場と見なして読まない（`src` の下で、並ぶのが `tsconfig.json` だけなら読む。#203）。
  読まなかった置き場は標準エラーに名前とファイル数を出し、中のファイルは `unbuilt.txt` に載せる。
  ビルドのスクリプトなど、ソースとして読みたいものは `ts-build --read-dir <ディレクトリ>` で足す（置き場の中の一部だけでもよい）。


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
  participant R as 調査の置き場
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
| その他のビルド | `meson.build`・`.gn`・`.bazelrc`・`SConstruct`・`*.vcxproj`・`Cargo.toml`・独自のスクリプト | 見分けられたものだけ記録し、独自のものは人に聞く |
| TypeScript | `tsconfig*.json`・`angular.json`・`package.json` の `scripts`・バンドラの設定 | 複数の `tsconfig`、Angular の構成、ビルドの `scripts` と `define` |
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
| `00-setup/configurations.candidates.json`・`configurations.answers.json` | 候補の機械が読む形と、人の回答 |
| `00-setup/configurations.md` | 確定した構成の一覧（名前・ビルドのオプション・意味）。人が読む正本 |
| `00-setup/configurations.lock.json` | 機械が読む形。構成名 → ビルドのオプション・断面コミット・道具の版 |
| ADR | 対象から外した候補と、その理由（後から足すときの手がかり） |

確定した一覧から構成を減らすのは分母を縮める判断なので HOLD-1（`GP-106`）として扱う。足すのは
次の自律走行で取り込む（差分更新の対象が増えるだけで、既存の結果は変わらない）。

### セットアップ手順への組み込み

調査ワークフローの入口（[investigation-workflow.md](investigation-workflow.md)）の初期化の 1 段目（`setup` の走行）で行う。
既存の `init.sh` と Phase 0 の手順書は変えない（2026-12-19 決定）。道具は `tools/atlas_survey.py`（Python 標準ライブラリだけ。#12）。

1. `atlas_run.py survey scan`: 断面を読んで `configurations.candidates.md`（人が読む確認の依頼）・`configurations.candidates.json`
   （機械が読む同じ中身）・`configurations.answers.json`（回答のひな形）を書き、解析用ブランチにコミットする。
2. 人が候補を読み、`configurations.answers.json` に回答を書く。
3. `atlas_run.py survey confirm --by <名前>`: 回答から `configurations.md`・`configurations.lock.json`・外した候補の ADR を書く。
4. `finish` で本線に取り込み、`start plan` で計画の走行（初期化の 2 段目）に進む。lock が本線に無い間、`plan` 以降は始まらない。

回答の形（どの欄も人が決める。ひな形の空の欄を埋めないと確定できない）:

```json
{
  "build_system": "CMake",
  "adopt": [{"candidate": "cmake-preset:product", "name": "product", "meaning": "出荷する製品"}],
  "exclude": [{"match": "ci:*", "reason": "OS の違いだけで、製品の構成は変わらない"}],
  "add": [{"name": "field", "meaning": "現地調整用", "build": "cmake", "options": ["-DFIELD=ON"]}],
  "drop": [{"name": "old", "reason": "前に確定した構成を減らすときの理由"}]
}
```

- **どの候補も、採るか、理由つきで外すかのどちらかになるまで確定しない。** `exclude` の `match` は候補の ID か glob で、
  `adopt` に書いた候補には効かない。1 つの候補から、オプションの違う 2 つの構成を作ってもよい（`options` を書くと候補の値を置き換える）。
- CI の行列の値からはビルドのオプションが決まらないので、採るときは `build` と `options` も書く。
- GN（`.gn`）の題材で、コードが `BUILDFLAG(IS_WIN)`・`OS_WIN` などで OS ごとに分かれていれば、`gn-target:<OS>` の候補
  （`--args=target_os="win"` など）を出す。推奨は付けない（その OS の道具一式が手元に要るため。#235）。
- 前に本線に取り込んだ構成が減るときは、`drop` に理由が無いと止まる（HOLD-1）。理由は ADR の「分母から外す」に書かれ、
  完了のゲート（#44）が前の走行の分母と比べる。
- `finish` は、候補を調べたのに確定していない・確定の後で候補が変わった・採否の記録や外した理由（ADR）が無い・
  候補と確定が走行の断面のものでないときに止まる。断面が変わった後の `setup` では、`scan` からやり直す（回答のファイルは残る）。
  `survey scan` を使わずに lock を手で書いた場合は、候補との突き合わせはしない。
- 正規表現と字下げで読むので、マクロや変数で組み立てた構成、別のリポジトリにある設定、CMake のプリセットの `include` に変数が入るものは
  見つからない。CI の行列が式や別名のとき、JSON が壊れているときなど、見つけたのに読めなかったものは「注意」に書く。`third_party`・`vendor`・`node_modules` などの下は調べず、除いた置き場を一覧に出す。
- 「ファイル数」は翻訳単位の数の上限のめやす。構成ごとの正しい数は `compile_commands.json` を作るまで分からない。

## 既存の仕組みから借りるもの

調査ワークフローの中での扱いを書く。既存の仕様生成パイプライン（`scope.md`・`gates.sh` の `G-GRAPHIFY` など）は変えない（2026-12-19 決定）。

| 借りる仕組み | 調査ワークフローでの扱い |
|--------------|-----------|
| 断面（既存の `scope.md` の考え方） | 調査の置き場の `00-setup/` に、断面・構成の一覧（`configurations.md`）・調査の結果（`configurations.candidates.md`）を置く |
| `GP-108` graphify | 構成ビューに対して動かし、構成ごとの分母を作る。調査用のゲートでは「どれかの構成で通るファイル」を分母にする（既存の `G-GRAPHIFY` は変えない） |
| `GP-2` コードグラフ | ノードに「成り立つ構成」の列を足す（全構成なら `all`） |
| `GP-4` 根拠 `path:line` | 原典の行のまま（構成ビューは行が同じなのでそのまま書ける） |
| ゲート（調査用。#140） | `G-PRESENCE`（節目）: 構成で変わる範囲（`00-setup/presence.json` の行と、一部の構成でだけビルドに入るファイル。#200）を根拠に持つ事実に `presence` があるか（空と `all` は不可）。書いた構成の名前が実在し、その構成で根拠の行が 1 行でも通るか（#178）。`G-NEVER-BUILT`（完了）: どの構成でも通らない範囲が、その範囲を根拠に持つ事実か、ADR の「分母から外す」の `never-built:<パスか glob>` で扱われているか。UNKNOWN の構成があるファイルは言い切らない。`presence.json` が無ければどちらも調べないが、構成が 2 つ以上あって事実があれば完了のゲートがそのこと自体を止める（#178） |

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
