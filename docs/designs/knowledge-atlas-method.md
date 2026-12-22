# Proposal: 既存コードから AI 用と人間用の 2 系統のナレッジを自律で作り、進化させ続ける

**状態**: 段階 1〜6 の大部分を実装済み（下の「段階的な導入」）。残りは段階ごとに Issue 番号で示す
**考え方を借りる既存の規約**: GP-1〜GP-5（段階パイプライン・コードグラフ・分析・トレーサビリティ・UNKNOWN）・GP-6（監査）・GP-9（機械可読）・GP-14（図）・GP-16（敵対的検証）・GP-105（Playbook）・GP-106（Tier と HOLD）・GP-108（graphify）・SB-1（裏取り）・SB-5（非破壊）
**ワークフロー**: 既存の仕様生成パイプライン（`init.sh`・Phase 0〜4・`gates.sh`）とは独立したコードベース調査ワークフローとして動かす（2026-12-19 決定。[investigation-workflow.md](investigation-workflow.md)）。ここに出てくる GP・SB は考え方を借りる元で、既存のゲートや規約をこのために書き換えない。
**詳細**: [investigation-workflow.md](investigation-workflow.md)（独立したワークフロー・置き場・ゲート）・[configuration-views.md](configuration-views.md)（条件コンパイル）・[review-status-and-audit.md](review-status-and-audit.md)（自動の取り込み・確認状態・定期監査）・[scale-and-autonomous-run.md](scale-and-autonomous-run.md)（100 万〜800 万行と自律走行）・[planned-exploration.md](planned-exploration.md)（計画してから調べ、途中で軌道修正する）・[../analysis-devcontainer.md](../analysis-devcontainer.md)（解析用コンテナ）
**調査記録**: [../research/2026-12-knowledge-from-code.md](../research/2026-12-knowledge-from-code.md)（この提案の根拠になった調査。出典の全体もここにある）

---

## 背景と要求

codebase-atlas は、既存のソースコードから根拠付きの仕様（`specs/`）を作る。これを次の要求に合わせて広げる。

