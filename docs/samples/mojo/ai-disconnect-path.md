---
id: AIK-cpp-bindings-8999988365
type: mechanism
title: "切断通知の経路: パイプの切断から利用者の disconnect handler まで"
derived-from: [F-cpp-bindings-b397b8fd64, F-cpp-bindings-a65bea14c4, F-cpp-bindings-2a2b53439b, F-cpp-bindings-12c16a93c7, F-cpp-bindings-33787ea93f, F-cpp-bindings-41ed7ab0f8, F-cpp-bindings-edd675d962, F-cpp-bindings-341d91157e, F-cpp-bindings-13eeb8342c, F-cpp-bindings-94cc92cd36, F-cpp-bindings-b0948b5b07, F-cpp-bindings-d5e906a451, F-cpp-bindings-39921e947a, F-cpp-bindings-7d0248fa43, F-cpp-bindings-bf8737d44e, F-cpp-bindings-de756e3464, F-cpp-bindings-855625877b, F-cpp-bindings-7696428b99, F-cpp-bindings-fb9850341f, F-cpp-bindings-d983afc926, F-cpp-bindings-f629811a77, F-cpp-bindings-3644f9e124, F-cpp-bindings-cb5be48f64]
source-commit: d6a71eb3453efb000fac1d268ca58105a4b19c36
source-paths: [mojo/public/cpp/bindings/lib/binding_state.cc:101-110, mojo/public/cpp/bindings/lib/binding_state.cc:146-149, mojo/public/cpp/bindings/lib/binding_state.cc:198-202, mojo/public/cpp/bindings/lib/binding_state.cc:63-73, mojo/public/cpp/bindings/lib/binding_state.cc:75-82, mojo/public/cpp/bindings/lib/binding_state.cc:94-99, mojo/public/cpp/bindings/lib/connector.cc:376-388, mojo/public/cpp/bindings/lib/connector.cc:548-563, mojo/public/cpp/bindings/lib/connector.cc:555-584, mojo/public/cpp/bindings/lib/connector.cc:600-603, mojo/public/cpp/bindings/lib/connector.cc:605-630, mojo/public/cpp/bindings/lib/connector.cc:622-635, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:426-430, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:459-484, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:665-666, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:675-678, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:682-695, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:694-703, mojo/public/cpp/bindings/lib/multiplex_router.cc:1029-1034, mojo/public/cpp/bindings/lib/multiplex_router.cc:1033-1063, mojo/public/cpp/bindings/lib/multiplex_router.cc:1119-1122, mojo/public/cpp/bindings/lib/multiplex_router.cc:1124-1144, mojo/public/cpp/bindings/lib/multiplex_router.cc:649-658, mojo/public/cpp/bindings/lib/multiplex_router.cc:855-882, mojo/public/cpp/bindings/lib/multiplex_router.cc:919-948, mojo/public/cpp/bindings/lib/multiplex_router.cc:950-952, mojo/public/cpp/bindings/lib/multiplex_router.cc:950-957, mojo/public/cpp/bindings/receiver.h:101-106, mojo/public/cpp/bindings/receiver.h:108-111, mojo/public/cpp/bindings/receiver.h:193-195, mojo/public/cpp/bindings/receiver.h:304-306]
presence: "linux-release"
verified:
  gp16: true
generated-by: atlas_unit/3 model=sonnet prompt=56c658215f5b
---

