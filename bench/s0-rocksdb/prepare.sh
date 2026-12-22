#!/usr/bin/env bash
# S0 の 2 つ目（RocksDB）の解析対象と答え（Answer Key）を作る（#34）。
#   bash prepare.sh <作業フォルダ>
# 作るもの:
#   <作業フォルダ>/rocksdb/      upstream の clone（断面 886be241）
#   <作業フォルダ>/target/       解析対象: 断面から散文の文書を外して 1 コミットにした git リポジトリ
#   <作業フォルダ>/answer-key/   隔離した文書（docs/・wiki/・claude_md/・unreleased_history/ と、すべての .md・README）
# java/・docs/（サイト）・.github/・buckifier/・BUCK・c_api_gen/ は、書き込みの経路にもビルドにも関わらないので解析対象に入れない。
# コードの中のコメントは外さない（S0 の制約。報告書を参照）。
set -euo pipefail
WORK=${1:?作業フォルダ}
COMMIT=886be2417a8c4e1382f543f1d61ddfd8aaa67b1d
mkdir -p "$WORK"
cd "$WORK"
[ -d rocksdb ] || git clone -q --filter=blob:none https://github.com/facebook/rocksdb.git rocksdb
git -C rocksdb cat-file -e "$COMMIT^{commit}"
rm -rf target answer-key
mkdir target answer-key
git -C rocksdb archive "$COMMIT" | tar -x -C target
( cd target
  for d in docs wiki claude_md unreleased_history; do mv "$d" ../answer-key/; done
  rm -rf java .github buckifier BUCK c_api_gen
  find . -type f \( -iname '*.md' -o -iname 'README*' \) -print0 | while IFS= read -r -d '' f; do
    mkdir -p "../answer-key/$(dirname "$f")"; mv "$f" "../answer-key/$f"
  done
  git init -q -b master
  git add -A -f  # 断面の .gitignore は *.cmake なども除くので、追跡中のファイルが落ちないように -f
  git -c user.name=atlas-s0 -c user.email=s0@example.invalid commit -qm "rocksdb ${COMMIT:0:8} S0 holdout snapshot"
)
echo "target: $WORK/target ($(git -C target ls-files | wc -l) files)"
echo "answer-key: $WORK/answer-key ($(find answer-key -type f | wc -l) files)"
