# 列挙の独立ソース表（angular-typescript / GP-105）

<!--
Playbook が提供する「分母の定義」。init.sh が `spec-extraction/01-code-graph/enumeration.md` へ配置する。
汎用手順書（pipeline-procedure）は「この表に従う」と抽象で書き、具体はここに置く（P6）。
下記のコマンドと件数は RealWorld の Angular 版（Angular 12.2.17 / 17.2.1 / 21.2.12 の 3 断面）と
angular-spotify（Angular 12.1.1・Nx の 73 プロジェクト）で実測検証済み（2026-12-02）。
-->

- **対象スタック**: TypeScript ＋ Angular 2〜21 の SPA（Angular CLI または Nx のワークスペース）。
  NgModule 方式（Angular 14 以前の主流）と standalone 方式（15 以降。19 から既定）の両方、
  ルーターは `RouterModule.forRoot/forChild` と `provideRouter` の両方、HTTP は `HttpClient`（直接・自前のラッパー経由）
- **適用判定**: `grep -lE '"@angular/core"' <src>/package.json` が 1 件、かつ `ls <src>/angular.json <src>/workspace.json <src>/nx.json` のどれかがある

## 独立ソース表（ノード種別ごとの分母）

| ノード種別 | 独立ソース（分母） | 全走査コマンド | 突合の等式 |
|-----------|-----------------|--------------|-----------|
| NODE-MOD | `angular.json`（Nx は `workspace.json` / `project.json`）の `projects` の項目 | `bash 03-audit/gate-snippets.sh mod <src>` | プロジェクト数 = MOD ノード数（アプリ・ライブラリ。e2e のプロジェクトは ADR で処分） |
| NODE-MOD（内部構造） | `@NgModule` のクラス ＋ standalone の部品 ＋ ルート定義のファイル | `bash 03-audit/gate-snippets.sh list-mod <src>` | — （仕様の modules の章立ての材料。分母ではない） |
| NODE-EP（画面） | **ルート定義が指す画面の部品**（`component:` のクラス・`loadComponent:` の import 先。ファイル単位で一意） | `bash 03-audit/gate-snippets.sh ep <src>` | 画面の部品のファイル数 = EP（画面）ノード数 |
| NODE-EP（起動） | `bootstrapModule` / `bootstrapApplication` を呼ぶファイル（`main.ts`） | `grep -rlE 'bootstrap(Module\|Application)[[:space:]]*\(' <src> --include='*.ts'` | アプリのプロジェクト数と一致 |
| NODE-BND（REST） | **パスの文字列を第 1 引数に渡す HTTP の呼び出し**（`get/post/put/patch/delete/head/options/jsonp/request`） | `bash 03-audit/gate-snippets.sh bnd <src>` | 呼び出しの箇所数 = BND（REST）の呼び出し。操作（動詞 ＋ パス）は `idents-endpoint` で一意化 |
| NODE-BND（その他） | `fetch`・WebSocket・EventSource・XMLHttpRequest・Web Storage・IndexedDB・`postMessage`・Cookie・Worker | `bash 03-audit/gate-snippets.sh list-ext <src>` | — （種別ごとに BND ノードを立てる） |

## 目印の系統（1 目印で数え切れるかの判定。GP-2 ルール8 / FB-9）

<!--
系統は**役割を表す型**で括る（登録手段は同一系統内の 1 経路にすぎない）。
下表は上記 4 断面の実測に基づく。系統が 1 つに見えても根拠欄は必ず埋める。
-->

