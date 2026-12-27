# AI が覚えていないコードでの比較（#253 の 2 回目）

[1 回目](../wide-rocksdb/README.md)は RocksDB で行い、資料もコードも渡さない AI が、ほかと近い点を取った。
ここでは、モデルの学習より後に書かれたコードで、同じ形の課題をやり直す。道具は `../wide-rocksdb/` の `wide.py` と `pool.py` を使う。

## 決めたこと（資料を作る前・本番を走らせる前に固定した）

- 対象: `awslabs/aidlc-workflows`（fork の `af0166c`）の `core/tools/*.ts` 135 ファイル・約 27.8 万行のうち、並行作業（swarm・bolt）と区切りの確認を
  受け持つ 5 ファイル・9,344 行（`files.txt`）。どのファイルも 2026-12-16 に足された。ほかのファイルは文脈として読める。
  リポジトリの説明文書とテストは、どの条件にも渡さない（答えに近いことが書いてあるため）。
- 負荷: 作業記憶は 4.5 万トークン（範囲のコードは約 43 万バイトで、その約 3 分の 1）。1 回の Read は 8,000 トークンまで。
  1 回目は、まとめ読みで条件ごとに負荷がずれたので、上限を足した。試しに 1 回走らせると、圧縮は 3 回起き、最大は 6.7 万トークンだった。
- 手法: reverse-spec-flow（上流の `caa0a9d`。独立検証と是正まで行う）・graphify（上流の 0.9.132）・codebase-atlas（この PR の版）。
  書く役のモデルは同じ。対象に合う Playbook はどちらにも無いので、使わない。人の知識が要る手順（知りたい仕組みの一覧）は、どの手法でも省く。
- ソースも読める条件（3 回ずつ）: ソースだけ / ＋reverse-spec-flow / ＋graphify / ＋codebase-atlas。
- ソースを渡さない条件（3 回ずつ）: 何も渡さない / reverse-spec-flow の仕様書 / codebase-atlas の人間用の章 / AI 用ナレッジ（短い一覧 `digest/` あり）/ 同（なし）。
  graphify のまとめは、1 回目で約束や理由を書かないと分かったので、ここでは測らない。
- 課題: `tasks.json` の `contract` と `change`。資料を作る走行には見せない。課題を書いた人（この比較をした AI）は、範囲の先頭のコメントと名前だけを見て書いた。
- 正解: 1 回目と同じ（全部の回の答えをまとめ、条件を伏せてソースで確かめる）。**母集団の全部を 2 人（sonnet と opus）が別々に採点し、2 人とも重要（3）とし、
  どちらも誤りとしなかった項目だけを「重要な項目」とする。** 1 回目は 1 人の線引きに頼ったため。
- 主な指標（この順に見る）:
  1. **毎回出る重要な項目の割合**（`key_every_run`。3 回とも挙げた ÷ 重要な項目の全部）。網羅とゆれを 1 つにした、この仕組みの目的に最も近い値。
  2. 重要な項目の網羅（`key_recall`。1 回あたり）
  3. 回どうしの一致（`agree`。何も渡さない条件が挙げた項目を除いた値も出す）
  4. 誤りの割合（`wrong_in_pool`）・圧縮の回数・費用
- 予想: ソースだけに比べて、codebase-atlas と reverse-spec-flow は 1 と 3 が高い。`digest/` があると、AI 用ナレッジだけの条件の 2 と 3 が上がる。
  人間用の章だけの条件は、量が多いぶん圧縮が多く、reverse-spec-flow の仕様書より 2 が低い。
- 限界: 1 つのコードベース・1 つのモデル・3 回ずつ。読み手は AI で、人の試験ではない。コメントの多いコードで、コメントが約束を書いている所がある。

## 結果

[docs/evaluations/2026-12-27-wide-tasks-unseen.md](../../docs/evaluations/2026-12-27-wide-tasks-unseen.md)。誤りの割合は、抜き取り（`check`）をせず、母集団の全部の判定から数えた。

## 使い方

```bash
python3 ../wide-rocksdb/wide.py tasks.json files.txt <条件のフォルダ> <出力> --reps 3 --window 45000 --read-max 8000
python3 ../wide-rocksdb/pool.py merge tasks.json <出力>/runs.jsonl pool.jsonl --task contract   # change も
python3 ../wide-rocksdb/pool.py verify tasks.json pool.jsonl <ソース> verdicts.jsonl --grader g1 --model sonnet   # g2 は opus
python3 ../wide-rocksdb/pool.py report <出力>/runs.jsonl pool.jsonl verdicts.jsonl checks.jsonl --grader g1+g2
```
