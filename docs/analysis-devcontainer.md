# 解析用コンテナ（DevContainer）

この文書は、解析に使う道具を 1 つのコンテナにまとめた **解析用コンテナ** の中身と使い方をまとめたものです。
Windows・macOS・Linux のどれでも、コンテナを開けば同じ版の道具で解析を始められます。

- 定義: [`.devcontainer/`](../.devcontainer/)（`Dockerfile`・`compose.yaml`・`devcontainer.json`・`verify-tools.sh`）
- 方式全体の中での位置づけ: [designs/knowledge-atlas-method.md](designs/knowledge-atlas-method.md)

> codebase-atlas 自体は今も bash・Markdown・Python 標準ライブラリだけで動きます（依存ゼロの核心は変えません）。
> 解析用コンテナは**任意の実行環境**で、使わずに手元の道具で進めることもできます。
> コンテナは構成ビューと索引を作る決定的な処理のためのもので、LLM は動かしません（GPU は要りません）。
> AI の読解はクラウドの Claude（Enterprise・Team・Pro プラン）で行います（2026-12-19 決定）。

## 何が入っているか

版はすべて [`Dockerfile`](../.devcontainer/Dockerfile) の `ARG` で固定しています。同じ断面から同じ索引・同じ構成ビューを作るためです
（`GP-108` ルール5 と同じ考え方）。

| 用途 | 道具 | 版 |
|------|------|----|
| C/C++ の解析 | clang・clang++・clangd・clang-tidy・clang-check・clang-scan-deps | LLVM 18（Ubuntu 24.04 の既定） |
| 静的索引（構成ごとに 1 回。#36） | clangd-indexer（clangd の公式リリースの配布物をチェックサムで固定。x86-64 だけ） | `CLANGD_INDEXER_VERSION`（LLVM と同じ 18 系） |
| 条件コンパイルの判定 | pp-trace（通らなかった範囲を元のファイルの行で出す）・unifdef（ビルドが動かないときの代替） | LLVM 18・unifdef 2.12 |
| ビルド情報（`compile_commands.json`） | CMake・Ninja・Make・bear（Make 系から作る） | CMake 3.28・bear 3.1 |
| TypeScript の解析 | Node.js・TypeScript（tsserver）・typescript-language-server | Node 26.15.1・TypeScript 6.0.3・6.1.0 |
| 決定的なコードグラフ（`GP-108`） | graphify（`GRAPHIFY_TESTED_REF` のコミット） | `tools/atlas_graph.py` と同じ |
| 探索 | ripgrep・universal-ctags・jq・git | Ubuntu 24.04 の版 |
| 秘密情報の検査（#27） | gitleaks（調査ランナーが送る文脈と、束に入れる成果物を検査する） | `GITLEAKS_VERSION` |
| 実行 | Python 3.12・uv | 3.12・0.14.0 |

`atlas-verify-tools` が、すべての道具がそろっていることと、構成ビューの前提（pp-trace が構成ごとに
通らなかった範囲を元の行番号で出せること）を確かめます。コンテナを作ったときに自動で走ります。

## フォルダの割り当て

```mermaid
flowchart LR
  subgraph host["あなたの PC"]
    repo["codebase-atlas<br/>(このリポジトリ)"]
    work["作業フォルダ<br/>ATLAS_WORK<br/>(既定: .atlas-work)"]
    target["解析対象<br/>ATLAS_TARGET<br/>(既定: 空の .atlas-target)"]
  end
  subgraph box["解析用コンテナ"]
    crepo["/workspaces/codebase-atlas"]
    cwork["/workspaces/work<br/>書き込み可"]
    ctarget["/workspaces/work/target<br/>既定は読み取り専用"]
    cspec["/workspaces/work/target-spec<br/>init.sh が作る仕様リポジトリ"]
  end
  repo --> crepo
  work --> cwork
  target --> ctarget
  cwork --- cspec
```

- **解析対象は既定で読み取り専用**で入ります（`SB-5`: 解析対象を変更しない）。書き込もうとするとエラーになります。
  コードベース調査ワークフローだけは、解析対象の中の `codebase-atlas/` と `.git` に書くので、`ATLAS_TARGET_MODE=rw` にして開きます
  （下の「コードベース調査を始める」）。解析対象のコードを変えていないかは、調査用のゲートが確かめます。
