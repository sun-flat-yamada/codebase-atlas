# Playbook: `angular-typescript`

TypeScript ＋ Angular の SPA（Angular CLI または Nx のワークスペース）を対象とする Playbook。
Angular CLI 6 以降（`angular.json`）・Nx の Angular 6〜21 の、NgModule 方式と standalone 方式の両方を読む（実測は 12・17・21）。
実測検証: RealWorld の Angular 版（Angular 12.2.17 / 17.2.1 / 21.2.12 の 3 断面）・angular-spotify（Angular 12.1.1・Nx）（2026-12-02）。

## 対象スタック

- **言語/実行基盤**: TypeScript / ブラウザで動く Angular（Angular 6〜21）。ビルドは Angular CLI（`angular.json`）か Nx（`workspace.json` / `project.json`）
- **エントリポイント**: ルーターが表示する画面の部品（`RouterModule.forRoot/forChild` または `provideRouter` のルート定義）、ダイアログ等の動的に生成する部品、起動の部品（`main.ts`）
- **外部境界**: `HttpClient` による REST の呼び出し（直接、または URL を受け取る自前のラッパー経由）、fetch・WebSocket・Web Storage・IndexedDB 等
- **バックエンドは対象外**: サーバー側（Java / .NET / Node.js 等）は別の Playbook と併用する（下記）

## 適用判定（この Playbook を選ぶべきか）

```bash
grep -E '"@angular/core"' <source>/package.json                     # 1 件
ls <source>/angular.json <source>/workspace.json <source>/nx.json 2>/dev/null   # どれか 1 つ以上
bash playbooks/angular-typescript/gate-snippets.sh stack <source>   # Angular の版・NgModule / standalone・ルーターの書き方
```

- ✅ **該当**: 上の 2 つがどちらもある
- ❌ **非該当**:
  - AngularJS（1.x。`angular.module(...)`・`$http`・`ng-controller`）→ **未対応**（部品・ルート・HTTP の書き方が全く違う。`--playbook` を省略し、`enumeration.md` を自分で埋める）
  - Angular 2〜5（`.angular-cli.json`・`@angular/http` の `Http`）→ **未対応**（`mod` が `unknown` になり、`Http` の呼び出しを経路A・B のどちらも読まない。
    `Http` を `HttpClient` と同じに数えたいなら、`gate-snippets.sh` を写して `fields_of` の型に `Http` を足す）
  - React / Vue / Svelte の SPA → 未対応（同上）
  - フロントエンドとサーバーが同じリポジトリにある場合は、サーバー側の Playbook を主、この Playbook を従にして併用する
    （`--playbook java-jaxrs-jpa --playbook angular-typescript`）。**REST の操作はサーバー側の EP が正本**で、この Playbook の BND（呼び出し）は
    「どの画面がどの操作を呼ぶか」の辺として突き合わせる（同じ操作を EP と BND の両方でノードにしない）

**Angular の版は数え方を変えない**（版で変わるのは登録手段だけで、役割は同じ。`enumeration.md` の「目印の系統」）。
ただし仕様の書き方は版で変わる（`spec-appendix.md` の「版による書き分け」）。

## 構成（init.sh が配置する先）

| ファイル | 役割 | プロジェクトへのコピー先 |
|---------|------|----------------------|
| `enumeration.md` | **最重要。** 独立ソース表 ＋ 走査の落とし穴（実測） | `01-code-graph/enumeration.md` |
| `practices.md` | ドメイン知見（`DP-angular-typescript-N`） | `docs/knowledge/practices.md` |
| `spec-appendix.md` | 29148 章立てへの追補（画面とルート・状態と変更検知・HTTP とインターセプター・版による書き分け） | `../specs/_appendix-angular-typescript.md` |
| `gate-snippets.sh` | 列挙コマンド（`ep`/`bnd`/`mod`、`ep-diff`/`bnd-diff` の 2 経路突合、`list-routes`/`list-ext`/`list-mod`/`stack`/`scope`、`idents-*`） | `03-audit/gate-snippets.sh` |

`gate-snippets.sh` は bash ＋ awk / grep / sed / find / xargs のみで動く（Node.js も `npm install` も要求しない。解析対象の `node_modules` が無くても数えられる）。
`ep-diff`（経路B）は部品ごとに全ファイルを読むので、部品の数の 2 乗に近い時間がかかる（合成した 1000 部品で約 25 秒）。数千の部品を持つ Nx のリポジトリでは数分かかる。
パスに空白を含むファイルは読み違える（ルート定義・部品のファイルを空白で区切って回すため）。

## 利用者が明示的に判断すべき項目（このスタック固有）

- **e2e のプロジェクトと Nx のライブラリを MOD にどう数えるか（Phase 1）。** `mod` は `projects` の項目を全部数える（Angular 12 の CLI は e2e も 1 プロジェクト）。
  Nx は数十のライブラリになるので、機能単位に集約するなら集約前の数を独立ソース欄に書き、ADR で処分する。
- **生成した API クライアントを分母に含めるか（Phase 0）。** 含めないなら生成元の OpenAPI 文書を BND の分母にし、生成コードを `SCAN_EXCLUDE` で外す（落とし穴 7）。
- **動的に生成する部品（ダイアログ・モーダル）を画面として仕様化するか。** `ep-diff` の「経路B のみ」に出る。仕様化しないなら ADR で処分する。
- **サーバー側と同じリポジトリか。** 同じなら Playbook を併用し、REST の操作をどちらのノードにするかを Phase 1 で決める（上記）。
- **画面の状態の持ち方**（コンポーネントのフィールド・RxJS の Subject・NgRx 等のストア・signals）。仕様の behavior の章の書き方が変わる（`practices.md` DP-angular-typescript-3）。
