#!/bin/bash
# =============================================================================
# gate-snippets.sh — 列挙コマンド（angular-typescript / GP-105）
# =============================================================================
#
# gates.sh が「独立ソースの実数」を得るために呼ぶ。数え方はスタック依存なので
# コマンド本体をここに分離する（gates.sh 本体はスタック非依存に保つ）。
#
# 使い方: bash gate-snippets.sh <subcommand> <source-path>
#   ep | bnd | mod        → 数値 1 行を出力（数えられない場合は "unknown"）
#   list-ep | list-bnd | list-mod → 一覧を出力（差分調査用。タブ区切り）
#   ep-diff               → 画面の 2 経路（ルート定義が指す部品 / どのテンプレートにも埋め込まれない部品）の要素差分
#   bnd-diff              → HTTP 呼び出しの 2 経路（パスの文字列を渡す呼び出し / HTTP の型を持つ受け手の呼び出し）の要素差分
#   list-routes           → ルート定義の項目（path・画面の部品・遅延読み込み・リダイレクト・ガード）
#   list-ext              → HTTP 以外の外部境界（fetch・WebSocket・EventSource・Web Storage・IndexedDB・postMessage 等）
#   stack                 → Angular の版・NgModule と standalone の数・ルーターの書き方（Phase 0 の確認用）
#   scope                 → ディレクトリごとの .ts の件数（生成コード・同梱ライブラリを見つけて SCAN_EXCLUDE を決める）
#   idents-endpoint | idents-route | idents-component → 識別子の抽出（G-IDENT 用。出典の綴りで出す）
#
# 環境変数（未設定なら生成先の 00-ingestion/gate-config.env の同名の行を読む。Phase 4 の再実行で付け忘れないように）:
#   SCAN_EXCLUDE : 走査から外すパスの POSIX ERE（`./` 始まりの相対パスに当てる。例: '^\./src/app/generated/'）。
#                  OpenAPI 等から生成した API クライアントを外すときに使う。外したものは ADR で処分する（enumeration.md 落とし穴 7）
#
# 実測検証（2026-12-02）: RealWorld の Angular 版（gothinkster/angular-realworld-example-app）の 3 つの断面
#   ── Angular 12.2.17（NgModule・RouterModule.forChild・API のラッパー・TSLint・Protractor）、
#      Angular 17.2.1（standalone・loadComponent・HttpClient を直接使う）、Angular 21.2.12（provideRouter・*.routes.ts・inject()）。
#   値は enumeration.md の検証記録を参照。
#
# 【前提】走査はすべて LC_ALL=C のバイト列で行う。テスト（*.spec.ts）・型定義（*.d.ts）・ビルド生成物
#   （node_modules・dist・.angular・coverage）は数えない（落とし穴 1）。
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
[ -n "${SCAN_EXCLUDE+x}" ] || SCAN_EXCLUDE="$(cfg_get SCAN_EXCLUDE)"
export SCAN_EXCLUDE="${SCAN_EXCLUDE:-}"

TMPD="$(mktemp -d)" || { echo "unknown"; exit 0; }
trap 'rm -rf "$TMPD"' EXIT
# 出力のパスは解析対象からの相対（`./` 始まり）にする。引用（path:line）にそのまま使えるように。
cd "$SRC" || { echo "unknown"; exit 0; }

# 走査対象のファイル一覧（1 行 1 パス）。落とし穴 1 の除外と SCAN_EXCLUDE を当てる。
list_files() { # $1 = 拡張子（ts / html）
  find . \( -name .git -o -name node_modules -o -name dist -o -name .angular -o -name coverage -o -name tmp -o -name out-tsc \) -prune \
      -o -type f -name "*.$1" -print 2>/dev/null \
    | grep -vE '\.(spec|e2e-spe[c]|e2e|test|stories|story|cy|mock|mocks|d)\.ts$|/e2e/|/cypress/|/playwright/|/__mocks__/|/mocks/|/\.storybook/' \
    | sort \
    | { if [ -n "$SCAN_EXCLUDE" ]; then grep -vE -- "$SCAN_EXCLUDE" || true; else cat; fi; }
}

