---
id: AIK-root-3baa2a346b
type: module
title: "WriteThread の実装（書き込みグループの調停）"
derived-from: [F-root-5370cdc1a2, F-root-afa88c0510, F-root-30c723f76a, F-root-97fdd64489, F-root-a89a5dde91, F-root-dc03c584c8, F-root-711ff14d44, F-root-13c315420b, F-root-b5ddd5e2e3, F-root-38953404e1, F-root-467d57fa60, F-root-b16e8d9999, F-root-1f2a3fdb7b, F-root-69788a9683, F-root-d841728e40, F-root-e03f78088d, F-root-feda2f46eb, F-root-8fa5724615, F-root-e5b2abe94a, F-root-41bfdf854c, F-root-d6459270b7, F-root-232fead0d7, F-root-5514313c5c, F-root-e6d7c2f9b8, F-root-0bc3e4cd47, F-root-b0d4703b30]
source-commit: 41998b9edab40ac707c06e27ab0161be57c3d4ee
source-paths: [db/write_thread.cc:131-131, db/write_thread.cc:142-181, db/write_thread.cc:144-190, db/write_thread.cc:175-180, db/write_thread.cc:19-22, db/write_thread.cc:192-205, db/write_thread.cc:212-223, db/write_thread.cc:226-258, db/write_thread.cc:234-252, db/write_thread.cc:327-359, db/write_thread.cc:362-379, db/write_thread.cc:381-401, db/write_thread.cc:404-440, db/write_thread.cc:42-61, db/write_thread.cc:449-458, db/write_thread.cc:513-523, db/write_thread.cc:524-533, db/write_thread.cc:534-568, db/write_thread.cc:586-590, db/write_thread.cc:597-626, db/write_thread.cc:639-664, db/write_thread.cc:667-680, db/write_thread.cc:683-718, db/write_thread.cc:723-739, db/write_thread.cc:742-750, db/write_thread.cc:76-82, db/write_thread.cc:774-846, db/write_thread.cc:847-891, db/write_thread.cc:896-909, db/write_thread.cc:911-934, db/write_thread.cc:949-958]
presence: "rel"
verified:
  gp16: true
generated-by: atlas_unit/3 model=sonnet prompt=4ace70390ffd
---

