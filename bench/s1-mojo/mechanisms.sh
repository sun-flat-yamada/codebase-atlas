#!/usr/bin/env bash
# S1 の後に足した仕組みの単位 10 個（#34）。1 回目の採点で一部だけだった 10 の要点に合わせて、問いと範囲を人の代わりに Claude が選んだ。
# 使い方: 解析対象のフォルダで、plan の走行を始めてから TOOL=<導入した写しの atlas_run.py> bash mechanisms.sh
set -euo pipefail
A="python3 ${TOOL:-codebase-atlas/tool/tools/atlas_run.py}"
B=mojo/public/cpp/bindings; L=$B/lib; I=mojo/core/ipcz_driver
m() { n=$1; q=$2; shift 2; a=(); for s in "$@"; do a+=(--source "$s"); done
  $A plan mechanism "$n" --force --question "$q" --view linux-release --budget-tokens "${BT:-32000}" "${a[@]}"; }
m message-dispatch "パイプから読んだメッセージは、どの interface のどの受け手に、どの順序で、どの sequence で渡されるか。すぐに渡さず後に回すのはどんなときか。" \
  $L/connector.cc:444-592 $L/multiplex_router.cc:293-381 $L/multiplex_router.cc:660-695 $L/multiplex_router.cc:762-850 $L/multiplex_router.cc:1024-1073 $L/multiplex_router.cc:1148-1262
m associated-binding "associated の interface の端は、どのように作られ、相手に送られ、結ばれるか。どのパイプを使い、どの sequence で動くか。" \
  $B/pending_associated_remote.h $B/associated_group_controller.h $L/scoped_interface_endpoint_handle.cc:18-300 $L/message.cc:606-716 $L/multiplex_router.cc:497-638 $L/multiplex_router.cc:1325-1411 $L/associated_receiver.cc
m sync-wait "同期の呼び出しを送った側は、返事をどう待つか。待っている間に届いたほかのメッセージや切断は、どう扱われるか。" \
  $L/interface_endpoint_client.cc:555-648 $L/multiplex_router.cc:38-292 $L/multiplex_router.cc:730-761 $L/multiplex_router.cc:991-1109 $L/multiplex_router.cc:1148-1238 $L/connector.cc:224-251 $L/connector.cc:336-344 $L/sequence_local_sync_event_watcher.cc:150-301
m disconnect-notice "パイプの切断は、どこで気付かれ、どの順序を経て利用者の handler に届くか。届くのはいつ、何回か。届かないのはどんなときか。" \
  $L/connector.cc:376-393 $L/connector.cc:548-637 $L/multiplex_router.cc:639-659 $L/multiplex_router.cc:851-959 $L/multiplex_router.cc:1024-1073 $L/multiplex_router.cc:1110-1147 $L/interface_endpoint_client.cc:426-486 $L/interface_endpoint_client.cc:665-705 $L/binding_state.cc $B/receiver.h:100-330
m invalid-message "受け取ったメッセージの検証に失敗したとき、または受け手が不正と報告したとき、何が起きるか。パイプと相手のプロセスはどうなるか。" \
  $L/connector.cc:449-637 $L/message.cc:77-126 $L/message.cc:600-605 $L/message.cc:796-856 $L/multiplex_router.cc:762-850 $L/multiplex_router.cc:1148-1238 $L/multiplex_router.cc:1280-1286 $L/interface_endpoint_client.cc:649-664 $L/interface_endpoint_client.cc:872-960 mojo/core/core_ipcz.cc:357-400
m ipcz-integration "Mojo Core は ipcz をどう使って作られているか。ipcz は OS の機能をどうやって使うか。" \
  mojo/core/ipcz_api.cc mojo/core/embedder/embedder.cc $I/driver.cc mojo/core/core_ipcz.cc:109-172 mojo/core/core_ipcz.cc:868-936
m channel-message "Channel が送るメッセージは、どんな形で並び、受け取り側はどう切り出すか。ハンドルはどう運ばれるか。" \
  mojo/core/channel.h:40-260 mojo/core/channel.cc:43-142 mojo/core/channel.cc:269-622 mojo/core/channel_posix.cc:182-198 mojo/core/channel_posix.cc:270-439
m shared-memory-alloc "共有メモリの領域は、どのプロセスで、どのように作られるか。" \
  $I/base_shared_memory_service.cc $I/base_shared_memory_service.h $I/shared_buffer.cc:96-170 $I/invitation.cc:320-360 $I/invitation.cc:440-496 mojo/core/embedder/embedder.cc:60-120
m signals-state "ハンドルの signals の状態は、何からできていて、どう計算されるか。状態は、待つ側や trap にどう使われるか。" \
  mojo/public/c/system/types.h:225-286 mojo/public/cpp/system/handle_signals_state.h mojo/core/core_ipcz.cc:126-172 $I/mojo_trap.cc:55-205 $I/data_pipe.cc:555-640
m pending-endpoint "PendingRemote・PendingReceiver は何を持ち、何ができるか。Remote・Receiver に結ぶと何が変わるか。結ぶのを解くとどうなるか。" \
  $B/pending_remote.h $B/pending_receiver.h $B/remote.h:240-345 $L/interface_ptr_state.cc $L/binding_state.cc
