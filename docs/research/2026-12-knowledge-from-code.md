# Research: コードからAI用・人間用ナレッジを作る最新手法の調査

**調査日**: 2026-12-17〜2026-12-18（その時点で公開されていた情報）。2026-12-19 に論文の本文と照合して数値を直し、出典を補った（[改訂履歴](#改訂履歴)）
**状態**: 記録（この調査をもとにした方式は [designs/knowledge-atlas-method.md](../designs/knowledge-atlas-method.md) ほかの提案文書にある）
**位置づけ**: codebase-atlas に「最新の手法を厳選して取り込む」ための調査記録。取り込むかどうかは、
自分のリポジトリでの A/B で決める（[取り込みの判断](#機構への取り込み推奨と理由)）。
**関連する設計**: [knowledge-atlas-method.md](../designs/knowledge-atlas-method.md)（全体の方式）・
[configuration-views.md](../designs/configuration-views.md)（条件コンパイル）・
[scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md)（100 万〜800 万行と自律走行）・
[review-status-and-audit.md](../designs/review-status-and-audit.md)（自動の取り込み・確認状態・定期監査）・
[analysis-devcontainer.md](../analysis-devcontainer.md)（解析用コンテナ）

> 数値やスター数の一部は各プロジェクト自身の公表値で、独立した検証はしていない。論文は 2026-12-19 に本文（HTML または PDF）を開き、結果の節と表で数値と結論を照合した。
> 新しい調査は、この記録を書き換えずに別ファイルとして足す（[README.md](README.md)）。

## 結論

機構の土台には、構造索引(codebase-memory-mcp)、OKF準拠のMarkdown束、OpenWiki型の差分更新を組み合わせるのが最も有力です。自動の検査を通った生成物は自動で束に入れ、人の確認は用語や境界づけられたコンテキストなど人が判断できる単位ごとに、VEXにならった確認状態として記録します。AI用と人間用は同じ根拠付きの束から出し分け、人間用の図はStructurizrのC4モデルとして生成します。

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
  chg["コードの変更"] --> diff["差分で影響を判定"] --> regen["変わった部分だけ作り直す"] --> chk["自動の検査"] --> okf
  okf --> rv["人が単位ごとに確認<br/>VEX にならった確認状態"]
  audit["定期監査"] --> diff
```

上から順に、構成ごとの前処理、2層の索引、契約先モデルでの生成を通って知識束に入ります。コードが変わると、下の輪で変わった部分だけを作り直し、自動の検査を通ったものは自動で束に入ります。人が確認したかどうかは単位ごとの状態として記録され、使うときに表示されます。

- **大きな指示ファイルは逆効果:** 2026年の評価([arXiv 2602.11988](https://arxiv.org/abs/2602.11988))で、LLMに書かせたAGENTS.mdは成功率を上げず、推論コストを約20〜23%増やしました。開発者が書いたものも成功率は有意に上がらず、コストは最大19%増えました。常時読ませるのは独自の慣習と束への参照だけにします。
- **人間用の高い抽象度は人が確定する:** アーキテクチャ図([arXiv 2603.21178](https://arxiv.org/abs/2603.21178))、ADR([arXiv 2604.03826](https://arxiv.org/abs/2604.03826)、[arXiv 2609.03721](https://arxiv.org/abs/2609.03721))、集約設計([arXiv 2603.26244](https://arxiv.org/abs/2603.26244))は、研究でも下書き水準です。用語集は自動化でき、境界づけられたコンテキストは叩き台になります。
- **放置すると確実に古くなる:** AI作成PRの63%は文書を更新していません([arXiv 2610.27381](https://arxiv.org/abs/2610.27381))。差分更新をCIで回すだけでなく、定期的に監査して古くなった項目を見つけ、自動で作り直す仕組みが要ります(下の「定期監査」)。
- **取り込みの判断基準は自分のリポジトリでのA/B:** 「最新手法を厳選して取り込む」仕組み自体も、この評価で効果が出たものだけを残す形にします。

## 調査の範囲

2026年12月17日時点で、公式ページ、README、論文の要旨ページを実際に開いて確認しました。スター数や性能値の一部は各プロジェクト自身の公表値で、独立した検証はしていません。論文は、2026年12月19日に各論文の本文(HTMLまたはPDF)を開き、結果の節と表で数値と結論を照合しました。要旨と本文が食い違うところは本文に従っています。照合で見つかった6か所の食い違い(人が書いたAGENTS.mdの費用、DocPrismの適合率、SWE-QAのリポジトリ数、SWE-QA-Proの差がモデルで変わること、MODELS論文のGPUの枚数、90日以内に文書が追いついた割合の定義)は本文に合わせて直しました。

## AI用ナレッジ生成の手法とツール

AI用は「常に読ませる短い指示」と「必要なときだけ引く知識」と「コード構造の索引」の3層に分ける形に収れんしています。ETH Zurichなどの2026年の研究([Evaluating AGENTS.md: Are Repository-Level Context Files Helpful for Coding Agents?、arXiv 2602.11988](https://arxiv.org/abs/2602.11988))では、LLMに書かせた指示ファイルは成功率を上げず(SWE-bench Liteで0.5ポイント、新設のベンチマークで2ポイント低下、いずれも有意差なし)、推論コストを約20〜23%増やしたと報告されました。

### 常時読み込みの指示ファイル

- [AGENTS.md](https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-agentic-ai-foundation): OpenAIが提供し、2025年12月にLinux Foundation傘下のAgentic AI Foundationへ移った共通形式です。6万以上のOSSが採用しています。CLAUDE.mdも同じ役割です。
- [Evaluating AGENTS.md(ETH Zurich ほか、arXiv 2602.11988)](https://arxiv.org/abs/2602.11988): LLMに生成させた指示ファイルは成功率をわずかに下げ(SWE-bench Liteで0.5ポイント、開発者の指示ファイルを持つ12リポジトリの新設ベンチマークで2ポイント、いずれも有意差なし)、推論コストを約20〜23%増やしました。開発者が書いたものは成功率が平均2.4ポイント上がったものの有意差はなく、コストは最大19%増えました。評価の対象はPythonのリポジトリだけです。エージェントは指示自体にはよく従うため、効くのは「標準と違う独自の慣習」を書いたときだけ、という結論です。

### 必要なときだけ読む知識束(段階的開示)

- [Agent Skills(SKILL.md)](https://agentskills.io/home): Anthropic発のオープン形式です。起動時は名前と説明だけを読み、該当タスクで本文と参照ファイルを読みます。手順知識の格納先に向きます。
- [Open Knowledge Format(OKF)v0.3](https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3): Google Cloudが2026年11月19日に出したMarkdown+YAMLの知識束の仕様です。`type`だけが必須で、`index.md`による目次、`generated.at`と`verified`(`human:`による確認)で鮮度と人手確認の段階を表せます。
- [/llms.txt v2.1](https://llmstxt.org/): 主にWebのドキュメント向けの入口ファイルです。上位1万サイトでの採用は約5.9%(2026年5月)で、主要LLM事業者は利用を公約していません([集計記事](https://dev.to/searchless_ai/llmstxt-adoption-in-2026-only-586-of-top-sites-use-it-but-early-data-reveals-a-clear-signal-39na))。リポジトリ内では目次の書き方の参考程度です。
- [Codified Context(arXiv 2602.20478)](https://arxiv.org/abs/2602.20478): 10.8万行のC#で、常時読む「憲法」、19の領域別エージェント、必要時に読む34本の仕様書の3層を283セッション運用した実例です。

### コード構造の索引(MCPで提供)

- [codebase-memory-mcp](https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/HEAD/README.md): Tree-sitterでコードと設定・IaC・文書を知識グラフ化し、17のMCPツールで引けます。MIT、ファイル変更の監視で再索引します。[論文(arXiv 2603.27277)](https://arxiv.org/abs/2603.27277)ではトークン約10分の1、ただし回答品質は83%でファイル探索型の92%を下回りました(31言語で各1リポジトリ、採点は著者自身。論文時点のMCPツールは14個)。
- [GitNexus](https://cdn.jsdelivr.net/gh/abhigyanpatwari/GitNexus@main/README.md): シンボル・呼び出し・実行フローのグラフと影響分析を提供し、AGENTS.md/CLAUDE.mdやSkillsも書き出します。ライセンスが非商用(PolyForm Noncommercial)なので、業務利用では注意が要ります。
- [Serena](https://github.com/oraios/serena): 言語サーバ経由でシンボル単位の検索と編集を40以上の言語で提供します。約3.1万スター。
- [aider repo map](https://aider.chat/docs/repomap.html): ファイル間の依存グラフを順位付けし、約1kトークンの要約地図を毎回渡す方式です。軽量な「地図」の作り方の手本になります。

### 一括パッキング

- [Repomix](https://cdn.jsdelivr.net/npm/repomix@1.14.0/README.md): リポジトリを1ファイルにまとめ、Tree-sitter圧縮、トークン計測、Secretlintによる秘密情報検査を行います。`--skill-generate`でSkill形式の参照一式も作れます。MIT。

## 人間用ドキュメント生成の手法とツール

人間用は「リポジトリwikiの自動生成」が実用段階に入った一方、アーキテクチャ図・ADR・ドメインモデルのような抽象度の高い成果物は、研究でも「人の判断を補う下書き」の水準に留まっています([アーキテクチャビュー、arXiv 2603.21178](https://arxiv.org/abs/2603.21178)、[ADR、arXiv 2604.03826](https://arxiv.org/abs/2604.03826)、[DDD、arXiv 2603.26244](https://arxiv.org/abs/2603.26244))。wiki型の多くはAI用(MCPやAGENTS.mdからの参照)も兼ねます。

### リポジトリwikiの自動生成(AI用も兼ねる)

- [DeepWiki(Cognition)](https://docs.devin.ai/work-with-devin/deepwiki-mcp): 公開リポジトリのwikiを無料で提供し、MCPの3ツール(構造・本文・質問)で引けます。非公開リポジトリはDevinの契約が必要です。
- [Code Wiki(Google)](https://developers.googleblog.com/en/introducing-code-wiki-accelerating-your-code-understanding/): 2025年11月公開のプレビューです。コードに紐づくwiki、アーキテクチャ図・クラス図・シーケンス図、チャットを作り、変更ごとに再生成します。非公開リポジトリ向けのGemini CLI拡張は順番待ちです。
- [OpenWiki(LangChain)](https://www.langchain.com/blog/introducing-openwiki-an-open-source-agent-for-repo-documentation): 2026年7月公開のOSSです。git差分で必要な箇所だけ更新し、AGENTS.md/CLAUDE.mdにはwikiへの短い参照だけを書きます。[0.2でOKF形式に対応](https://langchain.com/blog/openwiki-0-2-adds-okf-support)し、frontmatter・index・変更ログを持ちます。
- [deepwiki-open](https://github.com/AsyncFuncAI/deepwiki-open): MIT、約1.8万スター。図とコードマップ付きのwikiを、Ollamaによるローカルモデルでも作れます。
- [CodeWiki(arXiv 2510.24428)](https://arxiv.org/abs/2510.24428): 階層分解と再帰的なマルチエージェント処理で、本文と構造図・データフロー図を作るOSSです。7言語・7リポジトリ(8.6万〜140万行)の評価で、DeepWikiの64.06%に対し68.79%でした。採点は各プロジェクトの公式ドキュメントから作った基準を3種のLLMが判定したものです。

### 関数・モジュール単位の説明

- [DocAgent(ACL 2025 Demo)](https://aclanthology.org/2025.acl-demo.44): 依存関係の順(トポロジカル順)に読み進め、Reader・Searcher・Writer・Verifierなど5役で書きます。処理順を無作為にすると有用性の評点と、書いた部品名が実在する割合(94.6%→86.8%)が下がり、処理順が性能に効くことを示しました。評価はPythonの9リポジトリです。

### アーキテクチャ図

- [Structurizr(C4のモデル・アズ・コード)](https://docs.structurizr.com/ai): AIワークフローには図のコード(Mermaid、PlantUML)ではなく「モデルのコード」を勧めています。1つのモデルから複数の図を作り、MCPサーバでDSLの検証と抜けの指摘ができます。
- [アーキテクチャビュー自動生成の評価(arXiv 2603.21178)](https://arxiv.org/abs/2603.21178): 340リポジトリ・4,137ビューの評価で、構文的に正しい図は作れるものの、抽象度がコード寄りにずれる問題が一貫して残りました。

### 設計判断の記録(ADR)

- [ADR生成の文脈戦略(arXiv 2604.03826)](https://arxiv.org/abs/2604.03826): 750リポジトリ・4,500件超のADRで比べ、著者は直近3〜5件を文脈に入れるのが品質と効率の釣り合いが最もよいと結論しました。ただし本文の表ではトークン量の差は一貫せず、検索による選択が横断的な判断で効くという点も出力の抜き取り確認に基づくものです。
- [コミットからの設計判断抽出(arXiv 2609.03721)](https://arxiv.org/abs/2609.03721): 3つのApacheプロジェクトの30件で試した予備的な研究で、意味の一致度は高い一方、出力の約3分の2が元の2〜10倍の長さで実装寄りになり、判断の理由が抜けがちでした。

### ドメインモデルと用語集

- [DDD自動化の実践(arXiv 2603.26244)](https://arxiv.org/abs/2603.26244): 1社の事例で、用語集は専門家に有用と評価され、イベントストーミングと境界づけられたコンテキストは部分的に使えましたが、集約設計と技術対応づけでは誤りが積み重なりました。評価は専門家3人への聞き取りによる定性的なものです。
- [軽量なドメインモデル逆解析(MODELS 2026)](https://conf.researchr.org/details/models-2026/models-2026-research-papers/25/Towards-Lightweight-Domain-Model-Reverse-Engineering-from-Source-Code): 構造と意味のヒューリスティクスで要素を絞り、ローカルで動く公開モデルを繰り返し使ってドメイン概念を抽出します。Javaの10プロジェクトで、クラスのF1は平均0.90でした。要旨は「GPU 1枚で動く」としていますが、本文の実験はLLaMA 3.1 70Bを24GBのGPU 4枚で動かしています([本文、arXiv 2608.12228](https://arxiv.org/pdf/2608.12228))。社外にコードを出せない現場向けの考え方です。

## コード変更への追従と継続更新の仕組み

継続更新は「git差分で該当ページだけ直す」方式と「事実の根拠をコードに結び、根拠が変わったら古いと判定する」方式の組み合わせが最も進んでいます。放置すると劣化は確実で、AIが作ったPRの63.2%はコードだけ変えて文書を更新せず、文書なしで変更されたファイルのうち、90日以内に文書も触る変更が入ったのは24.0%に留まりました(下限値で、元の食い違いが直ったかまでは見ていません([Documentation Drift in AI-Generated PRs、arXiv 2610.27381](https://arxiv.org/abs/2610.27381))。

**図: 差分で直して自動で束に入れ、人は単位ごとに確認する**

```mermaid
flowchart LR
  c["① 新しいコミット"] --> f["② 変わったファイル"]
  f --> i["③ 影響する項目<br/>根拠 path:line から逆引き"]
  i --> r["④ 該当ページだけ作り直す"]
  r --> v["⑤ 自動の検査<br/>根拠の実在・別の検証役・2 系統の一致"]
  v -- 合格 --> b["⑥ 自動で束に入れる<br/>確認状態は「未確認」"]
  b --> h["人が単位ごとに確認<br/>変更開発の PR・キャンペーン"]
```

自動の検査(根拠の実在、別の検証役による判定、AI用と人間用の一致)を通った生成物は、人の承認を待たずに自動で束に入れます(2026-12-19に決定)。人が見ていない項目が混ざるので、人の確認は束に入れたあとに、人が判断できる単位ごとの確認状態として積み上げ、使う側に必ず見せます。

### 人の確認状態(VEXにならう)

脆弱性の影響の有無を「状態・理由・誰がいつ判断したか」で機械可読に表すVEX([OpenVEX仕様](https://github.com/openvex/spec/blob/main/OPENVEX-SPEC.md)、[CISAの最低要件](https://www.cisa.gov/sites/default/files/2023-04/minimum-requirements-for-vex-508c.pdf))の形を、ナレッジの確認に当てはめます。

- **確認の単位:** 1行1事実の項目では人が判断できないので、用語、境界づけられたコンテキスト、集約、ユースケース、外部とのインターフェース、ADR、構成、C4のコンテナを単位にします。各項目は所属する単位を持ち、単位の大きさは担当者が5〜15分で判断できる量を目安にします。
- **状態:** 未確認(自動で入れた直後の既定)、確認済み、修正して確認、否認(理由と対処が必須)、要再確認(確認後に根拠のコードや生成器が変わったとき、監査が自動で付ける)、対象外(範囲外・構成で通らない・呼ばれない・生成コードなどの理由が必須)の6つです。
- **記録:** 状態は「誰が、いつ(RFC 3339)、どの根拠の版(ハッシュ)とコミットで、どの経路(PRかキャンペーンか)で」と組にして、追記だけの台帳に残します。生成器が付けられるのは要再確認だけで、それ以外は人の操作でしか付きません。
- **使うときに見せる:** AI用の索引と各項目に状態を載せ、入口のAGENTS.mdに「否認と対象外は使わない、未確認と要再確認を根拠にしたらPRに列挙してコードで裏を取る」と書きます。人間用は各ページの先頭に状態を出し、要再確認には前回の確認済みの版との差分を付けます。
- **変更開発での確認:** 解析対象のPRで、変えたファイルから関係する単位を逆引きし、botが状態の一覧をコメントします。開発者が「確認・修正・否認・対象外」を一言付けると、マージ時に台帳に入ります。否認は次の生成の評価の題材に加え、生成器の版ごとの否認率を手法の取り込みの指標にするので、使うほど精度が上がります。
- **確認キャンペーン:** リリース前などにメンバー全員で一気に確かめる場合は、範囲・期間・参加者・目標の確認率を計画に書き、範囲の単位の版を期間中は固定します。CODEOWNERSで割り当て、重要な単位は2人で見て、判断が割れたらDecision Queueで決めます。確認は表で一括に入れ、毎日の確認率と終了報告を追跡用のIssueに載せます。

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

実測では、PR単位の要否判定は過去の更新PRの約半分を拾うに留まり、利用者に見せた推薦が正しいのは28%でした([arXiv 2603.00489](https://arxiv.org/abs/2603.00489))。食い違い検出も関数単位の適合率が0.56〜0.70(平均0.63)です([DocPrism、arXiv 2511.00215](https://arxiv.org/abs/2511.00215))。自動の判定だけでは誤りが残るため、自動で束に入れたうえで、人が確認したかどうかを単位ごとの状態として持ち、使う側に必ず見せる形にしました。

### 定期監査で古さを直す

差分更新はコードが変わったときにしか動かないので、別に定期監査を回します。起動は週1回の定期実行、リリースのタグ、随時の3つです。検出は手元の決定的な処理で行い、作り直すときだけ契約先のモデルを使います。

- **根拠のコードが変わった:** 引用している `path:line` の範囲のハッシュが、確認したときと違えば作り直します。確認済みの単位は「要再確認」に戻し、前の版との差分を残します。
- **根拠が消えた・移った:** 引用の実在検査で見つけ、移った先を索引で探して作り直します。見つからなければ保留にします。
- **確認から時間がたった:** 既定で180日、重要な単位は90日を過ぎたら要再確認にして、CODEOWNERSの担当に割り当てます。
- **生成器・モデル・プロンプト・構成の一覧が変わった:** 固定した評価を通ってから、影響する単位を作り直します。
- **新しいコードがどの単位にも入っていない:** 単位を足す候補として作り、未確認のまま入れます。

作り直したものは自動の検査を通れば自動で束に入ります。1回の監査の予算に上限を置き、超えた分と作り直せなかった単位は次回に回して報告に残し、監査そのものは止めません。結果は日付ごとの監査報告と追跡用のIssueにまとめます。

## 生成物の品質評価の方法

品質は「正しいか」「使うと役に立つか」「人が読んで分かるか」の3軸で別々に測るのが主流です。特にAI用は、文書の出来ではなく「入れたときと入れないときのタスク成功率とコストの差」で判断しないと、逆効果を見落とします。

| 軸 | 測り方 | 参考になる先行例 |
| --- | --- | --- |
| 正しさ(コードと食い違わないか) | 主張ごとに根拠のコード位置を持たせて照合し、食い違い検出を掛ける | [DocPrism](https://arxiv.org/abs/2511.00215)、[DocAgentのVerifierとTruthfulness](https://aclanthology.org/2025.acl-demo.44)、[OpenWiki Grounded Claims](https://docs.langchain.com/oss/openwiki/overview) |
| AIにとっての効果 | 自社リポジトリの過去のissueと修正から課題を作り、ナレッジありとなしで成功率・トークン・ツール呼び出し回数を比べる | [Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988)、[Codebase-Memory論文](https://arxiv.org/abs/2603.27277) |
| 理解を問う質問への回答力 | issueから作った「ファイルをまたぐ質問」への回答を採点する | [SWE-QA(576問、12リポジトリ)](https://arxiv.org/abs/2509.14635v1)、[SWE-QA-Pro](https://arxiv.org/abs/2603.16124) |
| 人間向けの網羅性と分かりやすさ | 観点別の採点基準を作り、LLM審査と人の抽出確認を併用する | [CodeWikiBench](https://arxiv.org/abs/2510.24428)、[アーキテクチャビュー評価](https://arxiv.org/abs/2603.21178) |
| 信頼の段階 | 誰がいつ確認したかを文書ごとに記録し、未確認や古いものを区別する | [OKF v0.3の`verified`](https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3) |

[SWE-QA-Pro](https://arxiv.org/abs/2603.16124)(26リポジトリ・260問)では、コードを探索するエージェントがClaude Sonnet 4.5で直接回答より50点満点中約13点高く、差はモデルにより−0.6〜+14点でした。「生成した知識を渡す」場合も、この探索型を比較の基準線に置く必要があります。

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

推奨は「構造索引を土台に、AI用と人間用を同じ根拠付きMarkdown束から出し分け、差分更新は自動の検査を通れば自動で束に入れ、人の確認状態を単位ごとに持つ」構成です。部品ごとの採否は次のとおりです。

### 採用を勧めるもの

1. **保存形式はOKF準拠のMarkdown束に統一する:** AI用も人間用も1つの束に置き、`type`・`generated.at`・`verified`で鮮度と人の確認を記録します。生成物を人が確認したかどうかを機械が区別できるのが決め手です。人の確認は、項目より大きい単位ごとに、VEXにならった確認状態として別の台帳に残します。
2. **AGENTS.md/CLAUDE.mdは短く保ち、束への参照と独自の慣習だけを書く:** ETH Zurichなどの評価で、LLMに書かせた指示ファイルは成功率を上げず推論コストを約20〜23%増やし、人が書いたものも成功率の差は有意でなくコストは最大19%増えたためです([arXiv 2602.11988](https://arxiv.org/abs/2602.11988))。OpenWikiも同じ方針です。
3. **手順の知識はAgent Skillsで渡す:** ビルド、テスト、リリースなどの手順は名前と説明だけ常時読み込み、使うときに本文を読む形が文脈を最も節約します。
4. **探索の土台にcodebase-memory-mcpを置き、編集時の精密な参照にSerenaを併用する:** MITでローカル完結し、呼び出し経路や影響範囲をグラフで答えられます。論文では回答品質がファイル探索型をやや下回ったため、索引だけに頼らず探索型エージェントとの併用を前提にします。
5. **wiki生成と差分更新はOpenWikiを土台か手本にする:** git差分による部分更新、PRでの承認、根拠付き主張、OKF出力、モデル選択の自由がすべて揃う唯一のOSSです。階層分解の手法はCodeWikiから借ります。
6. **アーキテクチャ図はStructurizr DSLを生成対象にする:** 図そのものではなくC4のモデルを生成し、MCPで検証させます。研究では抽象度がコード寄りにずれやすいので、モデルの最上位(システムとコンテナ)は人が決めて固定します。
7. **ADR・用語集・ドメインモデルは「自動で入れた下書き」と位置づけ、人の確認状態で区別する:** ADRは直近3〜5件を文脈に入れて下書きし、DDDは用語集と境界づけられたコンテキストまでを自動化の範囲にします。
8. **評価は自分のリポジトリの過去のissueでA/Bを取る:** ナレッジありとなしで成功率・トークン・ツール呼び出しを比べ、効かない項目は削ります。新しい手法を取り込むかどうかも、この同じ評価で決めます。運用で集まる人の確認(否認率など)も指標に加えます。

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
- **ローカルLLM:** 前提にしません。LLMはクラウドSaaS型のClaude(Enterprise、Team、Proプラン)を基本とし、手元で動かすのは索引や前処理などLLMを使わない処理だけです(2026-12-19に決定)。予算はプランの利用枠で考え、走行は利用枠に合わせて何回かに分けて再開します。プランによってデータの扱いが違うので、使う前に確かめます。TeamとEnterpriseは商用規約で、送ったコードとプロンプトは生成モデルの学習に使われず、標準の保存期間は30日です。Proは個人向け規約で、「モデルの改善に使う」設定がオンだと学習に使われて保存は5年になり、オフなら30日です。業務のコードをProで扱うなら、この設定をオフにし、組織の方針で使ってよいかを確かめます([Claude Codeのデータの扱い](https://code.claude.com/docs/en/data-usage))。

### 対象言語と索引の組み立て(2026-12-18に決定)

対象は主にC、C++、TypeScriptで、他の言語も後から足せることが条件です。このため、索引は「広く浅い層」と「狭く正確な層」の2層にします。

- **広く浅い層(codebase-memory-mcp):** 164のTree-sitter文法を内蔵し、C、C++、TypeScriptは型の解決にも対応しています([README](https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/HEAD/README.md))。全体の地図、呼び出し経路、影響範囲を受け持ち、言語を足すときは文法があればまず使えます。
- **狭く正確な層(Serena):** C/C++はclangdを自動で用意し、TypeScriptはtypescript-language-serverを使います([対応言語](https://oraios.github.io/serena/01-about/020_programming-languages.html))。新しい言語は言語サーバのアダプタか外部の言語サーバの登録で足せます。
- **C/C++の前提:** clangdで正しく参照をたどるには、リポジトリ直下に`compile_commands.json`が要り、言語規格のフラグとインクルードパスを含める必要があります([C/C++設定ガイド](https://oraios.github.io/serena/03-special-guides/cpp_setup.html))。ビルドからこのファイルを作る手順を、機構の前処理に組み込みます。
- **確かめること:** codebase-memory-mcpのREADMEはマクロやプリプロセッサの扱いに触れていません。マクロの多いC/C++では、Tree-sitter側の関係がずれていないかを対象リポジトリで確かめ、ずれる部分はclangd側の結果を正とします。

### プリプロセッサ条件の多いコードで、指定した構成のソースを確定する方式(2026-12-18追加)

**結論:** 本物のコンパイラに構成ごとのビルド設定を通して、どの行が有効かを記録し、元のファイルの行番号を保ったまま無効な行だけを空行にした「構成ビュー」を中間コードベースとして作る方式を勧めます。`clang -E`で全文を展開した結果は主役にせず、マクロ展開を確かめる参照用に留めます。構成を並べきれない問いには、行ごとの「有効になる条件」(presence condition)を添えて答えます。

**調べてわかったこと**

- **部分プリプロセッサ(unifdef、coan):** 指定したマクロだけを定義済みか未定義として`#if`を畳み、知らないマクロの条件はそのまま残します。コメントとマクロ呼び出しが残るので人が読むのに向きます。ただしどちらも`#include`を追わないため、ヘッダで定義されるマクロは別に与える必要があり、ビルドの`-D`指定や生成ヘッダと食い違うことがあります。[unifdef 3](https://dotat.at/prog/unifdef3/unifdef.html)はC++とマクロ展開に、[coan](https://coan2.sourceforge.net/coan_man_1.html)は関数形式マクロとディレクトリの再帰処理に対応しています。
- **コンパイラのプリプロセッサ記録:** clangは`#if`や`#elif`ごとの評価結果と、読み飛ばした範囲を元ファイルの行と列で報告でき、[pp-trace](https://clang.llvm.org/extra/pp-trace.html)でYAMLとして取り出せます。clangdがエディタで無効な領域を灰色にするのも同じ仕組みです([clangdの変更](https://lists.llvm.org/pipermail/cfe-commits/Week-of-Mon-20230410/469380.html))。実際のビルド設定(`compile_commands.json`)をそのまま使うので、生成ヘッダ、`-D`、インクルードパスまで正確に反映されます。
- **構成ごとのコンパイルDB:** clangdは最寄りの`compile_commands.json`を1つだけ使うため、構成ごとに別のビルドディレクトリとDBを作り分ける必要があります([clangd: Compile commands](https://clangd.llvm.org/design/compile-commands))。
- **全構成をまとめて扱う解析:** [PatchLens(FSE 2026)](https://arxiv.org/pdf/2606.25863)はTree-sitterで展開前のCを解析し、`#if`の入れ子とビルドシステム(Kbuild、Autotools、Make)のファイル選択条件から、変更された構文木の部分ごとに「どの構成で効くか」の論理式を作ります。Linuxのパッチの約89%(1,192件中1,057件)を1件あたり約47ミリ秒で処理し、Linux・FFmpeg・PHPから手で確かめた500件に誤りはなく、5.4%は安全側に広めでした。KconfigのLinuxなら[kmax](https://github.com/paulgazz/kmax)(GPL-2.0)で条件式を出せます。[SuperC](https://paulgazzillo.com/papers/pldi12.pdf)や[TypeChef](https://github.com/ckaestne/TypeChef)は全構成を一度に構文解析できますが、研究用で保守は細っています(TypeChefの最後のリリースは2014年11月)。
- **LLMの位置づけ:** 構成に依存するコンパイルエラーの検出で、合成した5,000件のCコード片に対し、GPT-OSS-20Bは壊れているかの判定では適合率92%、再現率97%と高い一方、どの構成で壊れるかの単位では再現率52%にとどまりました([arXiv 2601.16755](https://arxiv.org/html/2601.16755v2))。構成の確定はLLMに任せず決定的な処理で行い、LLMは説明や要約に使います。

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

**ほかの言語への広げ方:** 構成ビューを作る部品を言語ごとの差し替え口にします。TypeScriptでは、tsconfigのターゲット別設定と、ビルド時定数([Bun](https://bun.com/docs/guides/runtime/build-time-constants)の`--define`や[Vueのコンパイル時フラグ](https://www.mintlify.com/vuejs/core/api/compile-time-flags)など)で消える分岐を、同じ形の有効行マップに落とします。

### 100万〜800万行規模と自律走行への対応(2026-12-18に決定)

対象は100万行から最大800万行までとし、解析は1プロジェクトずつ、モノリポジトリを基本に行います。調査と探索は止まらずにやり切る形にしました。具体的な方式は [scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md) に書き、解析用の DevContainer（[analysis-devcontainer.md](../analysis-devcontainer.md)）と合わせて用意しました。

**規模への備え:** 全体を一度に読まず、翻訳単位とディレクトリ単位に分けて索引を作り、知識の葉は約3万2千トークン以内に収めます(CodeWikiが葉のモジュールを32,768トークンで分ける設定と同じ考え方。[arXiv 2510.24428](https://arxiv.org/abs/2510.24428))。clangd の静的索引は、Chromium で48コア・64GBのマシンを使って2〜3時間、ディスク約550MB・メモリ約2.7GBという公表値があります([Chromiumのclangd手順](https://chromium.googlesource.com/chromium/src/+/master/docs/clangd.md))。800万行では処理量がおよそ100万行の8倍になり、翻訳単位は数万、AIが読む単位は数千〜1万個になる見込みです。そこで、索引は全員で共有する1つを必須にし、解析用の機械は16コア・メモリ32GB以上を目安にします(どちらも実測ではなく、行数に比例するとした見積もり)。コミットごとには、入力が変わった翻訳単位だけを処理し直します。

**800万行での分け方:** 数百万行を超えたら、トップのディレクトリやビルドのターゲットで50万〜100万行ずつの区画に分け、区画ごとに作業の一覧を持たせて並列に走らせます。各区画は100万行の場合と同じ扱いになり、区画をまたぐ呼び出しは共有の索引から引きます。区画をまたぐ関心事と全体の要約は、全区画が終わってから1か所でまとめて書きます。走行は何回かに分けてよく、レビューしやすいよう区画ごとにPRを出せます。

**複数リポジトリの扱い(提案):** 基本は、人が1つのリポジトリに集めてから指示する形です。別案として、各リポジトリとコミットを並べた一覧ファイル(マニフェスト)を置き、解析用コンテナがそれぞれをそのコミットで取り出して1つの解析対象として扱う方法を提案しています。人が集める手間がなく、根拠を「リポジトリ@コミット:パス:行」で残せ、リポジトリごとに差分だけを更新できます。ただし、束ねたあとにビルド情報をまとめる手順は別に要ります。

**止まらない進め方:** work-plan から作業の一覧(JSON)を作り、1単位ずつ解析して1コミットにします。解析役とは別の評価役が確かめ、通らなければ上限回数までやり直し、それでも通らないものは保留として記録して次へ進みます。人の判断が要る点も仮の扱いで先へ進め、母数は減らしません。予算と停止条件を先に決めておき、合格した成果は自動で束に入れ、全単位が終わったら判断待ちと保留をまとめて報告します。人が関わるのは、その判断と、単位ごとの確認だけです。

**図: 止まらずに回り、合格した成果は自動で束に入る**

```mermaid
flowchart TB
  plan["作業の一覧（JSON）<br/>work-plan から作る"] --> pick["次の 1 単位を取る"]
  pick --> work["解析役が分析する"]
  work --> eval{"評価役が確かめる"}
  eval -- 合格 --> commit["1 単位 = 1 コミット<br/>自動で束に入る（未確認）"]
  eval -- 不合格 --> retry{"上限回数まで<br/>やり直したか"}
  retry -- まだ --> work
  retry -- 上限 --> park["保留として記録"]
  work -. 人の判断が要る .-> dq["仮の扱いで先へ<br/>Decision Queue に積む"]
  commit & park & dq --> more{"残りがあるか<br/>予算は残っているか"}
  more -- ある --> pick
  more -- 無い --> final["最後に報告"] --> human["人が判断待ちと保留を決める"]
```

通らない単位も保留として記録されて先へ進むため、ループは途中で止まりません。

**解析用 DevContainer:** clang 18 系(clangd、clang-tidy、pp-trace など)、bear、CMake、Node.js と TypeScript、graphify を版固定で入れたコンテナを用意しました。対象コードは読み取り専用で入れるので、どのPCでも開けばすぐ解析できます。イメージを組み立て、2つの構成で前処理の結果が変わることまで確認済みです。

### 計画してから調べ、途中で軌道修正する(2026-12-19追加)

場当たりに順に読むと、全体の当たりをつける前に予算を使い、大事な所を読み残します。そこで、読む前に観点(構造、ドメイン、振る舞い、外部境界、構成、変化、リスク)を決め、観点と区画の組を層として少しずつサンプリングし、仮の全体像と調査計画を先に作ります。サンプルは、参照の多いファイル、入口と設定、最近よく変わるファイル、無作為の4通りで選び、無作為の分を偏りの対照にします。

**手本にした事例:** 本文で数値を確かめたものです。

- **観点を先に決めて目次を作る:** STORMは観点ごとに問いを立てて調べ、本文の前に目次を作ります。目次なしの方式と比べ、「整理されている」の判定が25ポイント、「網羅が広い」が10ポイント増えました([arXiv 2402.14207](https://arxiv.org/abs/2402.14207))。
- **計画を途中で直す:** Plan-and-Actは計画役と実行役を分け、実行の途中で計画を直すことで成功率を43.63%から53.94%に上げました([arXiv 2503.09572](https://arxiv.org/abs/2503.09572))。
- **工程ごとに終わる条件を決める:** 企業向けのDeep Researchは、目次から依存のある計画を作り、一区切りごとに目次と照らして手順を足し直します。各工程が最初に決める終了条件を外すと質が最も下がり、順番に実行すると所要時間が47分から222分に延びました([arXiv 2604.24978](https://arxiv.org/abs/2604.24978))。
- **どこから読むかが効く:** 構造の地図を作らせる評価で、行動10回の予算では設定とレジストリを先に読む方式が0.175、無作為が0.056でした。25回では差がほぼなくなります([arXiv 2603.00601](https://arxiv.org/abs/2603.00601))。
- **個別は依存の順に積み上げる:** MemDocAgentは依存グラフから全体の順番を先に決め、下位から上位へ書いて上位の文書に下位の文書を使い、文書どうしの食い違いを75.5%減らしました([arXiv 2605.14563](https://arxiv.org/abs/2605.14563))。
- **仮の全体像とコードを突き合わせる:** Reflexion Modelsは人の描いた構成図とコードの構造を比べ、一致・食い違い・欠落を出します。25万行のC(NetBSD)で数時間のうちに全体像が得られました([FSE 1995](https://www.cs.ubc.ca/~murphy/papers/rm/fse95.html))。
- **区画ごとに並列に、関係する所だけ:** 区画ごとの専門役に関係する所だけ聞かせた方式は約1,860万トークンで、全区画に聞かせる方式(約2,510万トークン)と精度が変わりませんでした([arXiv 2606.11976](https://arxiv.org/abs/2606.11976))。

**方式:** 初回計画を人がレビューしてから走ります。走行では、俯瞰の流れ(区画の要約、依存の地図、ドメインモデル)と個別の流れ(単位を依存の帰りがけ順に読んで書き、別の評価役が判定)を並べて進めます。節目(M0計画の承認、M1俯瞰の骨格、M2重点の単位、M3網羅、M4まとめ)ごとに、仮の全体像とコードの事実の一致・食い違い・欠落を数えます。食い違いが依存の辺の20%を超える、層の不合格率が30%を超える、予算の消化が進み具合の1.2倍を超える、といった判断条件に当たったら計画を直します(しきい値は案で、最初の対象で測って決め直します)。

```mermaid
flowchart TB
  V["観点を決める<br/>構造・ドメインなど7つ"] --> S["層別サンプリング<br/>観点×区画で読む"] --> P["仮の全体像と計画<br/>節目と判断条件"] --> R{"計画レビュー（人）<br/>図で概観を確かめる"}
  R -- 承認 --> G["俯瞰の流れ<br/>区画の要約・依存の地図・ドメインモデル・C4"]
  R -- 承認 --> D["個別の流れ<br/>単位を依存の帰りがけ順に読む・書く・別の役が判定"]
  G -- 重要度 --> D
  G --> C["節目ごとに突き合わせ<br/>一致・食い違い・欠落を数える"]
  D --> C
  C -. 判断条件に当たれば計画を直す .-> P
  C -- 最後の節目 --> F["最後の報告・本線へ自動で取り込み"]
```

範囲と予算の中の直しは記録だけで進め、範囲や予算を超える直しは図をつけて人に知らせます。そのときも影響のない区画は走り続けます。

**計画レビューで見せる図:** 人が短い時間で全体をつかめるよう、計画は図を中心にまとめます。C4のコンテキスト、C4のコンテナ(区画)、ドメインモデルの概観、区画の依存の地図、観点と区画ごとの優先度と予算の表、節目と判断条件の流れの6つです。どれも「仮説」と明記し、根拠のファイルを添えます。レビューで人が見た区画やドメインの単位は、そのまま確認状態の最初の記録になります。

**止まらない方針との関係:** 初期化は2段にします(2026-12-19に決定)。1段目は構成の確定、2段目は構成ビュー・索引・サンプリングの後の計画レビューです。計画は構成ビューと索引の上で作るので、同じ場ではできません。待つ間は構成ビューや索引など計画に依存しない決定的な処理だけを進め、止めるのは計画に依存する本番の生成だけです。承認の後は止まりません。差分更新と定期監査は、承認済みの計画の範囲内なら人を待ちません。初回も待たずに走り、計画を「未確認」として後で確かめるモードも選べるようにします(既定は待つ)。方式の詳細は [planned-exploration.md](../designs/planned-exploration.md) にあります。

### 決まったこと（2026-12-18〜19）

- コードベース調査は、既存の仕様生成パイプライン（`init.sh`、Phase 0〜4、`gates.sh`）とは独立したワークフローにします。自分の入口、リポジトリ、規約、ゲートを持ち、既存のゲートや規約は書き換えません(2026-12-19に決定。他のAIツールの対抗レビューで、既存のゲートの上では差分更新・節目の取り込み・検証官の隔離・並列の区画が動かないと分かったため。方式は[investigation-workflow.md](../designs/investigation-workflow.md))。
- 生成には Claude を既定で使い、GitHub Copilot CLI を補助に使います(2026-12-18に決定)。
- 対象の規模は100万行級から最大800万行程度までを前提にします(2026-12-18に決定)。解析は1プロジェクトごとに行い、リポジトリはモノリポジトリが基本です。複数のリポジトリは、人が1つに集めてから解析を指示します。一覧ファイル（マニフェスト）で束ねる別案は [scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md#複数リポジトリの扱い) に提案として書きました。
- 構成を何で決めているか(CMake、Make、Kconfig、独自のスクリプト)と、構成ビューを作る名前付き構成の数は、対象プロジェクトのセットアップ時に機構が調べて候補を出し、人が確認して確定し、設定ファイルに記録します(2026-12-18に決定。[configuration-views.md](../designs/configuration-views.md#セットアップ時の調査と確定))。
- 生成物は自動の検査に合格したら自動で束に入れ、人の確認は用語や境界づけられたコンテキストなどの単位ごとに、VEXにならった確認状態として記録して使うときに表示します。変更開発のPRと全員での確認キャンペーンで確認を積み上げ、定期監査で古くなった項目を作り直します(2026-12-19に決定。方式は[review-status-and-audit.md](../designs/review-status-and-audit.md))。
- LLMはクラウドSaaS型のClaude(Enterprise、Team、Proプラン)を前提とし、ローカルLLMでの実行は必須にしません。手元の解析用の機械は索引や前処理など決定的な処理だけに使います(2026-12-19に決定)。
- 機密のコードはTeam、Enterprise、商用APIに限り、Proは公開OSSや機密でないコードに使います(2026-12-19に決定)。
- 解析を始めるときは、その解析用のブランチを調査リポジトリに作って始め、検査に合格した分を本線へ自動で取り込みます(2026-12-19に決定。名前と取り込み方は[scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md#解析用ブランチ))。
- 調査は観点にもとづく層別サンプリングで計画を先に立て、節目と判断条件で軌道修正しながら、俯瞰と個別を並べて進めます。計画は全体を俯瞰できる図を中心に人がレビューします。初期化は、構成の確定と計画のレビューの2段にします(2026-12-19に決定)。承認の後は止まりません(2026-12-19に決定。方式は[planned-exploration.md](../designs/planned-exploration.md))。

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
- [Towards Lightweight Domain Model Reverse Engineering 本文(arXiv 2608.12228)](https://arxiv.org/pdf/2608.12228)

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

規模と確認状態

- [Chromium: Using clangd to build Chromium](https://chromium.googlesource.com/chromium/src/+/master/docs/clangd.md)
- [TypeChef(GitHub)](https://github.com/ckaestne/TypeChef)
- [OpenVEX Specification v0.2.0](https://github.com/openvex/spec/blob/main/OPENVEX-SPEC.md)
- [CISA: Minimum Requirements for Vulnerability Exploitability eXchange (VEX)(2023年4月)](https://www.cisa.gov/sites/default/files/2023-04/minimum-requirements-for-vex-508c.pdf)

計画してから調べる探索と利用条件

- [STORM(NAACL 2024)、arXiv 2402.14207](https://arxiv.org/abs/2402.14207)
- [Plan-and-Act、arXiv 2503.09572](https://arxiv.org/abs/2503.09572)
- [企業向けDeep Researchの終了条件と計画DAG、arXiv 2604.24978](https://arxiv.org/abs/2604.24978)
- [MemDocAgent、arXiv 2605.14563](https://arxiv.org/abs/2605.14563)
- [Theory of Code Space、arXiv 2603.00601](https://arxiv.org/abs/2603.00601)
- [区画ごとの専門エージェント、arXiv 2606.11976](https://arxiv.org/abs/2606.11976)
- [DeepRepoQA、arXiv 2608.24221](https://arxiv.org/abs/2608.24221)
- [ArchAgent、arXiv 2601.13007](https://arxiv.org/abs/2601.13007)
- [The Code of Theseus、arXiv 2610.20068](https://arxiv.org/abs/2610.20068)
- [Software Reflexion Models(FSE 1995)](https://www.cs.ubc.ca/~murphy/papers/rm/fse95.html)
- [aiderのrepo map](https://aider.chat/2023/10/22/repomap.html)
- [Claude Codeのデータの扱い(プランごとの学習と保存期間)](https://code.claude.com/docs/en/data-usage)

## 改訂履歴

| 日付 | 変更 |
|------|------|
| 2026-12-18 | 初版（調査の結果を Doc から書き出した） |
| 2026-12-19 | 論文の本文と照合し、6 か所の食い違いを本文に合わせて直した（人が書いた AGENTS.md の費用、DocPrism の適合率、SWE-QA のリポジトリ数、SWE-QA-Pro の差がモデルで変わること、MODELS 論文の GPU の枚数、90 日以内に文書が追いついた割合の定義）。数値と主張に出典を補った。生成物の自動の取り込み・人の確認状態・確認キャンペーン・定期監査の決定（2026-12-19）を反映した |
| 2026-12-19 | 計画してから調べる探索（観点サンプリング・節目と判断条件・人の計画レビュー）の調査と方式を追加した。LLM はクラウド SaaS の Claude を前提にすること、解析ごとにブランチを作ることの決定を反映した |