> **これは見本です。** codebase-atlas の評価で AI が作ったもので、題材は [RocksDB](https://github.com/facebook/rocksdb)（Apache-2.0 と GPL-2.0 の二重ライセンス。ここでは [Apache-2.0](LICENSE.Apache) で使う）。人の確認は受けていません。
> 対象・読み方・限界は [見本の説明](../README.md) にあります。この囲みのほかは、できたものから変えていません。

# WriteThread の実装（書き込みグループの調停）

`db/write_thread.cc` は `WriteThread` を実装し、並行する書き込みを連結リストに並べてリーダーとグループを決め、状態遷移で待機と起床を調停する。パイプライン書き込み、並列 memtable 書き込み、書き込みストール、バッチなしの単独実行（unbatched）も扱う。

## invariant

- バッチグループの最大バイト数は `max_write_batch_group_size_bytes` で、リーダーのバッチがその 1/8 以下なら「リーダーのサイズ + その 1/8」に制限する。（db/write_thread.cc:449-458, db/write_thread.cc:586-590）[[F-root-1f2a3fdb7b]]
- `EnterAsBatchGroupLeader` は、非 sync のリーダーに対する sync 書き込みや、`no_slowdown`・`disable_wal`・`protection_bytes_per_key`・`rate_limiter_priority` がリーダーと異なる書き込みをグループに入れない。（db/write_thread.cc:513-523）[[F-root-69788a9683]]
- `EnterAsBatchGroupLeader` は、`batch` が null、コールバックがバッチ化を許さない、最大サイズを超える、リーダーか当該書き込みが `ingest_wbwi`、のいずれかの書き込みもグループに入れない。（db/write_thread.cc:524-533）[[F-root-d841728e40]]

## flow

- `BlockingAwaitState` は mutex を遅延生成し、目標状態でなければ CAS で `STATE_LOCKED_WAITING` を設定して、状態がそれ以外に変わるまで条件変数で待つ。（db/write_thread.cc:42-61）[[F-root-afa88c0510]]
- `AwaitState` は、まず `port::AsmVolatilePause` を挟む 200 回のループで待ち、次に条件を満たせば `std::this_thread::yield` で待ち、それでも目標状態でなければ `BlockingAwaitState` でブロックする。（db/write_thread.cc:76-82, db/write_thread.cc:144-190）[[F-root-30c723f76a]]
- yield の段階は `max_yield_usec_ > 0` で、かつ 1/256 の抽出に当たったか yield の credit が 0 以上のときに実行する。`slow_yield_usec_` 以上かかった（または時計が進まなかった）yield が 3 回になると打ち切る。（db/write_thread.cc:131-131, db/write_thread.cc:142-181）[[F-root-97fdd64489]]
- `SetState` は CAS で状態を書き換える。相手が `STATE_LOCKED_WAITING` の場合は、`StateMutex` を取って状態を格納し、`StateCV` に通知する。（db/write_thread.cc:212-223）[[F-root-dc03c584c8]]
- `LinkOne` はストール中（先頭が `write_stall_dummy_`）に `no_slowdown` か `non_blocking_join` が真の書き込みを `Status::Incomplete("Write stall")` で完了させて false を返し、それ以外は `stall_cv_` で解除を待つ。（db/write_thread.cc:234-252）[[F-root-13c315420b]]
- `BeginWriteStall` は `write_stall_dummy_` をキューに積み、グループ未所属の待機中 `Writer` のうち、`no_slowdown` のものと、リーダーでなく `non_blocking_join` のものを `Status::Incomplete` で完了させてキューから外す。（db/write_thread.cc:327-359）[[F-root-b5ddd5e2e3]]
- `EndWriteStall` は `stall_mu_` の下で `write_stall_dummy_` をキューから外し、`stall_ended_count_` を増やして `stall_cv_` の待機者を全て起こす。（db/write_thread.cc:362-379）〔高影響: 全称・検証範囲: EndWriteStall の本体（SignalAll の呼び出し）を確認した〕[[F-root-38953404e1]]
- グループに入れなかった `Writer` は別リスト `r_list` に退避し、走査後にグループ末尾の直後へつなぎ戻す。（db/write_thread.cc:534-568）[[F-root-e03f78088d]]
- `EnterAsMemTableWriter` は、並列 memtable 書き込みが許可され、かつリーダーのバッチが Merge を含む場合は、リーダーだけのグループにする。それ以外では後続を追加し、`batch` が null か Merge を含むものが現れた時点で打ち切る。サイズ上限は並列が無効なときだけ適用する。（db/write_thread.cc:597-626）[[F-root-feda2f46eb]]
- `ExitAsMemTableWriter` は後続がいれば次の `STATE_MEMTABLE_WRITER_LEADER` を指名し、グループのエラー状態を各 `Writer` に伝えて完了させる。コメントによると、グループを所有するリーダーは最後に完了させる。（db/write_thread.cc:639-664）[[F-root-8fa5724615]]
- `LaunchParallelMemTableWriters` は、グループが 20 未満なら全員を `STATE_PARALLEL_MEMTABLE_WRITER` にする。20 以上なら sqrt(サイズ) を stride にし、`STATE_PARALLEL_MEMTABLE_CALLER` を立てて起床の指示を分担させる。（db/write_thread.cc:683-718, db/write_thread.cc:667-680）[[F-root-e5b2abe94a]]
- `ExitAsBatchGroupFollower` は `ExitAsBatchGroupLeader` を呼んでグループを終了させた後、リーダーを `STATE_COMPLETED` にする。（db/write_thread.cc:742-750）[[F-root-d6459270b7]]
- `enable_pipelined_write_` が真のとき、`ExitAsBatchGroupLeader` はダミー `Writer` を挟み、memtable に書かない `Writer` を完了させる。残りを `newest_memtable_writer_` に連結してから次のリーダーを指名し、自身は次の状態を待つ。（db/write_thread.cc:774-846）[[F-root-232fead0d7]]
- `enable_pipelined_write_` が偽のとき、`ExitAsBatchGroupLeader` は後続がいれば次のリーダーを `STATE_GROUP_LEADER` にし、リーダー以外のグループ内 `Writer` を `status` を設定して完了させる。（db/write_thread.cc:847-891）[[F-root-5514313c5c]]
- `WaitForMemTableWriters` はパイプライン書き込みを前提とする（assert はデバッグのビルドだけ）。memtable writer キューが空でなければダミー `Writer` を連結してリーダーになるまで待ち、その後キューを空にする。（db/write_thread.cc:949-958）[[F-root-b0d4703b30]]

## api

- `LinkOne` は `Writer` をリストの最新側へ CAS で追加し、追加前のリストが空なら true（リーダー）を返す。（db/write_thread.cc:226-258）[[F-root-711ff14d44]]
- `GetBegunCountOfOutstandingStall` は未解除のストールがあれば `stall_begun_count_`、なければ 0 を返す。`WaitForStallEndedCount` は `stall_ended_count_` が指定値に達するまで待つ。（db/write_thread.cc:381-401）[[F-root-467d57fa60]]
- `JoinBatchGroup` は `Writer` を `newest_writer_` に連結し、リーダーなら `STATE_GROUP_LEADER` にする。そうでなければ、グループリーダー、memtable 書き込みリーダー、並列 caller、並列 writer、完了のいずれかの状態になるまで待つ。（db/write_thread.cc:404-440）[[F-root-b16e8d9999]]
- `CompleteParallelMemTableWriter` は失敗した状態を `write_group->status` に記録する。`running` を減らして最後でなければ `STATE_COMPLETED` を待って false を返し、最後の 1 人は true を返して終了処理を担う。（db/write_thread.cc:723-739）[[F-root-41bfdf854c]]
- `EnterUnbatched` は DB の mutex を解放してキューに入り、リーダーになるまで待ってから再ロックする。パイプライン書き込みが有効なら、再ロックの前に `WaitForMemTableWriters` を呼ぶ。（db/write_thread.cc:896-909）[[F-root-e6d7c2f9b8]]
- `EnterUnbatchedNonBlocking` は `non_blocking_join` を立ててキューに入り、ストールで完了扱いにされた場合は false を、リーダーになった場合は true を返す。（db/write_thread.cc:911-934）[[F-root-0bc3e4cd47]]

## note

- コンストラクタは `max_yield_usec_` を、`enable_write_thread_adaptive_yield` が真なら `write_thread_max_yield_usec`、偽なら 0 にする。（db/write_thread.cc:19-22）[[F-root-5370cdc1a2]]
- credit は抽出に当たったときと遅い yield で打ち切ったときに更新する。値を 1/1024 減衰させ、yield が成功していれば 131072 を加え、そうでなければ引く。（db/write_thread.cc:175-180, db/write_thread.cc:192-205）[[F-root-a89a5dde91]]

## 関係

- includes: db/column_family.h
- includes: db/write_thread.h
- includes: monitoring/perf_context_imp.h
- includes: port/port.h
- includes: test_util/sync_point.h
- includes: util/random.h
