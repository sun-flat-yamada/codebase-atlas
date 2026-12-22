# Playbook: `c-cpp`

C・C++ のライブラリとアプリケーション（CMake が主。Make・Meson・Kconfig でも `compile_commands.json` があれば一部を数えられる）を対象とする Playbook。
調査ワークフロー（`atlas_run.py`）の構成ビュー（`tools/atlas_view.py`。`docs/designs/configuration-views.md`）と組み合わせて使う。
実測検証: mimalloc（microsoft/mimalloc。C11・CMake。Release と Debug＋`MI_SECURE` の 2 構成）（2026-12-21）。

## 対象スタック

- **言語/実行基盤**: C（C99 以降）・C++（C++11 以降）。プリプロセッサの条件（`#if`・`#ifdef`）で構成ごとにコードが変わる
- **ビルド**: CMake（`CMakeLists.txt`・`*.cmake`）。構成ごとの `compile_commands.json`（`-DCMAKE_EXPORT_COMPILE_COMMANDS=ON` か `bear`）
- **エントリポイント**: ライブラリは公開ヘッダの関数（公開 API）、アプリケーションは `main` とコマンドの入口
- **外部境界**: 断面の外から取り込むヘッダ（OS・libc・サードパーティのライブラリ）

## 適用判定（この Playbook を選ぶべきか）

```bash
find <source> -name .git -prune -o -type f \( -name '*.c' -o -name '*.cpp' -o -name '*.cc' \) -print | head   # 1 件以上
bash playbooks/c-cpp/gate-snippets.sh stack <source>   # ビルドの仕組み・C と C++ のファイル数・公開ヘッダ・compile_commands.json
```

- ✅ **該当**: C・C++ のソースがあり、`stack` の `CMakeLists.txt` が 1 以上か、構成ごとの `compile_commands.json` を作れる
- ❌ **非該当**:
  - ビルドの定義が無く `compile_commands.json` も作れない（ソースの断片だけ）→ `ep`・`bnd` は数えられるが、`mod`・`tu`・構成ビューは使えない。
    `--playbook` を省略し、`enumeration.md` を自分で埋める
  - Objective-C・CUDA が主のリポジトリ → 未検証（拡張子 `.m`・`.mm` は読むが、`.cu` は読まない）
  - 組み込みの Kconfig のプロジェクト（Linux カーネル等）→ 分母は数えられるが、構成の取り出し（`make prepare`）は `docs/analysis-devcontainer.md` の手順で先に作る

## 構成（init.sh が配置する先）

| ファイル | 役割 | プロジェクトへのコピー先 |
|---------|------|----------------------|
| `enumeration.md` | **最重要。** 独立ソース表 ＋ 2 経路突合 ＋ 走査の落とし穴（実測） | `01-code-graph/enumeration.md` |
| `practices.md` | ドメイン知見（`DP-c-cpp-N`） | `docs/knowledge/practices.md` |
| `spec-appendix.md` | 29148 章立てへの追補（構成と条件・公開 API の契約・所有権と寿命・並行性・プラットフォーム層） | `../specs/_appendix-c-cpp.md` |
| `gate-snippets.sh` | 列挙コマンド（`ep`/`bnd`/`mod`/`tu`、`ep-diff`/`bnd-diff`/`mod-diff` の 2 経路突合、`list-*`、`stack`/`scope`、`idents-*`） | `03-audit/gate-snippets.sh` |

`gate-snippets.sh` は bash ＋ awk / grep / sed / find のみで動く（clang もビルドも要求しない）。
**プリプロセッサは通さない**ので、宣言は `#if` の両側を数える。構成ごとの違い（どの行が通るか）は構成ビューで見る（`DP-c-cpp-1`）。
パスに空白を含むファイルは読み違える。

## 利用者が明示的に判断すべき項目（このスタック固有）

- **どの構成を対象にするか（Phase 0・初期化 1 段目）。** 構成の確定は `docs/designs/configuration-views.md` の「セットアップ時の調査と確定」。
  構成を減らすのは HOLD-1（`GP-106`）。`tu`・`mod-cc` は構成ごとの `compile_commands.json`（`COMPILE_COMMANDS`）で数える。
- **公開ヘッダと公開の印（Phase 0）。** `PUBLIC_HEADERS`（未設定なら CMake の `install(FILES …)`・`install(DIRECTORY …)` のヘッダ、それも無ければ `include/`）と
  `EXPORT_MACRO`（`MYLIB_API` など）を `gate-config.env`（調査ワークフローでは `PLAYBOOK_PUBLIC_HEADERS`・`PLAYBOOK_EXPORT_MACRO`）に書く。
- **設定項目の列挙型（調査ワークフローの計画のとき）。** 実行時オプションを列挙型で持つなら、そのタグを `PLAYBOOK_OPTION_ENUM` に書く。
  `plan surface` が、公開 API と設定項目の名前を分母に固定し、述べていない名前を完了のゲートで止める（`enumeration.md` 落とし穴 15・16）。
- **C++ のクラスと、設定の構造体（調査ワークフローの計画のとき）。** クラスで API を出すなら `PLAYBOOK_API_CLASSES`（空白区切り。全部なら `*`）、
  設定を構造体で持つなら `PLAYBOOK_OPTION_STRUCTS` に名前を書く。書かないと公開メンバは分母に入らない（標準エラーに個数が出る）。
  候補は `gate-snippets.sh list-members` で見る（`enumeration.md` 落とし穴 17・18）。
- **テスト・サンプル・同梱ライブラリを分母に含めるか。** 含めないなら `SCAN_EXCLUDE`（例: `'^\./(test|tests|examples|third_party)/'`）で外して ADR で処分する。
- **単一の翻訳単位にまとめるビルド（unity build）か。** 翻訳単位の数はファイルの数ではない（`enumeration.md` 落とし穴 1）。

## 他の Playbook との併用

- C・C++ のサーバーに別の言語のクライアントがある場合は、こちらを主、クライアント側の Playbook を従にする。
- SQL を埋め込む C のアプリケーション（Pro*C 等）は `oracle-plsql` を従にして、DB の表は `oracle-plsql` の BND に寄せる（`idents-table` は空のことが多い）。