- **このリポジトリも読み取り専用**で入ります（#39）。フレームワーク自体をコンテナの中で直すときだけ、
  環境変数 `ATLAS_REPO_MODE=rw` を入れてから開きます。
- 解析対象は作業フォルダの**中**に入るので、`init.sh` が解析対象の隣に作る仕様リポジトリ（`target-spec`）は
  作業フォルダにでき、**コンテナを作り直しても PC に残ります**。
- ビルド（`compile_commands.json` 用）・構成ビュー・索引も作業フォルダに置きます。

## 開き方

### 1. 解析対象と作業フォルダを決める

コンテナを開く前に、環境変数で場所を伝えます。指定しないと、空の `.atlas-target` と `.atlas-work` が使われます。

Windows（PowerShell）:

```powershell
setx ATLAS_TARGET "C:\src\legacy-system"
setx ATLAS_WORK   "D:\atlas-work\legacy-system"
# setx の値は新しく開いた VS Code から見える。VS Code を開き直す
```

macOS・Linux（bash・zsh）:

```bash
export ATLAS_TARGET="$HOME/src/legacy-system"
export ATLAS_WORK="$HOME/atlas-work/legacy-system"
code /path/to/codebase-atlas      # この端末から VS Code を開くと環境変数が引き継がれる
```

### 2. コンテナを開く

| 方法 | 手順 |
|------|------|
| VS Code | Dev Containers 拡張を入れ、このリポジトリを開いて「Reopen in Container」 |
| GitHub Codespaces | リポジトリの「Code」→「Codespaces」で作る（解析対象は Codespace の中に clone する） |
| devcontainer CLI | `devcontainer up --workspace-folder .` のあと `devcontainer exec --workspace-folder . bash` |
| Docker だけ | `docker compose -f .devcontainer/compose.yaml up -d --build` のあと `docker compose -f .devcontainer/compose.yaml exec atlas bash` |

初回はイメージのビルドに 10 分前後かかります（約 3 GB）。2 回目からはすぐ開きます。
公開イメージ（下の「公開イメージ」）が取れるときは、Compose がその層を使い回すので、初回も短くなります。

#### 公開イメージ

`main` の `Dockerfile` から作ったイメージを、GitHub Container Registry に公開しています（#12 D20）。

```bash
docker pull ghcr.io/sun-flat-yamada/codebase-atlas-analysis:latest   # 決まった版は :sha-<コミットの先頭 7 文字>
```

- `compose.yaml` の `cache_from` がこのイメージを指すので、上のどの開き方でも層を使い回します。取れなくても普通にビルドします。
- 中身はこのリポジトリの `Dockerfile` で入れる OSS の道具だけです。解析対象のコードも秘密も入りません。
  公開の前に `atlas-verify-tools` を通します（`.github/workflows/publish-image.yml`）。
