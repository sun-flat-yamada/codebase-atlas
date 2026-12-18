# Research（調査記録）

codebase-atlas に取り込む手法を選ぶための調査を、日付ごとに 1 ファイルで残す。

- 調査記録は**その時点の事実の記録**として書き換えない。状況が変わったら、新しい日付のファイルを足して前の記録を指す。
- ただし、同じ調査の誤り（出典の本文との食い違い・出典の欠け）を直すときと、その調査をもとに決まったことを書き足すときは、
  同じファイルを直してよい。直したら末尾の「改訂履歴」に日付と内容を残す。
- 取り込むかどうかは調査だけで決めない。自分のリポジトリでの A/B（ナレッジあり／なしで成功率・トークン・ツール呼び出しを比べる）で
  効果が出たものだけを、GP/SB の改訂として取り込む（[designs/knowledge-atlas-method.md](../designs/knowledge-atlas-method.md) の「新しい手法の取り込み」）。
- 解析対象のコード・顧客名・非公開の情報は書かない（このリポジトリは公開されている）。出典は公開されている一次情報に限る。

| 日付 | 調査 | 取り込み先 |
|------|------|-----------|
| 2026-12-17〜18（2026-12-19 改訂） | [コードからAI用・人間用ナレッジを作る最新手法](2026-12-knowledge-from-code.md)（知識束の形式・構造索引・wiki 生成・差分更新・品質評価・条件コンパイル・大規模化・確認状態と監査・計画してから調べる探索） | [knowledge-atlas-method.md](../designs/knowledge-atlas-method.md)・[configuration-views.md](../designs/configuration-views.md)・[scale-and-autonomous-run.md](../designs/scale-and-autonomous-run.md)・[review-status-and-audit.md](../designs/review-status-and-audit.md)・[planned-exploration.md](../designs/planned-exploration.md) |