# TypeScript の字句を軽く読む: stdin = ファイル一覧 → path<TAB>行番号<TAB>注釈を除いた行。
# 文字列（' " `）の中の `//` `/*` は注釈ではない（URL の `https://` を注釈と誤認しない。落とし穴 2）。
# テンプレート文字列の `${...}` の入れ子は 1 段だけ読む。正規表現リテラルは扱わない（`/` で始まる式は除算とみなす）。
ts_lines() {
  local f
  while IFS= read -r f; do
    awk -v P="$f" '
      BEGIN { blk = 0; str = "" }
      {
        sub(/\r$/, "")
        line = $0; out = ""; n = length(line); i = 1
        while (i <= n) {
          c = substr(line, i, 1); d = substr(line, i, 2)
          if (blk) { if (d == "*/") { blk = 0; i += 2 } else i++; continue }
          if (str != "") {
            out = out c
            if (c == "\\") { out = out substr(line, i + 1, 1); i += 2; continue }
            if (c == str) str = ""
            i++; continue
          }
          if (d == "/*") { blk = 1; i += 2; continue }
          if (d == "//") break
          if (c == "\"" || c == "\047" || c == "`") str = c
          out = out c; i++
        }
        if (str == "\"" || str == "\047") str = ""   # 閉じない単純文字列は行末で終わる（壊れた行で全体を巻き込まない）
        printf "%s\t%d\t%s\n", P, FNR, out
      }' "$f"
  done
}

TS="$TMPD/ts.tsv"; HTML="$TMPD/html.lst"
prep() {
  [ -s "$TS" ] && return 0
  list_files ts | ts_lines > "$TS"
  list_files html > "$HTML"
}

# ルート定義を持つファイル: Routes の型・RouterModule.forRoot/forChild・provideRouter・Route[] を書くファイルと、
# 型を書かない配列（`export const routes = [` / `export default [...] satisfies Routes`）のファイル。
route_files() {
  awk -F'\t' '$3 ~ /(:[ \t]*Routes([^A-Za-z0-9_]|$)|<Routes>|Route\[\]|RouterModule\.for(Root|Child)[ \t]*\(|provideRouter[ \t]*\(|Routes[ \t]*=|[Rr][Oo][Uu][Tt][Ee][Ss][ \t]*=[ \t]*\[|satisfies[ \t]+Routes)/ { print $1 }' "$TS" | sort -u
}

# クラス名 → 宣言するファイル（`export class X` / `class X`）。同名が複数あれば全部（ambiguous として出る）。
class_index() {
  awk -F'\t' '{ s = $3; while (match(s, /(^|[^A-Za-z0-9_$])class[ \t]+[A-Za-z_$][A-Za-z0-9_$]*/)) {
      m = substr(s, RSTART, RLENGTH); sub(/.*class[ \t]+/, "", m); print m "\t" $1; s = substr(s, RSTART + RLENGTH) } }' "$TS" | sort -u
}

