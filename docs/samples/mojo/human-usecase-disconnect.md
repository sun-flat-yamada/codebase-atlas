---
id: HK-all-765117809e
type: chapter
title: "相手との切断を知って後始末する"
derived-from: [F-cpp-bindings-3b8b995cc0, F-cpp-bindings-4501868d2d, F-cpp-bindings-639be46092, F-cpp-bindings-8d6471c742, F-cpp-bindings-a19f754d82, F-cpp-bindings-a5668799d4, F-cpp-bindings-aa92588e56, F-cpp-bindings-be05a59cdd, F-cpp-bindings-c53b517d4e, F-cpp-bindings-c6016df606, F-cpp-bindings-ccd0fd3b1d]
generated-by: atlas_human/1
---

> **これは見本です。** codebase-atlas の評価で AI が作ったもので、題材は [Chromium](https://chromium.googlesource.com/chromium/src) の mojo（[BSD-3-Clause](LICENSE)）。人の確認は受けていません。
> 対象・読み方・限界は [見本の説明](../README.md) にあります。この囲みを足し、見本に無い章へのリンクを外したほかは、できたものから変えていません。
>
> 後で照らして分かったこと:
>
> - 事前条件に付いた〔言いすぎの疑い〕は、検証役のほうが誤りです。`receiver.h`・`remote.h` のコメントは、どちらのハンドラも束縛済みで呼ぶよう求めています。
> - 印の理由にある f56 などは検証のときの内部の番号で、この見本からは引けません。
> - エラー通知のタスクが積まれるのは、端点の中ではなく `MultiplexRouter` の `tasks_` です。

# 相手との切断を知って後始末する

ユースケースの一覧へ（見本では省略）。この章は台帳の事実の解釈（読み方は一覧の章）。

| 項目 | 内容 |
|---|---|
| 目的 | 相手が閉じたことを知り、必要なら理由を受け取って端点を片付ける。 |
| 段階・分類 | 利用者の目的・インターフェース通信 |
| 主アクター | インターフェースを呼ぶ側のコード |
| 関わるアクター | インターフェースを実装する側のコード、相手のプロセス |
| きっかけ | 相手側の端点やパイプが閉じる。 |
| 根拠 | [[F-cpp-bindings-4501868d2d]] [[F-cpp-bindings-c53b517d4e]] [[F-cpp-bindings-be05a59cdd]] |

## 事前条件

- 〔言いすぎの疑い〕`Remote` や `Receiver` が束縛されており、切断時のハンドラを設定している。（検証役: 束縛を前提とするのは f63 の Receiver の理由付きハンドラだけで、f56・f57 からは Remote を含め束縛が必須とは言えない。） [[F-cpp-bindings-be05a59cdd]] [[F-cpp-bindings-8d6471c742]] [[F-cpp-bindings-a19f754d82]]

## 流れ

```mermaid
sequenceDiagram
  autonumber
  actor n_9d3a0955 as インターフェースを呼ぶ側のコード
  participant n_670bdd48 as 呼び出し側（Remote）
  participant n_1088f65c as Connector
  participant n_033b642d as MultiplexRouter
  participant n_58e1d8c8 as インターフェース端点の送受信
  n_9d3a0955->>n_670bdd48: 切断ハンドラを登録する
  opt reset_on_disconnect を使い、すでに切断されている
    Note over n_670bdd48: 直ちに reset() する。
  end
  n_1088f65c->>n_033b642d: パイプのエラーを知らせる
  n_033b642d->>n_58e1d8c8: 端点にエラー通知を積む
  n_58e1d8c8->>n_9d3a0955: 切断ハンドラを実行する
  opt 自分から理由を付けて閉じる
    Note over n_9d3a0955,n_58e1d8c8: ResetWithReason で理由コードと説明を付けて閉じる。
  end
```

| # | から | へ | すること | 根拠 |
|---|---|---|---|---|
| 1 | インターフェースを呼ぶ側のコード | 呼び出し側（Remote） | 切断ハンドラを登録する | [[F-cpp-bindings-a19f754d82]] [[F-cpp-bindings-a5668799d4]] |
| 2 | Connector | MultiplexRouter | パイプのエラーを知らせる | [[F-cpp-bindings-c6016df606]] [[F-cpp-bindings-aa92588e56]] |
| 3 | MultiplexRouter | インターフェース端点の送受信 | 端点にエラー通知を積む | [[F-cpp-bindings-c53b517d4e]] |
| 4 | インターフェース端点の送受信 | インターフェースを呼ぶ側のコード | 切断ハンドラを実行する | [[F-cpp-bindings-4501868d2d]] |

## 分岐・失敗

| 手順 | 条件 | すること | 根拠 |
|---|---|---|---|
| 1 | `reset_on_disconnect` を使い、すでに切断されている | 直ちに `reset()` する。 | [[F-cpp-bindings-a5668799d4]] |
| 全体 | 自分から理由を付けて閉じる | `ResetWithReason` で理由コードと説明を付けて閉じる。 | [[F-cpp-bindings-3b8b995cc0]] [[F-cpp-bindings-639be46092]] [[F-cpp-bindings-ccd0fd3b1d]] |

## 結果

- 登録したハンドラが呼ばれ、理由付きのハンドラなら提供された切断理由も受け取る。 [[F-cpp-bindings-4501868d2d]] [[F-cpp-bindings-8d6471c742]]

## 関係するユースケース

- 相手との切断を知って後始末する —拡張する→ 相手の実装のメソッドを呼び出す  [[F-cpp-bindings-a19f754d82]] [[F-cpp-bindings-4501868d2d]]

## 引用した事実

- 〔未確認〕Receiver::ResetWithReason は reset と同様に閉じるが、切断理由として uint32_t の custom_reason_code と std::string_view の description を指定し、internal_state_.CloseWithReason に渡す。（mojo/public/cpp/bindings/receiver.h:113-117）〔linux-release〕[[F-cpp-bindings-3b8b995cc0]]
- 〔未確認〕`NotifyError()` の処理は最初の 1 回だけ行う。応答待ちの responder をメンバーからスタックへ移し、`control_message_proxy_` に接続エラーを伝える。その後 `error_handler_` を優先して実行し、無ければ `error_with_reason_handler_` を実行する（理由が無いときは 0 と空文字列）。（mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:675-703）〔linux-release〕[[F-cpp-bindings-4501868d2d]]
- 〔未確認〕`AssociatedRemote::ResetWithReason` は `reset` と同様のリセットを行い、あわせて切断理由として `uint32_t custom_reason` と `description` を指定する。（mojo/public/cpp/bindings/associated_remote.h:175-178）〔linux-release〕[[F-cpp-bindings-639be46092]]
- 〔未確認〕Receiver::set_disconnect_with_reason_handler は set_disconnect_handler に似るが、ConnectionErrorWithReasonCallback を登録し、相手が閉じた理由の詳細が提供されていれば受け取れる。束縛済みであることを前提とする（DCHECK はデバッグの検査）。（mojo/public/cpp/bindings/receiver.h:99-106）〔linux-release〕[[F-cpp-bindings-8d6471c742]]
- 〔未確認〕`Remote::set_disconnect_with_reason_handler` は `set_disconnect_handler` に似るが、受信側の端点が閉じられた理由の追加情報も受け取る `ConnectionErrorWithReasonCallback` を設定する。関数内に `is_connected()` の判定はない。（mojo/public/cpp/bindings/remote.h:153-159）〔linux-release〕〔高影響: 不在・検証範囲: remote.h の 153〜159 行の関数本体を確かめた。・独立検証済み〕[[F-cpp-bindings-a19f754d82]]
- 〔未確認〕`Remote::reset_on_disconnect` は、接続中なら切断後に `reset()` するハンドラを設定し、切断済みなら直ちに `reset()` する。束縛済みの Remote で呼ぶ。（mojo/public/cpp/bindings/remote.h:161-173）〔linux-release〕[[F-cpp-bindings-a5668799d4]]
- 〔未確認〕`StartReceiving` は接続エラーハンドラに `OnPipeConnectionError(false)` を登録する。`config_` が `SINGLE_INTERFACE_WITH_SYNC_METHODS` か `MULTI_INTERFACE` の場合は、`allow_woken_up_by_others` を true にして `connector_` の受信を始める。（mojo/public/cpp/bindings/lib/multiplex_router.cc:457-470）〔linux-release〕[[F-cpp-bindings-aa92588e56]]
- 〔未確認〕Receiver::set_disconnect_handler は、Receiver が Remote（または PendingRemote）から切り離されたときに呼ぶ base::OnceClosure を登録し、internal_state_.set_connection_error_handler に渡す。コメントでは、相手の Remote や未消費の PendingRemote の破棄、Remote からの不正なメッセージで起こりうるとされる。（mojo/public/cpp/bindings/receiver.h:87-97）〔linux-release〕[[F-cpp-bindings-be05a59cdd]]
- 〔未確認〕`OnPipeConnectionError` は `encountered_error_` を立て、全エンドポイントをピア閉鎖状態にする。クライアントがあるものは、外部同期待ちの要求を `ForgetAsyncRequest` で破棄し、エラー通知タスクを積む。（mojo/public/cpp/bindings/lib/multiplex_router.cc:922-948）〔linux-release〕〔高影響: 全称・検証範囲: OnPipeConnectionError の本体で、endpoints_ の全要素を走査することを確認した・独立検証済み〕[[F-cpp-bindings-c53b517d4e]]
- 〔未確認〕`HandleError` は非同期扱いなら、一時停止中でない場合に `WaitToReadMore` で監視し直す。同期扱いなら `error_` を立て、`connection_error_handler_` があれば実行する。（mojo/public/cpp/bindings/lib/connector.cc:626-635）〔linux-release〕[[F-cpp-bindings-c6016df606]]
- 〔未確認〕`ResetWithReason` は `CHECK(is_valid())` で有効なハンドルを要求し、`PipeControlMessageProxy::ConstructPeerEndpointClosedMessage` で `kPrimaryInterfaceId` と切断理由を持つメッセージを作り、`WriteMessageNew` でパイプに書いてから `reset()` する。（mojo/public/cpp/bindings/pending_receiver.h:99-115）〔linux-release〕[[F-cpp-bindings-ccd0fd3b1d]]