| # | 要求 | この提案での答え |
|---|------|-----------------|
| 1 | 自律で探索し、**AI 用と人間用の 2 系統**の体系的なナレッジを作る | 同じ根拠（分析物）から 2 つの成果物を投影する（下の「2 系統」） |
| 2 | 最新の手法を厳選して取り込み、**進化させ続ける** | 固定した評価で比べてから取り込む（「新しい手法の取り込み」） |
| 3 | コードを送れる先は**契約済みの提供元だけ**（Claude・GitHub Copilot・GCP など）。LLM は**クラウド SaaS の Claude（Enterprise・Team・Pro プラン）**を前提とし、ローカル LLM は必須にしない | 既定は Claude、補助は GitHub Copilot CLI。送り先の許可リストを設定に持ち、LLM を使わない決定的な処理だけを手元で行う（「モデルの利用条件」） |
| 4 | 主に **C・C++・TypeScript**。ほかの言語も足せる | 言語ごとの差は Playbook と索引の設定に閉じ込める（「言語の足し方」） |
| 5 | コンパイルオプション（プリプロセッサ条件）が大量にあっても、**指定した構成のソースを確定**できる | 構成ビュー（[configuration-views.md](configuration-views.md)） |
| 6 | **100 万〜最大 800 万行**でも成り立つ。1 プロジェクトごと、モノリポジトリが基本 | 決定的な処理を全体に、AI の読解は小さな単位で。数百万行以上は区画に分けて並列に（[scale-and-autonomous-run.md](scale-and-autonomous-run.md)） |
| 7 | 調査・探索は**自律で止まらずにやり切る** | 判断は積んで先へ進み、最後に判断待ちと保留を人に渡す（同上） |
| 10 | 生成したナレッジは**自動で束に入れる**。人の確認は単位ごとの状態として持ち、使うときに見せる。全員での確認キャンペーンもできる | 確認状態（VEX にならう）と確認の単位（[review-status-and-audit.md](review-status-and-audit.md)） |
| 11 | **定期的に監査**し、古くなったら更新する | 定期監査（同上） |
| 12 | 場当たりに順に読まず、**観点にもとづくサンプリングで調査計画を先に立て**、途中の判断条件とマイルストーンで軌道修正する。俯瞰（依存・構造）と個別要素の両方を押さえる | 観点 × 区画の層別サンプリング、俯瞰と個別の 2 本の流れ、判断条件（[planned-exploration.md](planned-exploration.md)） |
| 13 | 調査計画は**人にレビューを求める**。全体を俯瞰できる図（ドメインモデルなど）を多めにする | 計画レビューの資料（図 6 種）。初期化は 2 段（構成の確定、計画のレビュー）で、承認後は止まらない（同上） |
| 14 | 解析を始めるときは、**その解析用のブランチを作って**始める | 解析用ブランチ（[scale-and-autonomous-run.md](scale-and-autonomous-run.md#解析用ブランチ)） |
| 15 | コードベース調査は**独立したワークフロー**にする | 自分の入口・リポジトリ・規約・ゲートを持ち、既存の仕様生成パイプラインは変えない（[investigation-workflow.md](investigation-workflow.md)。2026-12-19 決定） |
| 8 | 文書には要所に**図解**を入れる | Mermaid（`GP-14`） |
| 9 | 解析用の **DevContainer**。環境によらず即時に解析できる | 解析用コンテナ（[../analysis-devcontainer.md](../analysis-devcontainer.md)） |

## 全体像

```mermaid
flowchart TB
  T["解析対象<br/>読み取り専用（SB-5）"] --> P0
  subgraph local["手元で決定的に（コードは外に出ない）"]
    P0["初期化 1 段目 断面と構成を固定<br/>構成は調査 → 人の確認 → 記録<br/>00-setup/"]
    CV["構成ビュー<br/>pp-trace"]
    IX1["広い索引<br/>graphify（GP-108）"]
    IX2["精密な索引<br/>clangd・tsserver"]
    P0 --> CV --> IX1
    CV --> IX2
  end
  IX1 --> P1["コードグラフと初期化 2 段目<br/>分母・作業リスト<br/>観点サンプリング → 調査計画 → 人のレビュー"]
  IX2 --> P2
  P1 --> P2["事実の台帳 facts/<br/>根拠 path:line・構成の条件"]
  P2 --> H["人間用<br/>human-knowledge/（章立て・図・統合ビュー）"]
  P2 --> A["AI 用<br/>ai-knowledge/（入口・項目・手順・索引）"]
  H --> P4["調査用のゲート（節目・完了）<br/>引用の実在・網羅・2 系統の一致"]
  A --> P4
  P4 --> B["束に自動で入れる<br/>確認状態は「未確認」"]
  B --> RV["人が単位ごとに確認<br/>変更開発の PR・キャンペーン"]
  RV --> AU["定期監査<br/>古さを検出して作り直す"]
  AU --> P2
```

- すべて解析対象のリポジトリの中の調査の置き場（`codebase-atlas/`。#65）で完結し、既存の仕様生成パイプラインには載せない（2026-12-19 決定。[investigation-workflow.md](investigation-workflow.md)）。
- LLM が関わるのは調査計画・事実の台帳・2 系統の読解と記述だけで、送り先は許可リストの提供元に限る。LLM はクラウドの Claude を使い、手元では動かさない。
- 解析は毎回その解析用のブランチで行い、検査に合格したら調査の置き場の本線（`atlas/<名前>`）に自動で取り込む。
- 構成ビューと索引は決定的なので、同じ断面・同じ道具の版から同じ結果が出る。道具の版は解析用コンテナで固定する。

## 2 系統のナレッジ

### 原則: 同じ根拠から 2 つを投影する

AI 用と人間用で**別々に事実を作らない**。事実の正本は事実の台帳（`facts/`。根拠 `path:line` 付きで、既存の分析物の考え方を借りる。`GP-3`・`GP-4`）で、
2 系統はどちらもそこから作る投影である。こうすると、片方だけに誤りや古い記述が残ることを監査で見つけられる。

| | 人間用（`human-knowledge/`） | AI 用（`ai-knowledge/`） |
|---|---|---|
| 読み手 | 開発者・設計者・保守担当・業務担当 | コーディングエージェント（Claude Code・GitHub Copilot など） |
| 目的 | 全体を理解し、判断する | 作業の前に必要な所だけを素早く引く |
| 形 | 29148 準拠の章立て・図・統合ビュー（`GP-8`・`GP-14`） | 短い入口と、引いて読む小さな項目 |
| 粒度 | 章・節 | 1 項目 1 事実（モジュール・API・不変条件・手順） |
| 量の方針 | 読み物として十分に | 入口は短く保ち、残りは必要なときに引かせる |
| 構成の違い | 本文に条件を併記 | 各項目に `presence` を持たせる |
| 根拠 | `[[事実ID]]`・`path:line` | 同じ ID と `path:line` を front-matter に持つ |

人間用の全体像と外部境界の図は、C4 のモデル（`human-knowledge/c4/model.json` と Structurizr DSL の `workspace.dsl`。#118）
から作る。モデルは計画の区画・外部境界と事実の台帳から `atlas_c4.py` が決定的に作り、コンテナと外部のシステムに根拠の事実を持たせる。
根拠の事実が無い要素は `unsupported` に並べて残す（消すかは人が決める）。確認の単位は `c4` 欄に要素の ID を持てば、その要素に結ばれる。
章と同じく手で直さない（台帳からの投影と合わなければゲートが止める）。描画の道具（Structurizr など）は必須にしない。

**人・運用由来の根拠（#119）**: コードだけからは確かめられない知識（運用の手順・運用の決まり・外部との取り決め）は、
`atlas_run.py ops add` で `facts/human.jsonl` に追記する。誰が（`source.by`。人の名前だけ）・何を出典に（`source.kind` と `cite`）・
いつ確かめたか（`verified_on`）を持ち、ID は `FH-<区画>-<ハッシュ>` でコードの根拠の事実（`F-`）と分ける。コードの根拠（`refs`）を
持たないので、根拠の実在やハッシュの検査にはかからない。1 行が 1 版で、確かめ直し（`ops verify`）・取り下げ（`ops retire`）も追記する。
書く前に秘密情報の検査にかける。運用の章（`human-knowledge/07-operations.md`）はここから作り、手順ごとに最後に確かめた日と期限を載せる。
期限（既定 180 日）を過ぎた事実が確認の単位（`--unit`）に結ばれていれば、`review audit` がその単位を要再確認にする。
コードの根拠と食い違う事実（`--contradicts F-…`）は判断待ちのキューに積み、積んでいなければゲートが止める。

**分析の章（#240）**: 人間用には、事実を並べた章に加えて、事実を読み解いた章（ユースケース・コンポーネントと責務・NLR 法）を
作る（`atlas_run.py analyze`）。解釈なので台帳には入れず `analysis/` に分けて置き、AI 用には流さない（[analysis-lenses.md](analysis-lenses.md)）。

AI 用の入口を短く保つのは、リポジトリの指示ファイル（AGENTS.md など）を大きくしても成功率は上がらず、
推論の費用が増えたという評価（arXiv 2602.11988。LLM に書かせたファイルは成功率が上がらず費用が約 20〜23% 増、
人が書いたファイルも成功率の差は有意でなく費用は最大 19% 増）による。

### AI 用バンドルの形（案）

```
<調査の置き場>/ai-knowledge/
  AGENTS.md                 # 入口。目次・用語・作業の約束だけ（目安 150 行以内）
  index.json                # 全項目の一覧（id・種類・対象パス・presence・source-commit・verified・単位と確認状態）
  items/<領域>/<id>.md      # 1 項目 1 ファイル。front-matter に根拠と条件
  skills/<作業>/SKILL.md    # ビルド・テスト・構成の切り替えなど、手順として使うもの（Agent Skills 形式）
```

項目の front-matter（`GP-9` の項目に、AI 用に要るものを足す）:

```yaml
---
id: AIK-payment-3f2a9c1b0d         # 永続 ID。atlas_run.py id が種類・区画・鍵から決定的に作る（#43）
type: module|api|invariant|flow|howto|glossary
derived-from: [F-payment-8c41d2e07a] # 元の事実（正本は facts/ledger.jsonl）
source-commit: <hash>
source-paths: [src/pay/charge.c:120-188]
presence: "cfg-standard || cfg-enterprise"   # 構成の条件（configuration-views.md）
units: [UNIT-payment-02b7e9f413]   # 確認の単位（review/units.jsonl。review-status-and-audit.md）
verified:
  gp16: true|false                 # GP-16 の検証を通ったか
                                   # 人の確認状態は review/status.review.jsonl が正本で、項目には書かない（#38）
generated-by: <生成器と版>
---
```

- 形式は特定の製品に結び付けない。OKF（Open Knowledge Format）の `type`・`generated.at`・`verified` に
  対応付けられる項目名を選んでおき、必要になったら変換する。
- コーディングエージェントからは、ファイルとして読ませるだけで使える。
- **配り方は Agent Skills を生成する（既定は切。#12 D25・#117）。** 常に読ませる入口（`ai-knowledge/AGENTS.md`）は小さく保ち、
  区画ごとの知識は `ai-knowledge/skills/<名前>/SKILL.md`（名前と説明を先に読み、本文は合う作業でだけ読む形）にも
  決定的に投影する（`atlas_run.py skills`。`ATLAS_SKILLS=on` で作る）。否認の項目は載せない。
  MCP サーバーでは配らない（常駐サービスを必須にしない）。既定を on にするかは、固定の題材の A/B（`tools/atlas_ab.py`。#30）で
  成功率と費用を比べてから決める。

### 2 系統の一致を監査する（ゲート案）

| ゲート（案） | 検査すること |
|--------------|-------------|
| `G-AIK-DERIVED` | AI 用の各項目の `derived-from` が台帳に実在する事実を指す。台帳に無い事実を AI 用だけに書いていない |
| `G-AIK-COVER` | 人間用（`human-knowledge/`）にあるモジュール・API が、AI 用の `index.json` にも 1 項目以上ある |
| `G-AIK-SIZE` | 入口（`ai-knowledge/AGENTS.md`）が上限の行数を超えない |
| `G-AIK-PRESENCE` | 構成で変わる根拠を持つ項目に `presence` がある |

これらは調査ワークフローのゲート（節目・完了の 2 層。[investigation-workflow.md](investigation-workflow.md#ゲート2-層)）に入れ、`gates.sh` には足さない。

## モデルの利用条件（コードの送り先）

- 解析対象のコードを送ってよいのは、**組織が契約・許可した提供元だけ**（例: Claude、GitHub Copilot、GCP の Vertex AI）。
- **生成には Claude を既定で使い、GitHub Copilot CLI を補助に使う**（2026-12-18 決定）。
- 調査の置き場の `atlas.config.env` に許可リスト（例: `ALLOWED_MODEL_PROVIDERS=anthropic,github-copilot`）を持ち、
  走行の記録（進捗ノート）に実際に使った提供元とモデルを残す。許可リストに無い提供元を記録に見つけたら FAIL にする。
- **LLM はクラウド SaaS 型の Claude を前提とする**（Claude Enterprise・Team・Pro プラン。2026-12-19 決定）。
  ローカル LLM での実行は必須にしない。手元の機械は LLM を動かさないので、GPU は要らない。
- **プランごとのデータの扱いを確かめてから使う。** Team と Enterprise は商用規約で、送ったコードとプロンプトは
  生成モデルの学習に使われず、標準の保存期間は 30 日。Pro は個人向け規約で、「モデルの改善に使う」設定がオンだと
  学習に使われ、保存期間は 5 年になる（オフなら 30 日）。業務のコードを Pro で扱うなら、この設定をオフにし、
  組織の方針で使ってよいかを確かめる（[Claude Code のデータの扱い](https://code.claude.com/docs/en/data-usage)）。
- **機密のコードは Team・Enterprise・商用 API に限り、Pro は公開 OSS や機密でないコードに使う**（2026-12-19 決定）。
  Pro の規約は個人向けで、学習に使うかどうかは個人の設定で決まり、組織が強制も監査もできないため。
- **予算はプランの利用枠で考える。** 走行は利用枠に合わせて何回かに分け、作業リストと進捗ノートから再開する（`GP-28`）。
- 構成ビュー・索引・分母の数え方は手元の決定的な処理で行い、コードを外に出さない（解析用コンテナで完結する）。
- 埋め込み（エンベディング）や外部の索引サービスに送る場合も同じ許可リストに従う。

## 言語の足し方

| 層 | 言語ごとに用意するもの | 置き場 |
|----|----------------------|--------|
| 分母の数え方 | `enumeration.md`・`gate-snippets.sh` | Playbook（`GP-105`） |
| 広い索引 | graphify が対応しているか（約 40 言語） | 道具の対応表 |
| 精密な索引 | その言語の Language Server（C/C++ は clangd、TypeScript は tsserver） | 解析用コンテナ |
| 構成の違い | 条件コンパイル・ビルド時定数の取り出し方 | Playbook の `practices.md` |

C/C++ と TypeScript は解析用コンテナに道具を入れてある。言語を足すときは、その言語の Language Server と
ビルド情報の取り出し方を `Dockerfile` と Playbook に足す。

## 継続更新（差分で作り直す）

```mermaid
sequenceDiagram
  participant G as 解析対象の git
  participant D as 差分の判定（決定的）
  participant W as 作業（AI）
  participant V as 検証役（GP-16）
  participant R as 調査の置き場
  G->>D: 新しい断面のコミット
  D->>D: 変わったファイル → 構成ビューの差 → 影響するノード（コードグラフ・索引）
  D->>W: 作り直す単位の一覧（作業リスト）
  W->>W: 影響する事実 → human-knowledge/ と ai-knowledge/ を更新
  W->>V: 更新した単位
  V-->>W: 合否（不合格はやり直しか保留）
  W->>R: 1 単位ごとにコミット
  R->>R: 節目の取り込みゲート（2 系統の一致を含む）
  R->>R: 合格なら自動で束に入れる（確認済みの単位は要再確認に）
```

- 変わっていない単位は作り直さない。影響の範囲はコードグラフのエッジと索引の呼び出し関係で決める。
- 構成ビューの差（どの構成で通る行が変わったか）も影響の判定に入れる。
- 自動の検査を通った更新は自動で束に入れる（2026-12-19 決定）。人の確認は束に入れたあと、単位ごとの確認状態として
  積み上げる。根拠が変わった確認済みの単位は「要再確認」に戻す（[review-status-and-audit.md](review-status-and-audit.md)）。
- 定期監査（週 1・リリース時・随時）で、根拠の変化・期限切れ・生成器の更新を検出し、作り直す（同上）。

## 新しい手法の取り込み（進化させ続ける）

```mermaid
flowchart LR
  W["見張る<br/>論文・道具・形式"] --> C["候補を絞る<br/>要求 1〜9 に効くか"]
  C --> E["固定した評価で比べる<br/>同じ題材・同じ質問・同じ基準"]
  E --> D{"基準を超えたか"}
  D -- はい --> A["取り込む<br/>GP/SB の改訂・道具の版・Playbook"]
  F["変更開発・キャンペーンでの<br/>確認率・否認率"] --> E
  D -- いいえ --> K["見送り<br/>理由を記録して再評価の条件を書く"]
  A --> PR["PR で人がレビュー"]
```

1. **評価の題材を固定する。** 公開リポジトリから C・C++・TypeScript の題材を選び（例: 数万行・数十万行・
   100 万行級・数百万行級を各 1 つ）、断面のコミットを固定する。
2. **質問と基準を固定する。** 題材ごとに、答えがコードで確かめられる質問の集合（SWE-QA 系の作り方）と、
   仕様の正しさ（`G-*` ゲート・検証役の fabricated 率）、AI 用ナレッジを使ったときのエージェントの作業成功率・費用を測る。
3. **今の方式（A）と候補（B）を同じ条件で走らせる。** B が A を基準以上に上回ったものだけを取り込む。
   費用だけ増えて成功率が変わらないもの（例: 入口の指示ファイルを大きくする）は取り込まない。
   運用で集まる人の確認（否認率など）も指標に加え、否認した単位は評価の題材に足す。
   走らせ方は `tools/atlas_ab.py`（#30）に固定する。題材の断面と質問と正解（変更対象のファイル・記号・presence）を
   問題ファイルに、方式を「問題を JSON で受けて答えを JSON で返すコマンド」にして、`run` で同じ条件で走らせ、`report` で表にする。
   採点は機械で採れる指標（ファイルの Recall@K・記号の F1・presence の一致・ゲートの通過率）を主にし、LLM の採点は方式の外で補助に足す。
   キャッシュで後に走った方が有利にならないよう、問題ごとの方式の順番を種から決まる並べ替えで入れ替え、キャッシュから読んだ量を先と後に分けて出す。
   取り込みを判断する前に、同じ方式を 2 つの名前で走らせて（A と A）物差しの揺れを測り、それより小さい差は差と見なさない。
   問題ファイルの形は #34 の軸 3（下流エージェントの比較）と共有する。
4. **取り込みはフレームワークの規約として行う。** 取り込んだ知見は調査ワークフローの規約の改訂として記録し（既存の GP/SB に効くものは、仕様生成ワークフロー側の改訂として別に提案する。
   採番はこのリポジトリだけ。CLAUDE.md の「採番権の所在」）、道具の版は解析用コンテナで上げる。

## 段階的な導入

| 段階 | 内容 | 実装した部分 | 残り |
|------|------|------|------|
| 1 | 解析用コンテナ（clang 一式・pp-trace・bear・TypeScript・graphify）と CI でのビルド確認 | 実装済み（`.devcontainer/`。PR #11） | なし |
| 1b | 調査の置き場の雛形と入口、調査用のゲートの枠（[investigation-workflow.md](investigation-workflow.md)） | 実装済み（`atlas_run.py` の `init`・`start`・`milestone`・`finish`・`gate`。#49・#65・#37） | なし |
| 2 | 構成ビューの生成器（`tools/`、Python 標準ライブラリ）と C/C++ の Playbook | 生成器（`atlas_view.py`。#35）・ゲート `G-PRESENCE`・`G-NEVER-BUILT`（#140）・静的索引（`atlas_clangd.py`。#36）・C/C++ の Playbook（`playbooks/c-cpp/`。mimalloc で実測。#141）・TypeScript のビルド時定数（`atlas_tsconst.py`。#145） | 複数の Playbook の併用（#186） |
| 3 | AI 用バンドルのテンプレートと `G-AIK-*` ゲート | 実装済み（項目・`index.json`・入口・`G-AIK-*`・ID の検査。#42・#43）。Agent Skills の投影（#117） | なし |
| 4 | 差分更新（影響範囲の判定と作業リストの生成） | 実装済み（作業リスト `units worklist`。#112。差分から単位への対応付け `review map`。#26。根拠のハッシュにマクロ・型の定義も入れる（新しい導入の既定。前からの導入は `ATLAS_HASH_DEFINITIONS=on` を足す）。#125） | なし |
| 5 | 自律走行（作業リスト・予算・Decision Queue を使った止まらない走行）と評価の題材 | 実装済み（予算・判断待ちと未検証のキュー・再開・利用量。#19・#50・#51。モデルの割り振り #29。A/B の道具 #30） | 固定の題材での実測（#29・#30）と大規模での答え合わせ（#34） |
| 6 | 確認状態・使うときの表示・定期監査・変更開発での確認・確認キャンペーン（[review-status-and-audit.md](review-status-and-audit.md) の段階 A〜E） | 実装済み（A〜E。#25・#24・#38・#26・#113・#114・#115・#116）。人・運用由来の根拠（#119）、C4 のモデル（#118）、納品用の設計書（#120） | なし |

### 研究記録の推奨の扱い

[調査記録](../research/2026-12-knowledge-from-code.md) の「採用を勧めるもの」の扱い（研究記録は書き換えないので、ここに書く）。

| 推奨 | 扱い |
|---|---|
| 1. 保存形式を OKF 準拠の Markdown 束に統一する | 採用（D27）。正本は項目と台帳のまま、`atlas_run.py okf` が OKF v0.3 の束（`okf/`）を決定的に書き出す（[optional-tools.md](../optional-tools.md)。#142） |
| 2. AGENTS.md を短く保ち、束への参照だけを書く | 採用（`atlas_run.py pointer`。#12 D21・D22） |
| 3. 手順の知識を Agent Skills で渡す | 採用。既定は切（#117・#12 D25） |
| 4. 探索の土台に codebase-memory-mcp、精密な参照に Serena | 採用（D27）。作業者が使う任意の MCP サーバとして案内する（[optional-tools.md](../optional-tools.md)）。根拠と分母は構成ビュー・clangd（#36）・graphify（`GP-108`）のまま。必須にはしない（D25） |
| 5. wiki 生成と差分更新は OpenWiki を土台か手本にする | 採用（D27）。比べる相手として A/B（#30）の方式に入れる（`tools/atlas_ab_openwiki.py`）。差分更新は自前（#112・#26）のまま |
| 6. アーキテクチャ図は Structurizr DSL を生成対象にする | 採用（`human-knowledge/c4/`。#118）。最上位（区画と外部境界）は計画レビューで人が決める |
| 7. ADR・用語集・ドメインモデルは下書きとして人の確認状態で区別する | 採用（ADR #44、用語の候補 #28、確認状態 #38） |
| 8. 評価は過去の issue で A/B を取る | 道具は実装（#30）。実測は残り |

## 決めてほしいこと

1. ~~スコープ境界を動かすか~~ → 2026-12-19 の決定（独立したワークフロー）で、`pipeline.md` のスコープ境界は動かさない。
   調査ワークフローは自分の境界（常駐サービスや DB を持たず、1 回の走行はローカルのコマンドとファイルで完結する）を持つ。
   CLAUDE.md に 2 つ目の入口を書き足すのは #49 で行う（2026-12-19 決定）。
2. ~~AI 用バンドルの置き場~~ → **決定済み**（2026-12-19。#12 D22 で D21 を見直し）: codebase-atlas を解析対象のリポジトリに
   道具として導入し、正本は解析対象のリポジトリの `codebase-atlas/`（`ai-knowledge/` など）に置く。codebase-atlas のリポジトリには
   解析対象に固有の情報を残さない。解析対象の入口ファイル（AGENTS.md など）には、束の場所と使い方の数行（`atlas_run.py pointer`）だけを貼る。
3. ~~対象のビルドの仕組みと構成の数~~ → **決定済み**（2026-12-18）: 事前には決めず、対象のセットアップ時に
   機構が調べて候補を出し、人が確認して確定・記録する（[configuration-views.md](configuration-views.md#セットアップ時の調査と確定)）。
4. ~~送り先の許可リスト~~ → **決定済み**（2026-12-18）: 生成は Claude を既定、GitHub Copilot CLI を補助とする。
   使うモデルは `atlas.config.env` の `ATLAS_MODEL` と、単位の種類と大きさで割り振る表 `ATLAS_MODEL_RULES`（#29）に書く。
   表の中身は最初の題材で比べて決めた（2026-12-22）: 生成と検証は `sonnet`、保留の単位の作り直しだけ `opus`、`haiku` には割り振らない
   （[測定の記録](../evaluations/2026-12-22-determinism-measurements.md)）。`ATLAS_MODEL_RULES` の既定は空のまま。
5. ~~解析用コンテナのイメージを配るか~~ → **決定済み**（2026-12-19）: 無料で済む間は GitHub Container Registry に公開する（#12 D20）。
   公開の仕方と条件は [analysis-devcontainer.md](../analysis-devcontainer.md#公開イメージ)。

## 出典

調査の全体と出典の一覧は [調査記録](../research/2026-12-knowledge-from-code.md) にある。ここには方式に直接効いたものだけを挙げる。

- AGENTS.md の評価（大きな指示ファイルは費用だけ増える）: https://arxiv.org/abs/2602.11988
- Agent Skills: https://agentskills.io/home
- OKF v0.3: https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3
- OpenWiki（差分更新と PR）: https://docs.langchain.com/oss/openwiki/automate-updates.md
- CodeWiki: https://arxiv.org/abs/2510.24428
- OpenVEX（確認状態の形の手本）: https://github.com/openvex/spec/blob/main/OPENVEX-SPEC.md
- Claude Code のデータの扱い（プランごとの学習と保存期間）: https://code.claude.com/docs/en/data-usage
- SWE-QA: https://arxiv.org/abs/2509.14635v1
- 条件コンパイル・100 万行と自律走行・計画してから調べる方式の出典は、それぞれの文書の末尾にある。