| ノード種別 | 目印の系統（役割で括る。複数あれば全部列挙） | 単一系統である根拠 / 系統間の重複の扱い |
|-----------|------------------------------------|--------------------------------|
| NODE-EP | ① ルーターが表示する画面の部品（登録手段: `component:` のクラス参照・`loadComponent:` の import・`loadChildren:` の先のモジュールが持つ子ルート）② 動的に生成される画面の部品（ダイアログ・モーダル・`ViewContainerRef.createComponent`・`nzContent` 等のライブラリの引数）③ 起動の部品（`bootstrap:` / `bootstrapApplication`） | **3 系統。単一ではない。** ①の登録手段は版で変わる（Angular 12: `component:` ＋ `loadChildren` の先の routing module／17 以降: `loadComponent`）——**登録手段を系統にしない**（同じ画面が 2 つの書き方で現れる）。②は実測 angular-spotify で 1 件（`nzContent: UnauthorizedModalComponent`）。重複は**部品のファイルのパスで `comm`** を取る |
| NODE-BND | ① `HttpClient` を直接呼ぶ ② URL を引数で受け取って `HttpClient` に渡す自前のラッパー（`ApiService.get(path)`）を呼ぶ ③ HTTP 以外の外部境界（fetch・WebSocket・Web Storage 等） | **3 系統。** ①と②は同じ役割（REST の呼び出し）だが受け手の型が違い、片方だけを数えると漏れる（実測: Angular 12 版は全 17 件が②で、`this.http.*` を数えると 0 件）。重複は**呼び出しの `path:line` で `comm`** を取る。③は呼び出しの形が全く違うので `list-ext` で別に数える |

> **分母は 2 経路で計算して突合する。**下の「分母の 2 経路突合」表が正本（機械検査あり）。
> **件数が一致しても集合が一致しているとは限らない**——`ep-diff` / `bnd-diff` が要素（ファイル・`path:line`）の差分を出す。

## 分母の 2 経路突合（GP-2 ルール8-4 / ルール9。実数は Phase 1 で埋める）

<!--
【なぜ 2 経路か】単一経路で数えた合算値は**検算できない**。系統ごとの件数を足しただけでは、
系統の定義そのものが漏れていても気づけない。**独立に計算できる別経路**と突き合わせて初めて検算される。
【件数一致 ≠ 集合一致】ルール9。要素単位で突き合わせる（`comm -3` / `diff`）。`*-diff` サブコマンドが要素を出す。
差分が 0 件なら「0 件」と書く——空欄は「測っていない」と区別できない。
【定義は Playbook が提供・実数は解析対象ごと】下表の定義列はこのスタックの実測に基づく。
`gates.sh` の `G-ENUM-SOURCE` が定義・実数・差分の記入を検査する（`phase1` の完了条件）。
【列順の理由】**数値と差分を末尾に固めてある**。定義欄に `|` が入ると前から数えた列がずれるため、
検査は末尾から数えている。
【表の中にパイプを書かない】`\|` とエスケープしても表の解析では分割される（実測）。
とくに**差分欄にコマンドをそのまま貼らない**——**差分欄には結果（要素名の列挙）だけ**を書く。
-->

| ノード種別 | 経路A の定義 | 経路B の定義 | 経路A 実数 | 経路B 実数 | 要素差分（`comm -3` の出力。無ければ「0 件」） |
|-----------|------------|------------|----------|----------|--------------------------------|
| NODE-EP | **ルート定義が指す部品**: `component:` のクラスと `loadComponent:` の import 先を解いたファイル（`ep-diff` 経路A） | **どこにも埋め込まれない部品**: 選択子の要素名が自分以外のテンプレート（`.html` とインラインの `template`）に現れない `@Component`（`ep-diff` 経路B） | `<数値>` | `<数値>` | `<0 件 ／ 差分 N 件: ファイルを全件（動的生成・起動の部品・死蔵・ルート定義から指されつつ埋め込まれもする部品の別）>` |
| NODE-BND | **パスを名指しする呼び出し**: 第 1 引数が `/` を含む文字列・テンプレート文字列の HTTP 動詞の呼び出し（`bnd-diff` 経路A） | **HTTP の型の受け手の呼び出し**: `HttpClient` と URL を受け取るラッパーの型を持つフィールド・`inject()` の変数に対する動詞の呼び出し（`bnd-diff` 経路B） | `<数値>` | `<数値>` | `<0 件 ／ 差分 N 件: path:line を全件（ラッパーの内部・URL をフィールドや連結で作る・HTTP 以外の .get の別）>` |

- **経路B のみの部品（NODE-EP）は分母から外さない。** ダイアログ・モーダルは画面として仕様化する（実測 angular-spotify: `UnauthorizedModalComponent`）。
  どこからも使われない部品（実測: `WorkInProgressComponent` は宣言・export だけ）は死蔵として ADR で処分する。
- **経路B のみの呼び出し（NODE-BND）は、ラッパーの内部なら REST の操作ではない**（実測 Angular 12 版: `ApiService` の 4 件）。
  URL をフィールドに持つ呼び出し（実測 angular-spotify: `this.http.put(this.playerUrl, ...)`）は REST の操作なので BND に足す。

