---
id: HK-all-f4ede2da94
type: chapter
title: "構成の違い"
derived-from: [F-cpp-bindings-1ed74d56b9, F-cpp-bindings-1f28b5615e, F-cpp-bindings-40f3cc1258, F-cpp-bindings-508b3f8143, F-cpp-bindings-9cc57cddbe, F-cpp-bindings-ac9b41f671, F-cpp-bindings-e8be6595be]
generated-by: atlas_human/1
---

> **これは見本です。** codebase-atlas の評価で AI が作ったもので、題材は [Chromium](https://chromium.googlesource.com/chromium/src) の mojo（[BSD-3-Clause](LICENSE)）。人の確認は受けていません。
> 対象・読み方・限界は [見本の説明](../README.md) にあります。この囲みのほかは、できたものから変えていません。
>
> 後で照らして分かったこと: 構成の印は「根拠の行の範囲に、構成で変わる行がある」という意味で、動きが変わるとは限りません。
> 下の `SendMessage()` は、範囲の中で変わるのがコメントだけなので、デバッグ版でも動きは同じです。

# 構成の違い

構成（00-setup/configurations.lock.json）ごとに、条件つきで効く事実の数。

| 構成 | 条件つきの事実 |
|---|---|
| chromeos-release | 2 |
| linux-debug | 5 |
| linux-release | 2 |

## 〔chromeos-release || linux-release〕

- 〔未確認〕`SendMessage()` はハンドルのシリアライズをエラー判定より先に行う。エラー発生済みか `controller_->SendMessage` が失敗した場合は、シリアライズ済みハンドルに相手側の切断を通知して false を返す。（mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:523-546）〔chromeos-release || linux-release〕[[F-cpp-bindings-40f3cc1258]]
- 〔未確認〕`AssertLockAcquired` の中身は `#if DCHECK_IS_ON()` の内側にあり、この構成（linux-release）では該当行は通らない。（mojo/public/cpp/bindings/lib/multiplex_router.cc:1317-1323）〔chromeos-release || linux-release〕[[F-cpp-bindings-9cc57cddbe]]

## 〔linux-debug〕

- 〔未確認〕`MultiplexRouter::AssertLockAcquired` は、`DCHECK_IS_ON()` が真で `lock_` が存在する場合に `lock_->AssertAcquired()` を呼び、ロックが取得済みであることを前提とする（デバッグの検査）。（mojo/public/cpp/bindings/lib/multiplex_router.cc:1317-1322）〔linux-debug〕[[F-cpp-bindings-1ed74d56b9]]
- 〔未確認〕`SetNextCallLocation` は、引数の `base::Location` をメンバ `next_call_location_` に代入する。（mojo/public/cpp/bindings/interface_endpoint_client.h:216-218）〔linux-debug〕[[F-cpp-bindings-1f28b5615e]]
- 〔未確認〕`lock_` が無い場合、または `DCHECK_IS_ON()` が偽の構成では、`MultiplexRouter::AssertLockAcquired` は何もしない。（mojo/public/cpp/bindings/lib/multiplex_router.cc:1317-1323）〔linux-debug〕〔高影響: 不在・検証範囲: この抜粋の `AssertLockAcquired` の本体全体（1317〜1323 行）を見た。・独立検証済み〕[[F-cpp-bindings-508b3f8143]]
- 〔未確認〕`next_call_location_` の宣言の直後には `#endif` があり、この宣言は条件付きコンパイルの区間内にある（条件マクロはこの抜粋に含まれない）。（mojo/public/cpp/bindings/interface_endpoint_client.h:389-390）〔linux-debug〕[[F-cpp-bindings-ac9b41f671]]
- 〔未確認〕コメントでは、`next_call_location_` はこのインターフェース端点のメソッドを直近に呼び出したコード位置であり、呼び出しの後、その呼び出しのメッセージが実際に送信される前に設定される。（mojo/public/cpp/bindings/interface_endpoint_client.h:386-389）〔linux-debug〕[[F-cpp-bindings-e8be6595be]]

根拠の行がすべての構成で同じに通る事実: 2435 件（区画の章に載せる）。

確かめるのに読んだ構成: linux-debug 7 件、linux-release 2435 件。ほかの構成で違いうるのは、マクロの値だけが変わる所。
