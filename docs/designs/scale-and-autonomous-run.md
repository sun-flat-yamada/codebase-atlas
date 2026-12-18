# Proposal: 100 万行規模に耐え、自律で止まらずに走り切る

**状態**: 提案（未実装）
**関連する規約**: GP-2（コードグラフ）・GP-10（縦串）・GP-15（並列）・GP-16（敵対的検証）・GP-17（work-plan）・GP-18（ロードマップ）・GP-28（中断耐性）・GP-101（進捗の正本）・GP-103（ゲートの適用単位）・GP-106（Tier と HOLD）・GP-108（graphify）・SB-11（分母消化）・SB-12（高影響宣言の独立検証）
**全体の設計**: [knowledge-atlas-method.md](knowledge-atlas-method.md)

---

## 要求

- 対象のコードベースが **100 万ステップ（約 100 万行）** でも成り立つこと。
- 調査・探索は**人の確認を待たずに自律で進み、できる限り止まらずに最後までやり切る**こと。
  人が関わるのは、判断を集めた最後のレビュー（PR）とする。

## 規模の見積もり

| 根拠 | 規模 | わかること |
|------|------|-----------|
| CodeWiki（arXiv 2510.24428） | 16K〜1.7M 行のリポジトリで評価。最大は C の約 1.7M 行 | 階層的にモジュールへ分け、葉のモジュールを約 32K トークンずつ LLM に読ませれば 100 万行級でも文書化できる。品質は規模より言語に左右された |
| clangd（Chromium） | 48 コア・64 GB の機械で最初の索引に 2〜3 時間。索引は約 550 MB（ディスク）・約 2.7 GB（メモリ） | 1 構成の精密な索引は 1 台で作れる。構成が多いなら共有の索引サーバーに置く |
| clangd-indexer と clangd-index-server | 静的な索引を作り、gRPC で配る（1 サーバー 1 索引） | 構成ごとの索引を 1 回作り、作業者全員で使い回せる。差分更新はしないので定期的に作り直す |
| codebase-memory-mcp（tree-sitter） | Linux（約 2,800 万行）を約 3 分で索引化と報告 | tree-sitter の広い索引は 100 万行なら数分以内。graphify も同じ種類の解析 |

100 万行は、C で言えば翻訳単位が数千〜1 万程度、AI が読む単位（約 32K トークン）に分けると数百〜千個程度になる。
**全体を 1 回で AI に読ませることはできないが、決定的な処理は全体に、AI の読解は小さな単位ごとに**行えば足りる。

## 設計の原則

```mermaid
flowchart LR
  subgraph det["決定的な処理（全体を機械で。速い・再現できる）"]
    d1["構成ビュー<br/>pp-trace"]
    d2["広い索引<br/>graphify（tree-sitter）"]
    d3["精密な索引<br/>clangd / tsserver"]
    d4["分割<br/>モジュール階層と作業リスト"]
  end
  subgraph llm["AI の読解（小さな単位ごとに。並列）"]
    l1["葉モジュールの分析<br/>約 32K トークン"]
    l2["上位モジュールの要約<br/>子の要約だけを読む"]
    l3["横断の関心事<br/>索引で呼び出し元を引く"]
  end
  det --> llm --> out["2 系統のナレッジ<br/>人間用 specs/・AI 用バンドル"]
```

1. **全体に掛けるのは決定的な処理だけ。** 構成ビュー・graphify・clangd の索引は機械で全体に掛ける。
   AI に「全体を眺めて」頼まない。分母（`GP-2`）も機械の数え方で検算する（`GP-108`）。
2. **AI が読む単位を小さく保つ。** モジュール階層の葉を約 32K トークンに収まるよう分ける（CodeWiki の方式）。
   上位のモジュールは子の要約と索引だけを読んで書く（下から上へ）。これは `GP-10` の縦串と `GP-103`
   （ゲートの適用単位を量で縛る）と同じ向きの考え方で、単位の上限を数で決めることで巨大な単位を作らせない。
3. **共有するものは 1 回だけ作る。** ヘッダ・共通ライブラリ・横断の関心事（`GP-11`）は、使う側ごとに読み直さず
   1 つの項目として作り、他から参照する。
4. **構成ごとの差は条件で持つ。** 構成ごとにナレッジを複製しない。項目は 1 つで、成り立つ構成を
   presence condition で持つ（[configuration-views.md](configuration-views.md)）。
5. **差分更新を普段の運用にする。** 2 回目以降は変わったファイルから影響を受けるノードだけを作り直す
   （[knowledge-atlas-method.md](knowledge-atlas-method.md) の「継続更新」）。全体の作り直しは道具の版を上げたときだけ。
6. **精密な索引は共有サーバーに置く（大規模時）。** 構成ごとに clangd-indexer で静的な索引を作り、
   clangd-index-server で配る。作業者（人も AI も）はそれを読むだけにする。

### 機械の目安（100 万行・C/C++・1 構成）

| 処理 | 目安 | 備考 |
|------|------|------|
| 構成ビュー（pp-trace を全翻訳単位に） | 数十分 | 翻訳単位ごとに独立なので並列にできる |
| graphify | 数分〜数十分 | tree-sitter の解析。構成ビューごとに 1 回 |
| clangd の索引 | 1〜3 時間 | Chromium（数千万行）で 2〜3 時間の実測から。構成ごとに 1 回 |
| 作業フォルダの容量 | 構成あたり 数 GB | 構成ビュー（原典と同じ大きさ）＋索引 |

数値は上の出典からの見積もりで、対象で測っていない。最初の 1 構成で測り、`work-plan.md` の見積もりを直す。

## 自律で走り切る仕組み