## 識別子の抽出（「実装できる粒度」の突合。GP-20 ルール5 / FB-11）

<!--
出力を `01-code-graph/identifiers/<種別>.txt`（1 行 1 識別子）に保存する。
`G-IDENT` が `specs/` 本文との差集合を自分で計算する（件数一致の自己申告では代替できない）。
SPA の仕様は「画面がどの API をどう呼ぶか」が中核で、パスと画面の部品名が本文に無ければ再実装できない。
-->

| 種別（ファイル名） | 仕様本文に実在すべき識別子 | 抽出コマンド |
|-----------------|----------------------|-----------|
| `endpoint` | **API のパス**（`/articles/{slug}/comments`。テンプレート文字列の `${a.b}` は `{b}` に、基点の `${environment.apiUrl}` は外す） | `bash 03-audit/gate-snippets.sh idents-endpoint <src>` |
| `route` | **ルートのパス**（`article/:slug`・`login`。空のパスとワイルドカード `**` は除く） | `bash 03-audit/gate-snippets.sh idents-route <src>` |
| `component` | **画面の部品のクラス名**（`ArticleComponent`。ルート定義が指すもの） | `bash 03-audit/gate-snippets.sh idents-component <src>` |
| `table` | **ブラウザの保存域のキー**（`localStorage` / `sessionStorage` の `getItem`・`setItem`・`removeItem`・`['k']` の文字列。画面側に DB の表は無いので、持続するデータの名前をこれで代える。`${…}` を含むキーは綴りが決まらないので除く。無ければ空） | `bash 03-audit/gate-snippets.sh idents-table <src>` |

> **パス変数の綴りはコードの変数名になる**（`/articles/{slug}`・`/articles/{articleSlug}/comments/{commentId}`）。
> 仕様の本文にこの綴りで書く（`G-IDENT` は記号入りの識別子を部分一致で探す）。

## 走査の落とし穴（このスタック固有。すべて実測で確認済み）

番号は `gate-snippets.sh` のコメントと対応する（「落とし穴 N」で検索できる）。

1. **テスト・型定義・生成物を数えない。** `*.spec.ts`・`*.test.ts`・`*.e2e.ts`・`*.cy.ts`・`*.stories.ts`・`*.mock.ts`・`*.d.ts`・`e2e/`・`cypress/`・`playwright/`・
   `mocks/`・`__mocks__/`・`.storybook/`・`node_modules`・`dist`・`.angular`・`coverage` を外す。
   外さないとテストの中の `this.http.get('/x')`（`HttpTestingController` の期待値）・`TestBed` のルート定義・Storybook の `RouterModule.forRoot([])`・
   MSW のモック（`http.get('/api/...')`）が分母に入る。`mocks/` を本番でも使う（デモ用のインメモリ API 等）なら、その旨を ADR に書いて仕様に含める。
