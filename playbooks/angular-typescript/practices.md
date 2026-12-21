# ドメイン知見（`DP-angular-typescript-N`）

TypeScript ＋ Angular の SPA（Angular 2〜21、Angular CLI / Nx）に固有の知見。
汎用知見（言語・スタックを問わないもの）はフレームワーク正本の `pipeline.md`（GP-N）/ `playbook.md`（SB-N）に属する。
実測値は OSS 2 件 4 断面（RealWorld の Angular 版 12.2.17 / 17.2.1 / 21.2.12・angular-spotify 12.1.1）。

<!--
【ID 規約】`DP-angular-typescript-N`。ドメイン名を含めて構成上一意にする（GP-9 の永続 ID 原則）。
【追記ルール】末尾の `## DP-angular-typescript-5: 構成で変わる枝は、ビルドの設定から取り出した定数の表で決め、決められない枝は UNKNOWN にする

### 目的
Angular の `environment.*.ts` の差し替え（`angular.json` の `fileReplacements`）や、Vite・webpack の `define`・Bun の `--define` は、
ビルドの構成ごとに `if (environment.production)` のような枝の片方を通らなくする。コードを読んだだけでは、どちらの枝が
どの構成で通るかは分からない。構成ビュー（`docs/designs/configuration-views.md`）は、この判定を決定的なプログラムに任せる。

### ルール
1. 構成ごとに `python3 tools/atlas_tsconst.py extract` で定数の表を作る。Angular は `--angular angular.json --project <名前>
   --configuration <構成>`、Vite は `--vite`、webpack は `--webpack`、Bun は `--bun package.json --script <名前>`。
   どれにも当たらない置き換え（独自のビルドスクリプトなど）は `--define KEY=VALUE` で渡し、渡した根拠をセットアップの記録に書く。
2. 表の `unknown`（値が式で書かれた定数）は人に確認する。値が構成で固定なら `--define` で渡し直す。
3. `python3 tools/atlas_view.py ts-build` で構成ごとの正本を作り、`presence` で重ねる（C・C++ と同じ。`G-PRESENCE`・`G-NEVER-BUILT` が効く）。
4. `unknown.json` の `files` に入ったファイルは、その構成では通る・通らないを言わない。`conditions` の理由（ローカルの同名・
   型の変換・波括弧の無い枝など）を見て、直せるもの（`--define` の追加）だけを直す。

### チェック方法
- `ts-build` の終了コードが 0（決められないファイルが無い）か、1 のときは `unknown.json` の `conditions` がすべて説明できる。
- `environment` を `import` していないファイル（同じ名前のローカル変数）の枝は決めない。表の `imports` は `import { environment } from`
  で差し替え元のファイルに結び付いたものだけに効く。パスの別名（`@env/environment`）で読んでいるものは UNKNOWN になる。

### アンチパターン
- `environment.prod.ts` の値だけを見て、すべての構成の仕様を書く。
- 三項演算子やテンプレートの `*ngIf`・`@if` による出し分けまで、この表で決まったものとして扱う（決めるのは `if` 文の波括弧の枝だけ）。

<!-- ENTRIES END -->` の直前に挿入。連番・番号の再利用禁止。
節構成: `### 目的` / `### ルール` / `### チェック方法` / `### アンチパターン`（任意で `### 実例`）。
サマリ表に行を追加する。汎用化できる知見はフレームワークへ還元する（dev/backport-procedure.md）。
-->

## サマリ

| ID | タイトル | 一言 |
|----|---------|------|
| DP-angular-typescript-1 | 画面は「ルート定義が指す部品」と「どこにも埋め込まれない部品」の 2 経路で数える | 部品の数は画面の数ではない。ルートの数も画面の数ではない（同じ部品が複数のルートに出る） |
| DP-angular-typescript-2 | REST の呼び出しは HttpClient の直接呼び出しとラッパー経由の両方を数え、ラッパーの内部を操作に数えない | Angular 12 の RealWorld は全 17 件がラッパー経由で、`this.http.*` を数えると 0 件 |
| DP-angular-typescript-3 | 画面の振る舞いは状態の持ち方（フィールド・RxJS・ストア・signals）を先に決めてから書く | 同じ画面でも状態の持ち方で「遷移の契機」の書き場所が変わる |
| DP-angular-typescript-4 | 版は Phase 0 で固定し、仕様の振る舞いを版の API 名に依存させない | Angular 12 の対象に Angular 17 の書き方で rebuild の指示を書くと、そのまま実装できない |
| DP-angular-typescript-5 | 構成で変わる枝は、ビルドの設定から取り出した定数の表で決め、決められない枝は UNKNOWN にする | `environment.production` の枝を読んだだけで書くと、本番で通らない処理を仕様に入れる |

---

## DP-angular-typescript-1: 画面は「ルート定義が指す部品」と「どこにも埋め込まれない部品」の 2 経路で数える

