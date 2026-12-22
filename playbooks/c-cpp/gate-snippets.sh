#!/bin/bash
# =============================================================================
# gate-snippets.sh — 列挙コマンド（c-cpp / GP-105）
# =============================================================================
#
# gates.sh・調査ワークフロー（atlas_run.py）が「独立ソースの実数」を得るために呼ぶ。数え方はスタック依存なので
# コマンド本体をここに分離する（gates.sh 本体はスタック非依存に保つ）。
#
# 使い方: bash gate-snippets.sh <subcommand> <source-path>
#   ep | bnd | mod | tu   → 数値 1 行を出力（数えられない場合は "unknown"）
#   list-ep               → 公開ヘッダの関数の宣言・定義（path:行<TAB>名前<TAB>decl|def）
#   list-surface          → 名前の分母（種類<TAB>名前<TAB>path:行<TAB>decl|def。調査ワークフローの plan surface が読む。#151）
#                           api = 公開ヘッダの関数と関数形式のマクロ（def は断面のソースの定義）。API_CLASSES のクラスは、
#                           公開メンバ関数を クラス::名前 で足す。option = OPTION_ENUM の列挙子と、OPTION_STRUCTS のメンバ
#   list-members          → 公開ヘッダのクラス・構造体の公開メンバ（path:行<TAB>クラス::名前<TAB>func|field。設定によらず全部）
#   ep-export             → 公開の印（EXPORT_MACRO）の付いた関数の宣言の名前の数（経路B。EXPORT_MACRO が無ければ unknown）
#   ep-diff               → 公開 API の 2 経路（公開ヘッダにある関数 / 公開の印の付いた関数）の名前の差分
#   list-bnd              → 外部のヘッダ（`#include <...>`）の取り込み（path:行<TAB>ヘッダ）
#   bnd-diff              → 外部のヘッダの 2 経路（`<>` で取り込む名前 / 断面の中に同じ名前のファイルが無い取り込み）の差分
#   list-mod              → ビルドの定義に書かれたターゲット（path:行<TAB>名前<TAB>種類）
#   mod-cc                → compile_commands.json に翻訳単位を持つターゲットの数（経路B。CMake の生成物の置き場から読む）
#   mod-diff              → ターゲットの 2 経路（ビルドの定義 / compile_commands.json）の名前の差分
#   list-tu               → compile_commands.json の翻訳単位のファイル（重複を除く。断面からの相対）
#   public-headers        → 公開ヘッダと判定したファイル（PUBLIC_HEADERS か、CMake の install(FILES …)・install(DIRECTORY …)）
#   stack                 → ビルドの仕組み・言語・ファイル数（Phase 0 の確認用）
#   scope                 → ディレクトリごとの C・C++ のファイル数（同梱ライブラリ・生成物を見つけて SCAN_EXCLUDE を決める）
#   idents-function | idents-target | idents-table → 識別子の抽出（G-IDENT 用。出典の綴りで出す）
#
# 環境変数（未設定なら生成先の 00-ingestion/gate-config.env の同名の行を読む。Phase 4 の再実行で付け忘れないように。
# 調査ワークフローでは atlas.config.env の PLAYBOOK_<名前> で渡す）:
#   SCAN_EXCLUDE      : 走査から外すパスの POSIX ERE（`./` 始まりの相対パスに当てる。例: '^\./(third_party|vendor)/'）
#   PUBLIC_HEADERS    : 公開ヘッダのパスの POSIX ERE（未設定なら CMake の install(FILES …)・install(DIRECTORY …) が配るヘッダ。
#                       それも無ければ '^\./include/'）
#   EXPORT_MACRO      : 公開の印のマクロ名（例: MYLIB_API・mi_decl_export）。未設定なら ep-export は unknown
#   OPTION_ENUM       : 設定項目を並べた列挙型のタグ（空白区切り。例: mi_option_e）。未設定なら list-surface は option を出さない
#   API_CLASSES       : 公開メンバ関数を api に数えるクラス（空白区切り。入れ子は Outer::Inner。全部なら *）。未設定なら数えず、
#                       数えていないことを標準エラーで知らせる（落とし穴 17）
#   OPTION_STRUCTS    : 公開のデータメンバを設定項目（option）に数える構造体（空白区切り。例: DBOptions WriteOptions。落とし穴 18）
#   COMPILE_COMMANDS  : 構成の compile_commands.json（ファイルかディレクトリ。断面からの相対か絶対パス）。
#                       未設定なら断面直下と build/ の compile_commands.json を探す
#
# 実測検証（2026-12-21）: mimalloc（microsoft/mimalloc。C11・CMake）の 2 つの構成
#   ── Release（単一の翻訳単位 src/static.c がほかの .c を #include する）と Debug＋MI_SECURE（ファイルごとの翻訳単位）。
#   値は enumeration.md の実行記録を参照。
#
# 【前提】走査はすべて LC_ALL=C のバイト列で行う。ビルドの置き場（build・out・cmake-build-*・_deps）と .git は見ない。
#   宣言の読み取りは字句を軽く読むだけで、プリプロセッサは通さない（`#if` の両側を数える。構成ごとの違いは構成ビューで見る）。
#
# 【重要】このスクリプト自体の正しさを検証すること（GP-6（ゲートのコマンド自体を検証する））。
#   件数が期待と桁違いなら、データを疑う前にコマンドを疑う。
# =============================================================================
set -uo pipefail
export LC_ALL=C

SUB="${1:-}"
SELF="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)/$(basename -- "$0")"
SRC="${2:-}"
[ -n "$SRC" ] && [ -d "$SRC" ] || { echo "unknown"; exit 0; }
# 【シンボリックリンクを物理パスに解決する】find は引数のリンクを辿らない（他の Playbook と同じ対処）。
SRC="$(CDPATH= cd -- "$SRC" 2>/dev/null && pwd -P)" || { echo "unknown"; exit 0; }
[ -n "$SRC" ] || { echo "unknown"; exit 0; }

# gate-config.env から値だけを取り出す（source しない。引用符つき・export つき・行末コメントつき・CRLF のどれでも。最後の行が勝つ）
cfg_get() { # $1 = キー
  local gc
  gc="$(dirname -- "$SELF")/../00-ingestion/gate-config.env"
  [ -f "$gc" ] || return 0
  tr -d '\r' < "$gc" | awk -v q="'" -v key="$1" '
    $0 ~ "^[ \t]*(export[ \t]+)?" key "=" {
      v = $0; sub("^[ \t]*(export[ \t]+)?" key "=", "", v); c = substr(v, 1, 1)
      if (c == q || c == "\"") { v = substr(v, 2); i = index(v, c); if (i > 0) v = substr(v, 1, i - 1) }
      else sub(/[ \t#].*$/, "", v)
      last = v }
    END { printf "%s", last }'
}
for _k in SCAN_EXCLUDE PUBLIC_HEADERS EXPORT_MACRO OPTION_ENUM API_CLASSES OPTION_STRUCTS COMPILE_COMMANDS; do
  eval "[ -n \"\${$_k+x}\" ] || $_k=\"\$(cfg_get $_k)\""
done
export SCAN_EXCLUDE="${SCAN_EXCLUDE:-}" PUBLIC_HEADERS="${PUBLIC_HEADERS:-}" EXPORT_MACRO="${EXPORT_MACRO:-}"
export OPTION_ENUM="${OPTION_ENUM:-}" API_CLASSES="${API_CLASSES:-}" OPTION_STRUCTS="${OPTION_STRUCTS:-}"
export COMPILE_COMMANDS="${COMPILE_COMMANDS:-}"

TMPD="$(mktemp -d)" || { echo "unknown"; exit 0; }
trap 'rm -rf "$TMPD"' EXIT
# 出力のパスは解析対象からの相対（`./` 始まり）にする。引用（path:line）にそのまま使えるように。
cd "$SRC" || { echo "unknown"; exit 0; }

# 走査対象のファイル一覧（1 行 1 パス）。ビルドの置き場と SCAN_EXCLUDE を外す。
list_files() { # $1 = headers | sources | all
  local pat
  case "$1" in
    headers) pat='\.(h|hh|hpp|hxx|h\+\+|inl|ipp|tcc)$' ;;
    sources) pat='\.(c|cc|cpp|cxx|c\+\+|m|mm)$' ;;
    *) pat='\.(h|hh|hpp|hxx|h\+\+|inl|ipp|tcc|c|cc|cpp|cxx|c\+\+|m|mm)$' ;;
  esac
  find . \( -name .git -o -name build -o -name 'build-*' -o -name out -o -name 'cmake-build-*' -o -name _deps \
            -o -name node_modules \) -prune -o -type f -print 2>/dev/null \
    | grep -E "$pat" \
    | sort \
    | { if [ -n "$SCAN_EXCLUDE" ]; then grep -vE -- "$SCAN_EXCLUDE" || true; else cat; fi; }
}

