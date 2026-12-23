# RocksDB で 3 つの手法を比べる道具（#251）

結果は [docs/evaluations/2026-12-23-three-way-rocksdb.md](../../docs/evaluations/2026-12-23-three-way-rocksdb.md)。
解析の成果と答えは置かない（置くのは問い・手順・採点の道具だけ）。

| ファイル | 中身 |
|---|---|
| `files.txt` | 調べる範囲（RocksDB `886be241` の 21 ファイル） |
| `questions.json` | 40 問と答えの要点。どの手法も走らせる前に固定した |
| `questions-holdout.json` | 構造の 10 問。`atlas usage` を実装した後、答えさせる前に作った |
| `qa.py` | 条件ごとのフォルダを渡して答えさせ、費用と時間を集める |
| `grade.py` | 条件を伏せて採点する（`run`）・集計する（`report`） |
| `claims.py` | 主張を抜き取り、出所を伏せてコードと照らす |

```bash
python3 -c "import json;print(json.dumps([{k: q[k] for k in ('id','question')} for q in json.load(open('questions.json'))['questions']]))" > q.json
python3 qa.py q.json conds answers.jsonl                 # conds/<条件>/how.txt と資料。鍵の入ったファイルは近くに置かない
python3 grade.py run questions.json answers.jsonl g1.jsonl --grader g1 --model opus
python3 grade.py run questions.json answers.jsonl g2.jsonl --grader g2 --model sonnet
cat g1.jsonl g2.jsonl > grades.jsonl && python3 grade.py report questions.json answers.jsonl grades.jsonl
python3 claims.py <rsf の spec-extraction/02-analysis> <Atlas の facts/ledger.jsonl> <ソース> claims.jsonl
```

- 走らせる AI からは、鍵・ほかの条件・ほかの手法の成果を見えなくする（この測定では `unshare -m` と tmpfs で隠した）。
- `grade.py run` は、採点していない条件が 1 つでもある問いを、全条件まとめて採点し直す（並べて比べるため）。`report` は後の採点を使う。