### 目的
Angular の `@Component` は画面の部品と、画面に埋め込む小さな部品（ボタン・一覧の行）を区別しない。ルートの数も画面の数ではない
（`editor` と `editor/:slug` が同じ `EditorComponent` を表示する。空のパスの子ルート・リダイレクト・`loadChildren` の中継がある）。
画面の分母を「ルート定義が指す部品」と「どこにも埋め込まれない部品」の 2 経路で取り、差分を 1 件ずつ説明する。

### ルール
1. **経路A**: ルート定義（`Routes` の型・`RouterModule.forRoot/forChild`・`provideRouter`）の `component:` と `loadComponent:` が指す部品を、ファイル単位で一意にする。
2. **経路B**: 選択子の要素名が自分以外のテンプレート（`.html` とインラインの `template`）に現れない `@Component`。起動の部品は `index.html` に現れるので外れる。
3. **経路B のみ**は、動的に生成する部品（ダイアログ・モーダル。画面として仕様化する）か死蔵（ADR で処分）。**経路A のみ**は、ルートからも指され、
   どこかに埋め込まれてもいる部品（両方の使われ方を仕様に書く）か、クラス名を解決できなかったもの（`unresolved:`）。
4. 画面のノードは部品で立て、ルートのパス（複数あれば全部）は画面のノードの属性に書く。

### チェック方法
```bash
bash 03-audit/gate-snippets.sh ep-diff <src>      # 経路A のみ / 経路B のみ / 両方の件数
bash 03-audit/gate-snippets.sh list-routes <src>  # ルート定義の項目（path・component・loadComponent・loadChildren・redirectTo・guard）
```

### 実例
- RealWorld（Angular 12 / 17 / 21 の 3 断面）: どれも 8 / 8 で差分 0。ルートの項目は 10〜11 で、`editor` と `editor/:slug`・`login` と `register` が同じ部品を指す。
- angular-spotify: 12 / 14。経路B のみの 2 件は `nzContent: UnauthorizedModalComponent`（ストアから開くモーダル）と、宣言・export だけの `WorkInProgressComponent`（死蔵）。

### アンチパターン
- `@Component` の数（RealWorld: 18）を画面の数として書く。
- ルートの `path:` の数（RealWorld 12 版: 14）を画面の数として書く。

---

## DP-angular-typescript-2: REST の呼び出しは HttpClient の直接呼び出しとラッパー経由の両方を数え、ラッパーの内部を操作に数えない

### 目的
Angular のアプリは `HttpClient` を直接呼ぶ書き方と、URL を引数で受け取って `HttpClient` に渡す自前のラッパー（`ApiService.get(path)`）を使う書き方がある。
片方だけを数えると REST の境界が丸ごと消える。ラッパーの内部の呼び出し（`this.http.get(`${environment.api_url}${path}`)`）は操作ではない。

### ルール
1. **経路A**: 第 1 引数がパスの文字列（`/` を含む文字列・テンプレート文字列）の HTTP 動詞の呼び出し。受け手を問わない。
2. **経路B**: 受け手が `HttpClient` か、ラッパーの型を持つ呼び出し。**ラッパー＝自分の `HttpClient` 呼び出しの第 1 引数にパスの文字列が無いクラス**。
   `HttpClient` を使う業務のサービス（`ArticlesService`）をラッパーにすると、画面が呼ぶ `articleService.get(slug)` まで HTTP に数えてしまう。
3. **経路B のみ**のうち、ラッパーの内部は操作から外し、URL をフィールド・連結で作る呼び出しは操作に足す（完全なパスはその行を読んで書く）。
4. API の操作は「動詞 ＋ パス」で一意にし、仕様の本文には `idents-endpoint` の綴りで書く。
5. フロントエンドとサーバーが同じリポジトリなら、操作の正本はサーバー側の EP。この Playbook の呼び出しは「画面 → 操作」の辺として突き合わせる。

### チェック方法
```bash
bash 03-audit/gate-snippets.sh bnd-diff <src>         # 経路A のみ / 経路B のみ / 両方
bash 03-audit/gate-snippets.sh list-bnd <src>         # path:line<TAB>動詞<TAB>第 1 引数の文字列（/ で終わるものは連結で作るパス）
bash 03-audit/gate-snippets.sh idents-endpoint <src>  # 仕様に書くパスの綴り
```

### 実例
- RealWorld Angular 12 版: 経路A 17 / 経路B 21。B のみの 4 件は `ApiService` の `get/post/put/delete` の内部。業務のサービスは全部ラッパー経由。
- RealWorld Angular 17 / 21 版: ラッパーが無くなり `HttpClient` を直接呼ぶ。18 / 18 で差分 0。
- angular-spotify: 23 / 24。B のみの 1 件は `this.http.put(this.playerUrl, ...)`（URL をフィールドに持つ）。`playerUrl` の代入を展開すると `/me/player` の操作が 9 件出る。

### アンチパターン
- `this.http.` だけを grep して REST の境界を数える（ラッパー経由の全件が漏れる）。
- `HttpClient` を import するクラスの数を API の数として書く。

---

## DP-angular-typescript-3: 画面の振る舞いは状態の持ち方（フィールド・RxJS・ストア・signals）を先に決めてから書く

