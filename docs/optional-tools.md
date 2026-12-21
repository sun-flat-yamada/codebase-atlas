# 任意の道具: OKF の束・codebase-memory-mcp・Serena・OpenWiki（#142・D27）

研究記録（[2026-12-knowledge-from-code.md](research/2026-12-knowledge-from-code.md)）の推奨 1・4・5 を採用したときの
使い方をまとめる。**どれも codebase-atlas の動作に必須ではない。** codebase-atlas は同梱も依存もしない（標準ライブラリだけ・
常駐のサービスを必須にしない。#12 D25）。正本は解析対象のリポジトリの `codebase-atlas/` の台帳と項目のままで、
ここに書く道具は「索引を引く」「束を別の形で配る」「比べる」ために使う。

| 推奨 | 採用の形 | 入口 |
|------|---------|------|
| 1. OKF 準拠の Markdown の束 | AI 用の項目から OKF v0.3 の束（`okf/`）を決定的に書き出す。正本は変えない | `atlas_run.py okf` |
| 4. 探索の土台に codebase-memory-mcp、精密な参照に Serena | 作業者（AI）が使う任意の MCP サーバとして案内する。ゲートや束の生成は使わない | この文書の 2・3 |
| 5. OpenWiki を土台か手本に | 比べる相手として A/B（#30）の方式に入れる | `tools/atlas_ab_openwiki.py` |

## 1. OKF v0.3 の束を書き出す

```bash
python3 codebase-atlas/tool/tools/atlas_run.py okf     # codebase-atlas/okf/ を作り直す
```

- 仕様: [Open Knowledge Format v0.3](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md)。
  束の根の `index.md` に `okf_version: "0.3"` を書き、区画ごとのディレクトリに項目 1 つを概念 1 つとして置く。
- 対応付けは `tools/atlas_okf.py` の冒頭が正本。要点:
  - `type`（必須）= 項目の種類、`title`・`description` = 見出しと要約、`sources` = 根拠の範囲（断面のコミットつき）。
  - `generated` = `codebase-atlas/<生成器>` と、項目を最後にコミットした時刻。
  - `verified` = 項目が「確認済み」「修正して確認」のときだけ、属する単位の最新の記録（人は `human:<名前>`、
    生成器・CI は `process:<名前>`）。未確認・要再確認は `status: draft`。否認の項目は束に入れない（数は根の
    `x-codebase-atlas-withheld`）。OKF の「人が確認した」段階は、codebase-atlas の確認状態と食い違わない。
  - codebase-atlas に固有の欄は `x-codebase-atlas-*`（ID・確認状態・presence・単位・元の事実）。
- 束は写し。手で直さない（次の `okf` で消える）。人の確認は従来どおり `review record` で台帳に書く。
- OKF を読む道具（OpenWiki など）に渡すときは `okf/` をそのまま渡す。`[[ID]]` は OKF ではリンクではない（本文の文字のまま）。

## 2. codebase-memory-mcp（広く浅い索引）

[codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp)（MIT）は Tree-sitter でコードを知識グラフにして MCP で引ける。
索引と問い合わせはローカルで動く（入れるときと更新のときだけネットワークを使う）。

```bash
curl -fsSL https://raw.githubusercontent.com/DeusData/codebase-memory-mcp/main/install.sh | bash
codebase-memory-mcp cli index_repository --repo-path <解析対象>
# Claude Code: claude plugin marketplace add DeusData/codebase-memory-mcp
#              claude plugin install codebase-memory@codebase-memory
```

- 索引は `~/.cache/codebase-memory-mcp/`（`CBM_CACHE_DIR` で変えられる）。解析対象のリポジトリには書かない。
- 除外は `.gitignore` と `.cbmignore`。`codebase-atlas/` を `.cbmignore` に入れ、成果を索引に混ぜない。
- **使いどころ**: 全体の地図・呼び出し経路・影響範囲の当たりを付けるとき（計画の観点サンプリング、`units worklist` の前の下調べ）。
- **使わないところ**: 事実の根拠（`path:line`）と分母。Tree-sitter はプリプロセッサを通さないので、マクロの多い C・C++ では
  関係がずれることがある。根拠は構成ビュー（`atlas_view.py`）と clangd・コンパイラの結果を正にする。
- 論文（arXiv 2603.27277）では回答品質がファイルを読む探索型を下回ったので、索引だけに頼らず探索と併用する。

## 3. Serena（狭く正確な参照）

[Serena](https://github.com/oraios/serena)（本体 GPL-3.0-or-later、SolidLSP は MIT）は言語サーバ経由でシンボル単位の検索を MCP で出す。
モデルは持たない（使うのは呼び出す側のモデル）。C・C++ は clangd を自動で取ってくる（初回にネットワークが要る）。

```bash
uv tool install -p 3.13 serena-agent && serena init
claude mcp add serena -- serena start-mcp-server --context claude-code --project "$(pwd)"
```

- C・C++ は `compile_commands.json` が要る。**構成ごとに 1 つ**を選び、`.serena/project.yml` の
  `ls_specific_settings.cpp.compile_commands_dir` でその構成の置き場（`/workspaces/work/build/<構成名>`）を指す
  （構成ビューと同じ構成で引かないと、通らない枝の参照を拾う）。
- GPL の本体は codebase-atlas に組み込まない。作業者の環境に入れる道具としてだけ使う。
- **使いどころ**: 宣言・定義・参照の正確な位置（項目を書くときの裏取り、`review map` の前の影響範囲の確認）。
  clangd の静的索引（#36）を既に作っているなら、そちらで足りる。

## 4. OpenWiki を A/B で比べる

[OpenWiki](https://github.com/langchain-ai/openwiki)（MIT。Node.js 22.22 以降、`npm install -g openwiki`）は、リポジトリから
OKF v0.3 の wiki を作り git の差分で更新する。codebase-atlas は土台にせず、**同じ問題ファイルで答えさせて比べる**。

```bash
cd /work/subject && openwiki --init          # 題材の断面に合わせて wiki を作る（以後は openwiki --update）
python3 codebase-atlas/tool/tools/atlas_ab.py run --problems problems.json --arms arms.json --out results.jsonl
python3 codebase-atlas/tool/tools/atlas_ab.py report --results results.jsonl
```

方式ファイル（`arms.json`）の例:

```json
{"arms": {
  "atlas":    {"cmd": ["python3", "arm_atlas.py"]},
  "openwiki": {"cmd": ["python3", "codebase-atlas/tool/tools/atlas_ab_openwiki.py"],
               "env": {"OPENWIKI_REPO": "/work/subject", "OPENWIKI_TELEMETRY_DISABLED": "1"}}}}
```

- `atlas_ab_openwiki.py` は `openwiki -p "<問題>"` を 1 回走らせ、答えの文から題材に実在するファイルと記号を取り出す。
  OpenWiki は利用量を返さないので、費用の欄は空になる（所要時間は測る）。presence は答えない。
- モデルの提供元は OpenWiki の設定（`~/.openwiki/.env`。`OPENWIKI_PROVIDER`・`OPENWIKI_MODEL_ID`）で、codebase-atlas と同じ
  モデルにそろえて比べる。CI では匿名のテレメトリを `OPENWIKI_TELEMETRY_DISABLED=1` で止める。
- 比べた結果で既定や方式を変えるときは、#30 の手順どおり固定の題材で測ってから決める（D25 と同じ）。
