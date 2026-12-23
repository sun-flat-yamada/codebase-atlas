# 想定しておくべき条件（NLR 法）（抜粋）

> **これは見本です。** codebase-atlas の評価で AI が作ったもので、題材は [Chromium](https://chromium.googlesource.com/chromium/src) の mojo（[BSD-3-Clause](LICENSE)）。人の確認は受けていません。
> 対象・読み方・限界は [見本の説明](../README.md) にあります。
> 元の章（約 102 KB）から、読み方・全体像・地図の 1 枚・確かめることの 19 件のうち 5 件を抜き出し、引用した事実の文を末尾に付けました。
> 省いたもの: 残りの表の行（地図の 6 件のうち、下の表にあるのは 2 件）、5W1H の表、外した要素の一覧。見本に無い章へのリンクも外しました。

> **この章は解釈です。** 台帳の事実（コードで確かめたもの。ID は F-）を、AI が分析の視点で読み解いた。
> 候補（分類 B・C）の引用は思いついたきっかけで、証拠ではない。採るかどうかは人が決める（「合意」の欄）。

- 断面: d6a71eb3453e・分析に渡した事実: 1045 / 2031 件
  （上限のため残りは渡していない。ここに無いことは、機能や部品が無いことを示さない）
- 独立検証: 済み・支えられずに外した要素: 2 件（章の末尾）
- 印: 〔言いすぎの疑い〕は、検証役が「中心は合うが言いすぎ」とした要素。理由は要素の説明に書く。

## この章の読み方

[NLR 法](https://www.juse.or.jp/sqip/workshop/report/attachs/2018/2_chakushumae_happyou.pdf)（日本科学技術連盟 ソフトウェア品質管理研究会、2019）は、要求を 5W1H に並べ、「要求には無いが、使われる場面を想像すれば予見できる条件」を設計の前に洗い出して合意する方法。ここでは、要求仕様書の代わりに、コードから確かめた事実を使う。

```mermaid
flowchart LR
  s1["<b>Ⅰ 資料の入手</b><br/>台帳の事実を、要求仕様書の代わりにする"]:::w
  s2["<b>Ⅱ 要求の整理</b><br/>事実から読めることを 5W1H に並べる（分類 A）"]:::a
  s3["<b>Ⅲ 目的の確認</b><br/>Why（価値）を推測する"]:::w
  s4["<b>Ⅳ 抜け漏れの検出</b><br/>区分・パラメータから候補を出す（分類 B・C の案）"]:::b
  s5["<b>Ⅴ 関係者との合意</b><br/>人が A・B・C を決め、理由を残す"]:::human
  s1 --> s2 --> s3 --> s4 --> s5
  classDef a fill:#d3f2d9,stroke:#2f7d3f,color:#1a1a1a
  classDef b fill:#ffe3bf,stroke:#b7600f,color:#1a1a1a
  classDef w fill:#e1efff,stroke:#2b6cb0,color:#1a1a1a
  classDef human fill:#fff3d6,stroke:#b7791f,color:#1a1a1a
```

| 仕様分類 | もとの意味 | この章での意味 |
|---|---|---|
| A | 意図する仕様（要求に書かれている） | コードに作られていると、台帳の事実から言えること。要求の資料は見ていないので、意図どおりかは分からない |
| B | 提示されていないが、合理的に予見できる仕様 | 予見できるが、台帳の事実からは対応を確かめられなかったこと。**実装に無いという意味ではない** |
| C | 予見できたうえで、本来の目的から外れるとした仕様 | 対象外にしてよさそうなことの案 |

- 「INPUT」はコードから読めたもの、「レビュー時」は AI の案、「合意」は人が決めたもの。**合意は AI では埋まらない。**
- 候補（B・C）の根拠の欄は、その場面を思いついたきっかけの事実で、候補が正しい証拠ではない。
- 〔一部は対応済みか、場面に無理〕は、検証役が、台帳の事実に照らしてそう見た候補。理由は「案と理由」の欄にある。
- 出典の論文は、この方法だけでは性能・保守性などの非機能の抜け漏れまでは覆えないとしている。

## 全体像

橙は、想定の候補（B）がある観点。緑は、コードから読めたことがあって B の候補は無い観点。

```mermaid
flowchart LR
  what["<b>What</b><br/>Mojo は、メッセージパイプ・データパイプ・共有バッファなどでプロセス間通信を行うライブラリである。C の API、…"]:::w
  n_5dc4771e["<b>Who 誰（どのシステム）が使う（使われる）か</b><br/>A 6・B 2・C 0"]:::b
  what --> n_5dc4771e
  n_bd811768["<b>When いつ使う（使われる）か</b><br/>A 5・B 6・C 0"]:::b
  what --> n_bd811768
  n_c1f1d040["<b>Where どこで使う（使われる）か</b><br/>A 3・B 0・C 1"]:::a
  what --> n_c1f1d040
  n_28cf9f15["<b>Where どんな状況で使う（使われる）か</b><br/>A 3・B 4・C 0"]:::b
  what --> n_28cf9f15
  n_7a6742f0["<b>How どのように使う（使われる）か</b><br/>A 18・B 6・C 0"]:::b
  what --> n_7a6742f0
  why["<b>Why 何のために（推測）</b><br/>4 件"]:::w
  what -.-> why
  classDef a fill:#d3f2d9,stroke:#2f7d3f,color:#1a1a1a
  classDef b fill:#ffe3bf,stroke:#b7600f,color:#1a1a1a
  classDef w fill:#e1efff,stroke:#2b6cb0,color:#1a1a1a
```

| 観点 | A コードから読めた | B 想定の候補 | C 対象外の案 | うち合意済み |
|---|---|---|---|---|
| Who 誰（どのシステム）が使う（使われる）か | 6 | 2 | 0 | 0 / 8 |
| When いつ使う（使われる）か | 5 | 6 | 0 | 0 / 11 |
| Where どこで使う（使われる）か | 3 | 0 | 1 | 0 / 4 |
| Where どんな状況で使う（使われる）か | 3 | 4 | 0 | 0 / 7 |
| How どのように使う（使われる）か | 18 | 6 | 0 | 0 / 24 |

## 想定しておくべきことの地図

観点から区分、候補へ枝を伸ばした図。橙は B、灰色は C、緑は人が A と合意したもの。文は次の表に全部ある。

```mermaid
flowchart LR
  n_092bed8c["<b>When いつ使う（使われる）か</b>"]:::w
  n_64842963(["終了のしかた"]):::w
  n_092bed8c --> n_64842963
  n_e6df11ce["招待先が起動に失敗するなどして、サーバー端点へ接続してこない場合を想定しておく。"]:::b
  n_64842963 --> n_e6df11ce
  n_8e02b5f0["相手が生きたまま応答しないときに、同期呼び出しや Wait() が戻らない場合を想定しておく。"]:::b
  n_64842963 --> n_8e02b5f0
  n_b4837321["パイプを受け渡している途中で、中継しているプロセスが異常終了する場合を想定しておく。"]:::b
  n_64842963 --> n_b4837321
  n_e06f1c91(["実行のきっかけ"]):::w
  n_092bed8c --> n_e06f1c91
  n_f82454a8["InitFeatures() と Init() の順序が逆の場合や、終了後に再び初期化する場合を想定しておく。"]:::b
  n_e06f1c91 --> n_f82454a8
  n_cd517f17(["更新やリリースの時"]):::w
  n_092bed8c --> n_cd517f17
  n_e7b3f2f1["実行時の機能フラグが無効な環境で、そのインターフェースを使おうとする場合を想定しておく。"]:::b
  n_cd517f17 --> n_e7b3f2f1
  n_f68bf311["更新の途中で、呼び出し側と受信側のインターフェース版が食い違う場合を想定しておく。"]:::b
  n_cd517f17 --> n_f68bf311
  classDef b fill:#ffe3bf,stroke:#b7600f,color:#1a1a1a
  classDef w fill:#e1efff,stroke:#2b6cb0,color:#1a1a1a
```

## 関係者に確かめること

影響の見積もりの大きい順。影響と案は AI の見積もり。

| ID | 想定しておくべきこと | 予見できる場面 | 確かめる問い | 影響 | 案と理由 | ユースケース | きっかけ |
|---|---|---|---|---|---|---|---|
| `slow-peer-unbounded-queue` | 相手が受信しない、または遅いまま送信を続けると、送信待ちのメッセージがたまり続ける状況を想定しておく。 | 相手のプロセスが固まっている間も通知を送り続け、送信側のメモリが増えていく。 | 送信キューや受信キューの量に上限や監視は必要か。上限に達したときは何を期待するか。 | 大 | B: キューに積む経路があり、クォータの設定は未実装の結果を返すため、利用側が制限する手段を確かめる必要がある。 | メッセージパイプで直接データを送受信する、相手の実装のメソッドを呼び出す | [[F-mojo-core-67e67bea2b]] [[F-mojo-core-5656f04849]] [[F-mojo-core-0462485df6]] [[F-mojo-core-6cd0b4211c]] |
| `oversized-message-assert` | 〔一部は対応済みか、場面に無理〕利用者のデータに比例して大きくなるメッセージが、全体の最大サイズを超える場合を想定しておく。 | 一覧や画像をそのまま引数にした呼び出しが、件数の多い利用者でだけアサーション失敗になる。 | 扱うデータの最大量はいくつか。超える場合はデータパイプや共有バッファへ切り替える取り決めがあるか。 | 大 | B: サイズ超過は戻り値ではなくアサーション失敗になるとされ、事前の設計が必要である。（検証役: F-c-system-5acb468700 が上限超過時の挙動（直列化時のアサーション失敗）と、制限を外すフラグという手段をすでに示している。） | 相手の実装のメソッドを呼び出す、メッセージパイプで直接データを送受信する | [[F-c-system-5acb468700]] |
| `sync-wait-hung-peer` | 相手が生きたまま応答しないときに、同期呼び出しや `Wait()` が戻らない場合を想定しておく。 | 画面を描くスレッドが固まった相手を待ち、アプリ全体が操作できなくなる。 | 同期待ちを使ってよい場所はどこか。期限や中断の手段は必要か。 | 大 | B: 待機は通知が来るまで続く形で、期限の引数は事実に現れない。 | ハンドルの状態をブロックして待つ、相手の実装のメソッドを呼び出す | [[F-cpp-bindings-34f24ba71b]] [[F-cpp-system-316d1885ff]] [[F-cpp-system-05e5b20a2c]] [[F-cpp-system-5d9e508931]] |
| `intermediate-process-death` | パイプを受け渡している途中で、中継しているプロセスが異常終了する場合を想定しておく。 | 直接の相手は動いているのにパイプが壊れ、利用者の操作が失敗する。 | 切断後に接続を作り直す担当はどちらか。やりとり中の要求はやり直すのか。 | 中 | B: 中継中のプロセスが終了するとパイプは壊れるとされる。なお、このコメントは下層の ports モデルの説明で、現行の ipcz での扱いは要確認である。 | [相手との切断を知って後始末する](human-usecase-disconnect.md)、別のプロセスを招待して接続する | [[F-mojo-core-e13c1a56b3]] [[F-mojo-core-a7fc6ec26e]] |
| `peer-update-lost` | データの書き込みは成功したのに、相手への通知が届かない場合を想定しておく。 | 送り側は成功と表示し、受け側はデータを待ち続ける。 | 通知の送信失敗は、どこで検出され、利用側にどう伝わるべきか。 | 小 | B: 二相書き込みの終了は通知の戻り値を見ずに成功を返す。 | データパイプで連続データを流す | [[F-mojo-core-1fe6fbd57e]] |

## 引用した事実

- 〔未確認〕`MOJO_CREATE_MESSAGE_FLAG_UNLIMITED_SIZE`（値 1）はメッセージのサイズ制限を外すフラグで、コメントでは、指定しない場合、設定された全体の最大サイズを超えると直列化時にアサーション失敗になるとされる。（mojo/public/c/system/message_pipe.h:102-106）[[F-c-system-5acb468700]]
- 〔未確認〕プロキシの同期呼び出しは、`task_runner_` のシーケンス上なら直接送る。別のシーケンスからは `kForceAsync` で投函して呼び出し元で待つ。割り込み可能なら `SyncEventWatcher::SyncWatch`、不可なら `WaitableEvent::Wait` を使う。（mojo/public/cpp/bindings/lib/interface_endpoint_client.cc:320-369）[[F-cpp-bindings-34f24ba71b]]
- 〔未確認〕Wait の引数は handle、signals、condition（MojoTriggerCondition）、省略可能な signals_state（既定値 nullptr）で、戻り値は MojoResult。（mojo/public/cpp/system/wait.h:36-40）[[F-cpp-system-05e5b20a2c]]
- 〔未確認〕4 引数版の Wait は、MojoArmTrap が MOJO_RESULT_FAILED_PRECONDITION を返すとブロックせず、signals_state が非 null ならイベントのシグナル状態を書いて blocking_event.result を返す。それ以外の場合は context->event().Wait() で最初の通知を待つ。（mojo/public/cpp/system/wait.cc:92-107）[[F-cpp-system-316d1885ff]]
- 〔未確認〕WaitMany の引数は handles、signals、num_handles と、省略可能な result_index と signals_states（どちらも既定値 nullptr）。Wait と違って condition 引数は無い。（mojo/public/cpp/system/wait.h:80-85）[[F-cpp-system-5d9e508931]]
- 〔未確認〕`MojoSetQuotaIpcz` は何もせず `MOJO_RESULT_UNIMPLEMENTED` を返す。（mojo/core/core_ipcz.cc:838-843）[[F-mojo-core-0462485df6]]
- 〔未確認〕`EndWriteData` は `two_phase_writer_` があれば、以降の検査の成否にかかわらずまずそれを解除する。0 でなく要素サイズの倍数のバイト数を `Commit` できたら相手に通知するが、`SendPeerUpdate` の戻り値は見ずに `MOJO_RESULT_OK` を返す。（mojo/core/ipcz_driver/data_pipe.cc:295-321）[[F-mojo-core-1fe6fbd57e]]
- 〔未確認〕コメントでは、`WriteNoLock` はメッセージをチャネルへ直接書こうとし、全体を書けない場合はキューに積んで、I/O スレッドでできるだけ早く書くための待機を始める。（mojo/core/channel_posix.h:63-67）[[F-mojo-core-5656f04849]]
- 〔未確認〕`Write()` は `write_lock_` の下で、`reject_writes_` なら何もせず戻り、送信キューが空なら `WriteNoLock()` で直接書き、空でなければ `outgoing_messages_` の末尾に積む。（mojo/core/channel_posix.cc:150-168）[[F-mojo-core-67e67bea2b]]
- 〔未確認〕`MojoQueryQuotaIpcz` は、受信キューの長さには `num_local_parcels`、受信キューのメモリ量には `num_local_bytes`、ほかの種類には 0 を現在の使用量として返し、上限は常に 0 を返す。`QueryPortalStatus` の成功を前提とする（`DCHECK_EQ` はその検査が有効なビルドだけ）。（mojo/core/core_ipcz.cc:850-865）〔高影響: 全称・検証範囲: この抜粋の `MojoQueryQuotaIpcz` 全体を見た・独立検証済み〕[[F-mojo-core-6cd0b4211c]]
- 〔未確認〕コメントでは、Mojo のメッセージパイプの下層モデルは自己収縮する「ports」の循環で、実装の詳細は `//mojo/core/ports` にある。（mojo/core/embedder/scoped_ipc_support.h:35-42）[[F-mojo-core-a7fc6ec26e]]
- 〔未確認〕コメントでは、プロキシ中の port を持つプロセスが終了すると、その port が属するメッセージパイプは必ず壊れる。（mojo/core/embedder/scoped_ipc_support.h:44-52）[[F-mojo-core-e13c1a56b3]]