### 目的
画面の状態は、部品のフィールド・RxJS の `Subject` / `BehaviorSubject`・NgRx 等のストア・signals（Angular 16 以降）のどれかで持つ。
どれで持つかで「状態がいつ変わるか」の書き場所が変わる（ストアならアクションと reducer、RxJS なら購読、signals なら `set` / `update` / `computed`）。
これを決めずに書くと、遷移の契機が仕様から落ちる。

### ルール
1. Phase 1 で画面ごとに状態の持ち方を記録する（`stack` の出力と、部品のフィールド・`inject(Store)`・`signal(` の有無）。
2. ストアで持つ画面は、状態の遷移をアクション単位で書く（部品のメソッドではなく、どのアクションがどの reducer・Effects を通るか）。
3. RxJS で持つ画面は、購読の開始と終了（`ngOnDestroy`・`takeUntil`・`async` パイプ）を書く。購読の漏れは振る舞いの一部（画面を離れても通信が続く）。
4. テンプレートの条件（`*ngIf` / `@if`）は状態から表示への写像として書く。

### アンチパターン
- 部品のメソッドの一覧を画面の振る舞いとして書く（状態と遷移が見えない）。
- ストアのアクションを、呼び出す部品の側だけで書く（Effects の HTTP 呼び出しが消える）。

---

## DP-angular-typescript-4: 版は Phase 0 で固定し、仕様の振る舞いを版の API 名に依存させない

### 目的
Angular は 2〜21 の間に、部品の登録（NgModule → standalone）・依存の注入（コンストラクタ → `inject()`）・テンプレートの制御構文（`*ngIf` → `@if`）・
状態（RxJS → signals）・部品の入出力（`@Input()` → `input()`）が変わった。仕様の振る舞いを API 名で書くと、別の版では読み替えが要る。
rebuild の層で実装の指示を書くときに新しい版の書き方を混ぜると、そのまま実装できない（Angular 12 に `@if` は無い）。

### ルール
1. Phase 0 で `stack` を走らせ、`@angular/core` の版・NgModule の数・ルーターの書き方を断面の記録に残す。
2. behavior / api の章は振る舞い（状態・条件・入出力・呼び出し）で書き、API 名は引用（`path:line`）の側に置く。
3. rebuild の層の実装の指示は、`spec-appendix.md` の「版による書き分け」で対象の版の書き方に合わせる。
4. 移行（版を上げる）を仕様に含める場合は、振る舞いの仕様とは別の章にする（同じ節で混ぜない）。

### アンチパターン
- Angular 12 の対象の仕様に「signals で状態を持つ」と書く。
- 版を記録しないまま `standalone: true` の有無で方式を判断する（Angular 19 から印を書かないのが既定。`enumeration.md` 落とし穴 9）。

## DP-angular-typescript-5: 構成で変わる枝は、ビルドの設定から取り出した定数の表で決め、決められない枝は UNKNOWN にする

### 目的
Angular の `environment.*.ts` の差し替え（`angular.json` の `fileReplacements`）や、Vite・webpack の `define`・Bun の `--define` は、
ビルドの構成ごとに `if (environment.production)` のような枝の片方を通らなくする。コードを読んだだけでは、どちらの枝が
どの構成で通るかは分からない。構成ビュー（`docs/designs/configuration-views.md`）は、この判定を決定的なプログラムに任せる。

### ルール
1. 構成ごとに `python3 tools/atlas_tsconst.py extract` で定数の表を作る。Angular は `--angular angular.json --project <名前>
   --configuration <構成>`、Vite は `--vite`、webpack は `--webpack`、Bun は `--bun package.json --script <名前>`。
   どれにも当たらない置き換え（独自のビルドスクリプトなど）は `--define KEY=VALUE` で渡し、渡した根拠をセットアップの記録に書く。
2. 表の `unknown`（値が式で書かれた定数）は人に確認する。値が構成で固定なら `--define` で渡し直す。
3. `python3 tools/atlas_view.py ts-build` で構成ごとの正本を作り、`presence` で重ねる（C・C++ と同じ。`G-PRESENCE`・`G-NEVER-BUILT` が効く）。
4. `unknown.json` の `files` に入ったファイルは、その構成では通る・通らないを言わない。`conditions` の理由（ローカルの同名・
   型の変換・波括弧の無い枝など）を見て、直せるもの（`--define` の追加）だけを直す。

### チェック方法
- `ts-build` の終了コードが 0（決められないファイルが無い）か、1 のときは `unknown.json` の `conditions` がすべて説明できる。
- `environment` を `import` していないファイル（同じ名前のローカル変数）の枝は決めない。表の `imports` は `import { environment } from`
  で差し替え元のファイルに結び付いたものだけに効く。パスの別名（`@env/environment`）で読んでいるものは UNKNOWN になる。

### アンチパターン
- `environment.prod.ts` の値だけを見て、すべての構成の仕様を書く。
- 三項演算子やテンプレートの `*ngIf`・`@if` による出し分けまで、この表で決まったものとして扱う（決めるのは `if` 文の波括弧の枝だけ）。

<!-- ENTRIES END -->