既存の `GP-106`（Tier と HOLD）は「HOLD は判断を止めるがセッションを止めない」（ルール5）と決めている。
これを、人がいない間も止まらずに進む運用として具体化する。

```mermaid
flowchart TB
  start["初期化<br/>作業リスト（JSON）・進捗ノート・最初のコミット"] --> pick
  pick["次の単位を選ぶ<br/>作業リストの未完了・依存が済んだもの"] --> work
  work["1 単位を作る<br/>分析 → 記述 → per-slice 監査"] --> eval
  eval{"別の検証役が判定<br/>（GP-16・合格基準つき）"}
  eval -- 合格 --> commit["コミット＋進捗ノート更新<br/>作業リストの状態だけ変える"]
  eval -- 不合格 --> retry{"やり直しは上限内?"}
  retry -- はい --> work
  retry -- いいえ --> park["保留にして理由を記録<br/>（Verification Queue）"]
  work -- HOLD に該当 --> queue["判断を Decision Queue に積む<br/>暫定の扱い・ADR ドラフト"]
  queue --> pick
  park --> pick
  commit --> budget{"予算・停止条件"}
  budget -- 続ける --> pick
  budget -- 終わり --> report["最後にまとめて提出<br/>PR：成果・判断待ち・保留の一覧"]
```

### ルール（案）

1. **初期化で作業リストを機械可読にする。** `work-plan.md`（`GP-17`）の各単位を JSON の作業リストにも書き出す。
   AI が変えてよいのは各単位の状態（`todo`・`done`・`parked`・`waiting-decision`）だけで、単位の追加・削除は
   `GP-17` の手続き（HOLD-5）による。進捗の正本は 1 つ（`GP-101`）なので、JSON は work-plan から生成し、
   食い違いをゲートで検出する。
2. **1 単位ずつ作り、毎回コミットする。** 単位を終えるたびに、成果物・作業リストの状態・進捗ノートを 1 コミットにする。
   途中で止まっても、git の履歴・進捗ノート・作業リストから再開できる（`GP-28`）。
   再開時は最初に既存のゲートを走らせ、壊れていないことを確かめてから次へ進む。
3. **HOLD に当たったら、止まらずに積んで先へ進む。** 判断は Decision Queue（`GP-106` ルール5）に積み、
   ADR ドラフト（4 節）と判断材料（件数・根拠 `path:line`）を添える。その判断に依存しない単位へ進む。
   - **暫定の扱いは「分母を縮めない側」に固定する。** HOLD-1（対象外化）なら対象に残したまま `waiting-decision` にする。
     自律の許可は範囲縮小の許可ではない（`GP-106` ルール8・`SB-11`）。
   - HOLD-6（高影響・不可逆な宣言）は確定させず、検証範囲を併記した候補として残す（`SB-12`）。
4. **失敗は保留にして先へ進む。** 同じ単位のやり直しは上限（例: 3 回）まで。超えたら `parked` にして理由を残し、
   別の単位へ進む。同一問題の仮説が 3 行に達したら HOLD-3 として積む。
5. **判定は別の検証役が行う。** 作った本人の自己評価は甘くなるため（Anthropic の長時間エージェントの設計記事）、
   合否は `GP-16` の検証役が、数値つきの合格基準で決める。基準は既存のゲート（`gates.sh`）と密度の基準（`GP-20`〜`GP-22`）。
6. **予算と停止条件を先に決める。** トークン・時間・単位数の上限と、止まる条件（全単位が `done`・`parked`・
   `waiting-decision` のどれか／予算切れ／同じゲートが連続で失敗）を初期化時に書く。
   予算切れで止まるときも、その時点の成果を PR にまとめる。
7. **最後にまとめて人に渡す。** PR に、できた範囲・Decision Queue の一覧（ADR ドラフト付き）・
   保留の一覧（理由付き）を載せる。人はここで判断を返し、次の自律走行がそれを取り込んで続きをやる。

### 人が関わる場所

| 場面 | 人がすること | 頻度 |
|------|-------------|------|
| 初期化 | 対象・断面・構成の一覧・予算を決める | 最初の 1 回 |
| 最後の PR | 成果の確認、Decision Queue の判断、保留の扱い | 自律走行 1 回ごとに 1 回 |
| 走行中 | なし（`git log` と進捗ノートで後から追える。Tier 1） | — |

## 既存の規約との関係

- `GP-106` の Tier 2（HOLD）を**弱めない**。HOLD は今までどおり人の判断を要するが、待つ間に走行を止めない。
- 今の `pipeline.md` の「スコープ境界」節は、無人の自動生成を「自動化プラットフォーム（別製品）」の領分として
  スコープ外にしている。この提案はその境界を動かすので、採用するなら ADR で決める
  （[knowledge-atlas-method.md](knowledge-atlas-method.md) の「決めてほしいこと」）。
  常駐サービスや DB は持ち込まず、**1 回の走行はローカルのコマンドとファイルだけで完結する**形を保つ。

## 出典

- CodeWiki: https://arxiv.org/abs/2510.24428
- Chromium の clangd 手順（索引の時間・容量の実測）: https://chromium.googlesource.com/chromium/src/+/master/docs/clangd.md
- clangd の索引の設計: https://clangd.llvm.org/design/indexing
- clangd remote index: https://clangd.llvm.org/guides/remote-index.html
- codebase-memory-mcp: https://github.com/DeusData/codebase-memory-mcp
- Anthropic「Effective harnesses for long-running agents」: https://anthropic.com/engineering/effective-harnesses-for-long-running-agents
- Anthropic「Harness design for long-running apps」: https://anthropic.com/engineering/harness-design-long-running-apps