# 相対 import のパスを解決する: $1 = 呼び出し元ファイル, $2 = import の文字列
resolve_import() {
  local from="$1" spec="$2" base cand
  case "$spec" in
    ./*|../*) base="$(dirname -- "$from")/$spec" ;;
    *) echo "unresolved:$spec"; return ;;
  esac
  for cand in "$base.ts" "$base/index.ts" "$base"; do
    if [ -f "$cand" ]; then
      # ./a/../b を正規化して ./ 始まりにする
      cand="$(cd "$(dirname -- "$cand")" && pwd -P)/$(basename -- "$cand")"
      echo "./${cand#"$SRC"/}"; return
    fi
  done
  echo "unresolved:$spec"
}

# --- NODE-EP 経路A: ルート定義が指す画面の部品（ファイル単位で一意） ---
# component: X（クラス名で参照）と loadComponent: () => import('...')（パスで参照）の両方を読む。
# 1 つのルート項目が複数行にわたるので、ファイルを 1 行につないでから読む（行番号は項目の先頭の行）。
routes_tsv() { # 出力: route-file<TAB>line<TAB>kind<TAB>value
  local f
  for f in $(route_files); do
    awk -F'\t' -v P="$f" '$1 == P { print $2 "\t" $3 }' "$TS" | awk -F'\t' -v P="$f" '
      { L[NR] = $1; T[NR] = $2 }
      END {
        for (k = 1; k <= NR; k++) {
          s = T[k]
          # component: Ident
          t = s; while (match(t, /(^|[^A-Za-z0-9_])component[ \t]*:[ \t]*[A-Za-z_$][A-Za-z0-9_$]*/)) {
            m = substr(t, RSTART, RLENGTH); sub(/.*:[ \t]*/, "", m); print P "\t" L[k] "\tcomponent\t" m; t = substr(t, RSTART + RLENGTH) }
          # loadComponent / loadChildren: import の文字列は同じ行か後続の 3 行以内にある
          t = s; kind = ""
          if (t ~ /loadComponent[ \t]*:/) kind = "loadComponent"
          else if (t ~ /loadChildren[ \t]*:/) kind = "loadChildren"
          if (kind != "") {
            buf = s; for (j = k + 1; j <= k + 3 && j <= NR; j++) buf = buf " " T[j]
            if (match(buf, /import[ \t]*\([ \t]*["\047`][^"\047`]+["\047`]/)) {
              m = substr(buf, RSTART, RLENGTH); sub(/^import[ \t]*\([ \t]*["\047`]/, "", m); sub(/["\047`]$/, "", m)
              print P "\t" L[k] "\t" kind "\t" m
            } else if (match(buf, /["\047][^"\047]+#[A-Za-z_$][A-Za-z0-9_$]*["\047]/)) {
              # Angular 7 以前の文字列形式（loadChildren: "./a/a.module#AModule"）
              m = substr(buf, RSTART + 1, RLENGTH - 2); sub(/#.*/, "", m); print P "\t" L[k] "\t" kind "\t" m
            } else print P "\t" L[k] "\t" kind "\t?"
          }
          t = s; while (match(t, /(^|[^A-Za-z0-9_])path[ \t]*:[ \t]*["\047`][^"\047`]*["\047`]/)) {
            m = substr(t, RSTART, RLENGTH); sub(/.*path[ \t]*:[ \t]*["\047`]/, "", m); sub(/["\047`]$/, "", m)
            print P "\t" L[k] "\tpath\t" m; t = substr(t, RSTART + RLENGTH) }
          if (s ~ /redirectTo[ \t]*:/) print P "\t" L[k] "\tredirectTo\t-"
          if (s ~ /canActivate|canMatch|canLoad|canActivateChild/) print P "\t" L[k] "\tguard\t-"
        }
      }'
  done
}

ep_a() { # 出力: ./file（画面の部品のファイル）
  prep
  routes_tsv > "$TMPD/routes.tsv"
  class_index > "$TMPD/classes.tsv"
  while IFS="$(printf '\t')" read -r rf _ kind val; do
    case "$kind" in
      component)
        awk -F'\t' -v c="$val" '$1 == c { print $2 }' "$TMPD/classes.tsv" | grep . || echo "unresolved:$val" ;;
      loadComponent) resolve_import "$rf" "$val" ;;
    esac
  done < "$TMPD/routes.tsv" | sort -u
}

# --- NODE-EP 経路B: どのテンプレートにも要素として埋め込まれない @Component ---
# 選択子（selector）の要素名が、自分以外の .html と .ts（インラインのテンプレート）に `<名前` で現れない部品。
# 起動の部品（index.html の <app-root>）は .html に現れるので外れる。選択子の無い部品は埋め込めないので経路B に入る。
component_files() {
  awk -F'\t' '$3 ~ /@Component[ \t]*\(/ { print $1 }' "$TS" | sort -u
}
# 引用符 3 種（一重・二重・逆引用符）の文字クラス。逆引用符をエスケープでは書かない（POSIX 非規定のエスケープ）
_dq='"'; _sq="'"; _bq=$(printf '\140')
QC="[$_dq$_sq$_bq]"; NQC="[^$_dq$_sq$_bq]"
ep_b() {
  prep
  local f sels sel used
  for f in $(component_files); do
    sels=$(awk -F'\t' -v P="$f" '$1 == P { printf "%s ", $3 }' "$TS" \
      | grep -oE "selector[[:space:]]*:[[:space:]]*${QC}${NQC}+${QC}" | head -1 \
      | sed -E "s/^selector[[:space:]]*:[[:space:]]*${QC}//; s/${QC}"'$'"//")
    used=0
    # 属性・クラスだけの選択子（[appX]・.x）は既存の要素に付くので「埋め込まれる」とみなす（落とし穴 8）
    if [ -n "$sels" ] && ! printf '%s' "$sels" | grep -qE '(^|,)[[:space:]]*[A-Za-z]'; then used=1; fi
    if [ -n "$sels" ] && [ "$used" -eq 0 ]; then
      for sel in $(printf '%s' "$sels" | tr ',' '\n' | sed -E 's/^[[:space:]]+//; s/[[:space:]].*$//; s/\[.*$//; s/[:.].*$//'); do
        [ -n "$sel" ] || continue
        if { cat "$HTML"; awk -F'\t' '{ print $1 }' "$TS" | sort -u; } | grep -vxF -- "$f" \
             | tr '\n' '\0' | xargs -0 -r grep -lE -- "<$sel([[:space:]>/]|\$)" 2>/dev/null | grep -q .; then
          used=1; break
        fi
      done
    fi
    [ "$used" -eq 0 ] && echo "$f"
  done | sort -u
}