# ファイル単位の関数の宣言・定義（ファイルの外側の段だけ）: stdin = ファイル一覧 → path:行<TAB>名前<TAB>decl|def<TAB>文
# 字句を軽く読む: 注釈・文字列・プリプロセッサの行（継続行を含む）を除き、`;` か `{` までを 1 つの文にする。
# 名前は、文の中で最初に `(` が続く語（前に型などの語があるもの）。`(名前)(…)`（マクロ避けの括弧。落とし穴 6）と C++ の operator
# （落とし穴 8）も読む。#if は評価しない（両側を読む。落とし穴 12。括弧の深さは片側だけで数える）。
# extern "C" { と namespace { の中はファイルの外側の段として読む。
decls() {
  local f
  while IFS= read -r f; do
    awk -v path="$f" '
function flush(endch,   s, i, c, c2, d, name, full, word, seen, rest) {
  s = stmt; gsub(/[ \t]+/, " ", s)
  # template <…> の前置きを外して、続く関数の宣言を読む（関数テンプレートも公開 API。#180）。( ) の中の < > は比較なので数えない
  while (s ~ /^ *template *</) {
    d = 0; c2 = 0
    for (i = index(s, "<"); i <= length(s); i++) {
      c = substr(s, i, 1)
      if (substr(s, i, 2) == "<<") { i++; continue }
      if (c == "(") c2++; else if (c == ")") c2--
      else if (c2 == 0 && c == "<") d++
      else if (c2 == 0 && c == ">" && substr(s, i - 1, 1) != "-") { d--; if (d == 0) break }
    }
    s = substr(s, i + 1)
  }
  # 型の引数 <…> を外す（std::function<T(int)> f(…) の T( を名前と読まない。int spec<int>(int) は spec）。推論補助 Box(T) -> Box<T> は関数ではない
  if (s ~ /^ *(explicit +)?[A-Za-z_0-9:]+ *\([^)]*\) *->/) { stmt = ""; return }
  if (s !~ /operator/) { gsub(/->/, " ", s); while (s ~ /[A-Za-z0-9_] *<[^<>]*>/) { match(s, /<[^<>]*>/); s = substr(s, 1, RSTART - 1) " " substr(s, RSTART + RLENGTH) } }
  if (s ~ /^ *$/) { stmt = ""; return }
  if (s ~ /^ *(typedef|using|static_assert|_Static_assert|friend|concept)[^A-Za-z0-9_]/) { stmt = ""; return }
  d = 0; name = ""; word = ""; seen = 0
  for (i = 1; i <= length(s); i++) {
    c = substr(s, i, 1)
    if (c ~ /[A-Za-z0-9_~:]/) { word = word c; continue }
    if (d == 0 && word == "operator") {
      rest = substr(s, i); match(rest, /^ *(\(\)|[^(]+)/)
      name = "operator" substr(rest, 1, RLENGTH); gsub(/ /, "", name); break
    }
    if (c == "(") {
      if (d == 0 && word == "" && seen && match(substr(s, i), /^\( *[A-Za-z_][A-Za-z0-9_]* *\) *\(/)) {
        name = substr(s, i + 1, RLENGTH); sub(/^ */, "", name); sub(/[ )].*$/, "", name); break
      }
      if (d == 0 && word != "" && seen && word !~ /^(__attribute__|__declspec|alignas|_Alignas|__pragma|_Pragma|decltype|noexcept|requires|explicit|throw|sizeof|__asm__|asm)$/ && word !~ /^[0-9]/) { name = word; break }
      if (d == 0 && word != "") seen = 1
      d++; word = ""; continue
    }
    if (c == ")") { d--; word = ""; continue }
    if (c == "=" && d == 0) break
    if (word != "" && d == 0) seen = 1
    word = ""
  }
  if (name != "" && name !~ /^(if|for|while|switch|return|sizeof|defined)$/) {
    full = name; sub(/^.*::/, "", name)
    print path ":" sline "\t" name "\t" (endch == "{" ? "def" : "decl") "\t" s "\t" full
  }
  stmt = ""
}
function abs(x) { return x < 0 ? -x : x }
# #if の片側の終わり。深さがいちばん動いた側を覚える（何も開閉しない #else を採ると、閉じた } を無かったことにする）
function far() {
  if (abs(depth + tdepth - idepth[nif] - itdepth[nif]) < abs(fdepth[nif] + ftdepth[nif] - idepth[nif] - itdepth[nif])) return
  fdepth[nif] = depth; ftdepth[nif] = tdepth; fstmt[nif] = stmt; fline[nif] = sline
}
BEGIN { depth = 0; stmt = ""; incom = 0; tdepth = 0; cont = 0; raw = ""; nif = 0 }
{
  sub(/\r$/, "")
  line = $0; out = ""; i = 1
  while (i <= length(line)) {
    if (raw != "") { k = index(substr(line, i), raw); if (!k) break; i += k - 1 + length(raw); raw = ""; continue }
    c = substr(line, i, 1); c2 = substr(line, i, 2)
    if (incom) { if (c2 == "*/") { incom = 0; i += 2 } else i++; continue }
    if (c2 == "/*") { incom = 1; i += 2; continue }
    if (c2 == "//") break
    pre = (c == "\"" || c == "\047") ? substr(line, 1, i - 1) : ""
    if (c == "\"" && pre ~ /(^|[^A-Za-z0-9_])(u8|u|U|L)?R$/ && match(substr(line, i), /^"[^ ()\\"]*\(/)) {  # R"区切り( … )区切り" は何行でも続く
      raw = ")" substr(line, i + 1, RLENGTH - 2) "\""; out = out "\"\""; i += RLENGTH; continue
    }
    if (c == "\"" || (c == "\047" && pre !~ /(^|[^A-Za-z0-9_])[0-9][0-9A-Za-z_.\047]*$/)) {  # 1\0471000・0xFF\047FF の区切りは文字ではない
      q = c; i++
      while (i <= length(line) && substr(line, i, 1) != q) { if (substr(line, i, 1) == "\\") i++; i++ }
      out = out q q; i++; continue
    }
    out = out c; i++
  }
  if (cont) { cont = (out ~ /\\$/); next }
  if (out ~ /^[ \t]*#/) {
    # #if の両側を読むが、括弧の深さは片側だけで数える（両側に関数の頭があると { を 2 回数え、残りの宣言が全部消える。#204）
    if (out ~ /^[ \t]*#[ \t]*if/) { nif++; idepth[nif] = depth; itdepth[nif] = tdepth; istmt[nif] = stmt; iline[nif] = sline; fdepth[nif] = depth; ftdepth[nif] = tdepth }
    else if (out ~ /^[ \t]*#[ \t]*(else|elif)/ && nif > 0) {
      far(); if (depth != idepth[nif] || tdepth != itdepth[nif]) { depth = idepth[nif]; tdepth = itdepth[nif]; stmt = istmt[nif]; sline = iline[nif] }
    } else if (out ~ /^[ \t]*#[ \t]*endif/ && nif > 0) {
      far(); if (depth != fdepth[nif] || tdepth != ftdepth[nif]) { depth = fdepth[nif]; tdepth = ftdepth[nif]; stmt = fstmt[nif]; sline = fline[nif] }
      nif--
    }
    cont = (out ~ /\\$/); next
  }
  for (j = 1; j <= length(out); j++) {
    c = substr(out, j, 1)
    if (depth == 0) {
      if (stmt !~ /[^ \t]/ && c ~ /[^ \t]/) sline = FNR
      if (c == ";") { flush(";"); continue }
      if (c == "{") {
        t = stmt; gsub(/[ \t]+/, " ", t)
        if (t ~ /extern *"" *$/ || t ~ /^ *(inline +)?namespace( [A-Za-z_0-9:]*)? *$/) { stmt = ""; tdepth++; continue }
        u = t; if (u ~ /^ *template *</) sub(/^.*> *(struct|class|union|enum) /, "struct ", u)
        if (t ~ /\)[^;]*$/ && u !~ /^ *(struct|class|union|enum)[ {]/ && t !~ /= *$/) flush("{"); else stmt = ""
        depth++; continue
      }
      if (c == "}") { if (tdepth > 0) tdepth--; stmt = ""; continue }  # 対になる { が #if の別の側にあれば、深さは 0 のまま
      stmt = stmt c
    } else {
      if (c == "{") depth++
      else if (c == "}") { depth--; if (depth == 0) stmt = "" }
    }
  }
  if (depth == 0 && stmt ~ /[^ \t]/) stmt = stmt " "
}' "$f"
  done
}

# クラス・構造体の公開メンバ（落とし穴 17・18）: stdin = ファイル一覧 → path:行<TAB>クラス::名前<TAB>func|field
# decls と同じく字句を軽く読む（#if は両側を読む）。コンストラクタ・デストラクタ・演算子・= delete と、using・typedef・friend・
# static のデータメンバは出さない。入れ子のクラスは Outer::Inner::名前。
members() {
  local f
  while IFS= read -r f; do
    awk -v path="$f" '
function strip_angles(s) { gsub(/->|<<|<=|>=/, " ", s); while (match(s, /<[^<>]*>/)) s = substr(s, 1, RSTART - 1) " " substr(s, RSTART + RLENGTH); return s }
# s の k 文字目の ( に対応する ) の位置（無ければ 0）
function close_paren(s, k,   d, c0) { d = 0; for (; k <= length(s); k++) { c0 = substr(s, k, 1); if (c0 == "(") d++; else if (c0 == ")" && --d == 0) return k }; return 0 }
function strip_attrs(s,   e) {
  while (match(s, /(alignas|__attribute__|__declspec) *\(/)) {
    e = close_paren(s, RSTART + RLENGTH - 1); if (!e) break
    s = substr(s, 1, RSTART - 1) " " substr(s, e + 1)
  }
  gsub(/\[\[[^]]*\]\]/, " ", s); return s
}
# 前置きの template <…>。( ) の中の > は比較なので数えない
function strip_template(s,   i, c0, d, d2) {
  while (s ~ /^ *template *</) {
    d = 0; d2 = 0
    for (i = index(s, "<"); i <= length(s); i++) {
      c0 = substr(s, i, 1)
      if (c0 == "(") d2++; else if (c0 == ")") d2--
      else if (d2 == 0 && c0 == "<") d++
      else if (d2 == 0 && c0 == ">" && --d == 0) break
    }
    s = substr(s, i + 1)
  }
  return s
}
# 文の前に付くマクロの呼び出し（DEPRECATED("…") void f()・; の無い Q_PROPERTY(…) int x）を外す。クラス自身の名前はコンストラクタ
function strip_lead(s, own,   w, e, t) {
  while (match(s, /^ *[A-Za-z_][A-Za-z0-9_]* *\(/)) {
    w = substr(s, RSTART, RLENGTH); gsub(/[^A-Za-z0-9_]/, "", w)
    e = close_paren(s, RSTART + RLENGTH - 1); if (w == own || !e) break
    t = substr(s, e + 1); sub(/^ +/, "", t)
    if (t !~ /^[A-Za-z_~]/ || t ~ /^(const|noexcept|override|final|try|requires)([^A-Za-z0-9_]|$)/) break
    s = t
  }
  return s
}
function clean(s, own) {
  gsub(/[ \t]+/, " ", s); s = strip_attrs(strip_template(strip_lead(strip_template(strip_attrs(s)), own)))
  s = strip_angles(s); sub(/^ +/, "", s); return s
}
# C++20 の requires 節（requires (A) && B void f()）を外す。requires 式は { の前で切れて届くので、後ろに宣言は残らない。< > は外してある
function strip_requires(s,   head, e) {
  while (match(s, /(^|[^A-Za-z0-9_])requires([^A-Za-z0-9_]|$)/)) {
    head = substr(s, 1, RSTART); if (head == "r") head = ""
    s = substr(s, index(s, "requires") + 8)
    while (1) {
      sub(/^[ !]+/, "", s)
      if (s ~ /^requires([^A-Za-z0-9_]|$)/) return head
      if (s ~ /^\(/) { e = close_paren(s, 1); if (!e) return head; s = substr(s, e + 1) }
      else if (!sub(/^(::)?[A-Za-z0-9_]+( *:: *[A-Za-z0-9_]+)*/, "", s)) break
      if (!sub(/^ *(&&|\|\|)/, "", s)) break
    }
    s = head " " s
  }
  sub(/^ +/, "", s); return s
}
# クラスの頭なら名前（無名は "?"、typedef struct は名前が } の後ろにあるので "\002"）、違えば ""
function class_name(s,   td, n, w, k) {
  s = clean(s, "")
  td = sub(/^typedef +/, "", s)
  if (s !~ /^(class|struct|union)([^A-Za-z0-9_]|$)/) return ""
  while (match(s, /[A-Za-z_][A-Za-z0-9_]* *\([^()]*\)/)) s = substr(s, 1, RSTART - 1) " " substr(s, RSTART + RLENGTH)  # class API(1) A
  if (s ~ /[(=]/) return ""
  if (td) return "\002"
  sub(/^(class|struct|union) */, "", s); gsub(/::/, "\001", s); sub(/:.*/, "", s); gsub(/\001/, "::", s)
  n = split(s, w, / +/); while (n > 0 && w[n] == "") n--
  # 名前の後ろの final と、大文字だけのマクロ（API_FINAL）。前に名前らしい語（大文字だけでない語）があるときだけ外す
  while (n > 1 && (w[n] == "final" || (w[n] ~ /^[A-Z][A-Z0-9]*_[A-Z0-9_]*$/ && !(w[n - 1] ~ /^[A-Z0-9_]+$/ && length(w[n - 1]) > 3)))) n--
  return n == 0 ? "?" : w[n]
}
function abs(x) { return x < 0 ? -x : x }
# #if の片側の終わり。括弧の深さがいちばん動いた側を覚え（far）、#endif の後はその側の続きとして読む（near）。decls() と同じ
function far(   i, m) {
  m = abs(top - itop[nif]) * 1000 + abs((top ? depth[top] : 0) - idepth[nif]); if (m < fmove[nif]) return
  fmove[nif] = m; ftop[nif] = top; fdepth[nif] = top ? depth[top] : 0; fstmt[nif] = stmt; fparen[nif] = paren
  for (i = itop[nif] + 1; i <= top; i++) { fkind[nif, i] = kind[i]; fname[nif, i] = cname[i]; facc[nif, i] = access[i]; fstart[nif, i] = cstart[i]; fafter[nif, i] = after[i]; flevel[nif, i] = depth[i] }
}
function near(   i) {
  top = ftop[nif]; stmt = fstmt[nif]; paren = fparen[nif]; if (top) depth[top] = fdepth[nif]
  for (i = itop[nif] + 1; i <= top; i++) { kind[i] = fkind[nif, i]; cname[i] = fname[nif, i]; access[i] = facc[nif, i]; cstart[i] = fstart[nif, i]; after[i] = fafter[nif, i]; depth[i] = flevel[nif, i] }
}
function qual(   i, q) { q = ""; for (i = 1; i <= top; i++) if (kind[i] == "c" && cname[i] != "?") q = q cname[i] "::"; return q }
function visible(   i) { for (i = 1; i <= top; i++) if (kind[i] == "o" || (kind[i] == "c" && access[i] != "public")) return 0; return 1 }
# 名前の決まっていないクラス（無名の struct・union、typedef struct）の中のメンバは、} の後ろの宣言子を読むまで溜める
function held(   i) { for (i = 1; i <= top; i++) if (kind[i] == "c" && (cname[i] == "?" || cname[i] == "\002")) return 1; return 0 }
function emit(name, k) { buf[++bn] = path ":" sline "\t" qual() name "\t" k; release() }
function release(   i) { if (held() || closing) return; for (i = 1; i <= bn; i++) if (buf[i] != "") print buf[i]; bn = 0 }
function own_name(   i) { for (i = top; i > 0; i--) if (kind[i] == "c" && cname[i] != "?") return cname[i]; return "" }
# 名前の決まっていないクラスを閉じた後の宣言（} と ; の間）を片づける。続けて flush が宣言子を読む
function settle(s,   i, n) {
  if (!closing) return
  n = s; gsub(/[ \t]+/, " ", n); sub(/^ *struct x/, "", n); gsub(/^ +| +$/, "", n)
  if (closing == "\002") {
    sub(/,.*/, "", n); n = strip_attrs(n); sub(/ +$/, "", n)
    if (n !~ /^[A-Za-z_][A-Za-z0-9_]*$/) n = ""
    for (i = bstart; i <= bn; i++) if (n == "") buf[i] = ""; else gsub(/\002/, n, buf[i])
  } else if (n != "") for (i = bstart; i <= bn; i++) buf[i] = ""  # struct { … } s; の中身はメンバの型の側
  closing = ""; release()
}
function flush(   s, i, k, e, n, name, own, pre, part, was, tpl) {
  was = closing; settle(stmt)
  own = own_name(); tpl = stmt ~ /(^|[^A-Za-z0-9_])template *</
  s = clean(stmt, own); stmt = ""
  # C の名前としての requires を消さないように、template の後か、引数の ) の後にあるときだけ
  if (tpl || s ~ /\).*[^A-Za-z0-9_]requires([^A-Za-z0-9_]|$)/) s = strip_lead(strip_requires(s), own)
  if (was == "\002") return
  if (!visible() || s == "" || s ~ /^(typedef|using|static_assert|friend)([^A-Za-z0-9_]|$)/ || s ~ /= *delete *$/ || s ~ /(^|[^A-Za-z0-9_])operator([^A-Za-z0-9_]|$)/) return
  if (s ~ /^(class|struct|union|enum( class| struct)?)( [A-Za-z0-9_:]+)? *(:[A-Za-z0-9_: ]+)?$/ && s !~ /^(class|struct|union) [^ ]+ *:[^:]/) return  # 前方宣言
  if (match(s, /\( *\* *[A-Za-z_][A-Za-z0-9_]* *\) *\(/) && RSTART == index(s, "(")) {  # 関数ポインタのメンバ（引数の関数ポインタは別）
    name = substr(s, RSTART, RLENGTH); gsub(/[^A-Za-z0-9_]/, "", name); emit(name, "field"); return
  }
  while (1) {
    i = index(s, "("); k = index(s, "="); e = index(s, "{"); if (e && (!k || e < k)) k = e
    if (!i || (k && k < i)) break          # データメンバ
    pre = substr(s, 1, i - 1); sub(/ +$/, "", pre); name = pre
    if (name !~ /[ *&]/) return            # 型が前に無い（コンストラクタ・マクロの呼び出し）
    sub(/^.*[^A-Za-z0-9_~]/, "", name); pre = substr(pre, 1, length(pre) - length(name)); sub(/ +$/, "", pre)
    # int size_ GUARDED_BY(mu_): 大文字だけの名前の前に「型 名前」がそろっていれば、後ろに付いたマクロ
    if (name ~ /^[A-Z][A-Z0-9]*_[A-Z0-9_]*$/ && pre ~ /[ *&][A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?$/ \
        && pre !~ /(^|[ *&])(const|int|char|bool|void|auto|short|long|unsigned|signed|float|double|volatile)$/ \
        && pre !~ /^((virtual|static|inline|constexpr|explicit|extern|const|unsigned|struct|class|enum) +)+[A-Za-z0-9_:]+$/) {
      e = close_paren(s, i); if (!e) return
      s = pre " " substr(s, e + 1); continue
    }
    if (name == "" || name ~ /^~/ || name == own || name ~ /^[0-9]/) return
    emit(name, "func"); return
  }
  if (s ~ /^(static|extern)[^A-Za-z0-9_]/ || s ~ /^(inline +)?(static|constexpr)[^A-Za-z0-9_]/) return
  while (match(s, /\([^()]*\)/)) s = substr(s, 1, RSTART - 1) " " substr(s, RSTART + RLENGTH)  # 初期値の中の , を分けない
  gsub(/[{][^{}]*[}]/, "", s); gsub(/::/, "\001", s)
  n = split(s, part, /,/)                  # int a = 1, b{2}, c : 3; は 3 つ
  for (i = 1; i <= n; i++) {
    name = part[i]; sub(/[=:].*/, "", name); gsub(/\[[^]]*\]/, "", name); gsub(/\001/, "::", name); sub(/ +$/, "", name)
    if (i == 1 && name !~ /[ *&]/) return
    sub(/^.*[^A-Za-z0-9_]/, "", name)
    if (name ~ /^[A-Za-z_]/) emit(name, "field")
  }
}
BEGIN { top = 0; stmt = ""; incom = 0; cont = 0; paren = 0; bn = 0; closing = ""; raw = ""; nif = 0 }
{
  sub(/\r$/, ""); line = $0; out = ""; i = 1
  while (i <= length(line)) {
    if (raw != "") { k = index(substr(line, i), raw); if (!k) break; i += k - 1 + length(raw); raw = ""; continue }
    c = substr(line, i, 1); c2 = substr(line, i, 2)
    if (incom) { if (c2 == "*/") { incom = 0; i += 2 } else i++; continue }
    if (c2 == "/*") { incom = 1; i += 2; continue }
    if (c2 == "//") break
    pre = (c == "\"" || c == "\047") ? substr(line, 1, i - 1) : ""
    if (c == "\"" && pre ~ /(^|[^A-Za-z0-9_])(u8|u|U|L)?R$/ && match(substr(line, i), /^"[^ ()\\"]*\(/)) {  # R"区切り( … )区切り" は何行でも続く
      raw = ")" substr(line, i + 1, RLENGTH - 2) "\""; out = out "\"\""; i += RLENGTH; continue
    }
    if (c == "\"" || (c == "\047" && pre !~ /(^|[^A-Za-z0-9_])[0-9][0-9A-Za-z_.\047]*$/)) {  # 1\0471000・0xFF\047FF の区切りは文字ではない
      q = c; i++
      while (i <= length(line) && substr(line, i, 1) != q) { if (substr(line, i, 1) == "\\") i++; i++ }
      out = out q q; i++; continue
    }
    out = out c; i++
  }
  if (cont) { cont = (out ~ /\\$/); next }
  if (out ~ /^[ \t]*#/) {
    # #if の両側を読むが、括弧の深さは片側だけで数える（両側に class の頭があると、閉じる } が 1 つ足りなくなる）
    if (out ~ /^[ \t]*#[ \t]*if/) { nif++; itop[nif] = top; idepth[nif] = top ? depth[top] : 0; istmt[nif] = stmt; iparen[nif] = paren; fmove[nif] = 0 }
    else if (out ~ /^[ \t]*#[ \t]*(else|elif)/ && nif > 0) {
      far(); if (top != itop[nif] || (top && depth[top] != idepth[nif])) { top = itop[nif]; if (top) depth[top] = idepth[nif]; stmt = istmt[nif]; paren = iparen[nif] }
    } else if (out ~ /^[ \t]*#[ \t]*endif/ && nif > 0) {
      far(); if (top != ftop[nif] || (top && depth[top] != fdepth[nif])) near()
      nif--
    }
    cont = (out ~ /\\$/); next
  }
  for (j = 1; j <= length(out); j++) {
    c = substr(out, j, 1); kd = top ? kind[top] : "n"
    if (kd == "o" || kd == "b") {          # 本体・列挙・初期化子の中は読まない（対応する } まで）
      if (c == "{") depth[top]++
      else if (c == "}" && --depth[top] == 0) { stmt = (kd == "b") ? stmt "{0}" : after[top]; top-- }
      continue
    }
    if (stmt !~ /[^ \t]/ && c ~ /[^ \t]/) sline = FNR
    if (c == "(") paren++; else if (c == ")") paren--
    if (paren > 0) { if (c == "{") { top++; kind[top] = "b"; depth[top] = 1 } else stmt = stmt c; continue }
    if (c == ";") { if (kd == "c") flush(); else { settle(stmt); stmt = "" }; continue }
    if (c == ":" && kd == "c" && match(stmt, /(^|[ \t)])(public|protected|private)([ \t]+(slots|Q_SLOTS))?[ \t]*$/)) {
      t = substr(stmt, RSTART); gsub(/[ \t)]|slots|Q_SLOTS/, "", t); access[top] = t; stmt = ""; continue
    }
    if (c == "{") {
      nm = class_name(stmt)
      if (nm != "") {
        t = clean(stmt, ""); sub(/^typedef +/, "", t)
        top++; kind[top] = "c"; cname[top] = nm; access[top] = (t ~ /^class/) ? "private" : "public"; cstart[top] = bn + 1; stmt = ""; continue
      }
      t = clean(stmt, own_name()); sub(/ +$/, "", t); done = (t ~ /[{]0[}]$/); gsub(/[{]0[}]/, "", t); sub(/ +$/, "", t)
      if (t ~ /(^|[^A-Za-z0-9_])namespace( [A-Za-z0-9_: ]*)?$/ || t ~ /^extern *"" *$/) { top++; kind[top] = "n"; stmt = ""; continue }
      isenum = (t ~ /^(typedef +)?enum([^A-Za-z0-9_]|$)/)
      # 初期化子 x{…}・コンストラクタの a_{…}。直前が } なら（A(int x) : a_{x} {}）本体の始まり
      if (!isenum && !done && (t !~ /\)/ || t ~ /\)[^:]*:[^:].*[A-Za-z0-9_] *$/)) { top++; kind[top] = "b"; depth[top] = 1; continue }
      if (kd == "c" && !isenum) flush(); else stmt = ""
      top++; kind[top] = "o"; depth[top] = 1; after[top] = isenum ? ((t ~ /^typedef/) ? "typedef x" : "enum x") : ""; continue
    }
    if (c == "}") {
      closing = ""
      if (top > 0) { if (kd == "c" && (cname[top] == "?" || cname[top] == "\002")) { closing = cname[top]; bstart = cstart[top] }; top-- }
      stmt = (kd == "c") ? "struct x" : ""; continue   # } の後の ; までは宣言ではない
    }
    stmt = stmt c
  }
  if (stmt ~ /[^ \t]/) stmt = stmt " "
}' "$f"
  done
}
# 公開メンバのうち、一覧（空白区切り。* は全部）のクラスのもの: $1 = func|field、$2 = 一覧、$3 = 設定の名前（見つからないときの知らせ）
members_of() {
  public_headers | members > "$TMPD/members"
  awk -F'\t' -v K="$1" -v L="$2" -v N="$3" '
    BEGIN { n = split(L, a, /[ \t]+/); for (i = 1; i <= n; i++) if (a[i] != "") want[a[i]] = 1 }
    $3 == K { q = $2; sub(/::[^:]*$/, "", q); if ("*" in want) print; else if (q in want) { print; hit[q] = 1 } }
    END { for (w in want) if (w != "*" && !(w in hit)) print N " の " w " の公開メンバが、公開ヘッダに見つかりません（名前空間は付けない。入れ子は Outer::Inner）" > "/dev/stderr" }' "$TMPD/members"
}

# install(DIRECTORY …) が配るヘッダ: $1 = CMake のファイル、$2 = その場所（#236。フォルダごと配る題材で、分母が空になっていた）
# FILES_MATCHING・PATTERN・REGEX・EXCLUDE を CMake と同じ意味で見る（PATTERN は名前全体、REGEX はパスの一部）。
installed_dirs() {
  tr -d '\r' < "$1" | sed 's/#.*//' | awk '
    { all = all $0 " " }
    END {
      while (match(all, /install[ \t]*\([ \t]*DIRECTORY[ \t]/)) {
        all = substr(all, RSTART + RLENGTH); depth = 1
        for (i = 1; i <= length(all) && depth > 0; i++) {
          c = substr(all, i, 1); if (c == "(") depth++; else if (c == ")") depth--
        }
        s = substr(all, 1, i - 2); all = substr(all, i); gsub(/"/, "", s)
        q = split(s, e, /\\\\/); s = e[1]; for (k = 2; k <= q; k++) s = s "\\" e[k]  # CMake の文字列の \\ は \ のこと
        n = split(s, a, /[ \t]+/); dirs = 1; only = 0; rules = ""; list = ""
        for (k = 1; k <= n; k++) {
          t = a[k]; if (t == "") continue
          if (t == "FILES_MATCHING") { only = 1; dirs = 0 }
          else if ((t == "PATTERN" || t == "REGEX") && k < n) {
            dirs = 0; kind = t; v = a[++k]; drop = (a[k + 1] == "EXCLUDE"); if (drop) k++
            rules = rules "\t" (drop ? "-" : "+") (kind == "REGEX" ? "r" : "p") v
          }
          else if (t ~ /^(DESTINATION|TYPE|FILE_PERMISSIONS|DIRECTORY_PERMISSIONS|USE_SOURCE_PERMISSIONS|OPTIONAL|MESSAGE_NEVER|CONFIGURATIONS|COMPONENT|EXCLUDE_FROM_ALL)$/) dirs = 0
          else if (dirs) list = list "\n" t
        }
        m = split(list, b, "\n")
        for (k = 1; k <= m; k++) if (b[k] != "") print b[k] "\t" only rules
      }
    }' | while IFS= read -r row; do
      h="${row%%"$TAB"*}"; rules="${row#*"$TAB"}"; base="$2"
      for v in CMAKE_CURRENT_SOURCE_DIR CMAKE_CURRENT_LIST_DIR; do h="${h/#\$\{$v\}/.}"; done
      case "$h" in
        '${CMAKE_SOURCE_DIR}'*|'${PROJECT_SOURCE_DIR}'*|'${'*'_SOURCE_DIR}'*) r=".${h#*\}}"; [ -d "./$r" ] && h="$r" && base=. ;;
      esac
      case "$h" in *'$'*) echo "公開ヘッダを決められません（変数を展開できない）: $1: install(DIRECTORY ${h})（PUBLIC_HEADERS で指定する）" >&2; continue ;; esac
      [ -d "$base/$h" ] || continue
      find "$base/$h" -type f \( -name '*.h' -o -name '*.hh' -o -name '*.hpp' -o -name '*.hxx' \) -print \
        | RULES="$rules" TOP="${base%/}/${h%/}" awk '
          # シェルの glob を、名前全体に合う ERE にする
          function glob(g,   i, c, r) {
            r = ""
            for (i = 1; i <= length(g); i++) {
              c = substr(g, i, 1)
              if (c == "*") r = r "[^/]*"; else if (c == "?") r = r "[^/]"
              else if (c ~ /[][A-Za-z0-9_\/-]/) r = r c; else r = r "[" c "]"
            }
            return "/" r "$"
          }
          # 途中のフォルダにも合う除外は、その下を全部落とす（CMake はそこへ降りない）
          function hit(p, rule,   q) {
            if (substr(rule, 2, 1) == "r") return p ~ substr(rule, 3)
            q = glob(substr(rule, 3)); if (p ~ q) return 1
            if (substr(rule, 1, 1) != "-") return 0
            while (match(p, /\/[^\/]*$/) && RSTART - 1 > length(TOP)) { p = substr(p, 1, RSTART - 1); if (p ~ q) return 1 }
            return 0
          }
          BEGIN { n = split(ENVIRON["RULES"], r, "\t"); TOP = ENVIRON["TOP"]; gsub(/\/\/+/, "/", TOP) }
          { gsub(/\/\/+/, "/"); keep = !r[1]
            for (k = 2; k <= n; k++) if (substr(r[k], 1, 1) == "+" && hit($0, r[k])) keep = 1
            for (k = 2; k <= n; k++) if (substr(r[k], 1, 1) == "-" && hit($0, r[k])) keep = 0
            if (keep) { print; some = 1 } }
          END { if (NR && !some) print "公開ヘッダを決められません（条件に合うヘッダが無い）: install(DIRECTORY " TOP ")（PUBLIC_HEADERS で指定する）" > "/dev/stderr" }'
    done
}
TAB="$(printf '\t')"
# パスの途中の ./ と ../ をたたむ
tidy_paths() { sed -e 's|/\./|/|g' -e 's|^\./\./|./|' -e ':a' -e 's|/[^/.][^/]*/\.\./|/|' -e 'ta'; }

# 公開ヘッダ: PUBLIC_HEADERS（ERE）→ CMake の install(FILES …)・install(DIRECTORY …) が配るヘッダ → ./include/ の順に決める。
public_headers() {
  if [ -n "$PUBLIC_HEADERS" ]; then
    list_files headers | grep -E -- "$PUBLIC_HEADERS" || true
    return
  fi
  list_files headers > "$TMPD/heads"
  # 断面のルートを指す変数だけを展開する。ほかの変数（生成したヘッダの置き場など）は決められないので、落とさずに標準エラーで知らせる
  cmake_files | while IFS= read -r cf; do
    d="$(dirname -- "$cf")"
    tr -d '\r' < "$cf" | sed 's/#.*//' | awk '
      # 1 行に命令が並ぶことも、1 つの命令が何行にも渡ることもあるので、全体をつないで 1 つずつ読む。
      # ファイルの並びは DESTINATION などの引数の前まで（置き場の変数を、決められないヘッダと取り違えない）
      { all = all $0 "\n" }
      END {
        while (match(all, /install[ \t\n]*\([ \t\n]*FILES[ \t\n]/)) {
          all = substr(all, RSTART + RLENGTH); depth = 1
          for (i = 1; i <= length(all) && depth > 0; i++) {
            c = substr(all, i, 1); if (c == "(") depth++; else if (c == ")") depth--
          }
          s = substr(all, 1, i - 2) "\n"; all = substr(all, i)
          if (match(s, /(^|[ \t\n])(DESTINATION|TYPE|PERMISSIONS|CONFIGURATIONS|COMPONENT|RENAME|OPTIONAL|EXCLUDE_FROM_ALL)[ \t\n]/))
            s = substr(s, 1, RSTART - 1)
          print s
        }
      }' \
      | grep -oE '[A-Za-z0-9_./${}+-]+\.(h|hh|hpp|hxx)|\$\{[A-Za-z0-9_]+\}([ \t)]|$)' | while IFS= read -r h; do
          case "$h" in *'}'?) h="${h%?}" ;; esac
          for v in CMAKE_CURRENT_SOURCE_DIR CMAKE_CURRENT_LIST_DIR; do h="${h/#\$\{$v\}/.}"; done
          case "$h" in
            '${CMAKE_SOURCE_DIR}/'*|'${PROJECT_SOURCE_DIR}/'*|'${'*'_SOURCE_DIR}/'*) h="${h#*\}/}"; [ -f "./$h" ] && echo "./$h" && continue ;;
          esac
          case "$h" in *'$'*) echo "公開ヘッダを決められません（変数を展開できない）: $cf: ${h}（PUBLIC_HEADERS で指定する）" >&2; continue ;; esac
          [ -f "$d/$h" ] && echo "$d/$h"
        done
    # フォルダごと配るものは、SCAN_EXCLUDE とビルドの置き場を除いた断面のヘッダに限る
    installed_dirs "$cf" "$d" | tidy_paths | awk -v H="$TMPD/heads" 'FILENAME == H { a[$0] = 1; next } $0 in a' "$TMPD/heads" -
  done | tidy_paths | sort -u > "$TMPD/pub"
  if [ -s "$TMPD/pub" ]; then cat "$TMPD/pub"; else list_files headers | grep -E '^\./include/' || true; fi
}

