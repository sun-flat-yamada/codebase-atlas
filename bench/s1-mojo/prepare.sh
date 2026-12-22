#!/usr/bin/env bash
# S1 の小さい題材（Chromium の mojo）の解析対象と答え（Answer Key）を作る（#34）。
#   bash prepare.sh <作業フォルダ>
# 作るもの:
#   <作業フォルダ>/src/          chromium/src の浅い・部分的な checkout（断面 3b93884b）。gn gen もここで動かす（README.md）
#   <作業フォルダ>/target/       解析対象: mojo・ipc・ipcz だけを、散文の文書を外して 1 コミットにした git リポジトリ
#   <作業フォルダ>/answer-key/   隔離した文書（mojo の *.md・mojo/docs・mojo/core/doc）
# コードの中のコメントは外さない（S0 と同じ制約。報告書を参照）。
set -euo pipefail
WORK=${1:?作業フォルダ}
COMMIT=3b93884b574aefad8db957378bd158d51f25cada
mkdir -p "$WORK"
cd "$WORK"
if [ ! -d src/.git ]; then
  git init -q src
  git -C src remote add origin https://chromium.googlesource.com/chromium/src.git
  git -C src config remote.origin.promisor true
  git -C src config remote.origin.partialclonefilter blob:none
  git -C src fetch -q --depth 1 --filter=blob:none origin "$COMMIT"
  # *.gn・*.gni は全部（gn が全体のグラフを読む）、ソースは mojo が使うところだけ
  { echo '/*'; echo '!/*/'; echo '*.gn'; echo '*.gni'
    for d in mojo ipc base build buildtools build_overrides testing tools url crypto third_party/abseil-cpp third_party/ipcz \
      third_party/protobuf third_party/perfetto third_party/boringssl third_party/zlib third_party/jinja2 third_party/markupsafe \
      third_party/ply third_party/modp_b64 third_party/rust third_party/libevent third_party/simdutf components/policy \
      third_party/libc++ third_party/libc++abi third_party/llvm-libc third_party/compiler-rt third_party/icu; do echo "/$d/"; done
  } | git -C src sparse-checkout set --no-cone --stdin
  git -C src checkout -q "$COMMIT"
fi
[ "$(git -C src rev-parse HEAD)" = "$COMMIT" ]
rm -rf target answer-key
mkdir target answer-key
# git archive は、部分的な clone では手元に無いブロブを 1 つずつ取りに行くので、作業ツリーから写す
git -C src ls-files -z mojo ipc third_party/ipcz build/build_config.h build/buildflag.h .gn | tar -C src --null -T - -c | tar -x -C target
( cd target
  find . \( -iname '*.md' -o -iname 'README*' -o -path './mojo/docs/*' -o -path './mojo/core/doc/*' \) -type f -print0 | while IFS= read -r -d '' f; do
    mkdir -p "../answer-key/$(dirname "$f")"; mv "$f" "../answer-key/$f"
  done
  git init -q -b main
  git add -A -f
  git -c user.name=atlas-s1 -c user.email=s1@example.invalid commit -qm "chromium ${COMMIT:0:8} mojo S1 holdout snapshot"
)
echo "target: $WORK/target ($(git -C target ls-files | wc -l) files)"
echo "answer-key: $WORK/answer-key ($(find answer-key -type f | wc -l) files)"
