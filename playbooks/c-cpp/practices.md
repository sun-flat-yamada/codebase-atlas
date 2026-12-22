# ドメイン知見（`DP-c-cpp-N`）

C・C++ のライブラリとアプリケーション（CMake が主）に固有の知見。
汎用知見（言語・スタックを問わないもの）はフレームワーク正本の `pipeline.md`（GP-N）/ `playbook.md`（SB-N）に属する。
実測値は OSS 1 件 2 構成（mimalloc の Release と Debug＋`MI_SECURE`。2026-12-21）。

<!--
【ID 規約】`DP-c-cpp-N`。ドメイン名を含めて構成上一意にする（GP-9 の永続 ID 原則）。
【追記ルール】末尾の `<!-- ENTRIES END -->` の直前に挿入。連番・番号の再利用禁止。
節構成: `### 目的` / `### ルール` / `### チェック方法` / `### アンチパターン`（任意で `### 実例`）。
サマリ表に行を追加する。汎用化できる知見はフレームワークへ還元する（dev/backport-procedure.md）。
-->

## サマリ

| ID | タイトル | 一言 |
|----|---------|------|
| DP-c-cpp-1 | 分母は字句で数え、どの構成で通るかは構成ビューで決める | `gate-snippets.sh` は `#if` の両側を数える。通る・通らないを字句で決めると構成ごとに分母が変わる |
| DP-c-cpp-2 | 翻訳単位はコンパイルの数で、ファイルの数ではない | mimalloc の Release は src/ の .c を 1 つの翻訳単位にまとめ、同じファイルを 3 つのターゲットでコンパイルする |
| DP-c-cpp-3 | 公開 API は「公開ヘッダにある」と「公開の印がある」の 2 経路で数える | インライン関数・C++ の演算子は印を持たず、内部の関数にも印が付いている |
| DP-c-cpp-4 | ターゲットはビルドの定義と compile_commands.json の 2 経路で数える | `foreach` の中のターゲット・別のプロジェクトのテスト・構成で切るターゲットは字句と生成物で食い違う |

---

## DP-c-cpp-1: 分母は字句で数え、どの構成で通るかは構成ビューで決める

### 目的
C・C++ のコードはプリプロセッサの条件で構成ごとに変わる。分母（関数・ターゲット・外部のヘッダ）を構成ごとに数えると、構成を足すたびに分母が動き、
「ある構成で通らない」ものが分母から黙って消える。分母は字句（`#if` の両側）で全部数え、構成ごとの違いは構成ビュー（`atlas_view.py`）の
`presence` で事実に付ける（`G-PRESENCE`・`G-NEVER-BUILT`）。

### ルール
1. `ep`・`bnd`・`mod` は `#if` を評価しない。プラットフォームの層（`prim/<OS>/`）の関数・ヘッダも全部数える。
2. 構成ごとの通る行は `atlas_view.py build`（pp-trace）で決め、`presence` で重ねる。字句で `#ifdef _WIN32` を読んで決めない。
3. どの構成でも通らない範囲は、ナレッジに書くか ADR（`never-built:<パス>`）で処分する（`G-NEVER-BUILT`）。

### チェック方法
```bash
bash 03-audit/gate-snippets.sh list-bnd <src> | grep -E 'windows.h|mach/'   # プラットフォームの層の外部のヘッダ
python3 tools/atlas_view.py presence --out views --configs <構成名>...       # 構成で変わる範囲
```

### 実例
- mimalloc: 外部のヘッダ 97 件のうち、Windows（`windows.h`・`bcrypt.h` 等）・macOS（`mach/mach.h` 等）・WASI・Emscripten の層のものは Linux の構成では通らない。

### アンチパターン
- Linux でビルドした `compile_commands.json` だけから外部境界を数え、Windows の層を分母に入れない。

---

## DP-c-cpp-2: 翻訳単位はコンパイルの数で、ファイルの数ではない

### 目的
`compile_commands.json` の項目はコンパイルの回数で、同じファイルが複数のターゲット（共有・静的・オブジェクトのライブラリ）で出る。
単一の翻訳単位にまとめるビルド（unity build）は、1 つの `.c` がほかの `.c` を `#include` する。ファイルの数を翻訳単位と書くと、
構成ビューの「ビルドに入らないファイル」と食い違う。

### ルール
1. `tu` は `compile_commands.json` の項目の数（= `atlas_view.py build` の翻訳単位の数）、`list-tu` は重複を除いたファイル。両方を実行記録に書く。
2. どのファイルがビルドに入るかは、`atlas_view.py build` が読んだファイル（`#include` した `.c` を含む）で決める。`list-tu` の外のファイルを
   「ビルドに入らない」と書かない。
