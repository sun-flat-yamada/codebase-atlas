# Research: コードからAI用・人間用ナレッジを作る最新手法の調査

**調査日**: 2026-12-17〜2026-12-18（その時点で公開されていた情報）
**状態**: 記録（この調査をもとにした方式は [designs/knowledge-atlas-method.md](../designs/knowledge-atlas-method.md) ほかの提案文書にある）
**位置づけ**: codebase-atlas に「最新の手法を厳選して取り込む」ための調査記録。取り込むかどうかは、
自分のリポジトリでの A/B で決める（[取り込みの判断](#機構への取り込み推奨と理由)）。
**関連する設計**: [knowledge-atlas-method.md](../designs/knowledge-atlas-method.md)（全体の方式）・
[configuration-views.md](../designs/configuration-views.md)（条件コンパイル）・
[scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md)（100 万〜800 万行と自律走行）・
[analysis-devcontainer.md](../analysis-devcontainer.md)（解析用コンテナ）

> 数値やスター数の一部は各プロジェクト自身の公表値で、独立した検証はしていない。論文は要旨と主要な数値の確認に留めた。
> 新しい調査は、この記録を書き換えずに別ファイルとして足す（[README.md](README.md)）。

## 結論

機構の土台には、構造索引(codebase-memory-mcp)、OKF準拠のMarkdown束、OpenWiki型の差分更新とPR承認を組み合わせるのが最も有力です。AI用と人間用は同じ根拠付きの束から出し分け、人間用の図はStructurizrのC4モデルとして生成します。

**図: AI用と人間用は、同じ根拠付きの知識束から出し分ける**

```mermaid
flowchart TB
  src["対象のコード（読み取り専用）"] --> pp["構成ごとの前処理<br/>構成ビュー（行番号を保つ）"]
  pp --> idx1["広く浅い索引<br/>codebase-memory-mcp（Tree-sitter）"]
  pp --> idx2["狭く正確な索引<br/>Serena（clangd・TypeScript の言語サーバ）"]
  idx1 & idx2 --> gen["契約先のモデルで生成<br/>根拠 path:line を付ける"]
  gen --> okf["根拠付きの知識束<br/>OKF 準拠の Markdown"]
  okf --> ai["AI 用<br/>短い AGENTS.md・Agent Skills・MCP"]
  okf --> hu["人間用<br/>wiki・C4 モデルの図・ADR の下書き"]
  chg["コードの変更"] --> diff["差分で影響を判定"] --> regen["変わった部分だけ作り直す"] --> pr["PR"] --> ok["人が承認"] --> okf
```

上から順に、構成ごとの前処理、2層の索引、契約先モデルでの生成を通って知識束に入ります。コードが変わると、下の輪で変わった部分だけを作り直し、人がPRで承認したものだけが束に反映されます。

- **大きな指示ファイルは逆効果:** 2026年の評価で、AGENTS.mdに概要を書いても成功率は上がらず、コストが20%以上増えました。常時読ませるのは独自の慣習と束への参照だけにします。
- **人間用の高い抽象度は人が確定する:** アーキテクチャ図、ADR、集約設計は、研究でも下書き水準です。用語集と境界づけられたコンテキストまでは自動化できます。
- **放置すると確実に古くなる:** AI作成PRの63%は文書を更新していません。差分更新をCIで回し、人がPRで承認する形が必要です。
- **取り込みの判断基準は自分のリポジトリでのA/B:** 「最新手法を厳選して取り込む」仕組み自体も、この評価で効果が出たものだけを残す形にします。

## 調査の範囲

2026年12月17日時点で、公式ページ、README、論文の要旨ページを実際に開いて確認しました。スター数や性能値の一部は各プロジェクト自身の公表値で、独立した検証はしていません。論文は要旨と主要数値の確認に留め、本文の精読はしていません。

## AI用ナレッジ生成の手法とツール

AI用は「常に読ませる短い指示」と「必要なときだけ引く知識」と「コード構造の索引」の3層に分ける形に収れんしています。2026年の研究では、リポジトリ概要を詰め込んだ指示ファイルは成功率を上げず、推論コストを20%以上増やすと報告されました。

### 常時読み込みの指示ファイル

- [AGENTS.md](https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-agentic-ai-foundation): OpenAIが提供し、2025年12月にLinux Foundation傘下のAgentic AI Foundationへ移った共通形式です。6万以上のOSSが採用しています。CLAUDE.mdも同じ役割です。
- [Evaluating AGENTS.md(ETH Zurich ほか、arXiv 2602.11988)](https://arxiv.org/abs/2602.11988): LLM生成でも開発者作成でも、指示ファイルは成功率をほぼ上げず、コストを平均20%以上増やしました。エージェントは指示自体にはよく従うため、効くのは「標準と違う独自の慣習」を書いたときだけ、という結論です。

### 必要なときだけ読む知識束(段階的開示)

- [Agent Skills(SKILL.md)](https://agentskills.io/home): Anthropic発のオープン形式です。起動時は名前と説明だけを読み、該当タスクで本文と参照ファイルを読みます。手順知識の格納先に向きます。
- [Open Knowledge Format(OKF)v0.3](https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3): Google Cloudが2026年11月19日に出したMarkdown+YAMLの知識束の仕様です。`type`だけが必須で、`index.md`による目次、`generated.at`と`verified`(`human:`による確認)で鮮度と人手確認の段階を表せます。
- [/llms.txt v2.1](https://llmstxt.org/): 主にWebのドキュメント向けの入口ファイルです。上位1万サイトでの採用は約5.9%(2026年5月)で、主要LLM事業者は利用を公約していません([集計記事](https://dev.to/searchless_ai/llmstxt-adoption-in-2026-only-586-of-top-sites-use-it-but-early-data-reveals-a-clear-signal-39na))。リポジトリ内では目次の書き方の参考程度です。
- [Codified Context(arXiv 2602.20478)](https://arxiv.org/abs/2602.20478): 10.8万行のC#で、常時読む「憲法」、19の領域別エージェント、必要時に読む34本の仕様書の3層を283セッション運用した実例です。

### コード構造の索引(MCPで提供)

- [codebase-memory-mcp](https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/HEAD/README.md): Tree-sitterでコードと設定・IaC・文書を知識グラフ化し、17のMCPツールで引けます。MIT、ファイル変更の監視で再索引します。[論文(arXiv 2603.27277)](https://arxiv.org/abs/2603.27277)ではトークン約10分の1、ただし回答品質は83%でファイル探索型の92%を下回りました。
- [GitNexus](https://cdn.jsdelivr.net/gh/abhigyanpatwari/GitNexus@main/README.md): シンボル・呼び出し・実行フローのグラフと影響分析を提供し、AGENTS.md/CLAUDE.mdやSkillsも書き出します。ライセンスが非商用(PolyForm Noncommercial)なので、業務利用では注意が要ります。
- [Serena](https://github.com/oraios/serena): 言語サーバ経由でシンボル単位の検索と編集を40以上の言語で提供します。約3.1万スター。
- [aider repo map](https://aider.chat/docs/repomap.html): ファイル間の依存グラフを順位付けし、約1kトークンの要約地図を毎回渡す方式です。軽量な「地図」の作り方の手本になります。

### 一括パッキング

- [Repomix](https://cdn.jsdelivr.net/npm/repomix@1.14.0/README.md): リポジトリを1ファイルにまとめ、Tree-sitter圧縮、トークン計測、Secretlintによる秘密情報検査を行います。`--skill-generate`でSkill形式の参照一式も作れます。MIT。

## 人間用ドキュメント生成の手法とツール

人間用は「リポジトリwikiの自動生成」が実用段階に入った一方、アーキテクチャ図・ADR・ドメインモデルのような抽象度の高い成果物は、研究でも「人の判断を補う下書き」の水準に留まっています。wiki型の多くはAI用(MCPやAGENTS.mdからの参照)も兼ねます。

### リポジトリwikiの自動生成(AI用も兼ねる)

- [DeepWiki(Cognition)](https://docs.devin.ai/work-with-devin/deepwiki-mcp): 公開リポジトリのwikiを無料で提供し、MCPの3ツール(構造・本文・質問)で引けます。非公開リポジトリはDevinの契約が必要です。
- [Code Wiki(Google)](https://developers.googleblog.com/en/introducing-code-wiki-accelerating-your-code-understanding/): 2025年11月公開のプレビューです。コードに紐づくwiki、アーキテクチャ図・クラス図・シーケンス図、チャットを作り、変更ごとに再生成します。非公開リポジトリ向けのGemini CLI拡張は順番待ちです。
- [OpenWiki(LangChain)](https://www.langchain.com/blog/introducing-openwiki-an-open-source-agent-for-repo-documentation): 2026年7月公開のOSSです。git差分で必要な箇所だけ更新し、AGENTS.md/CLAUDE.mdにはwikiへの短い参照だけを書きます。[0.2でOKF形式に対応](https://langchain.com/blog/openwiki-0-2-adds-okf-support)し、frontmatter・index・変更ログを持ちます。
- [deepwiki-open](https://github.com/AsyncFuncAI/deepwiki-open): MIT、約1.8万スター。図とコードマップ付きのwikiを、Ollamaによるローカルモデルでも作れます。
- [CodeWiki(arXiv 2510.24428)](https://arxiv.org/abs/2510.24428): 階層分解と再帰的なマルチエージェント処理で、本文と構造図・データフロー図を作るOSSです。7言語の評価でDeepWikiの64.06%に対し68.79%でした。

### 関数・モジュール単位の説明

- [DocAgent(ACL 2025 Demo)](https://aclanthology.org/2025.acl-demo.44): 依存関係の順(トポロジカル順)に読み進め、Reader・Searcher・Writer・Verifierなど5役で書きます。処理順が性能に効くことを示しました。

### アーキテクチャ図

- [Structurizr(C4のモデル・アズ・コード)](https://docs.structurizr.com/ai): AIワークフローには図のコード(Mermaid、PlantUML)ではなく「モデルのコード」を勧めています。1つのモデルから複数の図を作り、MCPサーバでDSLの検証と抜けの指摘ができます。
- [アーキテクチャビュー自動生成の評価(arXiv 2603.21178)](https://arxiv.org/abs/2603.21178): 340リポジトリ・4,137ビューの評価で、構文的に正しい図は作れるものの、抽象度がコード寄りにずれる問題が一貫して残りました。

### 設計判断の記録(ADR)

- [ADR生成の文脈戦略(arXiv 2604.03826)](https://arxiv.org/abs/2604.03826): 直近3〜5件のADRを文脈に入れるのが品質と効率の釣り合いが最もよく、検索による選択は横断的な判断でだけ少し効きました。
- [コミットからの設計判断抽出(arXiv 2609.03721)](https://arxiv.org/abs/2609.03721): 内容の一致度は高い一方、出力が長く実装寄りで、判断の理由が抜けがちでした。

### ドメインモデルと用語集

- [DDD自動化の実践(arXiv 2603.26244)](https://arxiv.org/abs/2603.26244): 用語集、イベントストーミング、境界づけられたコンテキストまでは使える成果物が出ましたが、集約設計と技術対応づけでは誤りが積み重なりました。
- [軽量なドメインモデル逆解析(MODELS 2026)](https://conf.researchr.org/details/models-2026/models-2026-research-papers/25/Towards-Lightweight-Domain-Model-Reverse-Engineering-from-Source-Code): 構造と意味のヒューリスティクスで要素を絞り、小さなローカルモデルを繰り返し使ってドメイン概念を抽出します。GPU 1枚で動き、社外にコードを出せない現場に向きます。

## コード変更への追従と継続更新の仕組み

継続更新は「git差分で該当ページだけ直し、PRで人が承認する」方式と「事実の根拠をコードに結び、根拠が変わったら古いと判定する」方式の組み合わせが最も進んでいます。放置すると劣化は確実で、AIが作ったPRの63.2%はコードだけ変えて文書を更新せず、その後90日で文書が追いついたのは24%に留まりました([Documentation Drift in AI-Generated PRs、arXiv 2610.27381](https://arxiv.org/abs/2610.27381))。

**図: 文書は差分で直し、確定は人のPR承認で行う**

```mermaid
flowchart LR
  c["① 新しいコミット"] --> f["② 変わったファイル"]
  f --> i["③ 影響する項目<br/>根拠 path:line から逆引き"]
  i --> r["④ 該当ページだけ作り直す"]
  r --> v["⑤ 自動の検査<br/>食い違い・古さの候補"]
  v --> p["⑥ PR を人が承認<br/>verified を更新"]
```

自動の検査は候補を絞るところまでに留め、束に入れるかどうかは人がPRで決めます。承認の記録が、そのまま項目の鮮度と確認者の情報になります。

| 方式 | 代表例 | 起動のきっかけ | 何を直すか | 人の関与 |
| --- | --- | --- | --- | --- |
| 差分による部分更新とPR | [OpenWiki](https://docs.langchain.com/oss/openwiki/automate-updates.md) | CIの定期実行 | 前回以降のコミットに関わるページと根拠 | 文書PRを人が承認 |
| 根拠付きの主張 | [OpenWiki Grounded Claims](https://docs.langchain.com/oss/openwiki/overview) | 根拠のコードが変わったとき | その主張を含むページ | PRで確認 |
| コードに結んだ文書と検査 | [Swimm](https://docs.swimm.io/new-to-swimm/benefits-of-code-coupled-documentation) | PRごとのCI | 埋め込んだコード片を自動同期し、大きな変更は「古い可能性」と表示 | 表示された文書を人が直す |
| 変更ごとの全体再生成 | [Code Wiki](https://developers.googleblog.com/en/introducing-code-wiki-accelerating-your-code-understanding/) | 変更のたび | wiki全体 | なし(公開リポジトリ向け) |
| 索引の差分再構築 | [codebase-memory-mcp](https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/HEAD/README.md)、[GitNexus](https://cdn.jsdelivr.net/gh/abhigyanpatwari/GitNexus@main/README.md) | ファイル監視 | グラフと索引 | なし(機械的) |
| 鮮度と確認者のメタデータ | [OKF v0.3](https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3) | 生成や確認のたび | `generated.at`と`verified`を更新 | `human:`の確認で信頼段階が上がる |
| PR単位の更新要否判定 | [README保守の研究(arXiv 2603.00489)](https://arxiv.org/abs/2603.00489) | PRごと | READMEの要更新箇所を提示 | 人が採否を決める |
| 文書とコードの食い違い検出 | [DocPrism(arXiv 2511.00215)](https://arxiv.org/abs/2511.00215) | 任意 | 誤った記述を指摘 | 人が直す |

実測では、PR単位の要否判定は過去の更新PRの約半分を拾うに留まり、食い違い検出も精度0.47〜0.67です。自動判定は「人に見せる候補の絞り込み」として使い、確定は人のPR承認に置くのが現実的です。

## 生成物の品質評価の方法

品質は「正しいか」「使うと役に立つか」「人が読んで分かるか」の3軸で別々に測るのが主流です。特にAI用は、文書の出来ではなく「入れたときと入れないときのタスク成功率とコストの差」で判断しないと、逆効果を見落とします。

| 軸 | 測り方 | 参考になる先行例 |
| --- | --- | --- |
| 正しさ(コードと食い違わないか) | 主張ごとに根拠のコード位置を持たせて照合し、食い違い検出を掛ける | [DocPrism](https://arxiv.org/abs/2511.00215)、[DocAgentのVerifierとTruthfulness](https://aclanthology.org/2025.acl-demo.44)、[OpenWiki Grounded Claims](https://docs.langchain.com/oss/openwiki/overview) |
| AIにとっての効果 | 自社リポジトリの過去のissueと修正から課題を作り、ナレッジありとなしで成功率・トークン・ツール呼び出し回数を比べる | [Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988)、[Codebase-Memory論文](https://arxiv.org/abs/2603.27277) |
| 理解を問う質問への回答力 | issueから作った「ファイルをまたぐ質問」への回答を採点する | [SWE-QA(576問、11リポジトリ)](https://arxiv.org/abs/2509.14635v1)、[SWE-QA-Pro](https://arxiv.org/abs/2603.16124) |
| 人間向けの網羅性と分かりやすさ | 観点別の採点基準を作り、LLM審査と人の抽出確認を併用する | [CodeWikiBench](https://arxiv.org/abs/2510.24428)、[アーキテクチャビュー評価](https://arxiv.org/abs/2603.21178) |
| 信頼の段階 | 誰がいつ確認したかを文書ごとに記録し、未確認や古いものを区別する | [OKF v0.3の`verified`](https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3) |

SWE-QA-Proでは、コードを探索するエージェントが直接回答より約13ポイント高い結果でした。「生成した知識を渡す」場合も、この探索型を比較の基準線に置く必要があります。

## 候補の比較表

機構の部品としてそのまま使えるのは、ライセンスが緩やかで自分の環境で動かせるOpenWiki、codebase-memory-mcp、Serena、Repomix、Structurizr、そして形式としてのAGENTS.md・Agent Skills・OKFです。種別の「形式」は仕様、「参考」は設計を借りる対象です。

| 候補 | 種別 | 対象 | 継続更新 | 成熟度・採用 | 提供形態 |
| --- | --- | --- | --- | --- | --- |
| [AGENTS.md / CLAUDE.md](https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-agentic-ai-foundation) | 形式 | AI | 手書きが前提 | 事実上の標準、6万以上のOSS | オープン形式(AAIF) |
| [Agent Skills](https://agentskills.io/home) | 形式 | AI | 手書きまたは生成 | 多数のエージェントが対応 | オープン形式 |
| [OKF v0.3](https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3) | 形式 | 両方 | 鮮度と確認者を記録 | 提案段階、OpenWikiが採用 | オープン仕様(Google Cloud発) |
| [/llms.txt v2.1](https://llmstxt.org/) | 形式 | AI | 生成ツールあり | Webで約6%、利用の証拠は薄い | オープン提案 |
| [OpenWiki](https://www.langchain.com/blog/introducing-openwiki-an-open-source-agent-for-repo-documentation) | wiki生成 | 両方(AI重視) | git差分で部分更新、PR | 2026年7月公開、導入事例あり | OSS CLI、モデルを選べる |
| [DeepWiki](https://docs.devin.ai/work-with-devin/deepwiki-mcp) | wiki生成 | 両方 | サービス側で更新 | 広く利用 | 公開は無料、非公開はDevin契約 |
| [Code Wiki](https://developers.googleblog.com/en/introducing-code-wiki-accelerating-your-code-understanding/) | wiki生成 | 人間(チャット付き) | 変更ごとに再生成 | プレビュー | 公開リポジトリのみ |
| [deepwiki-open](https://github.com/AsyncFuncAI/deepwiki-open) | wiki生成 | 人間 | 再実行 | 約1.8万スター | MIT、ローカルモデル可 |
| [CodeWiki](https://arxiv.org/abs/2510.24428) | wiki生成 | 人間 | 記載なし | 研究(評価基準付き) | OSS |
| [codebase-memory-mcp](https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/HEAD/README.md) | 構造索引 | AI | ファイル監視で再索引 | 論文あり | MIT、ローカル |
| [GitNexus](https://cdn.jsdelivr.net/gh/abhigyanpatwari/GitNexus@main/README.md) | 構造索引+生成 | 両方 | `--watch` | 活発 | 非商用ライセンス |
| [Serena](https://github.com/oraios/serena) | シンボル検索・編集 | AI | 言語サーバが即時反映 | 約3.1万スター | GPL-3.0とMIT |
| [Repomix](https://cdn.jsdelivr.net/npm/repomix@1.14.0/README.md) | 一括パッキング | AI | 再実行 | 広く利用 | MIT |
| [Structurizr](https://docs.structurizr.com/ai) | 図のモデル | 人間 | モデルを更新すれば全図が揃う | C4の定番 | DSLとMCPサーバ |
| [Swimm](https://docs.swimm.io/new-to-swimm/benefits-of-code-coupled-documentation) | コード連動文書 | 人間 | 自動同期とCI検査 | 商用製品 | 有償サービス(参考) |
| [Codified Context](https://arxiv.org/abs/2602.20478) | 運用設計 | AI | 記載なし | 実例1件 | OSSの付属リポジトリ(参考) |

## 機構への取り込み推奨と理由

推奨は「構造索引を土台に、AI用と人間用を同じ根拠付きMarkdown束から出し分け、差分更新をPRで人が承認する」構成です。部品ごとの採否は次のとおりです。

### 採用を勧めるもの

1. **保存形式はOKF準拠のMarkdown束に統一する:** AI用も人間用も1つの束に置き、`type`・`generated.at`・`verified`で鮮度と人の確認を記録します。生成物を人が確認したかどうかを機械が区別できるのが決め手です。
2. **AGENTS.md/CLAUDE.mdは短く保ち、束への参照と独自の慣習だけを書く:** ETHの評価で、概要を詰め込むと成功率は上がらずコストだけ20%以上増えると示されたためです。OpenWikiも同じ方針です。
3. **手順の知識はAgent Skillsで渡す:** ビルド、テスト、リリースなどの手順は名前と説明だけ常時読み込み、使うときに本文を読む形が文脈を最も節約します。
4. **探索の土台にcodebase-memory-mcpを置き、編集時の精密な参照にSerenaを併用する:** MITでローカル完結し、呼び出し経路や影響範囲をグラフで答えられます。論文では回答品質がファイル探索型をやや下回ったため、索引だけに頼らず探索型エージェントとの併用を前提にします。
5. **wiki生成と差分更新はOpenWikiを土台か手本にする:** git差分による部分更新、PRでの承認、根拠付き主張、OKF出力、モデル選択の自由がすべて揃う唯一のOSSです。階層分解の手法はCodeWikiから借ります。
6. **アーキテクチャ図はStructurizr DSLを生成対象にする:** 図そのものではなくC4のモデルを生成し、MCPで検証させます。研究では抽象度がコード寄りにずれやすいので、モデルの最上位(システムとコンテナ)は人が決めて固定します。
7. **ADR・用語集・ドメインモデルは「下書き+人の確定」と位置づける:** ADRは直近3〜5件を文脈に入れて下書きし、DDDは用語集と境界づけられたコンテキストまでを自動化の範囲にします。
8. **評価は自分のリポジトリの過去のissueでA/Bを取る:** ナレッジありとなしで成功率・トークン・ツール呼び出しを比べ、効かない項目は削ります。新しい手法を取り込むかどうかも、この同じ評価で決めます。

**図: 新しい手法は、自分のリポジトリで効いたものだけ取り込む**

```mermaid
flowchart TB
  n["新しい手法の候補"] --> t["自分のリポジトリの過去の issue と修正から課題を作る"]
  t --> ab["ナレッジあり／なしで比べる<br/>成功率・トークン・ツール呼び出し回数"]
  ab --> q{"効果が出たか"}
  q -- はい --> adopt["取り込む<br/>GP/SB の改訂として記録"]
  q -- いいえ --> skip["取り込まない"]
  ab --> old["既にある項目も同じ評価にかける"] --> q2{"効いているか"}
  q2 -- いいえ --> del["削る"]
```

最新の手法を取り込むかどうかも、この同じ評価で決めます。効果が出ないものは取り込まず、既にある項目も効かなければ削ります。

### 見送りや参考に留めるもの

- **/llms.txt:** Webの入口としては有効でも、リポジトリ内でエージェントの成果を上げる証拠は見つかりませんでした。
- **GitNexus:** 機能は最も近いものの非商用ライセンスなので、業務で使う機構の部品には入れず、設計の参考に留めます。
- **DeepWikiとCode Wiki:** 非公開リポジトリには契約や順番待ちが要るため、出来栄えの比較対象として使います。
- **Swimm:** 有償サービスなので、「コード片の埋め込みとCIでの古さ判定」という発想だけを取り込みます。

### 外部モデルの利用条件(2026-12-18に決定)

コードを送ってよいのは、許可した契約先(Claude、GitHub Copilot、GCP)だけです。これに合わせて、上の推奨は次の条件付きで使います。

- **OpenWiki:** 既定の提供元はOpenRouterなので、AnthropicかGitHub Copilotに切り替えます([自動更新のドキュメント](https://docs.langchain.com/oss/openwiki/automate-updates.md)はCopilotのOAuthトークンでの接続に触れています)。CIの匿名テレメトリは`OPENWIKI_TELEMETRY_DISABLED=1`で止め、LangSmithへのトレース送信は使いません。
- **codebase-memory-mcp、Serena、Repomix:** モデルを使わずローカルで動くので、条件の影響を受けません。
- **DeepWikiとCode Wiki:** 非公開リポジトリにはCognitionとの契約が要るか、まだ使えないため、対象のコードには使いません。
- **GitNexusのwiki生成とdeepwiki-open:** 使うなら接続先を契約先のモデルに限ります。deepwiki-openがGCP経由のGeminiにつなげるかは未確認です。
- **ローカルモデル:** 必須ではなくなりました。

### 対象言語と索引の組み立て(2026-12-18に決定)

対象は主にC、C++、TypeScriptで、他の言語も後から足せることが条件です。このため、索引は「広く浅い層」と「狭く正確な層」の2層にします。

- **広く浅い層(codebase-memory-mcp):** 164のTree-sitter文法を内蔵し、C、C++、TypeScriptは型の解決にも対応しています([README](https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/HEAD/README.md))。全体の地図、呼び出し経路、影響範囲を受け持ち、言語を足すときは文法があればまず使えます。
- **狭く正確な層(Serena):** C/C++はclangdを自動で用意し、TypeScriptはtypescript-language-serverを使います([対応言語](https://oraios.github.io/serena/01-about/020_programming-languages.html))。新しい言語は言語サーバのアダプタか外部の言語サーバの登録で足せます。
- **C/C++の前提:** clangdで正しく参照をたどるには、リポジトリ直下に`compile_commands.json`が要り、言語規格のフラグとインクルードパスを含める必要があります([C/C++設定ガイド](https://oraios.github.io/serena/03-special-guides/cpp_setup.html))。ビルドからこのファイルを作る手順を、機構の前処理に組み込みます。
- **確かめること:** codebase-memory-mcpのREADMEはマクロやプリプロセッサの扱いに触れていません。マクロの多いC/C++では、Tree-sitter側の関係がずれていないかを対象リポジトリで確かめ、ずれる部分はclangd側の結果を正とします。

### プリプロセッサ条件の多いコードで、指定した構成のソースを確定する方式(2026-12-18追加)

**結論:** 本物のコンパイラに構成ごとのビルド設定を通して、どの行が有効かを記録し、元のファイルの行番号を保ったまま無効な行だけを空行にした「構成ビュー」を中間コードベースとして作る方式を勧めます。`clang -E`で全文を展開した結果は主役にせず、マクロ展開を確かめる参照用に留めます。構成を並べきれない問いには、行ごとの「有効になる条件」(presence condition)を添えて答えます。

**調べてわかったこと**

- **部分プリプロセッサ(unifdef、coan):** 指定したマクロだけを定義済みか未定義として`#if`を畳み、知らないマクロの条件はそのまま残します。コメントとマクロ呼び出しが残るので人が読むのに向きます。ただしどちらも`#include`を追わないため、ヘッダで定義されるマクロは別に与える必要があり、ビルドの`-D`指定や生成ヘッダと食い違うことがあります。unifdef 3はC++とマクロ展開に、coanは関数形式マクロとディレクトリの再帰処理に対応しています。
- **コンパイラのプリプロセッサ記録:** clangは`#if`や`#elif`ごとの評価結果と、読み飛ばした範囲を元ファイルの行と列で報告でき、pp-traceでYAMLとして取り出せます。clangdがエディタで無効な領域を灰色にするのも同じ仕組みです。実際のビルド設定(`compile_commands.json`)をそのまま使うので、生成ヘッダ、`-D`、インクルードパスまで正確に反映されます。
- **構成ごとのコンパイルDB:** clangdは最寄りの`compile_commands.json`を1つだけ使うため、構成ごとに別のビルドディレクトリとDBを作り分ける必要があります。
- **全構成をまとめて扱う解析:** PatchLens(FSE 2026)はTree-sitterで展開前のCを解析し、`#if`の入れ子とビルドシステム(Kbuild、Autotools、Make)のファイル選択条件から、変更箇所ごとに「どの構成で効くか」の論理式を作ります。Linuxのパッチの約89%を1件あたり約47ミリ秒で処理し、手で確かめた500件に誤りはなく、5.4%は安全側に広めでした。KconfigのLinuxならkmax(GPL-2.0)で条件式を出せます。SuperCやTypeChefは全構成を一度に構文解析できますが、研究用で保守は細っています。
- **LLMの位置づけ:** 構成に依存するコンパイルエラーの検出で、LLMは対象単位では適合率92%、再現率97%と高い一方、どの構成で壊れるかの単位では再現率52%にとどまりました(arXiv 2601.16755)。構成の確定はLLMに任せず決定的な処理で行い、LLMは説明や要約に使います。

**方式の比較**

| 方式 | 正確さ | 元の行との対応 | 人とAIの読みやすさ | 必要なもの |
| --- | --- | --- | --- | --- |
| 1. 構成ごとに`clang -E`で全展開 | 高い | 行マーカー経由で間接的 | 低い(ヘッダまで展開され、コメントが消える) | 動くビルド設定 |
| 2. unifdefやcoanで部分前処理 | 与えたマクロの範囲で正確 | 行を消すとずれる(空行化で回避できる) | 高い | マクロの一覧だけ |
| 3. コンパイラの記録から構成ビューを作る(推奨) | 高い | 同じ行番号 | 高い | 設定生成まで動くビルド(コンパイルは不要) |
| 4. 行ごとに条件式を付ける | 安全側に広め | 同じ行番号 | 条件式付きで読む | ビルド定義の読み取り |

**提案する前処理の流れ**

1. **構成の定義:** 構成ごとに名前、入力(CMakeのオプション、Kconfigの`.config`、`-D`の一覧など)、ターゲットとツールチェーンをファイルに書き、ハッシュを付けて版管理します。同じコミットと同じ定義からは同じ結果が出ることを保証の単位にします。
2. **構成ごとのビルド設定:** 構成ごとに別ディレクトリで設定を生成し、CMakeなら`CMAKE_EXPORT_COMPILE_COMMANDS`、MakeならBearで`compile_commands.json`を作ります。生成ヘッダもここで作ります。
3. **有効行マップ:** 各翻訳単位をclangのプリプロセッサだけで処理し、`#if`の評価結果、読み飛ばした範囲、読み込んだヘッダ、マクロ定義を元ファイルの行で記録します。ヘッダの行は、その構成のどれかの翻訳単位で有効なら有効とし、どの翻訳単位経由かも残します。
4. **構成ビューの生成:** その構成でビルドされるファイルだけを集め、無効な行を空行に置き換えて行番号をそろえます。コメント、マクロ呼び出し、指令の行は残すので、根拠のリンクは元のリポジトリの行をそのまま指せます。
5. **全構成の条件:** 3とは別に、PatchLensのやり方にならって行や関数ごとの条件式を求め、知識の各項目に「どの構成で成り立つか」として付けます。全構成で成り立つ項目は1回だけ作り、構成で変わる部分だけを構成別に作ります。
6. **索引と知識束:** codebase-memory-mcpとSerena(clangd)を構成ビューごとに走らせ、clangdにはその構成の`compile_commands.json`を渡します。OKFの各項目には構成IDと条件式を持たせます。
7. **検証と差分更新:** 構成ビューの有効行を、実ビルドで実際にコンパイルされた結果やunifdefの結果と突き合わせます。コミットごとには、入力が変わった翻訳単位だけを処理し直します。

**図: 構成ごとに、行番号を保った構成ビューを作ってから索引する**

```mermaid
flowchart TB
  s1["1. 構成の定義<br/>名前・入力・ツールチェーン・ハッシュ"] --> s2["2. 構成ごとのビルド設定<br/>compile_commands.json（CMake / Bear）"]
  s2 --> s3["3. 有効行マップ<br/>clang のプリプロセッサだけ（pp-trace）"]
  s3 --> s4["4. 構成ビュー<br/>無効な行を空行にして行番号を保つ"]
  s1 --> s5["5. 全構成の条件<br/>行・関数ごとの presence condition"]
  s4 --> s6["6. 索引と知識束<br/>構成 ID と条件式を持たせる"]
  s5 --> s6
  s6 --> s7["7. 検証と差分更新<br/>変わった翻訳単位だけ処理し直す"]
  nb["ビルドが動かない"] -. 代わりの道 .-> un["coan / unifdef で部分前処理<br/>評価できない条件は「未確定」"]
  un -.-> s4
```

1〜4 が構成ごとに正確なビューを作る本線です。5 の条件式は全構成についての問いに答えるために使い、点線はビルドが動かないときの代わりの道です。

**構成が多すぎるとき:** 全組み合わせは並べず、出荷する製品構成など名前のある構成だけ構成ビューを作ります。それ以外の「この条件ではどうなるか」という問いには、行ごとの条件式に構成の値を当てはめて答え、必要なときだけ3と4で確かめます。

**ビルドが動かないとき:** coanかunifdefに既知のマクロの一覧を与えて部分前処理し、評価できなかった条件はそのまま残して「未確定」と印を付けます。

**ほかの言語への広げ方:** 構成ビューを作る部品を言語ごとの差し替え口にします。TypeScriptでは、tsconfigのターゲット別設定と、ビルド時定数(Bunの`--define`やVueのコンパイル時フラグなど)で消える分岐を、同じ形の有効行マップに落とします。

### 100万〜800万行規模と自律走行への対応(2026-12-18に決定)

対象は100万行から最大800万行までとし、解析は1プロジェクトずつ、モノリポジトリを基本に行います。調査と探索は止まらずにやり切る形にしました。具体的な方式は [scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md) に書き、解析用の DevContainer（[analysis-devcontainer.md](../analysis-devcontainer.md)）と合わせて用意しました。

**規模への備え:** 全体を一度に読まず、翻訳単位とディレクトリ単位に分けて索引を作り、知識の葉は約3万2千トークン以内に収めます(CodeWiki と同じ考え方)。clangd の静的索引は、Chromium で48コア・64GBのマシンを使って2〜3時間、ディスク約550MB・メモリ約2.7GBという公表値があります。800万行では処理量がおよそ100万行の8倍になり、翻訳単位は数万、AIが読む単位は数千〜1万個になる見込みです。そこで、索引は全員で共有する1つを必須にし、解析用の機械は16コア・メモリ32GB以上を目安にします(どちらも実測ではなく、行数に比例するとした見積もり)。コミットごとには、入力が変わった翻訳単位だけを処理し直します。

**800万行での分け方:** 数百万行を超えたら、トップのディレクトリやビルドのターゲットで50万〜100万行ずつの区画に分け、区画ごとに作業の一覧を持たせて並列に走らせます。各区画は100万行の場合と同じ扱いになり、区画をまたぐ呼び出しは共有の索引から引きます。区画をまたぐ関心事と全体の要約は、全区画が終わってから1か所でまとめて書きます。走行は何回かに分けてよく、レビューしやすいよう区画ごとにPRを出せます。

**複数リポジトリの扱い(提案):** 基本は、人が1つのリポジトリに集めてから指示する形です。別案として、各リポジトリとコミットを並べた一覧ファイル(マニフェスト)を置き、解析用コンテナがそれぞれをそのコミットで取り出して1つの解析対象として扱う方法を提案しています。人が集める手間がなく、根拠を「リポジトリ@コミット:パス:行」で残せ、リポジトリごとに差分だけを更新できます。ただし、束ねたあとにビルド情報をまとめる手順は別に要ります。

**止まらない進め方:** work-plan から作業の一覧(JSON)を作り、1単位ずつ解析して1コミットにします。解析役とは別の評価役が確かめ、通らなければ上限回数までやり直し、それでも通らないものは保留として記録して次へ進みます。人の判断が要る点も仮の扱いで先へ進め、母数は減らしません。予算と停止条件を先に決めておき、全単位が終わったら最終PRを出します。人が承認するのはそこだけです。

**図: 止まらずに回り、人が承認するのは最後のPRだけ**

```mermaid
flowchart TB
  plan["作業の一覧（JSON）<br/>work-plan から作る"] --> pick["次の 1 単位を取る"]
  pick --> work["解析役が分析する"]
  work --> eval{"評価役が確かめる"}
  eval -- 合格 --> commit["1 単位 = 1 コミット"]
  eval -- 不合格 --> retry{"上限回数まで<br/>やり直したか"}
  retry -- まだ --> work
  retry -- 上限 --> park["保留として記録"]
  work -. 人の判断が要る .-> dq["仮の扱いで先へ<br/>Decision Queue に積む"]
  commit & park & dq --> more{"残りがあるか<br/>予算は残っているか"}
  more -- ある --> pick
  more -- 無い --> final["最終 PR"] --> human["人が承認する"]
```

通らない単位も保留として記録されて先へ進むため、ループは途中で止まりません。

**解析用 DevContainer:** clang 18 系(clangd、clang-tidy、pp-trace など)、bear、CMake、Node.js と TypeScript、graphify を版固定で入れたコンテナを用意しました。対象コードは読み取り専用で入れるので、どのPCでも開けばすぐ解析できます。イメージを組み立て、2つの構成で前処理の結果が変わることまで確認済みです。

### 決まったこと（2026-12-18）

- 生成には Claude を既定で使い、GitHub Copilot CLI を補助に使います(2026-12-18に決定)。
- 対象の規模は100万行級から最大800万行程度までを前提にします(2026-12-18に決定)。解析は1プロジェクトごとに行い、リポジトリはモノリポジトリが基本です。複数のリポジトリは、人が1つに集めてから解析を指示します。一覧ファイル（マニフェスト）で束ねる別案は [scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md#複数リポジトリの扱い) に提案として書きました。
- 構成を何で決めているか(CMake、Make、Kconfig、独自のスクリプト)と、構成ビューを作る名前付き構成の数は、対象プロジェクトのセットアップ時に機構が調べて候補を出し、人が確認して確定し、設定ファイルに記録します(2026-12-18に決定。[configuration-views.md](../designs/configuration-views.md#セットアップ時の調査と確定))。

## 出典

形式・標準

- [Linux Foundation: Agentic AI Foundation 設立発表(2025年12月9日)](https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-agentic-ai-foundation)
- [Agent Skills Overview](https://agentskills.io/home)
- [Google Cloud: Introducing OKF v0.3](https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3)
- [The /llms.txt file v2.1](https://llmstxt.org/)
- [llms.txt adoption in 2026(dev.to)](https://dev.to/searchless_ai/llmstxt-adoption-in-2026-only-586-of-top-sites-use-it-but-early-data-reveals-a-clear-signal-39na)

ツール

- [OpenWiki 紹介記事(LangChain)](https://www.langchain.com/blog/introducing-openwiki-an-open-source-agent-for-repo-documentation)
- [OpenWiki 0.2 OKF対応](https://langchain.com/blog/openwiki-0-2-adds-okf-support)
- [OpenWiki 概要ドキュメント](https://docs.langchain.com/oss/openwiki/overview)
- [OpenWiki 自動更新ドキュメント](https://docs.langchain.com/oss/openwiki/automate-updates.md)
- [DeepWiki MCP(Devin Docs)](https://docs.devin.ai/work-with-devin/deepwiki-mcp)
- [Introducing Code Wiki(Google for Developers)](https://developers.googleblog.com/en/introducing-code-wiki-accelerating-your-code-understanding/)
- [deepwiki-open(GitHub)](https://github.com/AsyncFuncAI/deepwiki-open)
- [codebase-memory-mcp README](https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/HEAD/README.md)
- [GitNexus README](https://cdn.jsdelivr.net/gh/abhigyanpatwari/GitNexus@main/README.md)
- [Serena(GitHub)](https://github.com/oraios/serena)
- [aider repo map](https://aider.chat/docs/repomap.html)
- [Repomix README](https://cdn.jsdelivr.net/npm/repomix@1.14.0/README.md)
- [Structurizr: AI](https://docs.structurizr.com/ai)
- [Swimm: code-coupled documentation](https://docs.swimm.io/new-to-swimm/benefits-of-code-coupled-documentation)

論文

- [Evaluating AGENTS.md(arXiv 2602.11988)](https://arxiv.org/abs/2602.11988)
- [Codified Context(arXiv 2602.20478)](https://arxiv.org/abs/2602.20478)
- [Codebase-Memory(arXiv 2603.27277)](https://arxiv.org/abs/2603.27277)
- [CodeWiki(arXiv 2510.24428)](https://arxiv.org/abs/2510.24428)
- [DocAgent(ACL 2025 Demo)](https://aclanthology.org/2025.acl-demo.44)
- [LLM-based Automated Architecture View Generation(arXiv 2603.21178)](https://arxiv.org/abs/2603.21178)
- [Context Matters: ADR生成(arXiv 2604.03826)](https://arxiv.org/abs/2604.03826)
- [コミットからの設計判断抽出(arXiv 2609.03721)](https://arxiv.org/abs/2609.03721)
- [Automating Domain-Driven Design(arXiv 2603.26244)](https://arxiv.org/abs/2603.26244)
- [Towards Lightweight Domain Model Reverse Engineering(MODELS 2026)](https://conf.researchr.org/details/models-2026/models-2026-research-papers/25/Towards-Lightweight-Domain-Model-Reverse-Engineering-from-Source-Code)
- [Documentation Drift in AI-Generated PRs(arXiv 2610.27381)](https://arxiv.org/abs/2610.27381)
- [LLMによるREADME保守(arXiv 2603.00489)](https://arxiv.org/abs/2603.00489)
- [DocPrism(arXiv 2511.00215)](https://arxiv.org/abs/2511.00215)
- [SWE-QA(arXiv 2509.14635)](https://arxiv.org/abs/2509.14635v1)
- [SWE-QA-Pro(arXiv 2603.16124)](https://arxiv.org/abs/2603.16124)

プリプロセッサと構成

- [unifdef(dotat.at)](https://dotat.at/prog/unifdef3/unifdef.html)
- [coan マニュアル](https://coan2.sourceforge.net/coan_man_1.html)
- [pp-trace User’s Manual(clang)](https://clang.llvm.org/extra/pp-trace.html)
- [clangd: Compile commands](https://clangd.llvm.org/design/compile-commands)
- [clangd: Inactive regions support via dedicated protocol(コミット)](https://lists.llvm.org/pipermail/cfe-commits/Week-of-Mon-20230410/469380.html)
- [Automated Detection of Configuration-Specific Security Vulnerabilities via Patch Analysis(PatchLens、FSE 2026)](https://arxiv.org/pdf/2606.25863)
- [An Empirical Study of Foundation Models for Variability-Induced Compilation Errors in Configurable C Code(arXiv 2601.16755)](https://arxiv.org/html/2601.16755v2)
- [kmax tool suite](https://github.com/paulgazz/kmax)
- [SuperC: Parsing All of C](https://paulgazzillo.com/papers/pldi12.pdf)
- [Bun: Build-time constants with --define](https://bun.com/docs/guides/runtime/build-time-constants)
- [Vue: compile time flags](https://www.mintlify.com/vuejs/core/api/compile-time-flags)