# CMake の定義ファイル（CMakeLists.txt と *.cmake。ビルドの置き場は除く）
cmake_files() {
  find . \( -name .git -o -name build -o -name 'build-*' -o -name out -o -name 'cmake-build-*' -o -name _deps \) -prune \
      -o -type f \( -name CMakeLists.txt -o -name '*.cmake' \) -print 2>/dev/null | sort \
    | { if [ -n "$SCAN_EXCLUDE" ]; then grep -vE -- "$SCAN_EXCLUDE" || true; else cat; fi; }
}

# ビルドの定義に書かれたターゲット: path:行<TAB>名前<TAB>種類（library|executable）
# IMPORTED・ALIAS・INTERFACE（翻訳単位を持たない）は除く。名前に変数（${…}）があればそのまま出す（展開しない。落とし穴 3）。
targets_text() {
  cmake_files | while IFS= read -r cf; do
    tr -d '\r' < "$cf" | awk -v P="$cf" '
      { s = $0; sub(/#.*/, "", s) }
      match(s, /(^|[^A-Za-z0-9_])add_(library|executable)[ \t]*\(/) {
        kind = (s ~ /add_library/) ? "library" : "executable"
        rest = substr(s, RSTART + RLENGTH); line = FNR
        while (rest !~ /\)/ && (getline nxt) > 0) { sub(/#.*/, "", nxt); rest = rest " " nxt }
        sub(/\).*/, "", rest); n = split(rest, a, /[ \t]+/); name = ""; skip = 0
        for (k = 1; k <= n; k++) { if (a[k] == "") continue; if (name == "") { name = a[k]; continue }
          if (a[k] ~ /^(IMPORTED|ALIAS|INTERFACE)$/) skip = 1 }
        if (name != "" && !skip) print P ":" line "\t" name "\t" kind
      }'
  done
}

# 構成の compile_commands.json を探す
cc_file() {
  local c
  if [ -n "$COMPILE_COMMANDS" ]; then
    c="$COMPILE_COMMANDS"
    [ -d "$c" ] && c="$c/compile_commands.json"
    [ -f "$c" ] && { echo "$c"; return; }
    return
  fi
  for c in ./compile_commands.json ./build/compile_commands.json; do
    [ -f "$c" ] && { echo "$c"; return; }
  done
}

# compile_commands.json の項目: directory<TAB>file<TAB>出力とコマンドをつないだ文字列（1 項目 1 行）
# JSON を 1 文字ずつ読む（キーの順序・改行の位置・arguments の配列のどれにもよらない）。
cc_entries() {
  local c; c="$(cc_file)"; [ -n "$c" ] || return 1
  tr -d '\r' < "$c" | tr '\n' ' ' | awk '
    { s = $0; L = length(s); depth = 0; str = 0
      for (i = 1; i <= L; i++) {
        ch = substr(s, i, 1)
        if (str) {
          if (ch == "\\") { nx = substr(s, i + 1, 1); buf = buf (nx == "/" ? "/" : nx); i++; continue }
          if (ch == "\"") { str = 0
            if (expect_key) { key = buf; expect_key = 0 }
            else if (key == "directory") dir = buf
            else if (key == "file") file = buf
            else rest = rest " " buf
            continue }
          buf = buf ch; continue }
        if (ch == "\"") { str = 1; buf = ""; continue }
        if (ch == "{") { depth++; if (depth == 1) { dir = ""; file = ""; rest = "" } ; expect_key = 1; continue }
        if (ch == "}") { if (depth == 1) printf "%s\t%s\t%s\n", dir, file, rest; depth--; continue }
        if (ch == ",") { if (depth == 1 && !inarr) expect_key = 1; continue }
        if (ch == "[") { if (depth == 1) inarr = 1; continue }
        if (ch == "]") { inarr = 0; continue }
        if (ch == ":") continue
      } }'
}

# 翻訳単位のファイル（断面の中なら ./ 始まりの相対。外なら絶対パス）。tu は項目の数、list-tu は重複を除いたファイル（落とし穴 1・2）
cc_files() {
  cc_entries | awk -F'\t' -v S="$SRC" '{ f = $2; if (f !~ /^\//) f = $1 "/" f
      while (f ~ /\/\.\//) sub(/\/\.\//, "/", f)
      while (f ~ /\/[^\/]+\/\.\.\//) sub(/\/[^\/]+\/\.\.\//, "/", f)
      if (index(f, S "/") == 1) f = "." substr(f, length(S) + 1)
      print f }'
}

# 公開ヘッダの関数形式のマクロ（落とし穴 15）: path:行<TAB>名前。`_` 始まりの名前（内部用）は除く
macros() {
  public_headers | while IFS= read -r f; do
    tr -d '\r' < "$f" | awk -v P="$f" 'match($0, /^[ \t]*#[ \t]*define[ \t]+[A-Za-z][A-Za-z0-9_]*\(/) {
        n = substr($0, RSTART, RLENGTH - 1); sub(/^.*[ \t]/, "", n); print P ":" FNR "\t" n }'
  done
}
# 設定項目: 公開ヘッダの OPTION_ENUM の列挙子（別名の列挙子を含む。`_` 始まりの番兵は除く）: path:行<TAB>名前
options() {
  [ -n "$OPTION_ENUM" ] || return 0
  public_headers | while IFS= read -r f; do
    tr -d '\r' < "$f" | awk -v P="$f" -v TAGS=" $OPTION_ENUM " '
      { line = $0; out = ""
        while (line != "") {
          if (incom) { k = index(line, "*/"); if (!k) { line = ""; break } line = substr(line, k + 2); incom = 0; continue }
          a = index(line, "/*"); b = index(line, "//")
          if (b && (!a || b < a)) { out = out substr(line, 1, b - 1); break }
          if (a) { out = out substr(line, 1, a - 1) " "; line = substr(line, a + 2); incom = 1; continue }
          out = out line; break
        }
        if (out ~ /^[ \t]*#/) next
        if (!on && match(out, /(^|[^A-Za-z0-9_])enum[ \t]+(class[ \t]+)?[A-Za-z_][A-Za-z0-9_]*/)) {
          tag = substr(out, RSTART, RLENGTH); sub(/^.*[ \t]/, "", tag)
          if (index(TAGS, " " tag " ")) { on = 1; body = 0; want = 0; out = substr(out, RSTART + RLENGTH) }
        }
        if (!on) next
        for (i = 1; i <= length(out); i++) {
          c = substr(out, i, 1)
          if (!body) { if (c == "{") { body = 1; want = 1; d = 0 } else if (c ~ /[;()=*&]/) { on = 0; break } ; continue }
          if (c == "}") { on = 0; break }
          if (c == "(") d++; else if (c == ")") d--
          else if (c == "," && d == 0) want = 1
          else if (want && match(substr(out, i), /^[A-Za-z_][A-Za-z0-9_]*/)) {
            n = substr(out, i, RLENGTH); i += RLENGTH - 1; want = 0
            if (n !~ /^_/) print P ":" FNR "\t" n
          }
        }
      }'
  done
}
surface() {
  public_headers > "$TMPD/ph"
  public_headers() { cat "$TMPD/ph"; }  # 下で 3 回読む。決められないヘッダの知らせを繰り返さない
  { public_headers | decls | cut -f1-3; macros | awk '{ print $0 "\tdecl" }'; } > "$TMPD/api"
  if [ -n "$API_CLASSES" ]; then
    members_of func "$API_CLASSES" API_CLASSES | awk -F'\t' '{ print $1 "\t" $2 "\tdecl" }' >> "$TMPD/api"
  else
    public_headers | members | awk -F'\t' '$3 == "func" { n++; q = $2; sub(/::[^:]*$/, "", q); if (!(q in c)) { c[q] = 1; m++ } }
      END { if (n) print "公開ヘッダのクラスの公開メンバ関数 " n " 個（クラス " m " 個）は api に数えていません（API_CLASSES にクラスを書く。一覧は list-members）" > "/dev/stderr" }'
  fi
  awk -F'\t' '{ print "api\t" $2 "\t" $1 "\tdecl" }' "$TMPD/api"
  # 定義: 断面のソース（.c 等）にある、公開 API と同じ名前の関数。メンバ関数は クラス::名前 で突き合わせる（前に付く名前空間は外す）。
  # 自由関数の定義は 名前空間::名前 で書かれる。公開ヘッダのクラスのメンバ（Foo::init）だけは、自由関数 init の定義と数えない
  public_headers | members | cut -f2 | sed 's/::[^:]*$//' | sort -u > "$TMPD/classes"
  list_files sources | decls | awk -F'\t' -v A="$TMPD/api" -v C="$TMPD/classes" '
    BEGIN { while ((getline l < A) > 0) { split(l, p, "\t"); api[p[2]] = 1 } while ((getline l < C) > 0) { sub(/^.*::/, "", l); cls[l] = 1 } }
    $3 == "def" {
      q = $5; owner = ""; while (index(q, "::") && !(q in api)) { owner = q; sub(/::.*/, "", owner); sub(/^[^:]*::/, "", q) }
      if (q in api && (index(q, "::") || !(owner in cls))) print "api\t" q "\t" $1 "\tdef"
    }'
  if [ -n "$OPTION_STRUCTS" ]; then members_of field "$OPTION_STRUCTS" OPTION_STRUCTS | awk -F'\t' '{ print "option\t" $2 "\t" $1 "\tdecl" }'; fi
  options | awk -F'\t' '{ print "option\t" $2 "\t" $1 "\tdecl" }'
}

ep_a() { public_headers | decls | cut -f2 | sort -u; }
ep_b() {
  [ -n "$EXPORT_MACRO" ] || return 1
  list_files all | decls | awk -F'\t' -v M="$EXPORT_MACRO" '{ s = " " $4 " "; if (s ~ ("[^A-Za-z0-9_]" M "[^A-Za-z0-9_]")) print $2 }' | sort -u
}
mod_a() { targets_text | cut -f2 | sort -u; }
mod_b() { cc_entries | grep -oE 'CMakeFiles/[^/ ]+\.dir/' | sed -E 's|CMakeFiles/||; s|\.dir/$||' | sort -u; }
bnd_list() {
  list_files all | while IFS= read -r f; do
    tr -d '\r' < "$f" | awk -v P="$f" 'match($0, /^[ \t]*#[ \t]*include[ \t]*<[^>]+>/) {
        h = substr($0, RSTART, RLENGTH); sub(/^[^<]*</, "", h); sub(/>$/, "", h); print P ":" FNR "\t" h }'
  done
}
# 経路B: 書き方（<> か ""）によらず、断面の中に同じ名前のファイルが無い取り込み（＝外から来るヘッダ）の名前（落とし穴 11）
bnd_b() {
  list_files all | sed 's|^\./||' > "$TMPD/tree"
  list_files all | while IFS= read -r f; do
    tr -d '\r' < "$f" | awk 'match($0, /^[ \t]*#[ \t]*include[ \t]*[<"][^>"]+[>"]/) {
        h = substr($0, RSTART, RLENGTH); sub(/^[^<"]*[<"]/, "", h); sub(/[>"]$/, "", h)
        while (h ~ /^\.\.?\//) sub(/^\.\.?\//, "", h)   # 相対の ../ は外して名前の末尾で比べる
        print h }'
  done | sort -u | awk 'FILENAME == T { have[$0] = 1; n = split($0, p, "/"); for (i = 1; i <= n; i++) {
        s = p[i]; for (j = i + 1; j <= n; j++) s = s "/" p[j]; have[s] = 1 } ; next }
      !($0 in have) { print }' T="$TMPD/tree" "$TMPD/tree" -
}
count() { awk 'END { print (NR ? NR : "unknown") }'; }

case "$SUB" in
  ep) ep_a | count ;;
  list-ep) public_headers | decls | cut -f1-3 ;;
  list-surface) surface ;;
  list-members) public_headers | members ;;
  ep-export) { ep_b || true; } | count ;;
  ep-diff)
    ep_a > "$TMPD/a"
    if ep_b > "$TMPD/b"; then
      echo "## 経路A（公開ヘッダ）のみ"; comm -23 "$TMPD/a" "$TMPD/b"
      echo "## 経路B（公開の印 ${EXPORT_MACRO}）のみ"; comm -13 "$TMPD/a" "$TMPD/b"
    else
      echo "unknown（EXPORT_MACRO が未設定）"
    fi
    ;;
  bnd) bnd_list | cut -f2 | sort -u | count ;;
  list-bnd) bnd_list ;;
  bnd-diff)
    bnd_list | cut -f2 | sort -u > "$TMPD/a"; bnd_b > "$TMPD/b"
    echo "## 経路A（<> で取り込む）のみ"; comm -23 "$TMPD/a" "$TMPD/b"
    echo "## 経路B（断面の中に無い）のみ"; comm -13 "$TMPD/a" "$TMPD/b"
    ;;
  mod) mod_a | count ;;
  list-mod) targets_text ;;
  mod-cc) { mod_b || true; } | count ;;
  mod-diff)
    mod_a > "$TMPD/a"; mod_b > "$TMPD/b" || true
    if [ -s "$TMPD/b" ]; then
      echo "## 経路A（ビルドの定義）のみ"; comm -23 "$TMPD/a" "$TMPD/b"
      echo "## 経路B（compile_commands.json）のみ"; comm -13 "$TMPD/a" "$TMPD/b"
    else
      echo "unknown（compile_commands.json が無いか、CMake の生成物の置き場の名前が無い）"
    fi
    ;;
  tu) { cc_entries || true; } | count ;;
  list-tu) { cc_files || true; } | sort -u ;;
  public-headers) public_headers ;;
  stack)
    echo "CMakeLists.txt: $(cmake_files | grep -c 'CMakeLists.txt$' || true)"
    echo "Makefile: $(find . -name .git -prune -o -type f \( -name Makefile -o -name GNUmakefile -o -name 'Makefile.am' \) -print 2>/dev/null | grep -c . || true)"
    echo "meson.build: $(find . -name .git -prune -o -type f -name meson.build -print 2>/dev/null | grep -c . || true)"
    echo "Kconfig: $(find . -name .git -prune -o -type f -name 'Kconfig*' -print 2>/dev/null | grep -c . || true)"
    echo "sources (.c): $(list_files sources | grep -c '\.c$' || true) / (C++): $(list_files sources | grep -cE '\.(cc|cpp|cxx|c\+\+|mm)$' || true)"
    echo "headers: $(list_files headers | grep -c . || true) / public: $(public_headers | grep -c . || true)"
    echo "compile_commands.json: $(cc_file || true)"
    ;;
  scope)
    list_files all | awk -F/ '{ d = (NF > 3 ? $2 "/" $3 : $2); n[d]++ } END { for (d in n) print n[d] "\t" d }' | sort -rn
    ;;
  # 識別子の抽出（G-IDENT 用。GP-20 ルール5 / FB-11）。出力を 01-code-graph/identifiers/<種別>.txt に保存する。
  idents-function) ep_a | grep -v '^operator' || true ;;
  idents-target) mod_a | grep -v '\$' || true ;;
  idents-table)
    # C・C++ のライブラリに DB の表は無いのが普通。埋め込みの SQL（CREATE TABLE の文字列）があれば表の名前を出す（無ければ空）
    list_files all | while IFS= read -r f; do
      grep -ohiE 'create[[:space:]]+table[[:space:]]+(if[[:space:]]+not[[:space:]]+exists[[:space:]]+)?["`]?[A-Za-z_][A-Za-z0-9_]*' "$f" 2>/dev/null \
        | sed -E 's/.*[[:space:]]["`]?//'
    done | sort -u
    ;;
  *)
    echo "usage: bash gate-snippets.sh <ep|bnd|mod|tu|list-ep|list-surface|list-members|ep-export|ep-diff|list-bnd|bnd-diff|list-mod|mod-cc|mod-diff|list-tu|public-headers|stack|scope|idents-function|idents-target|idents-table> <source-path>" >&2
    exit 2
    ;;
esac