# --- NODE-BND: HTTP 呼び出し ---
VERB='(get|post|put|patch|delete|head|options|jsonp|request)'
# 経路A: 第 1 引数が「/ を含む文字列・テンプレート文字列」の呼び出し（パスを名指しする呼び出し）。
# 呼び出しの括弧で行が終わる書き方（第 1 引数が次の行）も読む。出力: path:line<TAB>verb<TAB>第 1 引数の文字列
bnd_a() {
  prep
  awk -F'\t' -v V="$VERB" '
    # パスを名指しする＝ / の後に区間の名前がある（区切りの "/" だけ（this.endpoint + "/" + id）はラッパーの内部）
    function emit(p, l, verb, arg) { if (arg ~ /\/[A-Za-z0-9_$:{]/) print p ":" l "\t" verb "\t" arg }
    # 第 1 引数の文字列: 文字列で始まる（"/x"・`${base}/x`）か、基点の式に連結する（base + "/x"・environment.apiUrl + "/x"。落とし穴 5）
    function first(r,   a) {
      if (match(r, /^[ \t]*["\047`][^"\047`]*/)) { a = substr(r, RSTART, RLENGTH); sub(/^[ \t]*/, "", a); return substr(a, 2) }
      if (match(r, /^[ \t]*[A-Za-z_$][A-Za-z0-9_$.]*[ \t]*\+[ \t]*["\047`][^"\047`]*/)) {
        a = substr(r, RSTART, RLENGTH); sub(/^[^+]*\+[ \t]*/, "", a); return "${base}" substr(a, 2) }
      return ""
    }
    {
      # 注釈だけの行（字句の読みで空になる）は、行をまたぐ呼び出しの続きを切らない
      if (pend != "" && $1 == pp && $3 !~ /^[ \t]*$/) { emit(pp, pl, pend, first($3)); pend = "" }
      else if ($1 != pp) pend = ""
      s = $3
      re = "\\." V "(<[^()]*>)?[ \t]*\\("
      while (match(s, re)) {
        head = substr(s, RSTART, RLENGTH); rest = substr(s, RSTART + RLENGTH)
        verb = head; sub(/^\./, "", verb); sub(/[<( \t].*/, "", verb)
        if (rest ~ /^[ \t]*$/) { pend = verb; pp = $1; pl = $2 }
        else emit($1, $2, verb, first(rest))
        s = rest
      }
      # httpResource（Angular 19.2 以降。落とし穴 12）: 第 1 引数は URL の文字列か、それを返す関数（() => `/api/x/${id()}`）
      s = $3
      while (match(s, /(^|[^A-Za-z0-9_$.])httpResource(\.[a-zA-Z]+)?(<[^()]*>)?[ \t]*\(/)) {
        rest = substr(s, RSTART + RLENGTH); s = rest
        sub(/^[ \t]*\([ \t]*\)[ \t]*=>/, "", rest)
        if (rest ~ /^[ \t]*$/) { pend = "resource"; pp = $1; pl = $2 }
        else emit($1, $2, "resource", first(rest))
      }
    }' "$TS"
}
# 経路B: HTTP の型を持つ受け手の呼び出し。型は HttpClient と、**URL を引数で受け取って HttpClient に渡すラッパー**
# （自分の HttpClient 呼び出しの第 1 引数にパスの文字列が無いクラス。例: ApiService.get(path)）。
# HttpClient を使う業務のサービス（ArticlesService 等）はラッパーではない——型に入れると、画面の部品が
# そのサービスを呼ぶ `articleService.get(slug)` を HTTP 呼び出しと数えてしまう（実測 Angular 17 / 21 版で 7 件。落とし穴 4）。
# 受け手の名前はコンストラクタ引数・フィールドの型注釈と inject(型) から集める。
fields_of() { # $1 = 型の一覧のファイル → 受け手の名前
  awk -F'\t' 'FILENAME == T { ty[$1] = 1; next }
    {
      s = $3
      while (match(s, /[A-Za-z_$][A-Za-z0-9_$]*[ \t]*[?!]?:[ \t]*[A-Za-z_$][A-Za-z0-9_$]*/)) {
        m = substr(s, RSTART, RLENGTH); s = substr(s, RSTART + RLENGTH)
        n = m; sub(/[ \t]*[?!]?:.*/, "", n); t = m; sub(/.*:[ \t]*/, "", t)
        if (t in ty) print n
      }
      s = $3
      while (match(s, /[A-Za-z_$][A-Za-z0-9_$]*[ \t]*=[ \t]*inject[ \t]*\([ \t]*[A-Za-z_$][A-Za-z0-9_$]*/)) {
        m = substr(s, RSTART, RLENGTH); s = substr(s, RSTART + RLENGTH)
        n = m; sub(/[ \t]*=.*/, "", n); t = m; sub(/.*\([ \t]*/, "", t)
        if (t in ty) print n
      }
    }' T="$1" "$1" "$TS" | sort -u
}
calls_on() { # $1 = 受け手の名前のファイル → path:line<TAB>verb<TAB>受け手
  [ -s "$1" ] || return 0
  awk -F'\t' -v V="$VERB" 'FILENAME == F { fld[$1] = 1; next }
    {
      # 受け手で行が終わり、次の行が .verb( で始まる書き方（this.http\n  .post(...)。落とし穴 3）
      if ($1 == pf && match($3, "^[ \t]*\\." V "(<[^()]*>)?[ \t]*\\(") && (prev in fld)) {
        verb = substr($3, RSTART, RLENGTH); sub(/^[ \t]*\./, "", verb); sub(/[<( \t].*/, "", verb)
        print $1 ":" $2 "\t" verb "\t" prev
      }
      if ($3 !~ /^[ \t]*$/) { pf = $1; prev = ""; if (match($3, /[A-Za-z_$][A-Za-z0-9_$]*[ \t]*$/)) { prev = substr($3, RSTART, RLENGTH); sub(/[ \t]*$/, "", prev) } }
      s = $3
      re = "[A-Za-z_$][A-Za-z0-9_$]*[ \t]*\\.[ \t]*" V "(<[^()]*>)?[ \t]*\\("
      while (match(s, re)) {
        m = substr(s, RSTART, RLENGTH); s = substr(s, RSTART + RLENGTH)
        r = m; sub(/[ \t]*\..*/, "", r); verb = m; sub(/^[^.]*\.[ \t]*/, "", verb); sub(/[<( \t].*/, "", verb)
        if (r in fld) print $1 ":" $2 "\t" verb "\t" r
      }
    }' F="$1" "$1" "$TS"
}
bnd_b() {
  prep
  echo HttpClient > "$TMPD/types"
  fields_of "$TMPD/types" > "$TMPD/fields"
  calls_on "$TMPD/fields" > "$TMPD/b0"
  bnd_a | cut -f1 | sort -u > "$TMPD/a0"
  # ラッパー: HttpClient の呼び出しのうち経路A に無い（パスの文字列を渡さない）ものを持つファイルのクラス
  cut -f1 "$TMPD/b0" | sort -u | comm -23 - "$TMPD/a0" | sed 's/:[0-9]*$//' | sort -u | while read -r f; do
    awk -F'\t' -v P="$f" '$1 == P' "$TS" | grep -q 'HttpInterceptor' && continue   # インターセプターは呼び出しを横取りするだけ
    awk -F'\t' -v P="$f" '$1 == P { s = $3; while (match(s, /class[ \t]+[A-Za-z_$][A-Za-z0-9_$]*/)) {
        m = substr(s, RSTART, RLENGTH); sub(/class[ \t]+/, "", m); print m; s = substr(s, RSTART + RLENGTH) } }' "$TS"
  done >> "$TMPD/types"
  sort -u -o "$TMPD/types" "$TMPD/types"
  fields_of "$TMPD/types" > "$TMPD/fields"
  calls_on "$TMPD/fields"
  # httpResource は受け手を持たない（関数の呼び出し）。呼び出しの箇所はすべて HTTP 呼び出し
  awk -F'\t' '$3 ~ /(^|[^A-Za-z0-9_$.])httpResource(\.[a-zA-Z]+)?(<[^()]*>)?[ \t]*\(/ { print $1 ":" $2 "\tresource\thttpResource" }' "$TS"
}

# パスの文字列を識別子の綴りに直す: ${a.b} → {b}、先頭の基点（${environment.apiUrl}・https://host）を外し、
# クエリ文字列と末尾の / を外す（落とし穴 5）。
norm_path() {
  sed -E 's/\$\{[^}]*[^A-Za-z0-9_$}]([A-Za-z_$][A-Za-z0-9_$]*)[^}]*\}/{\1}/g; s/\$\{([A-Za-z_$][A-Za-z0-9_$]*)\}/{\1}/g' \
    | sed -E 's#^https?://[^/]+##; s#^(\{[^}]*\})+##; s#\?.*$##; s#/+$##' \
    | grep -E '^/' || true
}

case "$SUB" in
  ep)
    ep_a | awk 'END { print (NR ? NR : "unknown") }'
    ;;
  list-ep)
    ep_a
    ;;
  ep-diff)
    ep_a > "$TMPD/a"; ep_b > "$TMPD/b"
    echo "## 経路A のみ（ルート定義が指すのに、どこかのテンプレートに埋め込まれてもいる部品。または unresolved）"
    comm -23 "$TMPD/a" "$TMPD/b"
    echo "## 経路B のみ（どこにも埋め込まれないのに、ルート定義が指さない部品: ダイアログ等の動的生成・遅延読み込みの子ルート・死蔵）"
    comm -13 "$TMPD/a" "$TMPD/b"
    echo "## 両方"
    comm -12 "$TMPD/a" "$TMPD/b" | awk 'END { print NR " 件" }'
    ;;
  list-routes)
    prep; routes_tsv
    ;;
  bnd)
    bnd_a | awk 'END { print (NR ? NR : "unknown") }'
    ;;
  list-bnd)
    bnd_a
    ;;
  bnd-diff)
    bnd_a | cut -f1 | sort -u > "$TMPD/a"; bnd_b | cut -f1 | sort -u > "$TMPD/b"
    echo "## 経路A のみ（パスを名指しするが、受け手が HTTP の型と分からない呼び出し: 受け手の型を推論できない・HTTP 以外の .get('/...')）"
    comm -23 "$TMPD/a" "$TMPD/b"
    echo "## 経路B のみ（HTTP の型の受け手だが、第 1 引数にパスの文字列が無い呼び出し: ラッパーの内部・変数や連結で URL を作る。ラッパーの内部の行は、そのラッパーのメソッドを呼ぶ側を手で追う＝落とし穴 11）"
    comm -13 "$TMPD/a" "$TMPD/b"
    echo "## 両方"
    comm -12 "$TMPD/a" "$TMPD/b" | awk 'END { print NR " 件" }'
    ;;
  list-ext)
    prep
    awk -F'\t' '$3 ~ /(^|[^A-Za-z0-9_.])fetch[ \t]*\(|new[ \t]+(WebSocket|EventSource|XMLHttpRequest|Worker|SharedWorker)[ \t]*\(|webSocket[ \t]*[(<]|(localStorage|sessionStorage)[ \t]*\.|indexedDB|navigator\.sendBeacon|\.postMessage[ \t]*\(|document\.cookie/ {
      k = "other"
      if ($3 ~ /fetch[ \t]*\(/) k = "fetch"
      else if ($3 ~ /WebSocket|webSocket/) k = "websocket"
      else if ($3 ~ /EventSource/) k = "sse"
      else if ($3 ~ /XMLHttpRequest/) k = "xhr"
      else if ($3 ~ /localStorage|sessionStorage/) k = "web-storage"
      else if ($3 ~ /indexedDB/) k = "indexeddb"
      else if ($3 ~ /sendBeacon/) k = "beacon"
      else if ($3 ~ /postMessage/) k = "postmessage"
      else if ($3 ~ /document\.cookie/) k = "cookie"
      else if ($3 ~ /Worker/) k = "worker"
      print $1 ":" $2 "\t" k }' "$TS"
    ;;
  mod)
    # angular.json（Nx の workspace.json）の projects の項目数。値はオブジェクトのほかに、Nx 12 以降はパスの文字列
    # （"app": "apps/app" ＝ project.json の場所）もある（実測 angular-spotify: 72 件すべてが文字列。落とし穴 6）。
    if [ -f angular.json ] || [ -f workspace.json ]; then
      # 両方あれば angular.json だけを読む（足すと二重に数える）
      wsf=angular.json; [ -f "$wsf" ] || wsf=workspace.json
      tr -d '\r\n' < "$wsf" | awk '
        # JSON を 1 文字ずつ読む: 深さ 1 のキー "projects" の値（深さ 2 のオブジェクト）の中の、深さ 2 のキーを数える
        { s = $0; L = length(s); depth = 0; str = 0; last = ""; inproj = 0
          for (i = 1; i <= L; i++) {
            c = substr(s, i, 1)
            if (str) { if (c == "\\") { i++; continue } if (c == "\"") str = 0; else buf = buf c; continue }
            if (c == "\"") { str = 1; buf = ""; continue }
            if (c == ":") { if (depth == 1 && buf == "projects") arm = 1; if (inproj && depth == 2) n++; buf = ""; continue }
            if (c == "{") { depth++; if (arm && depth == 2) { inproj = 1; arm = 0 } continue }
            if (c == "}") { if (inproj && depth == 2) inproj = 0; depth--; continue }
            if (c == "," ) { buf = ""; continue }
          } }
        END { print (n ? n : "unknown") }'
    elif find . -name project.json -not -path '*/node_modules/*' 2>/dev/null | grep -q .; then
      find . -name project.json -not -path '*/node_modules/*' | awk 'END { print (NR ? NR : "unknown") }'
    else
      echo "unknown"
    fi
    ;;
  list-mod)
    prep
    echo "## NgModule（ファイル<TAB>行）"
    awk -F'\t' '$3 ~ /@NgModule[ \t]*\(/ { print $1 "\t" $2 }' "$TS"
    echo "## standalone の部品（ファイル）"
    awk -F'\t' '$3 ~ /standalone[ \t]*:[ \t]*true/ { print $1 }' "$TS" | sort -u
    echo "## ルート定義のファイル"
    route_files
    ;;
  stack)
    prep
    ver=$(grep -oE '"@angular/core"[[:space:]]*:[[:space:]]*"[^"]+"' package.json 2>/dev/null | head -1 | sed -E 's/.*:[[:space:]]*"//; s/"$//')
    inst=$(grep -oE '"version"[[:space:]]*:[[:space:]]*"[^"]+"' node_modules/@angular/core/package.json 2>/dev/null | head -1 | sed -E 's/.*:[[:space:]]*"//; s/"$//')
    echo "@angular/core (package.json): ${ver:-none}"
    echo "@angular/core (installed): ${inst:-not installed}"
    echo "NgModule: $(awk -F'\t' '$3 ~ /@NgModule[ \t]*\(/' "$TS" | wc -l | tr -d ' ')"
    echo "@Component: $(component_files | wc -l | tr -d ' ')"
    echo "standalone: true: $(awk -F'\t' '$3 ~ /standalone[ \t]*:[ \t]*true/' "$TS" | wc -l | tr -d ' ')"
    echo "route files: $(route_files | wc -l | tr -d ' ')"
    echo "loadChildren: $(awk -F'\t' '$3 ~ /loadChildren[ \t]*:/' "$TS" | wc -l | tr -d ' ') / loadComponent: $(awk -F'\t' '$3 ~ /loadComponent[ \t]*:/' "$TS" | wc -l | tr -d ' ')"
    echo "*ngIf/*ngFor templates: $(cat "$HTML" | tr '\n' '\0' | xargs -0 -r grep -lE '\*ng(If|For)' 2>/dev/null | wc -l | tr -d ' ') / @if/@for templates: $(cat "$HTML" | tr '\n' '\0' | xargs -0 -r grep -lE '@(if|for)[[:space:]]*\(' 2>/dev/null | wc -l | tr -d ' ')"
    ;;
  scope)
    list_files ts | awk -F/ '{ d = (NF > 3 ? $2 "/" $3 "/" $4 : $2); n[d]++ } END { for (d in n) print n[d] "\t" d }' | sort -rn
    ;;
  # 識別子の抽出（G-IDENT 用。GP-20 ルール5 / FB-11）。出力を 01-code-graph/identifiers/<種別>.txt に保存する。
  idents-endpoint)
    # 基点をフィールド・定数に持つ URL（`${this.playerUrl}/next`）は、同じファイルの代入
    # （`this.playerUrl = `${base}/me/player``）を 1 段だけ展開してから綴りに直す（落とし穴 5。実測 angular-spotify: 9 件）。
    prep
    awk -F'\t' '{ s = $3
        while (match(s, /(this\.)?[A-Za-z_$][A-Za-z0-9_$]*[ \t]*(:[ \t]*string[ \t]*)?=[ \t]*["\047`][^"\047`]*["\047`]/)) {
          m = substr(s, RSTART, RLENGTH); s = substr(s, RSTART + RLENGTH)
          n = m; sub(/^this\./, "", n); sub(/[ \t:=].*/, "", n)
          v = m; sub(/^[^=]*=[ \t]*["\047`]/, "", v); sub(/["\047`]$/, "", v)
          print $1 "\t" n "\t" v } }' "$TS" > "$TMPD/assign"
    bnd_a | awk -F'\t' 'FILENAME == A { val[$1 SUBSEP $2] = $3; next }
      { f = $1; sub(/:[0-9]+$/, "", f); u = $3
        if (match(u, /^\$\{(this\.)?[A-Za-z_$][A-Za-z0-9_$]*\}/)) {
          n = substr(u, RSTART + 2, RLENGTH - 3); sub(/^this\./, "", n)
          if ((f SUBSEP n) in val) u = val[f SUBSEP n] substr(u, RLENGTH + 1)
        }
        print u }' A="$TMPD/assign" "$TMPD/assign" - | norm_path | sort -u
    ;;
  idents-route)
    prep; routes_tsv | awk -F'\t' '$3 == "path" && $4 != "" && $4 != "**" { print $4 }' | sort -u
    ;;
  idents-component)
    ep_a | grep -v '^unresolved:' | while read -r f; do
      awk -F'\t' -v P="$f" '$1 == P' "$TS" | awk -F'\t' '
        /@Component[ \t]*\(/ { want = 1 }
        want && match($3, /class[ \t]+[A-Za-z_$][A-Za-z0-9_$]*/) { m = substr($3, RSTART, RLENGTH); sub(/class[ \t]+/, "", m); print m; want = 0 }'
    done | sort -u
    ;;
  idents-table)
    # 画面側に DB の表は無い。持続するデータの名前として、ブラウザの保存域（localStorage / sessionStorage）の
    # キーを出す（`.getItem('k')`・`.setItem('k', …)`・`.removeItem('k')`・`['k']`。`${…}` を含むキーは綴りが決まらないので除く。無ければ空）
    prep
    awk -F'\t' '{ s = $3
        while (match(s, /(local|session)Storage([ \t]*\.[ \t]*(get|set|remove)Item[ \t]*\(|\[)[ \t]*["\047`][^"\047`]+["\047`]/)) {
          m = substr(s, RSTART, RLENGTH); s = substr(s, RSTART + RLENGTH)
          sub(/^[^"\047`]*["\047`]/, "", m); sub(/["\047`]$/, "", m)
          if (index(m, "${") == 0) print m } }' "$TS" | sort -u
    ;;
  *)
    echo "Usage: $0 {ep|bnd|mod|list-ep|list-bnd|list-mod|ep-diff|bnd-diff|list-routes|list-ext|stack|scope|idents-endpoint|idents-route|idents-component|idents-table} <source-path>" >&2
    exit 2
    ;;
esac