2. **注釈と文字列。** `https://` の `//` を注釈と読むと URL が消える。`gate-snippets.sh` は文字列（`'` `"` `` ` ``）の中を注釈と読まない。
   コメントアウトしたルート・呼び出しは数えない。
3. **呼び出しが行をまたぐ。** `return this.http\n  .post<{ user: User }>("/users/login", ...)` のように受け手と動詞が別の行にある
   （実測: 行頭が `.動詞(` の呼び出しが Angular 12 版 4・17 版 11・21 版 5・angular-spotify 2 件）。動詞の括弧で行が終わり、パスが次の行にある書き方もある。どちらも読む。
4. **HTTP を呼ぶ業務のサービスはラッパーではない。** `HttpClient` を使うクラスを全部「HTTP の型」にすると、画面の部品が呼ぶ
   `articleService.get(slug)` まで HTTP 呼び出しに数える（最初の版で Angular 17 / 21 版に 7 件の偽陽性）。
   **ラッパー＝自分の `HttpClient` 呼び出しの第 1 引数にパスの文字列が無いクラス**（URL を引数で受け取る）とした。インターセプターは外す。
5. **パスの綴り。** テンプレート文字列の基点（`${environment.api_url}${path}`・`${this.appConfig.baseURL}/me/player`）・
   連結（`'/articles/' + slug`・`'/users' + route`・基点が先の `environment.apiUrl + '/x'`）・条件で選ぶパス（`'/articles' + (feed ? '/feed' : '')`）は、静的に全体が決まらない。
   基点の式に連結する書き方は、経路A が基点を外した文字列の部分を読む。区切りの `'/'` だけ（`this.endpoint + '/' + id`）はパスの名指しとみなさない（ラッパーの内部。落とし穴 11）。
   `idents-endpoint` は同じファイルの代入（`this.playerUrl = `...``）を 1 段だけ展開する（実測 angular-spotify: `/next` → `/me/player/next` ほか 9 件）。
   **連結と条件で作るパスは文字列の部分しか出ない**（実測 RealWorld: `/articles/feed`・`/users/login`（Angular 12 版）が出ない）。
   `list-bnd` の第 3 列（第 1 引数の文字列）が `/` で終わるもの・短すぎるものは、その行を読んで仕様に完全なパスを書く。
6. **Nx のワークスペース。** `angular.json` / `workspace.json` の `projects` の値が、オブジェクトではなく `project.json` の場所の文字列のことがある
   （実測 angular-spotify: 73 件すべて）。`mod` は両方を数える。ライブラリ（`libs/`）が 70 件を超えるので、MOD は**アプリ・機能のライブラリに集約**し、
   集約前の数を実行記録の独立ソース欄に書く（GP-2 ルール8-7）。
7. **生成した API クライアント。** OpenAPI Generator / ng-openapi-gen 等で生成した `api/` のサービスは、パスを `${this.configuration.basePath}${localVarPath}`
   のように変数で組み立てるため、経路A に出ず経路B（ラッパー扱い）に大量に出る。**生成元の OpenAPI 文書を BND の分母にし**、生成コードは
   `SCAN_EXCLUDE='^\./src/app/api/'` の形で外して ADR で処分する。
8. **選択子の形。** 属性の選択子（`[appHighlight]`・ディレクティブ）と、複数の選択子（`'app-a, [app-a]'`）がある。属性だけの選択子の部品は
   既存の要素に付くので「埋め込まれる」とみなす。選択子の無い部品は埋め込めないので経路B に入る（ルート専用の部品に多い）。
9. **standalone の印。** Angular 19 から `standalone: true` を書かないのが既定（実測 Angular 21 版: 18 部品のうち印のあるものは 3）。
   `stack` の `standalone: true` の数で NgModule 方式か standalone 方式かを判断しない——`@NgModule` の数（Angular 21 版: 0）で判断する。
10. **`loadChildren` の書き方。** Angular 7 以前は文字列（`'./a/a.module#AModule'`）、8 以降は `() => import('./a/a.module').then(m => m.AModule)`、
    standalone では `() => import('./a.routes')` でルートの配列を返す。`list-routes` はどれも import 先として出す。先のファイルにある子ルートは
    そのファイルがルート定義のファイルとして読まれる。型を書かない配列も、`routes = [`（名前の末尾が routes）と `satisfies Routes` は読む。
    **それ以外の名前で型も書かない配列**（`export default [ ... ]`・`const appPaths = [`）はルート定義のファイルと認識されないので、
    `ep` が `unknown` または少なすぎるときは `list-routes` の `loadChildren` の先と `provideRouter(...)` の引数を開いて確かめる。
11. **パスを受け取るラッパーのメソッド名は動詞とは限らない。** `ApiService.getList(path)`・`create(path, body)` や、総称の CRUD の基底クラス
    （`CrudService<T>` が `this.http.get(this.endpoint)`、派生が `super(http, '/api/orders')`）は、経路A にも経路B にも**呼ぶ側の操作が出ない**。
    `bnd-diff` の「経路B のみ」に出るラッパーの内部の行は、REST の操作ではないが**消してよい行でもない**——そのラッパー（と基底クラス）のメソッドを
    呼ぶ側を `grep` で追い、パスの文字列（`'/items'`・`super(..., '/api/orders')`）を BND に足す。足した数と追った方法を実行記録の差分欄に書く。
12. **`httpResource`（Angular 19.2 以降）。** 受け手を持たない関数の呼び出し（`httpResource(() => `/api/users/${id()}`)`）で、`HttpClient` を経由するが
    `.get(` の形をとらない。経路A は第 1 引数（URL を返す関数か文字列）を、経路B は呼び出しの箇所すべてを読む（動詞は `resource` と出す）。

### 作成時の検証記録（このファイルのコマンドを OSS で走らせた結果。プロジェクトの実行記録ではない）

| 対象 | MOD | 画面（経路A / 経路B） | REST 呼び出し（経路A / 経路B） | API のパス（一意） | その他の境界 | 備考 |
|---|---|---|---|---|---|---|
| RealWorld Angular 12.2.17 | 2（アプリ ＋ e2e） | 8 / 8（差分 0） | 17 / 21（B のみ 4＝`ApiService` の内部） | 7 | Web Storage 1 | NgModule 16・routing module 7・`loadChildren` 4・TSLint・Protractor・Karma |
| RealWorld Angular 17.2.1 | 1 | 8 / 8（差分 0） | 18 / 18（差分 0） | 10 | Web Storage 1 | standalone・`loadComponent` 9・`HttpClient` を直接 |
| RealWorld Angular 21.2.12 | 1 | 8 / 8（差分 0） | 18 / 18（差分 0） | 10 | Web Storage 1 | `provideRouter`・`*.routes.ts`・`inject()`・`@if`/`@for`・Vitest |
| angular-spotify（Angular 12.1.1・Nx） | 73 | 12 / 14（B のみ 2＝`nzContent` のモーダル・死蔵の部品） | 23 / 24（B のみ 1＝URL をフィールドに持つ `put`） | 23 | Web Storage 5 | `project.json` 73・NgModule 55・`loadChildren` 13・Jest |

### 逆引き索引の分母（`SOURCE_EXCLUDE`）

`gate-config.env` の `SOURCE_EXCLUDE`（POSIX ERE）は、逆引き索引（`GP-4` ルール7〜8）が
**引用を実ファイルへ解決するときの分母**から除くパスを決める。**Phase 0 で設定する。**

```sh
# ビルド出力・Angular のキャッシュ・テスト結果を除く（この Playbook の列挙と同じ除外にそろえる）
SOURCE_EXCLUDE='(^|/)(node_modules|dist|\.angular|coverage|out-tsc)/'
```

**入れないとどうなるか**: `dist/` に同名の `main.js` や部品のファイルが並び、basename の引用が「候補複数」で解決できなくなる。
`SCAN_EXCLUDE` に入れたディレクトリ（生成した API クライアント等）も `SOURCE_EXCLUDE` にそろえる。

**値は必ず引用符で囲む**（囲まないと `gate-config.env` が bash の構文エラーになり `gates.sh` が中断する）。

## 実行記録（Phase 1 で埋める。Phase 4 で再実行して突合する）

<!--
【「独立ソースの実数」は**集約前**の実数を書く（GP-2 ルール8-7）】
役割で束ねてノード登録する場合（例: Nx の 73 プロジェクトを 12 の機能にまとめる）、
**独立ソース側には 73 を書き、ノード登録数に 12 を書く**。集約はここで差分として現れる。
集約した数をそのまま独立ソース欄に書くと差分が 0 になり、**粒度の粗さが記録から消える**。
差分に説明があるだけでは完了にしない——**完了を宣言する前に差分には ADR 参照が必要**である
（説明＝観察／ADR＝決定。決定のない粒度で完了させない。分母の粒度の処分は `G-ENUM-SOURCE` が検査する）。
-->

| ノード種別 | 独立ソースの実数 | ノード登録数 | 差分の説明 | 実行日 |
|-----------|--------------|-----------|----------|-------|
| NODE-MOD | `<N>` | `<M>` | `<差分がある場合は全件の理由。e2e のプロジェクト・Nx のライブラリの集約を明示>` | `<YYYY-MM-DD>` |
| NODE-EP | `<N>` | `<M>` | `<同上。動的生成の部品・死蔵の部品を明示>` | `<YYYY-MM-DD>` |
| NODE-BND | `<N>` | `<M>` | `<同上。ラッパーの内部・生成した API クライアントの除外を明示>` | `<YYYY-MM-DD>` |

> **差分を「だいたい合っている」で閉じない。** 1 件でも説明できない差があれば列挙が不完全である
> （FB-1: 狙い撃ち grep で 48 ファイルを丸ごと見落とし、reconciliation は取りこぼしゼロと出た）。
