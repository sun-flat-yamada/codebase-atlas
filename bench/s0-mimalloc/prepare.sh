#!/usr/bin/env bash
# S0（mimalloc）の解析対象と答え（Answer Key）を作る（#34）。
#   bash prepare.sh <作業フォルダ>
# 作るもの:
#   <作業フォルダ>/mimalloc/     upstream の clone（断面 a959ed11 = v3.7.2-5）
#   <作業フォルダ>/target/       解析対象: 断面のうちコード・ビルド定義だけを 1 コミットにした git リポジトリ
#   <作業フォルダ>/answer-key/   隔離した Reference 文書（readme.md・doc/・docs/・すべての readme.md）
# 散文の文書は解析対象から外す（生成役・検証役が読めないように）。コードの中のコメントは外さない（S0 の制約。報告書を参照）。
set -euo pipefail
WORK=${1:?作業フォルダ}
COMMIT=a959ed113802407dfc01bc6a53a5a60fc6ec6f54
mkdir -p "$WORK"
cd "$WORK"
[ -d mimalloc ] || git clone -q https://github.com/microsoft/mimalloc.git mimalloc
git -C mimalloc cat-file -e "$COMMIT^{commit}"
rm -rf target answer-key
mkdir target answer-key
git -C mimalloc archive "$COMMIT" src include test cmake CMakeLists.txt mimalloc.pc.in LICENSE .gitattributes .gitignore azure-pipelines.yml | tar -x -C target
git -C mimalloc archive "$COMMIT" readme.md doc docs SECURITY.md | tar -x -C answer-key
( cd target
  find . -iname 'readme.md' -print0 | while IFS= read -r -d '' f; do
    mkdir -p "../answer-key/$(dirname "$f")"; mv "$f" "../answer-key/$f"
  done
  git init -q -b master
  git add -A
  git -c user.name=atlas-s0 -c user.email=s0@example.invalid commit -qm "mimalloc ${COMMIT:0:8} S0 holdout snapshot"
)
echo "target: $WORK/target ($(git -C target ls-files | wc -l) files)"
echo "answer-key: $WORK/answer-key ($(find answer-key -type f | wc -l) files)"
