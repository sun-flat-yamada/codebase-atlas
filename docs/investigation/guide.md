# コードベース調査・分析の実施手順

既存のコードベースを調べて、**AI 用ナレッジ**と**人間用ナレッジ**（分析の章を含む）を作り、使い始めるまでの手順です。
初めて実施する人が、上から順に進めれば終わるように書いています。コマンドの細かい仕様と設計の理由は、最後の「[詳しい文書](#詳しい文書)」にあります。

> 作りたいものが、再構築の入力にする**仕様書**（ISO/IEC/IEEE 29148 の章立て）なら、この手順ではなく `init.sh` を使います
> （[README](../../README_ja.md#クイックスタート)・[how-it-works.md](../how-it-works.md)）。

| こういうとき | 読む所 |
|---|---|
| まず全体を知りたい | [1. 全体の流れ](#1-全体の流れ) |
| 費用と時間を見積もりたい | [2. 始める前に決めること](#2-始める前に決めること) |
| 実際に始める | [3. 準備](#3-準備) から順に |
| できたものを読みたい・使いたい | [9. 結果を読む・使う](#9-結果を読む使う) |
| コードが変わった | [10. コードが変わったら](#10-コードが変わったら) |
| 途中で止まった | [11. 止まったとき](#11-止まったとき) |

---

## 1. 全体の流れ

```mermaid
flowchart TB
  P["3. 準備<br/>道具をそろえ、調査専用の clone に導入する"]
  subgraph S1["setup の走行"]
    A["4. 構成を確定する<br/>どのビルドの設定を調べるか"]
  end
  subgraph S2["plan の走行"]
    B["5. 計画を立てる<br/>範囲・単位・予算"]
  end
  subgraph S3["explore の走行"]
    C["6. 調査する<br/>AI が書き、別の AI が確かめる"]
    D["7. 分析する<br/>ユースケース・設計・想定の漏れ"]
    E["8. 完了する<br/>ゲートに合格したら本線へ"]
    C --> D --> E
  end
  U["9. 結果を読む・使う・人が確認する"]
  P --> A
  A -- "finish" --> B
  B -- "finish" --> C
  E --> U
  U -. "コードが変わったら 10 へ" .-> B
  H1(["人が構成を決める"]):::human --> A
  H2(["人が計画を承認する"]):::human --> B
  H3(["人が正しさを確かめる"]):::human --> U
  classDef human fill:#ffe3bf,stroke:#b7600f,color:#1a1a1a
```

- **人の答えを待つのは、構成の確定と計画の承認の 2 回だけ**です（橙）。調査が始まれば、判断の要ることは一覧に積まれ、調査は進みます。
- 作業は**走行**という単位で行います。`start` で作業用のブランチを切り、`finish` で点検に合格したものだけを調査の本線に取り込みます。

| ブランチ | 役割 | 書き込み方 |
|---|---|---|
| `main` など（解析対象の開発） | 解析対象のコード | 調査は変えない |
| `atlas/<名前>`（調査の本線） | 点検に合格した成果 | `finish`・`milestone`・`sync` で入る。設定や成果を直接コミットしない |
| `run/<名前>/<種類>-<日付>-<断面>` | 走行の作業場所 | `start` が切る。設定もここで変える |

できるものは、すべて解析対象のリポジトリの `codebase-atlas/` に入ります。その外のコードは変わりません。

| 置き場（`codebase-atlas/` の中） | 中身 | 読む人 |
|---|---|---|
| `facts/ledger.jsonl` | 事実の台帳。1 件ごとに根拠の `path:行` が付く。下の 2 つの元 | 道具 |
| `ai-knowledge/` | 入口 `AGENTS.md`・索引 `index.json`・項目・全体を見る短い一覧 `digest/`・使われている所の一覧 `usage/` | AI エージェント |
| `human-knowledge/` | 1〜7 章（事実）と 8〜10 章（分析）。図つき | 人 |
| `review/` | 人の確認の記録 | 両方 |

---

## 2. 始める前に決めること

| 決めること | 決め方の目安 |
|---|---|
| **範囲** | 数万行までなら全部。それより大きければ、1 本の処理の経路や 1 つの層に絞る。初回は 100 ファイル・3 万行くらいまでが扱いやすい |
| **構成** | 出荷する設定と、コードの通り方が大きく違う設定の 1〜3 個。増やすほど手間が増える |
| **予算** | 下の実績から見積もる。上限を決めておき、超えたら次の単位を始めないようにする |
| **モデル** | 測定の結果から `sonnet` を使う。通らなかった単位だけ `opus` にする（[測定](../evaluations/2026-12-22-determinism-measurements.md)） |
| **送ってよいか** | 範囲のコードは Claude に送られる。社外に出してよいコードかを先に確かめる |
| **承認する人** | 構成と計画を決められる人。計画には、知りたい仕組みを 10 個ほど挙げてもらう（手順 5-3） |

**費用の実績**（`sonnet`。道具が出す見積もりの金額で、購読プランでは利用枠を使います）

| 題材 | 範囲 | 単位 | 事実 | 費用 | 報告 |
|---|---|---:|---:|---:|---|
| mimalloc（C） | `src/`・`include/` | 78 | 1,105 | $38.3（道具を直しながらの作り直しを含む） | [S0](../evaluations/2026-12-21-s0-mimalloc.md) |
| RocksDB（C++） | 39 ファイル・約 3.0 万行 | 67 | 1,411 | $37.7（作り直しを含む） | [S0](../evaluations/2026-12-22-s0-rocksdb.md) |
| RocksDB の読み取り（C++。分析 3 章を含む） | 21 ファイル・約 1.3 万行 | 23 | 399 | $7.5 | [3 手法の比較](../evaluations/2026-12-23-three-way-rocksdb.md) |
| Chromium の mojo（C++） | 103 ファイル・約 2.9 万行 | 134 | 2,031 | $23.3 | [S1](../evaluations/2026-12-22-s1-mojo.md) |
| 同じ mojo への追加（仕組み 10・調べ残し 11） | — | 21 | 411 | $6.4 | [追加の調査](../evaluations/2026-12-22-s1-mojo-mechanisms.md) |
| 同じ mojo の分析 3 章 | 事実 2,031 件 | — | — | 約 $3.5 | [分析](../designs/analysis-lenses.md#試した結果2026-12-22) |

見積もりは「単位の数 × $0.2〜0.6 ＋ 分析の数ドル」から始め、最初の数単位の実績で直します。
時間は、1 回の呼び出しが生成 15〜20 秒・検証 8〜15 秒（中央値）で、1 単位に少なくとも 1 回ずつ要ります。

---

## 3. 準備

### 3-1. 道具をそろえる

[解析用コンテナ](../analysis-devcontainer.md)を使うと、下の表の道具は、Claude Code を除いて入っています。このとき解析対象に書き込めるように、
開く前に `ATLAS_TARGET_MODE=rw` を設定します。手元の環境で行うなら、次をそろえます。

| 道具 | 要るとき |
|---|---|
| git・bash・Python 3.10 以上 | いつも |
| [Claude Code](https://code.claude.com/docs/en/overview)（`claude`。サインイン済み） | いつも。調査ランナーが呼ぶ |
| [gitleaks](https://github.com/gitleaks/gitleaks) | いつも。AI に送る前に秘密情報を検査する。無いと送らずに止まる |
| [graphify](../graphify-integration.md) | いつも（計画の区画と依存の地図に使う） |
| clang・pp-trace・CMake・Ninja など、対象をビルドの設定まで進められる道具 | C・C++ のとき |

### 3-2. 調査専用の clone に導入する

**普段の開発に使う作業ツリーとは別に、調査専用の clone を作ります。** 同じ作業ツリーで `main` に戻ると、`codebase-atlas/` の中の
版管理しないファイルが残り、`git add -A` で開発のコミットに紛れ込みます。

```bash
git clone https://github.com/sun-flat-yamada/codebase-atlas.git
git clone <解析対象の URL か、手元のリポジトリのパス> target-atlas        # 調査専用

ATLAS=$PWD/codebase-atlas
python3 $ATLAS/tools/atlas_run.py init target-atlas <名前> --playbook c-cpp   # 名前は英小文字・数字・ハイフン
```

`--playbook` は対象の技術に合うものを選びます（[一覧](../../playbooks/)。言語が混ざるなら繰り返す。合うものが無ければ省く）。
`init` は本線 `atlas/<名前>` と、最初の走行（setup）のブランチを作ります。

以降のコマンドは、`target-atlas/` で次の変数を設定した端末で実行します。**端末を開き直したら、もう一度設定します。**

```bash
[ -n "${ZSH_VERSION:-}" ] && setopt interactive_comments
cd target-atlas
atlas()      { python3 codebase-atlas/tool/tools/atlas_run.py "$@"; }    # 導入された写しを使う
atlas_view() { python3 codebase-atlas/tool/tools/atlas_view.py "$@"; }
ATLAS=$PWD/../codebase-atlas                             # 手順の道具（run_units.sh など）を読む場所
W=$PWD/.git/atlas-work                                   # 作り直せる中間物の置き場（版管理されない）
G=$W/graph/graphify-out/graph.json                       # コードグラフ（手順 5 で作る）
snap() { echo "$W/source/$(git log -1 --format=%H -- . ':(exclude)codebase-atlas' | cut -c1-12)"; }   # 調べるコミットの写し
SCOPE=()                                                 # 範囲を絞るとき: SCOPE=(--include 'src/net/*' --include include/net.h)

atlas status                                             # active の走行が 1 つ出れば準備完了
```

- 名前とパスは例です。macOS・Linux の bash か zsh で動きます。Windows では WSL を使います。1 行目は、`#` の後の説明ごと貼り付けられるようにする zsh の設定です。
- 走行の状態は、この clone の `.git` の中にあります。**1 つの調査は、同じ clone で最後まで進めます。**

---

## 4. 構成を確定する（setup の走行）

**目的**: どのビルドの設定で通るコードを調べるかを決める。

### 4-1. 候補を調べて、人が決める

```bash
atlas survey scan        # ビルドは走らせず、候補と根拠を書く
```

`codebase-atlas/00-setup/configurations.candidates.md` を読み、`configurations.answers.json` に答えを書きます。

```json
{
  "build_system": "CMake",
  "adopt": [{"candidate": "cmake-preset:release", "name": "release", "meaning": "出荷する設定"}],
  "exclude": [{"match": "ci:*", "reason": "OS の違いだけで、製品の構成は変わらない"}],
  "add": [],
  "drop": []
}
```

- どの候補も、採る（`adopt`）か、理由を付けて外す（`exclude`）かを決めます。残っていると確定できません。
- 候補に無い構成は `add` に足します。構成の違いが無い対象（Python など）でも 1 つは要るので、次のように書きます:
  `"add": [{"name": "default", "meaning": "構成の違いは無い", "build": "none", "options": []}]`

```bash
atlas survey confirm --by user:<あなたの名前>
```

### 4-2. 構成ごとの見え方を作る（C・C++）

構成ごとに、`#if` で通らない行を空白にした写し（**構成ビュー**）を作ります。AI が通らないコードを読まないようにするためです。

```bash
make_view() {   # make_view <構成の名前> <CMake のオプション>...
  local c=$1; shift
  cmake -S "$(snap)" -B $W/build/$c -G Ninja -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
        -DCMAKE_EXPORT_COMPILE_COMMANDS=ON "$@" &&
  atlas_view build --compile-commands $W/build/$c --source "$(snap)" --config $c --out $W/views --materialize "${SCOPE[@]}"
}
make_view release -DCMAKE_BUILD_TYPE=Release
make_view debug   -DCMAKE_BUILD_TYPE=Debug
atlas_view presence --out $W/views --configs release debug > codebase-atlas/00-setup/presence.json
git add codebase-atlas && git commit -m "setup: 構成ごとの見え方"
```

- **`確定できない翻訳単位 0` と出ることを確かめます。** 0 でなければ、`$W/views/<構成>/unknown.json` の理由を見て直します。多いのは生成ヘッダの不足です。
- 範囲を絞る `SCOPE`（手順 3-2）は、すべての構成と、手順 5 の計画で同じものを使います。
- CMake 以外のビルドは [compile_commands.json を作る](../analysis-devcontainer.md#cc-の-compile_commandsjson-を作る)、
  TypeScript のビルド時定数は [TypeScript への広げ方](../designs/configuration-views.md#typescript-への広げ方) を見てください。
- そのほかの言語では 4-2 を飛ばします。

### 4-3. 終える

```bash
atlas finish             # finished … (now on atlas/<名前>) と出れば次へ
```

---

## 5. 計画を立てる（plan の走行）

**目的**: 何を・どの単位で・いくらまで調べるかを決め、人が承認する。

### 5-1. 走行を始めて、設定を書く

```bash
atlas start plan
```

`codebase-atlas/atlas.config.env` を直します（走行のブランチで直します。本線で直すと `finish` が止まります）。

| 設定 | 書く値 |
|---|---|
| `ATLAS_MODEL` | `sonnet` |
| `PLAYBOOK_…` | 公開ヘッダ・API のクラス・設定の構造体など、Playbook が求める値（例: [c-cpp](../../playbooks/c-cpp/README.md)）。書かないと、数えられない名前が残る |
| `ATLAS_SOURCE_ENCODINGS` | UTF-8 でないファイルがあるとき。日本の旧資産なら `'euc_jp cp932'`。`atlas encodings` で確かめる |
| `ATLAS_ANALYSIS` | 完了に求める分析。既定は 3 つすべて。要らないものは消す |

```bash
git commit -am "config: モデルと数え方を決める"
```

### 5-2. 単位を作る

```bash
python3 codebase-atlas/tool/tools/atlas_graph.py build --source "$(snap)" --out $W/graph     # コードグラフ
G=$W/graph/graphify-out/graph.json

atlas plan init --graph $G                                  # 区画（ディレクトリのまとまり）
atlas plan units --view release --view debug "${SCOPE[@]}"         # 1 ファイル = 1 単位
atlas plan surface --view release --view debug              # 公開 API・設定項目を、名前の抜けが無いように単位にする
atlas plan sample --graph $G                                # 先に読むとよいファイルの候補
```

- `--view` は主に読む構成から順に書きます。1 つ目でビルドに入らないファイルだけ、2 つ目の構成で読みます。
- C・C++ 以外では `--view` を付けず、`atlas plan units --include 'app/*.py' --graph $G` のように拡張子を指定します。
- `plan surface` は、`list-surface` を持つ Playbook（`c-cpp` など）を選んだときだけ使えます。範囲を絞ったときは、`PLAYBOOK_PUBLIC_HEADERS` も
  範囲の中のヘッダだけに当たる正規表現にします（例: `PLAYBOOK_PUBLIC_HEADERS='^\./include/net\.h$'`）。範囲の外のヘッダが入ると止まります。
  範囲に公開ヘッダが 1 つも無ければ、`plan surface` は飛ばします（`finish` が「名前の分母がありません」と知らせますが、止まりません）。
- **範囲を絞ったときは**、`codebase-atlas/00-setup/decisions.md` の末尾に、次の形で理由を書きます。見出しが無いと読まれず、`finish` で止まります
  （番号は、すでにある ADR の次。手順 4 で候補を外していれば、ADR-1 はもう使われている）。

  ```markdown
  ## ADR-2: 調査の範囲を通信の部分に絞る

  - 理由: 今回知りたいのは通信の失敗時の動きだけのため
  - **分母から外す**: scope:include
  ```

### 5-3. 知りたい仕組みを足す

1 ファイル 1 単位では、**複数のファイルにまたがる仕組みのつながりが抜けやすい**ことが分かっています。題材に詳しい人に 10 個ほど挙げてもらい、問いにします。

```bash
atlas plan mechanism write-flow --view release \
  --question "値を保存するとき、どの順に何が行われ、途中で失敗すると何が残るか。" \
  --source src/store.c:19-60 --source src/log.c
```

### 5-4. 人が承認する

`codebase-atlas/01-plan/plan/model.json` の `budget.total_usd` に予算（ドル）を書いてから、レビューの資料を作ります。

```bash
atlas plan render --graph $G
git add codebase-atlas && git commit -m "plan: 調査計画"
```

承認する人は次を見ます。

- [ ] `01-plan/plan/overview.md` — 図で見た全体像・区画・依存の地図が、知っているシステムと合っているか
- [ ] `01-plan/work-plan.md` — 単位の一覧に、調べたいものが入っているか。予算は妥当か
- [ ] `01-plan/plan/units-report.json` の `left_out` — 単位にしなかったファイルと理由に、おかしなものが無いか
- [ ] `00-setup/decisions.md` — 外すと決めたものは、本当に外してよいか

```bash
atlas approve-plan --by user:<承認した人>        # この後に model.json を変えると、承認は外れる
atlas finish
```

---

## 6. 調査する（explore の走行）

**目的**: 計画した単位を 1 つずつ、AI が書き、別の AI がコードと照らして確かめる。

```mermaid
flowchart LR
  U["単位"] --> G["生成役<br/>事実と根拠を書く"]
  G --> C{"機械の検査<br/>根拠の行はあるか"}
  C -- 不合格 --> G
  C -- 合格 --> V{"検証役<br/>コードと合うか"}
  V -- "合わない主張だけ外す<br/>多ければ作り直す" --> G
  V -- 合格 --> L[("台帳と 2 つのナレッジ")]
  G -. "3 回合わない" .-> Q["保留として一覧に積む"]
```

```bash
atlas start explore
mkdir -p $W/log
TARGET=$PWD OUT=$W/log BUDGET=20 bash $ATLAS/bench/s0-rocksdb/run_units.sh; echo "rc=$?"
```

`run_units.sh` は、下位の単位から順に「生成 → 検証」を進めます。`BUDGET`（ドル）を超えたら、次の単位を始めずに止まります。
`$ATLAS` は手順 3-2 で取得した codebase-atlas の場所です。

| 終わり方 | 意味 | 次にすること |
|---|---|---|
| `rc=0`・ログの最後が `DONE` | どの単位も、終わったか保留になった | 下の確認へ |
| `rc=1` | 終わらなかった単位がある（名前と理由が出る） | 理由を直して（`gitleaks` が無い、など）同じ命令 |
| `rc=3` | 認証や請求で断られた | `claude` を単独で動かしてサインインを確かめ、同じ命令 |
| `rc=75` | 利用枠などで一時停止 | 枠が戻ってから `atlas resume`、続けて同じ `run_units.sh` |
| `rc=76` | `BUDGET` を超えた | 続けるなら `BUDGET` を上げて同じ命令 |

**何度実行し直しても、終わった単位は飛ばされます。** 長くかかるので、端末やコンテナが閉じても困らない所で動かします。
進み具合は `$W/log/run-units.log` で見ます。

一巡したら確かめます。

```bash
atlas units pending --plan codebase-atlas/01-plan/units     # 何も出なければ、どの単位も終わったか保留
atlas units report                                          # 費用（cost_usd_estimate）と回数
atlas queue list                                            # codebase-atlas/queue/README.md に、判断待ちと保留の一覧
```

**保留の単位は調べられていないのに、完了の点検は止めません。** `queue list` で必ず見て、作り直すか、そのままにするかを決めます。

一方、判断待ちが残っていると完了できません。人が決めたら `atlas queue resolve <ID> --choice <選んだもの> --by user:<名前>` で記録します。
保留の単位は、同じように `queue resolve` で「作り直す」と記録してから、モデルを上げて作り直せます:

```bash
atlas units set-model <単位> --model opus
atlas ask --unit-file codebase-atlas/01-plan/units/<定義>.json --redo
atlas verify --unit-file codebase-atlas/01-plan/units/<定義>.json
```

> 大きな調査では、区切りのよい所で `atlas milestone` を実行すると、終わった分だけを先に本線へ取り込めます。

### 使われている所の一覧を作る

項目は「そのファイルが何をするか」を述べます。**誰が呼ぶか・持つか・継承するか**は範囲の外にあることが多いので、別の一覧にします。
AI は呼ばないので、費用はかかりません。

```bash
atlas usage --graph $G                               # ai-knowledge/usage/<ファイル>.md
```

調べたファイルで定義した名前が、断面の全体（調べていないファイルも含む）のどの行に出るかを並べます。コードが変わったら作り直します
（古いままだと、`finish` が `G-USAGE` で止めます）。

---

## 7. 分析する

**目的**: 集めた事実を 3 つの視点で読み解き、人間用の章にする。調査と同じ explore の走行の中で行います。

```bash
atlas weigh                          # 知らずに直すと壊れる事実を選び（見た数の 15% まで）、人が先に読む章を作る（354 件で 0.2 ドル）
atlas analyze all --dry-run          # 渡す事実の数と大きさだけを見る（費用はかからない）
atlas analyze all --graph $G         # 作る・独立に検証する・章にする・コミットする
```

| 視点 | できる章 | 答える問い |
|---|---|---|
| `usecases` | `08-usecases.md`（ユースケースごとの図は `08-usecases/`） | 誰が・何のために・どの手順で使うか |
| `architecture` | `09-architecture.md` | どの部品が何に責任を持つか。Clean Architecture・DDD の見方が当てはまるか（当てはまらなければ、そう書く） |
| `nlr` | `10-nlr.md` | 要求に書かれていなくても、想定しておくべき条件は何か（NLR 法） |

- **分析は事実ではなく解釈**です。どの要素も事実を引用し、引用した事実に支えられないものは検証役が外します。
- `渡す事実 48 / 48 件` の左が右より小さければ、一部の事実しか渡っていません。`ATLAS_ANALYSIS_BUDGET_TOKENS` を上げてコミットし、やり直します。
- `10-nlr.md` の候補は、関係者と話して採否を決めます。合意は人だけが記録できます。走行の中で書きます:
  `atlas agree <要素の ID> A|B|C --by user:<名前> --reason '<理由>'`（書いたらコミットする）。合意待ちが残っていても完了できます。

---

## 8. 完了する

```bash
atlas units gaps                     # どの事実も触れていないコード（下の説明）
atlas gate finish                    # 完了の点検だけを走らせる。直す所があれば一覧が出る
atlas finish                         # 点検に合格したら、本線に取り込む
atlas check-mainline                 # 本線に余計なコミットが無いことの確認
git push origin atlas/<名前>      # 共有とバックアップ（成果にはコードの抜粋と説明が入るので、置き場の公開範囲に注意）
```

点検が主に見るのは、根拠の行が実在して中身が同じか、計画した単位と名前が全部済んだか、判断待ちが無いか、
外したものに理由の記録があるか、分析がそろっているか、秘密情報が混ざっていないか、です。
C・C++ では、どの構成でも通らない範囲も、調べるか、`decisions.md` に `never-built:<パス>` で外す理由を書くまで止まります。

**`units gaps` に大事なコードが出たら**、調べ残しだけの単位を足して、もう 1 周します。

```bash
atlas start plan && atlas plan gaps && atlas plan render --graph $G && atlas human render
git add codebase-atlas && git commit -m "plan: 調べ残しを足す"
atlas approve-plan --by user:<承認した人> && atlas finish
atlas start explore
ONLY='^gap/' TARGET=$PWD OUT=$W/log BUDGET=5 bash $ATLAS/bench/s0-rocksdb/run_units.sh
atlas usage --graph $G && atlas weigh && atlas analyze all --graph $G && atlas finish    # 材料の事実が増えたので、分析も新しくする
```

> **いつもやる必要はありません。** RocksDB の 21 ファイルで試すと、4.0 ドル（調査 2.2・分析の作り直し 1.8）で、事実が触れた
> コードは 61% から 73% に増えましたが、理解を問う 30 問では 1 問が良くなり 1 問が下がり、差し引きの効果は見えませんでした
> （[比較の結果](../evaluations/2026-12-23-three-way-rocksdb.md)）。一覧に**変えるつもりの所や、失敗の扱いが並んだとき**に行います。
> 既定では 30 行以上続く所だけが出ます。短い関数の漏れは `atlas units gaps --min-lines 8` で見ます。

---

## 9. 結果を読む・使う

### 人が読む

`codebase-atlas/human-knowledge/README.md` から始めます。急ぐときの順番は次のとおりです。

```mermaid
flowchart LR
  z["00 先に知っておくこと<br/>（weigh をしたとき）"] --> a["01 全体像"] --> b["08 ユースケース"] --> c["09 コンポーネントと責務"] --> d["02 区画<br/>知りたい所だけ"] --> e["10 想定しておくべき条件<br/>関係者と話す"]
```

| 印 | 読み方 |
|---|---|
| `path:開始-終了` | 根拠のコード。疑わしければここを読む |
| 〔未確認〕 | AI どうしの検証は通ったが、人はまだ見ていない。最初は全部これ |
| 〔要注意: …〕 | いまの動きだが、誤りや移行の途中に見える所。ついでに直さない |
| 〔高影響: … 検証範囲: …〕 | 「すべて」「無い」などの言い切り。書いてある範囲の外では当てにしない |

### AI エージェントに使わせる

このナレッジの目的は、コードを読めることの代わりではありません。**大きくて一度には読みきれないコード**を相手にするときの、次の 3 つのためにあります。

- **作業記憶のあふれを抑える**: 全体に渡る仕事では、`digest/`（事実を種類ごとに 1 行ずつ並べた一覧）を先に読ませ、要る所だけ項目とコードへ進ませる。
- **答えのゆれを抑える**: 毎回コードを読み直すと、拾う所が回ごとに変わる。検証と確認を通した同じ記録を、毎回の出発点にする。
- **人の理解につなげる**: 同じ事実から人が読む章を作り、確かめた結果を残す。

**いま確かめられているのは 1 つ目です。** AI が知らない 9,344 行のコードで、作業記憶をコードの約 3 分の 1 に絞って測ると、範囲の約束を全部挙げる仕事で、
作業記憶のあふれは 3〜4 回から 1 回に、費用は 4 割に下がりました。変更の影響を洗い出す仕事では、ほとんど下がりませんでした。
**答えの漏れとゆれは、コードも読める AI では良くなりませんでした**（3 回ずつ）。大事な答えは、資料を使っても人が確かめてください。
作る費用の元が取れるのは、同じ範囲で全体を見渡す仕事を 10 回ほど行うときです（[測った結果と限界](../evaluations/2026-12-27-wide-tasks-unseen.md)）。

```bash
atlas pointer                        # 解析対象の AGENTS.md・CLAUDE.md に貼る数行が出る
```

出てきた数行を、解析対象の入口ファイル（`AGENTS.md`。Claude Code だけなら `CLAUDE.md`）に**チームの PR で**貼ります。
本線 `atlas/<名前>` も、チームの PR で既定のブランチへ入れます。貼った後、`atlas pointer --check AGENTS.md` で届くかを確かめられます。

### 答えの漏れを確かめる（任意）

AI に「守るべき約束を全部挙げて」のような全体に渡る仕事をさせた後で、`weigh` で選んだ事実のうち、その答えに無いものを一覧にします。

```bash
atlas cover --task task.md --answer answer.md --out missing.md   # 課題と答えはファイルで渡す。先に weigh が要る（事実 54〜77 件で 0.1 ドルほど）
```

答えも調査の結果も書き換えません。どのブランチでも使えます。`--out` は調査の成果のフォルダの外に指定します。
一覧の長さは選んだ事実の数で変わり（測った 2 例では、54 件から 26〜29 件、77 件から 25〜40 件）、答えにすでにあるものも混じるので、**要るかどうかは人が選びます。**

- 2 つのコードベースで測ると、約束を全部挙げる仕事で、答えと一覧を合わせた重要な項目の網羅は 0.39 から 0.56、0.38 から 0.59 に上がりました。
- 走らせる前に決めた 4 つの基準のうち 1 つ（資料を渡さずに漏れを挙げさせる対照より上がる）は、片方のコードベースで満たしていません。採点も一部残っています
  （[測った結果と限界](../evaluations/2026-12-28-missing-list.md)）。
- 変更の影響を洗い出す仕事では、足せるものがほとんどありませんでした（[前の測定](../evaluations/2026-12-28-check-each-fact.md)）。一覧に無いことは、漏れが無いことを意味しません。

### 人が正しさを確かめる

検証役に合格しても、誤りが無いとは限りません。大事な所から人が確かめ、記録します。

1. 確かめるまとまりを `codebase-atlas/review/units.jsonl` に 1 行ずつ書く:
   `{"id": "UNIT-api", "kind": "interface", "name": "公開 API", "important": true}`
2. 関係する単位の定義（`01-plan/units/*.json`）に `"review_units": ["UNIT-api"]` を足す。
   **1 と 2 は計画の走行（手順 5-2 の後）で書いておくのが楽**です。その単位が調査されたときに、項目に結び付きます。
   調査の後に足したときは、`start plan` で書いて承認・`finish` し、次の走行でその単位を `atlas ask --unit-file … --redo` → `atlas verify --unit-file …` で作り直し、
   分析もやり直して `finish` します（`run_units.sh` は、変わっていない単位として飛ばします）。
3. 結び付いたことを `grep -rl "UNIT-api" codebase-atlas/ai-knowledge` で見る。**何も出ないまま記録すると、中身の無い確認になります。**
4. コードと照らして確かめ、本線で記録してコミットする:

```bash
atlas review record --unit UNIT-api --status confirmed --reviewer github:<名前> --notes "本番の動きと照合した"
git add codebase-atlas && git commit -m "review: UNIT-api"
```

誤っていたら `--status disputed --action regenerate --notes "<理由>"` にします。否認した項目は AI に使わせません。
根拠のコードが後で変わると、`atlas review audit` が「要再確認」に戻します。全員でまとめて確かめる方法と、CI で回す方法は
[review-status-and-audit.md](../designs/review-status-and-audit.md) と [CI の雛形](../../ci-templates/README.md) にあります。

### 納品用の設計書にする

```bash
atlas start update && atlas deliver render --format basic-design-ja     # deliverables/basic-design-ja/current/document.md
git add codebase-atlas && git commit -m "deliver: 基本設計書" && atlas finish
```

---

## 10. コードが変わったら

変わった所に関わる単位だけを作り直します。変わっていない単位は呼び出しを飛ばすので、費用はかかりません。

```bash
git fetch origin && git branch -f main origin/main     # 解析対象の新しいコード（ブランチ名は対象に合わせる）
atlas sync                                                # 調査の本線に取り込む
atlas start plan
```

1. **構成ビューを作り直す**: `rm -rf $W/build` の後、手順 4-2 の `make_view` と `presence` をもう一度（C・C++）。
2. **計画を作り直す**: 手順 5-2 を `plan init` を除いてもう一度。`plan mechanism` で作った単位の範囲が変わったと出たら、
   新しい行番号で `--force` を付けて作り直す。
3. `atlas plan render --graph $G` → `atlas human render`（構成や依存の図を新しい断面に合わせる）→ コミット → `atlas approve-plan --by …`。
   続けて `atlas finish`。「根拠のコードが変わった事実が … 件あります」と出るのは、次で作り直すものの数で、誤りではありません。
4. `atlas start update` → 手順 6 の `run_units.sh` で、変わった単位を作り直す。ここで保留になった単位は、古い事実が残るので `finish` を止めます。手順 6 の
   「保留の単位」のとおり、モデルを上げて作り直します。
5. `atlas usage --graph $G`（使っていれば。グラフは手順 5-2 で新しい断面から作ったもの）→ `atlas weigh`（使っていれば。増えた事実だけを見る）→ `atlas analyze all --graph $G` →（納品用の設計書があれば `atlas deliver render --format <様式>` → コミット）→ `atlas finish`。

> 計画を直さずに `start update` すると、公開 API などの一覧の行がずれているとき、「名前の分母 … が、いまの断面の一覧と違います」で始められません。
> 先に 1〜3 を行います。
>
> **単位が計画から無くなった**とき（ファイルが消えた・名前が変わった・仕組みの単位を消した）は、3 の `finish` が
> 「分母から unit:… が減りましたが ADR がありません」と止めます。手順 5-2 の ADR の形で、理由と `- **分母から外す**: unit:<単位>` を
> `00-setup/decisions.md` に書いてコミットします。その単位の古い事実と項目は、4 の `start update` が自動で外し、
> 外したものを `runs/<走行>/retired.json` に残します。`human-knowledge/notes/` などでその事実を引いていれば知らせるので、直します。

どの単位が作り直しになるかは、`atlas units worklist --head HEAD` で先に見られます。これが書く `01-plan/update/` は、次の
`start` や `finish` の前にコミットするか消してください。

**道具を新しくするとき**は、`$ATLAS` で `git pull` してから、本線で次を実行します。

```bash
python3 $ATLAS/tools/atlas_run.py upgrade-tool .
```

その後の最初の走行で、手順 4-2 の `presence` → `atlas human render` → コミット、の順に 1 回ずつ実行します
（納品用の設計書があれば `deliver render` も）。章の決まり文句が版で変わるためです。
新しい設定は自動では足されません。[CHANGELOG](../../CHANGELOG.md) を見て、使うものを `atlas.config.env` に書きます
（例: `ATLAS_CAUTIONS=on`・`ATLAS_ANALYSIS='architecture usecases nlr'`）。

---

## 11. 止まったとき

まず `atlas status` で、いまの走行とブランチを確かめます。

| 出たこと | 原因と対処 |
|---|---|
| `作業ツリーに未コミットの変更があります` | `git status` で見てコミットする。`plan measure`・`units worklist` が書いたファイルのこともある |
| `進行中の走行があります` | 前の走行を `atlas finish` で終える。捨てるなら `atlas abandon --reason '…'`（ブランチは残る） |
| `構成が確定していません`・`調査計画が承認されていません` | 手順 4・5 の `finish` がまだ。承認の後に計画を変えたなら、`approve-plan` からやり直す |
| 終了コード 75 | 利用枠などの一時停止。枠が戻ってから `atlas resume` |
| 終了コード 3 | 認証や請求で断られた。待っても直らないので、`claude` を単独で動かしてサインインを確かめる |
| 終了コード 4 | 出力が検査に合わなかった。`run_units.sh` なら自動でやり直す |
| 検査器が無いので送らない | `gitleaks` が PATH に無い |
| `根拠の中身が変わりました（作り直す）` | 断面が進んだのに、作り直していない単位（保留を含む）がある。手順 10 の 4 |
| `根拠が実在しません` | 調べていたファイルが消えたか短くなった。手順 10 の 4。単位が計画に無ければ、`atlas abandon --reason '…'` して `start update` をやり直すと外れる（この走行で作り直した分も捨てることになる） |
| `構成ビュー … がこの機械にありません`・`走行の断面と合いません` | 手順 4-2 を、いまの断面の写しで作り直す |
| `未消化の単位` | `run_units.sh` をもう一度 |
| `…の分析がありません` | 手順 7。求めないなら、走行の中で `ATLAS_ANALYSIS` から外す |
| `ADR の番号が重複しています` | `survey confirm` で候補を外すと、ADR が自動で足されている。メッセージの空き番号に直す |
| `使われている所の一覧が、走行の断面と合いません` | `atlas usage --graph $G` で作り直す（手順 6） |
| `G-COVER`・`G-SURFACE`・`G-NEVER-BUILT` | 調べていないファイル・名前・範囲がある。単位を足すか、`00-setup/decisions.md` に外す理由を書く |
| `finish` が、本線への直接のコミットを理由に止まる | 設定などを本線で変えた。設定は走行のブランチで変える |

点検に合わせるために、`ledger.jsonl` や `human-knowledge/` の章を手で直してはいけません。直しても次の点検で見つかります。
人が説明を足したいときは `human-knowledge/notes/` に書きます。

---

## 12. AI エージェントに実施を任せるとき

調査専用の clone を Claude Code などで開き、次のように頼めます。人が決める 2 か所で止まるように書いてあります。

```text
<codebase-atlas の場所>/docs/investigation/guide.md の手順で、このリポジトリを調査・分析してください。
- 知りたいこと: <例: 書き込みの経路と、失敗したときの動き>
- 範囲: <例: src/net/ と include/net.h>  予算の上限: <例: 20 ドル>
- codebase-atlas/ の外は変更しないでください。
- 手順 4 の構成の候補と、手順 5 の計画は、私に見せて、答えを待ってから確定・承認してください。
- 止まったら手順 11 を見て、範囲を狭める判断だけは私に聞いてください。
```

---

## 詳しい文書

| 知りたいこと | 文書 |
|---|---|
| コマンド・ゲート・設定のすべての仕様 | [investigation-workflow.md](../designs/investigation-workflow.md) |
| 守っている規約（IV-N） | [rules.md](rules.md) |
| 構成ビューと構成の確定 | [configuration-views.md](../designs/configuration-views.md) |
| 分析の 3 つの視点 | [analysis-lenses.md](../designs/analysis-lenses.md) |
| 人の確認・監査・キャンペーン | [review-status-and-audit.md](../designs/review-status-and-audit.md) |
| 計画の考え方・判断条件 | [planned-exploration.md](../designs/planned-exploration.md) |
| 100 万行を超えるとき（並列の区画など） | [scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md) |
| 解析用コンテナ | [analysis-devcontainer.md](../analysis-devcontainer.md) |
| 実際に走らせた手順と結果 | [docs/evaluations/](../evaluations/)・[bench/](../../bench/) |
