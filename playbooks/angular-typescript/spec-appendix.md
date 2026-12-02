# 仕様章立ての追補（angular-typescript）

ISO/IEC/IEEE 29148 準拠の章立て（GP-8）に対する、このスタック固有の追補。
汎用テンプレート（`specs/*/_template.md`）の節では表現しきれない要素だけを扱う。

- **対象スタック**: TypeScript ＋ Angular 2〜21 の SPA（Angular CLI / Nx）

## 追加すべき節（カテゴリ別）

| カテゴリ | 追加する節 | 理由（このスタックで必要になるもの） | 密度の判定基準 |
|---------|----------|--------------------------------|--------------|
| behavior | ルートの木と画面 | 画面は URL のパターン（`article/:slug`）とルートの入れ子（`children`・`loadChildren`）で決まり、1 つの部品が複数のルートに出る（`editor` と `editor/:slug`） | ルート 1 つにつき パス・部品・ガード（`canActivate` 等）・リゾルバー・遅延読み込みの単位 |
| behavior | 画面の状態と遷移 | 画面の状態はフィールド・RxJS の Subject・ストア・signals のどれかで持ち、テンプレートの条件（`*ngIf` / `@if`）が状態を表示に写す | 画面 1 つにつき 状態の一覧・初期状態・遷移の契機（操作・HTTP の応答・ルートの引数） |
| behavior | 部品の入出力 | 親子の部品は `@Input()` / `@Output()`（`input()` は 17.1・`output()` は 17.3 から）でつながり、これが部品の契約 | 部品 1 つにつき 入力・出力の名前と型・必須か |
| api | 画面 × API の操作 | 「どの画面のどの操作がどの API を呼ぶか」は呼び出しのサービスとテンプレートのイベントにまたがる | 操作 1 つにつき 動詞・パス（`idents-endpoint` の綴り）・要求の本体・応答の使い方・呼び出し元の画面 |
| api | インターセプターと共通の HTTP の処理 | 認証の付与・エラーの共通処理・基点の URL は `HTTP_INTERCEPTORS` / `withInterceptors` とラッパーにあり、個々の呼び出しからは見えない | インターセプター 1 つにつき 順序・付与するヘッダー・エラー時の振る舞い |
| modules | ワークスペースとモジュールの境界 | NgModule 方式では `declarations` / `imports` / `exports` が部品の見える範囲を決め、Nx ではライブラリの境界が依存の向きを決める | MOD 1 つにつき 含む部品・公開する部品・依存するモジュール |
| modules | 依存注入の提供範囲 | サービスの生存期間が `providedIn: 'root'`・モジュールの `providers`・部品の `providers`・ルートの `providers` で変わる | サービス 1 つにつき 提供する場所・生存期間 |
| data | クライアント側の保存 | トークン・設定を Web Storage / IndexedDB / Cookie に置く（`list-ext`） | キー 1 つにつき 保存する値・読み書きする箇所・消す契機 |

## 記述方式の指定

同じ対象を複数の書き方で書くと横断突合ができなくなるため、方式を固定する。

- **画面 ID（`SCR-NN`）は画面の部品のクラス名と 1 対 1 に対応させ、本文にクラス名とルートのパスを必ず書く**
  （`ArticleComponent`・`article/:slug`。`idents-component` / `idents-route` の出力と `G-IDENT` で突合する）。
- **API のパスは `idents-endpoint` の綴りで書く**（`/articles/{slug}/comments`。パス変数の名前もコードの変数名に合わせる）。
- **引用は `path:line` で書く**。テンプレートは `.html` の行、インラインのテンプレートは `.ts` の行を指す。
- **画面遷移は mermaid `stateDiagram` で書き、ノード ID を画面 ID と一致させる**（統合画面遷移図のノード数 = 画面数の突合。GP-14 ルール6）。

## 版による書き分け（再構築の仕様を書くとき）

仕様は振る舞いを書き、Angular の API 名に依存させない。ただし rebuild の層（GP-13）で実装の指示を書くときは、
**解析対象の版で使える書き方**に合わせる（例: Angular 12 の対象に `@if`・signals・`inject()`・standalone を指示しない）。

| 振る舞い | Angular 14 以前 | Angular 15〜17.2 | Angular 17.3 以降 |
|---------|----------------|-----------------|-----------------|
| 部品の登録 | `NgModule` の `declarations` | standalone の部品（NgModule も可） | standalone（19 から既定） |
| 依存の注入 | コンストラクタの引数（14 から `inject()` も可） | `inject()` | `inject()` |
| 条件・繰り返しの表示 | `*ngIf` / `*ngFor`（`trackBy`） | 17.0 から `@if` / `@for`（`track`） | `@if` / `@for` |
| 状態 | フィールド・RxJS（`async` パイプ） | 17.0 から signals | signals |
| 部品の入出力 | `@Input()` / `@Output()` | 同左 | `input()` / `output()` |
| 遅延読み込み | `loadChildren`（モジュール） | `loadComponent` / `loadChildren`（ルートの配列） | 同左 |

## このスタックで静的読解が効かない箇所（SB-6 の具体化）

- **動的に生成する部品**: `MatDialog.open(X)`・`nzContent: X`・`ViewContainerRef.createComponent(X)` はテンプレートにもルートにも現れない（`ep-diff` の経路B のみ）。
- **URL を組み立てる呼び出し**: 連結・条件・フィールドで作るパスは、文字列の部分しか読めない（`enumeration.md` 落とし穴 5）。呼び出しの行を読んで完全なパスを書く。
- **実行時の設定**: `environment.ts` のファイルの置き換え（`fileReplacements`）・`APP_INITIALIZER` で読む設定 JSON は、ビルドの構成と実行環境で値が決まる。
- **ガード・リゾルバーの順序**: `canActivate` の配列の順・`runGuardsAndResolvers` が画面に入れるかを決める。
- **ストアの副作用**: NgRx の Effects・ComponentStore の `effect` が HTTP を呼ぶ場合、呼び出し元は部品ではなくアクションになる（アクションの名前で辿る）。
- **変更検知**: `OnPush` と zone.js の有無で表示の更新の契機が変わる（`ChangeDetectorRef.markForCheck` の呼び出しが振る舞いの一部になる）。