3. 構成ごとに数える（mimalloc は Release と Debug で翻訳単位の作り方が違う）。

### チェック方法
```bash
COMPILE_COMMANDS=build/<構成名> bash 03-audit/gate-snippets.sh tu <src>        # 項目の数
COMPILE_COMMANDS=build/<構成名> bash 03-audit/gate-snippets.sh list-tu <src>   # ファイル
```

### 実例
- mimalloc の Release: 項目 18・ファイル 14。ライブラリの翻訳単位は `src/static.c` だけで、`src/` の `.c` を 33 行の `#include` で取り込む（プラットフォームの条件の中のものを含む）。
- mimalloc の Debug＋`MI_SECURE`: 項目 80・ファイル 46（ライブラリの 32 ファイルを共有と静的の 2 回ずつ）。

### アンチパターン
- Release の `list-tu`（14）を「ビルドに入るファイル」と書き、`src/alloc/alloc.c` などを死蔵と判断する。

---

## DP-c-cpp-3: 公開 API は「公開ヘッダにある」と「公開の印がある」の 2 経路で数える

### 目的
ライブラリの入口は公開ヘッダの関数だが、公開ヘッダには印の無いインライン関数・C++ の演算子があり、内部のファイルにも公開の印（`EXPORT_MACRO`）の付いた
関数がある。片方だけで数えると、呼べるのに仕様に無い関数か、呼べないのに仕様にある関数が出る。

### ルール
1. **経路A**: 公開ヘッダ（`PUBLIC_HEADERS`、未設定なら CMake の `install(FILES …)`・`install(DIRECTORY …)` のヘッダ）のファイルの外側の段の関数の宣言・定義の名前。
2. **経路B**: 断面全体で、公開の印（`EXPORT_MACRO`）を含む宣言の名前。
3. **経路A のみ**はインライン関数（ヘッダだけで完結する API）・C++ の演算子・印の付け忘れ。**経路B のみ**は内部のヘッダや `.c` にある公開の関数
   （テスト用・プラットフォームの入口・`malloc` の置き換え）。どちらも 1 件ずつ説明し、仕様に入れるかを ADR で決める。
4. マクロ避けの括弧（`void* (mi_rezalloc)(…)`）は括弧の中の名前で数える。

### チェック方法
```bash
EXPORT_MACRO=<印> bash 03-audit/gate-snippets.sh ep-diff <src>
```

### 実例
- mimalloc（`EXPORT_MACRO=mi_decl_export`）: 経路A 259・経路B 253。A のみ 15（`static inline` の 11・`mimalloc-new-delete.h` の演算子 4）、
  B のみ 9（`mi_os_*` の 6・`malloc`・`mi_heap_new_qsbr`・`_mi_redirect_entry`）。clang の AST（C で読む）では公開ヘッダの関数は 255 で、
  経路A から C++ だけのヘッダの演算子 4 を除いた数と一致した。

### アンチパターン
- 公開の印の数（`grep -c EXPORT_MACRO`）を公開 API の数として書く（マクロの定義の行・複数行の宣言を数え違える）。

---

## DP-c-cpp-4: ターゲットはビルドの定義と compile_commands.json の 2 経路で数える

### 目的
CMake のターゲットは `add_library`・`add_executable` で定義するが、`foreach` の中で変数から名前を作るもの、オプションで切るもの、
`add_subdirectory` されない別のプロジェクト（テストのディレクトリ）がある。字句だけでも生成物だけでも数え違える。

### ルール
1. **経路A**: CMake の定義ファイルの `add_library`・`add_executable`（`IMPORTED`・`ALIAS`・`INTERFACE` を除く）。変数の名前は展開しない。
2. **経路B**: 構成の `compile_commands.json` の `CMakeFiles/<ターゲット>.dir/`（翻訳単位を持つターゲット）。
3. **経路A のみ**は、変数の名前（`foreach` の元）・その構成で切ったターゲット・別のプロジェクト。**経路B のみ**は、`foreach` で展開したターゲット。
   変数の名前は展開した名前に置き換えて数え、展開の元の行を引用する。

### チェック方法
```bash
COMPILE_COMMANDS=build/<構成名> bash 03-audit/gate-snippets.sh mod-diff <src>
```

### 実例
- mimalloc: 経路A 16・経路B 18（両構成とも）。A のみ 10（`mimalloc-test-${TEST_NAME}`・構成で切る `mimalloc-test-fuzz`・`mimalloc-test-mte`・
  `add_subdirectory` されない `test/CMakeLists.txt` の 7）、B のみ 12（`foreach` で展開した `mimalloc-test-api` ほか）。

### アンチパターン
- `add_executable` の行の数をターゲットの数として書く。

<!-- ENTRIES END -->
