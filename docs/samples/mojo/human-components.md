# コンポーネントと責務（Clean Architecture・DDD の視点）（抜粋）

> **これは見本です。** codebase-atlas の評価で AI が作ったもので、題材は [Chromium](https://chromium.googlesource.com/chromium/src) の mojo（[BSD-3-Clause](LICENSE)）。人の確認は受けていません。
> 対象・読み方・限界は [見本の説明](../README.md) にあります。
> 元の章（約 84 KB）から、判定・地図の一部・気づいたことの一部を抜き出し、引用した事実の文を末尾に付けました。
> 省いたもの: 図の矢印ごとの根拠の表、分析が挙げていない依存の一覧、ほかのまとまりの図、外した要素の一覧。図の矢印の根拠は、この見本からはたどれません。

> **この章は解釈です。** 台帳の事実（コードで確かめたもの。ID は F-）を、AI が分析の視点で読み解いた。
> どの要素にも支える事実の引用があり、引用の無いものは載せていない。人の確認はまだ受けていない。

- 断面: d6a71eb3453e・分析に渡した事実: 1672 / 2031 件
  （上限のため残りは渡していない。ここに無いことは、機能や部品が無いことを示さない）
- 独立検証: 済み・支えられずに外した要素: 0 件（章の末尾）
- 印: 〔言いすぎの疑い〕は、検証役が「中心は合うが言いすぎ」とした要素。理由は要素の説明に書く。

## 視点は当てはまるか

| 視点 | 判定 | 理由 | 根拠 |
|---|---|---|---|
| Clean Architecture | **当てはまらない** | 対象はプロセス間通信の基盤で、業務ルールやユースケースの層を示す事実はありません。C の API を関数テーブルで実装に差し替える依存の逆転はありますが、同心円の 4 層には対応づけず、コンポーネント間の関係として示します。 | [[F-mojo-core-1c0f8a5930]] [[F-mojo-core-b25e461f1a]] [[F-c-system-f49f830769]] [[F-cpp-bindings-daeb83b677]] |
| ドメイン駆動設計（DDD） | **当てはまらない** | 扱う言葉はハンドル、パイプ、チャネル、招待などの通信機構のもので、業務領域のモデルや集約を示す事実はありません。 | [[F-mojo-core-411b2453f6]] [[F-mojo-core-cbdb817f86]] [[F-c-system-579f9b3fa9]] [[F-cpp-bindings-2a9ef3d430]] |

当てはまらない視点の図や分類は作っていない。

## コンポーネントの地図

矢印は依存の向き。実線はコードグラフの参照でも確かめたもの、点線は事実の文だけが根拠のもの。

まず、まとまりどうしの関係（数は、次の図の矢印の数）。

```mermaid
flowchart LR
  n_d3d1ccfe["<b>C API</b><br/>C の公開システム API"]:::part
  n_b422db09["<b>C++ システムラッパー</b><br/>C++ のハンドル・パイプ・バッファのラッパー<br/>ハンドルの監視と待機<br/>C++ の招待 API"]:::part
  n_dc84a90a["<b>OS の部品</b><br/>プラットフォームハンドル<br/>プラットフォームの通信路"]:::part
  n_ddd1d35a["<b>型つき interface</b><br/>呼び出し側（Remote）<br/>受信側（Receiver）<br/>関連インターフェース<br/>インターフェース端点の送受信<br/>MultiplexRouter<br/>Connector<br/>mojo::Message<br/>同期待ちの登録と多重化"]:::part
  n_a7acf33d["<b>Mojo Core</b><br/>埋め込み側の初期化<br/>C API の ipcz 実装<br/>ipcz ドライバとオブジェクト基盤<br/>ipcz のトランスポート<br/>OS の通信チャネル<br/>共有メモリのオブジェクト<br/>データパイプの実装<br/>トラップの実装<br/>Mojo メッセージの実装<br/>招待の実装"]:::part
  n_b422db09 -->|3| n_d3d1ccfe
  n_b422db09 -->|2| n_dc84a90a
  n_a7acf33d -->|1| n_d3d1ccfe
  n_a7acf33d -->|2| n_dc84a90a
  n_ddd1d35a -->|2| n_b422db09
  n_ddd1d35a -->|1| n_d3d1ccfe
  classDef part fill:#eef2f6,stroke:#4a5568,color:#1a1a1a
```

次に、まとまりごとの中身。破線の枠は、ほかのまとまりにある相手。

### 型つき interface

```mermaid
flowchart TB
  subgraph n_ddd1d35a["型つき interface"]
    n_1c54b313["呼び出し側（Remote）"]:::part
    n_5965923d["受信側（Receiver）"]:::part
    n_49db9a45["関連インターフェース"]:::part
    n_7855ac9f["インターフェース端点の送受信"]:::part
    n_0fce59d7["MultiplexRouter"]:::part
    n_8a6ac69a["Connector"]:::part
    n_bb03d656["mojo::Message"]:::part
    n_bdc8d88c["同期待ちの登録と多重化"]:::part
  end
  style n_ddd1d35a fill:#fafbfc,stroke:#a0aec0,color:#1a1a1a
  n_bfc8aff5["C の公開システム API"]:::weak
  n_3e342055["ハンドルの監視と待機"]:::weak
  n_1c54b313 -->|"ルーター作成"| n_0fce59d7
  n_1c54b313 -->|"端点を所有"| n_7855ac9f
  n_5965923d -->|"ルーター作成"| n_0fce59d7
  n_5965923d -->|"端点を所有"| n_7855ac9f
  n_49db9a45 -->|"端点を所有"| n_7855ac9f
  n_49db9a45 -->|"切断パイプ用"| n_0fce59d7
  n_0fce59d7 -->|"Controller実装"| n_49db9a45
  n_7855ac9f -->|"端点を接続"| n_49db9a45
  n_0fce59d7 -->|"入出力を委譲"| n_8a6ac69a
  n_8a6ac69a -->|"読取りを監視"| n_3e342055
  n_8a6ac69a -->|"読んで配送"| n_bb03d656
  n_bb03d656 -.->|"C API を呼ぶ"| n_bfc8aff5
  n_bb03d656 -->|"端点を直列化"| n_49db9a45
  n_bdc8d88c -.->|"WaitSet で待つ"| n_3e342055
  classDef part fill:#eef2f6,stroke:#4a5568,color:#1a1a1a
  classDef weak fill:#ffffff,stroke:#a0aec0,color:#1a1a1a,stroke-dasharray:4 3
```

## 気づいたこと

### 良い所

- C の API と実装は関数テーブルで分かれていて、初期化時に ipcz 版の実装を差し込みます。 [[F-mojo-core-1c0f8a5930]] [[F-mojo-core-b25e461f1a]] [[F-c-system-f49f830769]] [[F-c-system-9f483f28f1]]

### 気をつける所

- 〔言いすぎの疑い〕`ScopedIPCSupport` はコメントでは破棄時に IPC を停止しますが、デストラクタは `= default` で、`ShutdownPolicy` も本体で使われません。呼び出し側が停止を期待すると誤解するおそれがあります。（検証役: 事実はこのファイルに明示的な停止処理が無いことを示すだけで、破棄時に停止しないとまでは言えません。） [[F-mojo-core-f896457f09]] [[F-mojo-core-7fefcc9045]] [[F-mojo-core-d0de9e105c]] [[F-mojo-core-eb391d61b7]]
- 招待の受け入れでポータルを結合する `MergePortals` の結果は、代入されるだけで検査されません。 [[F-mojo-core-97cfdad707]] [[F-mojo-core-d2a53dc2cc]]
- `SharedBuffer::Deserialize` の失敗ログは `return` の後にあるため出力されず、原因を追いにくくなります。 [[F-mojo-core-c73c5b4b4d]]

### 人に確かめたい所

- `embedder.h` の `Init` のコメントは対応する終了操作が無いとしていますが、`ShutDown()` も宣言されています。どちらが正しいか確認したいです。 [[F-mojo-core-6fba328a95]] [[F-mojo-core-f417b7448e]] [[F-mojo-core-80e7c5033c]]
- 切断理由つきの reset で、`PendingReceiver` は相手が閉じている場合の書き込み結果も想定しますが、`PendingRemote` は成功だけを前提にしています。この違いは意図したものでしょうか。 [[F-cpp-bindings-12e5d66bf7]] [[F-cpp-bindings-906aee540a]]
- この分析は `linux-release` 構成の事実に基づきます。Windows や macOS などの経路の構成は分かりません。 [[F-mojo-core-fd9467bb7e]] [[F-mojo-core-6f986e0c29]]

## 引用した事実

- 〔未確認〕コメントでは、`MojoCreateDataPipe` は区切りのないデータを一方向に送るデータパイプを作る。データの読み書きは、`options` で指定する要素サイズの倍数単位で行う。（mojo/public/c/system/data_pipe.h:190-192, mojo/public/c/system/data_pipe.h:214-217）[[F-c-system-579f9b3fa9]]
- 〔未確認〕thunks.cc の `MojoCreateInvitation`・`MojoAttachMessagePipeToInvitation`・`MojoExtractMessagePipeFromInvitation`・`MojoSendInvitation`・`MojoAcceptInvitation`・`MojoSetDefaultProcessErrorHandler` は、引数をそのまま対応する `INVOKE_THUNK` に渡して結果を返す。（mojo/public/c/system/thunks.cc:333-377, mojo/public/c/system/thunks.cc:398-402）〔高影響: 全称・検証範囲: thunks.cc の抜粋にある上記 6 関数の定義を見た・独立検証済み〕[[F-c-system-9f483f28f1]]
- 〔未確認〕thunks.cc では、`MojoGetTimeTicksNow`・`MojoClose`・`MojoQueryHandleSignalsState` は `INVOKE_THUNK` でそれぞれ `GetTimeTicksNow`・`Close`・`QueryHandleSignalsState` を呼び出し、その結果を返す。（mojo/public/c/system/thunks.cc:60-72）[[F-c-system-f49f830769]]
- 〔未確認〕`ResetWithReason` は、書き込み結果が `MOJO_RESULT_OK` か `MOJO_RESULT_FAILED_PRECONDITION`（相手側が既に閉じている場合）であることを前提とする（`DCHECK` はデバッグの検査）。（mojo/public/cpp/bindings/pending_receiver.h:108-112）[[F-cpp-bindings-12e5d66bf7]]
- 〔未確認〕コメントでは、`AssociatedGroupController` はメッセージパイプの片方の端に対応する関連グループ内のエンドポイントを管理する内部インターフェースとされる。（mojo/public/cpp/bindings/associated_group_controller.h:24-25）[[F-cpp-bindings-2a9ef3d430]]
- 〔未確認〕`ResetWithReason` は `WriteMessageNew` の結果が `MOJO_RESULT_OK` であることを前提とする（`DCHECK_EQ` はデバッグの検査）。（mojo/public/cpp/bindings/pending_remote.h:106-109）[[F-cpp-bindings-906aee540a]]
- 〔未確認〕`MultiplexRouter` は `COMPONENT_EXPORT(MOJO_CPP_BINDINGS)` 付きで `mojo::internal` に宣言され、`MessageReceiver`・`AssociatedGroupController`・`PipeControlMessageHandlerDelegate` を公開継承する。コメントでは、1 本のメッセージパイプ上で複数インターフェースのメッセージのルーティングを支える。（mojo/public/cpp/bindings/lib/multiplex_router.h:48-59）[[F-cpp-bindings-daeb83b677]]
- 〔未確認〕`GetMojoIpczImpl()` は `MojoSystemThunks2` 型の関数テーブル `g_mojo_ipcz_thunks` へのポインタを返す。テーブルは先頭に `sizeof(MojoSystemThunks2)` を持ち、続けて `Mojo*Ipcz` 関数を並べる。（mojo/core/core_ipcz.cc:881-885, mojo/core/core_ipcz.cc:932-934）[[F-mojo-core-1c0f8a5930]]
- 〔未確認〕`Channel` は `base::RefCountedThreadSafe<Channel>` を継承する参照カウントのクラスで、コメントでは区切られたメッセージとプラットフォームハンドルを読み書きし、ipcz 接続のドライバトランスポートになる。（mojo/core/channel.h:46-53）[[F-mojo-core-411b2453f6]]
- 〔未確認〕`BUILDFLAG(IS_LINUX) || BUILDFLAG(IS_CHROMEOS) || BUILDFLAG(IS_ANDROID)` では、`Channel::Create()` は `ChannelLinux` を生成する。（mojo/core/channel_posix.cc:490-497）[[F-mojo-core-6f986e0c29]]
- 〔未確認〕コメントでは、`Init` は最初に、または設定パラメータを設定した直後に呼ぶ必要があり、対応する終了操作は無く、初期化後は公開の Mojo C API 呼び出しがプロセスの寿命の間ずっと利用できるとされる。（mojo/core/embedder/embedder.h:24-27）[[F-mojo-core-6fba328a95]]
- 〔未確認〕デストラクタ `~ScopedIPCSupport` は `= default` で定義され、このファイルには明示的な停止処理が書かれていない。（mojo/core/embedder/scoped_ipc_support.cc:18-18）〔高影響: 不在・検証範囲: このファイル（1〜20 行）を見た。メンバーや基底クラスの破棄時の動作は対象外・独立検証済み〕[[F-mojo-core-7fefcc9045]]
- 〔未確認〕`ShutDown()` は `DestroyIpczNodeForProcess()` を呼ぶ。（mojo/core/embedder/embedder.cc:107-109）[[F-mojo-core-80e7c5033c]]
- 〔未確認〕`Accept` は `kMaxAttachments + 1` 個の初期ポータルで `ConnectNode` を呼び、先頭を `BaseSharedMemoryService::CreateClient` に渡す。残りの各ポータルは新しく作ったポータル組の片方と結合し、もう片方を `attachments_` に入れて、招待を `Box` したハンドルを返す。（mojo/core/ipcz_driver/invitation.cc:473-491）[[F-mojo-core-97cfdad707]]
- 〔未確認〕`Init(const Configuration&)` は構成を `internal::g_configuration` に保存し、ipcz ノードを初期化してから、`MojoEmbedderSetSystemThunks(GetMojoIpczImpl())` を呼ぶ。（mojo/core/embedder/embedder.cc:89-101）[[F-mojo-core-b25e461f1a]]
- 〔未確認〕`Deserialize` の `TakeOrFail` 失敗時の `LOG(ERROR)` は `return nullptr;` の後に置かれているため、実行されない。（mojo/core/ipcz_driver/shared_buffer.cc:286-290）〔高影響: 不在・検証範囲: この抜粋の `Deserialize` の該当ブロックを見た・独立検証済み〕[[F-mojo-core-c73c5b4b4d]]
- 〔未確認〕コメントでは、ipcz には招待オブジェクトの概念が無いため、このクラスは Mojo の招待の振る舞いを妥当な範囲で近似するために存在するとされる。（mojo/core/ipcz_driver/invitation.h:21-23）[[F-mojo-core-cbdb817f86]]
- 〔未確認〕コメントでは、`ScopedIPCSupport` は構築時に Mojo の IPC サポートを初期化し、破棄時に停止する単純なクラスで、任意でデストラクタをクリーンな IPC 停止の完了までブロックする。（mojo/core/embedder/scoped_ipc_support.h:18-21）[[F-mojo-core-d0de9e105c]]
- 〔未確認〕`Accept` の結合ループでは、`MergePortals` の結果を `result` に代入するが検査しない。（mojo/core/ipcz_driver/invitation.cc:479-491）〔高影響: 不在・検証範囲: Accept の結合ループから return まで（479〜491 行）を確認した・独立検証済み〕[[F-mojo-core-d2a53dc2cc]]
- 〔未確認〕コメントでは、`ShutdownPolicy` には効果がない。影響したのは旧来の（ipcz でない）Mojo Core の停止だけで、その Mojo Core はもうサポートされていない。（mojo/core/embedder/scoped_ipc_support.h:23-27）[[F-mojo-core-eb391d61b7]]
- 〔未確認〕`ShutDown()` が宣言されており、コメントでは IO スレッドの処理を止め、`Init()` が初期化したグローバル状態を破棄して Mojo を明示的に終了するとされる(`Init` のコメントにある「対応する終了操作は無い」という記述とは食い違う)。（mojo/core/embedder/embedder.h:24-27, mojo/core/embedder/embedder.h:34-36）[[F-mojo-core-f417b7448e]]
- 〔未確認〕コンストラクタの `ShutdownPolicy` 引数には名前が無く、本体で参照されない。（mojo/core/embedder/scoped_ipc_support.cc:12-16）〔高影響: 不在・検証範囲: このファイルのコンストラクタ定義の全体（12〜16 行）を見た・独立検証済み〕[[F-mojo-core-f896457f09]]
- 〔未確認〕`linux-release` 構成（`IS_WIN` でない枝）では `CanTransmitHandles()` は true、`ShouldSerializeProcessHandle()` は false を返すため、Transport のシリアライズに使うハンドルは 1 個である。（mojo/core/ipcz_driver/transport.cc:684-689, mojo/core/ipcz_driver/transport.cc:848-869）[[F-mojo-core-fd9467bb7e]]
