# S1 の小さい題材: Chromium の mojo の一部で調査ワークフローを通す（#34）

[RocksDB](../s0-rocksdb/README.md) の次に、GN・生成コード・複数の対象 OS を持つ題材で同じ手順を通す。題材は chromium/src（BSD-3-Clause）の
`mojo/` のうち、メッセージパイプ・データパイプ・招待・C++ バインディングの約 3 万行。
結果と見つけたことは [docs/evaluations/2026-12-22-s1-mojo.md](../../docs/evaluations/2026-12-22-s1-mojo.md)。

このフォルダは**手順と採点の道具だけ**を置く。調査の成果は解析対象のリポジトリの `codebase-atlas/` に残り、ここには入れない（#65）。

## 固定したもの

| もの | 値 |
|------|----|
| 断面 | chromium/src `3b93884b574aefad8db957378bd158d51f25cada` |
| 解析対象に入れるもの | `mojo/`・`ipc/`・`third_party/ipcz/` と `build/` の 2 つのヘッダ（`prepare.sh`） |
| 隔離（Holdout）するもの | すべての `.md`・`README*`、`mojo/docs/`、`mojo/core/doc/` |
| 範囲 | `files.txt` の 109 ファイル（6 つは Windows・Mac だけのもので、Linux と ChromeOS の構成では読まれない） |
| 名前の分母 | 公開ヘッダ 24 の自由関数と、API のクラス 19 の公開メンバ関数（値は報告書の付録） |
| 構成 | `linux-release`・`linux-debug`・`chromeos-release` |
| 採点の表 | `propositions.json`（隔離した README から選んだ 56 の要点と、手がかりの語） |

## Chromium を用意する

`depot_tools`・`gclient sync` は使わず、`gn gen` が読むものだけを取る（全体の取得は数十 GB になる）。

1. `prepare.sh <作業フォルダ>` が `src/` を浅く・部分的に取り、`target/` と `answer-key/` を作る。
   （新しく取る部分は、取った後に作り直す形でしか確かめていない。`src/` があれば取り直さない。）
2. `src/DEPS` を読み、`gn gen` が「無い」と言ったものを 1 つずつ足す。要ったのは gn・ninja・clang・sysroot・Rust のツールチェーンと、
   `gclient` の hook が作るもの（`build/config/gclient_args.gni`・`build/util/LASTCHANGE`・`LASTCHANGE.committime`・`chromeos/tast_control.gni`）。
3. 構成ごとに `gn gen out/<構成> --root-target=//mojo/core --export-compile-commands --args='use_remoteexec=false
   use_clang_modules=false is_component_build=false …'`。`use_clang_modules` は既定で有効だが、pp-trace が読めないので切る。
   `linux-release` は `is_debug=false dcheck_always_on=false`、`linux-debug` は `is_debug=true`、`chromeos-release` は release に `target_os="chromeos"` を足す。
4. ビューが読む生成ヘッダ（mojom・buildflag・protobuf）を作る。Chromium の本体はビルドしない（1 構成に約 770 手順・3 分弱）。

## 手順

`$ATLAS` はこのリポジトリ、`$WORK` は作業フォルダ、`$A` は導入した写しの `atlas_run.py`。

```bash
bash $ATLAS/bench/s1-mojo/prepare.sh "$WORK"
python3 $ATLAS/tools/atlas_run.py init "$WORK/target" mojo --playbook c-cpp
cd "$WORK/target"; A="python3 codebase-atlas/tool/tools/atlas_run.py"; W=.git/atlas-work; SNAP=$W/source/<断面>
# 初期化: survey scan → 回答（linux-debug を採り、残りの 2 構成を add）→ survey confirm
SCOPE="$(sed 's/^/--include /' $ATLAS/bench/s1-mojo/files.txt) --include mojo/public/c/system/thunks.cc"
for c in linux-release linux-debug chromeos-release; do
  python3 $ATLAS/bench/s1-mojo/compdb.py "$WORK/src/out/$c" $SNAP $W/build/$c mojo/public/cpp/bindings/self_owned_receiver.h
  python3 codebase-atlas/tool/tools/atlas_view.py build --compile-commands $W/build/$c --source $SNAP --config $c --out $W/views --materialize $SCOPE
done
python3 codebase-atlas/tool/tools/atlas_view.py presence --out $W/views --configs linux-release linux-debug chromeos-release > codebase-atlas/00-setup/presence.json
# どの構成でも通らない範囲と、範囲を絞ったことの ADR を書く → $A finish
$A start plan                       # atlas.config.env に ATLAS_MODEL と PLAYBOOK_*（報告書の付録）
V="--view linux-release --view linux-debug --view chromeos-release"
$A plan units $V $(sed 's/^/--include /' $ATLAS/bench/s1-mojo/files.txt); $A plan surface $V; $A plan render
$A approve-plan --by <人>; $A finish
# 自律走行。1 単位ずつ進める道具は RocksDB のものを使う
$A start explore
TARGET="$WORK/target" OUT="$WORK/run" BUDGET=38 bash $ATLAS/bench/s0-rocksdb/run_units.sh
# 採点
bash $ATLAS/playbooks/c-cpp/gate-snippets.sh list-surface $SNAP > surface.tsv   # PUBLIC_HEADERS・API_CLASSES を渡す
python3 -I $ATLAS/bench/s1-mojo/score.py "$WORK/target" "$WORK/answer-key" $SNAP --surface surface.tsv --candidates cand.md --json score.json
```

要点（P）は語の一致だけでは決めない。`--candidates` が並べた事実を読んで、`grades.json` の形（判定と、使った事実の ID）に残し、
`--grades` で集計する。抜き取りは `--sample <件数> --seed <種>` で選ぶ。`grades.json`・`review-sample.json` は S1 の記録。

仕組みの単位と調べ残しの単位を足す続きは、`$A start plan` → `$A plan gaps` と `mechanisms.sh` → 承認・finish → `start explore` →
`ONLY='^(gap|mech)/'` を付けて `run_units.sh`。範囲に無い 3 ファイルも読むので、先に構成ビューの `--include` に
`mojo/core/ipcz_api.cc`・`mojo/core/ipcz_driver/base_shared_memory_service.{cc,h}` を足して作り直す（1 ファイルずつ書く）。
結果は [2026-12-22-s1-mojo-mechanisms.md](../../docs/evaluations/2026-12-22-s1-mojo-mechanisms.md)、判定は `grades-mechanisms.json`。