- 公開は無料で済む間だけ行います。GitHub Packages は公開パッケージに課金せず、Container registry の保存と転送は
  現在無料で、変えるときは 1 か月以上前に知らせるとしています（[GitHub Packages の課金](https://docs.github.com/en/billing/concepts/product-billing/github-packages)）。
  公開リポジトリの標準ランナーの Actions も無料です（[GitHub Actions の課金](https://docs.github.com/en/billing/concepts/product-billing/github-actions)）。
  このリポジトリが非公開になったら、ワークフローは走りません。
- 最初に公開したパッケージは非公開で作られます。公開にするのは、リポジトリの持ち主がパッケージの設定（Package settings → Change visibility）で 1 回だけ行います。

### 3. 解析を始める

```bash
atlas-verify-tools                                    # 道具がそろっているか（作成時にも自動で走る）
cd /workspaces/codebase-atlas
./init.sh /workspaces/work/target my-system rebuild --playbook <名前>
cd /workspaces/work/target-spec
# この解析用のブランチを作る（本線 spec/my-system から。2026-12-19 決定）
git switch -c "run/my-system/initial-$(date +%Y%m%d)-$(git -C /workspaces/work/target rev-parse --short=7 HEAD)"
python3 spec-extraction/tools/atlas_graph.py build    # graphify でコードグラフを作る（GP-108）
```

ブランチの名前と取り込み方は [designs/scale-and-autonomous-run.md](designs/scale-and-autonomous-run.md#解析用ブランチ) にあります。
ここで始めるのは既存の仕様生成ワークフローです。AI 用と人間用の 2 系統のナレッジを作るコードベース調査ワークフローは、
それとは独立したもので、次の手順で始めます（[designs/investigation-workflow.md](designs/investigation-workflow.md)。2026-12-19 決定）。

### 4. コードベース調査を始める

調査の正本は解析対象のリポジトリの `codebase-atlas/` に置きます（#12 D22）。このリポジトリには解析対象の情報を残しません。
コンテナを開く前に `ATLAS_TARGET_MODE=rw` を設定します（Windows は `setx ATLAS_TARGET_MODE rw`）。

```bash
cd /workspaces/codebase-atlas
python3 tools/atlas_run.py init /workspaces/work/target my-system --playbook <名前>   # 導入と初期化 1 段目
cd /workspaces/work/target
python3 codebase-atlas/tool/tools/atlas_run.py status                               # 以降は導入した写しで
```

本線 `atlas/my-system` は解析対象のリポジトリのブランチです。チームの既定のブランチへは、チームの PR で入れます。

以降の進め方は [investigation/guide.md](investigation/guide.md) の手順 4 からです。
（上の 3 で始めた仕様生成の進め方は [how-it-works.md](how-it-works.md)。仕様リポジトリは
`/workspaces/work/target-spec`、PC では `ATLAS_WORK` の中の `target-spec` にあります。）

### 4-1. ビルドの仕組みと構成を確定する

ビルドの仕組みと構成の数は事前に決めず、セットアップ時に調べて人に確認し、確定したものを記録します
（[designs/configuration-views.md](designs/configuration-views.md#セットアップ時の調査と確定)）。
調査は `setup` の走行の中で行い、解析対象を読むだけでビルドは走らせません。

```bash
cd /workspaces/work/target
python3 codebase-atlas/tool/tools/atlas_run.py survey scan                 # 候補と根拠、回答のひな形を書く
# codebase-atlas/00-setup/configurations.candidates.md を読み、configurations.answers.json に回答を書く
python3 codebase-atlas/tool/tools/atlas_run.py survey confirm --by <名前>   # 一覧・lock・外した候補の ADR を書く
python3 codebase-atlas/tool/tools/atlas_run.py finish                      # 本線に取り込む
```

どの候補も、採るか、理由つきで外すかを決めるまで確定しません。候補に無い構成は回答の `add` で足します。

### 5. 調査計画を立ててレビューを受ける

構成を確定し、構成ビューと索引を作った後に、調査計画を図でレビューしてもらいます（初期化の 2 段目。[designs/planned-exploration.md](designs/planned-exploration.md#計画レビュー)）。
計画の資料は `atlas_run.py start plan` の走行で `plan init`・`plan sample`・`plan render` を使って作り、人が `approve-plan --by <名前>` で
承認します。承認の後の走行は止めません。

## C/C++ の `compile_commands.json` を作る

構成ビュー（[designs/configuration-views.md](designs/configuration-views.md)）と clangd は、構成ごとの
`compile_commands.json` を必要とします。解析対象は読み取り専用なので、**ビルドの置き場は作業フォルダ**にします。

CMake（ソースの外でビルドできる）:

```bash
cmake -S /workspaces/work/target -B /workspaces/work/build/<構成名> -G Ninja \
      -DCMAKE_EXPORT_COMPILE_COMMANDS=ON <構成のオプション>
# /workspaces/work/build/<構成名>/compile_commands.json ができる
```

Make など、ソースの中にビルドするもの（解析対象を書き換えないよう、作業フォルダに clone してからビルドする）。
まずドライラン（`make -n`）の出力を `compiledb` などで変換する方法を試し、足りないときだけ bear を使う
（bear は実際にコンパイルした翻訳単位しか記録しないので、フルビルドが要る。#35）:

```bash
git clone /workspaces/work/target /workspaces/work/checkout/<構成名>    # 解析対象からの読み取りだけ
cd /workspaces/work/checkout/<構成名>
git checkout <断面のコミット>                                          # 00-ingestion/scope.md と同じ
bear --output /workspaces/work/build/<構成名>/compile_commands.json -- make <構成のオプション>
```

clone したものの中のパスは解析対象のパスと違うので、構成ビューでは**リポジトリからの相対パス**で突き合わせます。

生成ヘッダ（CMake の生成ターゲット、Kconfig の `make prepare` などで作るもの）は、構成ビューを作る前に作っておきます。
無いと `#include` の解決に失敗し、その翻訳単位は確定できない（UNKNOWN）として扱われます。

構成ビューの正本を作る（構成ごと。[designs/configuration-views.md](designs/configuration-views.md)）:

```bash
python3 tools/atlas_view.py build --compile-commands /workspaces/work/build/<構成名> --source <断面の写し> \
        --config <構成名> --out /workspaces/work/views      # exit 1 なら確定できない翻訳単位がある（unknown.json）
# 大きい題材で一部だけを調べるなら --include <glob> を足す（すべての構成で同じ範囲に。plan units・plan surface で読むファイルを全部入れる）
python3 tools/atlas_view.py presence --out /workspaces/work/views --configs <構成名>... > presence.json
# TypeScript のビルド時定数（#145）は pp-trace を使わない: atlas_tsconst.py extract で表を作り、ts-build で同じ形の正本を作る
```

## clangd の静的索引を作る（構成ごとに 1 回。#36）

構成ごとの `compile_commands.json` から静的索引を 1 回だけ作り、作業者はそのファイルを読むだけにします
（作業者ごとに clangd の背景索引を作り直さない。常駐の `clangd-index-server` は使いません）。

```bash
python3 tools/atlas_clangd.py index --compile-commands /workspaces/work/build/<構成名> \
        --out /workspaces/work/index/<構成名>/index.dex                     # clangd が読む形
python3 tools/atlas_clangd.py index --compile-commands /workspaces/work/build/<構成名> \
        --out /workspaces/work/index/<構成名>/index.yaml --format yaml      # 記号の一覧を出す形
python3 tools/atlas_clangd.py symbols /workspaces/work/index/<構成名>/index.yaml --root <断面の写し> > symbols.jsonl
python3 tools/atlas_clangd.py query /workspaces/work/index/<構成名>/index.dex --root <断面の写し> <名前>...
```

- **clangd-indexer は `.clangd` の `CompileFlags` を読みません。** 構成のフラグは `compile_commands.json` の側で完結させます
  （`.clangd` で足したフラグは索引に入らない）。
- `index` は、解析に失敗した翻訳単位があると、件数と例を標準エラーに出して終了コード 1 で終わります（索引は書きますが、
  その翻訳単位の記号は欠けています）。索引を作れなかったときは終了コード 2 で、前の索引を残します（#215）。
- `query` は clangd を `--index-file`・`--background-index=false`・`--enable-config=false` で起動します。解析対象の `.clangd`
  （`Index.External.Server` で外の索引サーバーへつなぐ設定もありうる）は読みません。`--index-file` は clangd 18 では
  実験的な扱いの引数なので、LLVM の版を上げるときは `atlas-verify-tools`（索引を読んで定義を引く確認）を通します。
- 記号の ID は clangd の SymbolID（USR から作る）で、オーバーロードやファイルごとの `static` も別の記号になります。
- 公式の配布物が x86-64 だけなので、arm64 の機械では索引を作れません（索引のファイルは x86-64 で作って持ち込めます）。

## 安全のための決まり

解析対象のコードを扱うので、コンテナは次のように絞っています（#39）。

- **root になれない。** 作業ユーザー（`atlas`）は sudo を使えません。道具を足すときは、コンテナの中で入れずに
  `Dockerfile` に足してイメージを作り直します。`atlas-verify-tools` がこれを確かめます。
- **ビルドはネットワークの無いコンテナで。** `compile_commands.json` を作るビルド（`cmake` の構成、`make -n` など）は、
  解析対象のビルドスクリプトを走らせます。外へ通信したり認証情報を読んだりできないよう、
  ネットワークを切った別のコンテナで走らせます。

  ```bash
  docker compose -f .devcontainer/compose.yaml run --rm atlas-build bash
  ```

- **外へは許可した宛先にだけ出る。** 解析用コンテナ（`atlas`）は外へ直接出られないネットワークにだけつながり、
  外へは中継（`egress`。squid）を通ります。中継が通すのは `.devcontainer/egress/allowed-hosts.txt` にある宛先への
  HTTPS だけです。既定の宛先は、Claude（`api.anthropic.com`、購読プランのトークンの交換と更新に使う `claude.ai`・
  `platform.claude.com`。[Claude Code の network-config](https://code.claude.com/docs/en/network-config)）と、
  Dev Containers で開くときの VS Code のサーバーと拡張機能の取得先です
  （[VS Code の network](https://code.visualstudio.com/docs/setup/network)）。GitHub Copilot CLI を使うときは、
  一覧の Copilot の行の `#` を外します（[Copilot allowlist reference](https://docs.github.com/en/copilot/reference/copilot-allowlist-reference)）。
  IP アドレスの直指定は、逆引きの名前が一覧に合っていても断ります（逆引きの名前は IP の持ち主が自由に決められるため。#216）。
  宛先を足すのは、そこへ解析対象のコードが出てよいと確かめてからにします。一覧を直したら中継を再起動します。

  ```bash
  docker compose -f .devcontainer/compose.yaml restart egress
  # 絞れているかを確かめる（許可していない宛先と、中継を通らない通信が失敗することを見る）
  docker compose -f .devcontainer/compose.yaml exec atlas atlas-check-egress
  # 断った記録
  docker compose -f .devcontainer/compose.yaml exec egress tail /var/log/squid/access.log
  ```

  `atlas-verify-tools` も同じ確認をします。CI の `Analysis container` ジョブは、許可していない宛先
  （`example.com`）に出られないこと、中継を通らずに出られないこと、`api.anthropic.com` には届くことを確かめます。
  `pip install` や `npm install` も通らないので、道具は `Dockerfile` に足します。
- **Claude Code の必須でない通信を止める。** コンテナで Claude Code を動かすとき、使用量の指標・エラー報告・
  `/feedback`（会話とコードを送り、5 年保持される）を、環境変数で止めてあります。
- **会話の記録の置き場。** Claude Code は会話の記録を `~/.claude/projects/` に平文で既定 30 日残します。
  短くするときは設定の `cleanupPeriodDays` を使います（[Data usage](https://code.claude.com/docs/en/data-usage)）。
- **解析対象を作業ディレクトリにして `claude -p` を呼ばない。** 解析対象に `.claude/` や `.mcp.json` があると、
  その hook と MCP が確認なしに走りえます。`atlas-verify-tools` は、それらを見つけると警告します（#18・#49）。

## 困ったとき

| 症状 | 原因と対処 |
|------|-----------|
| Linux で作業フォルダに書けない | コンテナの利用者（UID 1000）と PC の利用者の UID が違う。VS Code・devcontainer CLI は `updateRemoteUserUID` で合わせる。Docker だけで使うときは作業フォルダを書き込み可にする |
| `ATLAS_TARGET` を設定したのに `/workspaces/work/target` が空 | 環境変数を設定する前に開いた VS Code から開いている。VS Code を閉じて開き直し、「Rebuild Container」 |
| 社内のプロキシで取得に失敗する | Docker Desktop のプロキシ設定を使う。社内の CA は、`Dockerfile` の最初の `RUN` の前に CA を入れる行を足した派生イメージで扱う |
| コンテナの中で `Could not resolve proxy: egress` や接続の失敗が出る | 中継（`egress`）が止まっている。`docker compose -f .devcontainer/compose.yaml up -d egress`。社内のプロキシの内側では、中継の先にもう 1 段プロキシが要る。`egress/squid.conf` に `cache_peer` と `never_direct allow all` を足した派生を使う |
| 要る宛先が断られる | `egress/allowed-hosts.txt` に足して `restart egress`。断った宛先は中継の `access.log` に出る。足すのは、そこへ解析対象のコードが出てよい宛先だけ |
| 社内の登録所（ミラー）から土台を取りたい | `--build-arg BASE_IMAGE=<ミラーの Ubuntu 24.04 系イメージ>` で差し替える |
| 道具の版を上げたい | `Dockerfile` の `ARG` を変え、`atlas-verify-tools` と CI の `Analysis container` ジョブを通す。graphify の版は `tools/atlas_graph.py` の `GRAPHIFY_TESTED_REF` が正本（`tests/test_devcontainer.py` が突き合わせる） |