> **これは見本です。** codebase-atlas の評価で AI が作ったもので、題材は [Chromium](https://chromium.googlesource.com/chromium/src) の mojo（[BSD-3-Clause](LICENSE)）。人の確認は受けていません。
> 対象・読み方・限界は [見本の説明](../README.md) にあります。この囲みのほかは、できたものから変えていません。
>
> 後で照らして分かったこと:
>
> - 切断に気付く入口はこの 2 つだけではありません。不正なメッセージ・`RaiseError`・待機の失敗からも `HandleError` に入ります（`connector.cc`）。
> - 「確認できません」とある結線は、読ませた抜粋の外にありました。[人間向けの見本](human-usecase-disconnect.md)が引く `F-cpp-bindings-aa92588e56` が述べています。

# 切断通知の経路: パイプの切断から利用者の disconnect handler まで

切断は `Connector` がハンドル監視の結果か `ReadMessage` の失敗で気付き、`HandleError` を通ります。ルーター側では `MultiplexRouter::OnPipeConnectionError` が端点ごとに通知タスクを積み、`ProcessTasks` → `ProcessNotifyErrorTask` → `InterfaceEndpointClient::NotifyError` の順で handler に届きます。届くのは `InterfaceEndpointClient` ごとに高々 1 回で、条件が合わなければ post されて後になり、`paused_` の間は保留されます。`reset()`・`Unbind()` などで先に端点クライアントを外すと届きません。`Connector` の `connection_error_handler_` が `OnPipeConnectionError` を呼ぶ結線は、抜粋からは確認できません。

## invariant

- `ReadAllAvailableMessages` は `paused_` か `error_` が真なら何も読まずに戻る。ディスパッチ中に `paused_` になった場合や自身が破棄された場合も、読み取りをやめる。（mojo/public/cpp/bindings/lib/connector.cc:548-563）[[F-cpp-bindings-2a2b53439b]]
- `Connector::HandleError` は、`error_` が真か `message_pipe_` が無効なら何もしない。（mojo/public/cpp/bindings/lib/connector.cc:600-603）[[F-cpp-bindings-12c16a93c7]]
- `ProcessTasks` は、`posted_to_process_tasks_` か `processing_tasks_` が真なら即座に戻り、`paused_` の間はタスクを処理しない。その間、通知は保留される。（mojo/public/cpp/bindings/lib/multiplex_router.cc:1029-1034）[[F-cpp-bindings-b0948b5b07]]
- `NotifyError` は `encountered_error_` が真なら戻る。このため、タスクが重複して積まれても、1 つの `InterfaceEndpointClient` で通知の処理が走るのは高々 1 回である。（mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:675-678）〔高影響: 全称・検証範囲: NotifyError の本体を見た〕[[F-cpp-bindings-39921e947a]]
- 通知タスクが積まれた後でも、処理の時点で端点にクライアントがなければ、`ProcessNotifyErrorTask` は何も呼ばずにそのタスクを消化する。（mojo/public/cpp/bindings/lib/multiplex_router.cc:1119-1122）[[F-cpp-bindings-7696428b99]]
- `BindingStateBase::Bind` に無効なパイプを渡すと、`Close()` を呼んで戻り、ルーターも端点クライアントも作らない。このため、この束縛から切断通知が出る経路はない。（mojo/public/cpp/bindings/lib/binding_state.cc:146-149）〔高影響: 不在・検証範囲: BindingStateBase::Bind の本体を見た（未束縛での呼び出しが前提。DCHECK はデバッグのビルドだけ）〕[[F-cpp-bindings-cb5be48f64]]

## flow

- 検知の入口の 1 つは `Connector::OnHandleReadyInternal` で、`MOJO_RESULT_FAILED_PRECONDITION`（コメントでは、読むメッセージがなくピアが閉じた状態）なら `HandleError(false, false)`、それ以外の非 `MOJO_RESULT_OK` なら `HandleError(true, false)` を呼ぶ。（mojo/public/cpp/bindings/lib/connector.cc:376-388）[[F-cpp-bindings-b397b8fd64]]
- もう 1 つの入口は `Connector::ReadAllAvailableMessages` で、`ReadMessage` が `MOJO_RESULT_FAILED_PRECONDITION` を返すと `HandleError(false, false)`、`MOJO_RESULT_OK` と `MOJO_RESULT_SHOULD_WAIT` 以外の他の値なら `HandleError(true, false)` を呼ぶ。（mojo/public/cpp/bindings/lib/connector.cc:555-584）[[F-cpp-bindings-a65bea14c4]]
- `HandleError` は、非同期通知でない場合は監視を止めて `error_` を真にし、`connection_error_handler_` をその場で move して実行する。（mojo/public/cpp/bindings/lib/connector.cc:622-635）[[F-cpp-bindings-33787ea93f]]
- `paused_` のときの `HandleError` は通知を非同期扱いにする。パイプをダミーの `MessagePipe` の端に差し替え、この呼び出しでは `error_` を立てず handler も実行しない。（mojo/public/cpp/bindings/lib/connector.cc:605-630）[[F-cpp-bindings-41ed7ab0f8]]
- `MultiplexRouter::OnPipeConnectionError` は `encountered_error_` を立てる。クライアントを持つ端点については、外部の同期待ちを解除して `ForgetAsyncRequest` を呼び、通知エラーのタスクを `tasks_` に積む。どの端点も `PEER_ENDPOINT_CLOSED` に更新する。（mojo/public/cpp/bindings/lib/multiplex_router.cc:919-948）〔高影響: 全称・検証範囲: OnPipeConnectionError の本体を見た〕[[F-cpp-bindings-edd675d962]]
- `OnPipeConnectionError` が `ProcessTasks` に渡す呼び出し方は、`force_async_dispatch` が真なら `NO_DIRECT_CLIENT_CALLS`、同期ハンドル監視のコールバック中なら `ALLOW_DIRECT_CLIENT_CALLS_FOR_SYNC_MESSAGES`、それ以外は `ALLOW_DIRECT_CLIENT_CALLS` である。（mojo/public/cpp/bindings/lib/multiplex_router.cc:950-957）[[F-cpp-bindings-341d91157e]]
- パイプ全体の切断とは別に、`OnPeerAssociatedEndpointClosed` も通知の起点になる。端点がまだ peer closed でなくクライアントがあれば通知エラーのタスクを積み、理由が渡されていれば端点に保存する。未知の ID は無視する。（mojo/public/cpp/bindings/lib/multiplex_router.cc:855-882）[[F-cpp-bindings-13eeb8342c]]
- `ProcessTasks` は `tasks_` を先頭から順に処理する。そのため通知エラーのタスクは、先に積まれたタスクの後に処理される。処理できないタスクは先頭に戻して打ち切る。（mojo/public/cpp/bindings/lib/multiplex_router.cc:1033-1063）[[F-cpp-bindings-94cc92cd36]]
- `ProcessNotifyErrorTask` は、呼び出し方が `ALLOW_DIRECT_CLIENT_CALLS` でないか、端点の task runner が現在のものと違えば、`MaybePostToProcessTasks` で後回しにする。条件が揃えばロックを外して `client->NotifyError(disconnect_reason)` を呼ぶ。（mojo/public/cpp/bindings/lib/multiplex_router.cc:1124-1144, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:665-666）[[F-cpp-bindings-d5e906a451]]
- `NotifyError` は、保留中の応答コールバック表をスタックに移し、`control_message_proxy_.OnConnectionError()` を呼んだ後で handler を実行する。（mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:682-695）[[F-cpp-bindings-7d0248fa43]]
- `NotifyError` は `error_handler_` があればそれだけを実行し、なければ `error_with_reason_handler_` を実行する（理由がなければ 0 と空文字列を渡す）。どちらもなければ利用者の handler は呼ばれない。（mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:694-703）〔高影響: 外部との境界・検証範囲: NotifyError の本体を見た〕[[F-cpp-bindings-bf8737d44e]]
- `Receiver::reset()` は `BindingStateBase::Close()` を呼ぶ。`Close()` はパイプを閉じる前に `endpoint_client_` を破棄してルーターから外すため、自分の handler は呼ばれない。（mojo/public/cpp/bindings/receiver.h:108-111, mojo/public/cpp/bindings/lib/binding_state.cc:63-73, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:426-430）〔高影響: 不在・検証範囲: Close() とデストラクタ、ProcessNotifyErrorTask の抜粋を見た〕[[F-cpp-bindings-855625877b]]
- `MultiplexRouter::CloseMessagePipe` は、コメントでは `connector_.CloseMessagePipe()` が接続エラー handler を起動しないとされ、`OnPipeConnectionError(true)` を明示的に呼んで、関連する端点への通知を非同期にする。（mojo/public/cpp/bindings/lib/multiplex_router.cc:649-658, mojo/public/cpp/bindings/lib/multiplex_router.cc:950-952）[[F-cpp-bindings-fb9850341f]]
- `Unbind()` は `endpoint_client_` を破棄してからパイプを取り出すので、その端点クライアントに設定した handler はこの経路では呼ばれない。（mojo/public/cpp/bindings/lib/binding_state.cc:198-202, mojo/public/cpp/bindings/receiver.h:193-195）〔高影響: 不在・検証範囲: BindingStateBase::Unbind と Receiver::Unbind のコメントを見た〕[[F-cpp-bindings-d983afc926]]
- `ResetWithReason` の経路では `InterfaceEndpointClient::CloseWithReason` が `PassHandle()` で自身をルーターから外し、その後に `Close()` が実行される。（mojo/public/cpp/bindings/lib/binding_state.cc:75-82, mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:459-484）[[F-cpp-bindings-f629811a77]]
- `GetBadMessageCallback` が返すコールバック（`ReportBadMessage` も使う）は、束縛が生きていれば `Close()` を呼ぶ。そのため `reset()` と同じく、端点クライアントが先に破棄される。（mojo/public/cpp/bindings/lib/binding_state.cc:101-110, mojo/public/cpp/bindings/receiver.h:304-306）[[F-cpp-bindings-3644f9e124]]

## api

- `Receiver::set_disconnect_with_reason_handler` は `BindingStateBase` を経て `InterfaceEndpointClient` の `set_connection_error_with_reason_handler` に handler を渡す。（mojo/public/cpp/bindings/receiver.h:101-106, mojo/public/cpp/bindings/lib/binding_state.cc:94-99）[[F-cpp-bindings-de756e3464]]

## 関係

- handler の登録と、束縛の解除・クローズ: mojo/public/cpp/bindings/lib/binding_state.cc
- パイプの切断を検知する: mojo/public/cpp/bindings/lib/connector.cc
- 利用者の handler を実行する: mojo/public/cpp/bindings/lib/interface_endpoint_client.cc
- 利用者向けの公開 API: mojo/public/cpp/bindings/receiver.h
- 端点ごとの通知タスクを積んで配送する: mojo/public/cpp/bindings/lib/multiplex_router.cc
