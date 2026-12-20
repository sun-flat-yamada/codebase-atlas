# 様式: basic-design-ja（基本設計書・現状）

納品用の設計書の様式の雛形（#120）。`atlas_run.py deliver render --format basic-design-ja` が、
事実の台帳（`facts/ledger.jsonl`）と AI 用の項目（`ai-knowledge/items/`）から
`deliverables/basic-design-ja/current/document.md` を決定的に作る。

## 契約（固定のファイル名）

| ファイル | 中身 |
|---|---|
| `format.json` | 章ごとに、どの記録（`items` か `facts`）のどの種類（`types`・`kinds`）を、どの欄（`columns`）で表にするか |
| `template.md` | 文書の骨組み。`{{title}}`・`{{baseline}}`・`{{chapter:<章 ID>}}`・`{{to_be}}` を置く。章はすべて 1 回ずつ置く |
| `README.md` | この説明 |

欄に使える名前: 項目は `id`・`title`・`summary`・`type`・`part`・`presence`・`state`・`sources`、
事実は `id`・`claim`・`kind`・`part`・`presence`・`state`・`sources`・`impact`。

## 決まり

- 現状（As-Is）だけを書く。作り直し（To-Be）は人が `deliverables/<様式>/to-be.md` に書く（ツールは書き換えない）。
- 根拠の無い欄は UNKNOWN（GP-5）。構成の条件と高影響は、無ければ「—」。
- 否認の項目と、否認の項目にしか載っていない事実は載せない（載せなかった数は版の記録に出る）。
- 未確認・要再確認の行は載せる。表には必ず確認状態の欄があり、様式が書いていなければ最後に足す。

新しい様式はこのディレクトリを写して `format.json` と `template.md` を直す。様式は業務ドメインの語を持たない形にする
（社内の様式名・顧客名などは、対象ごとの様式をこのリポジトリの外に置き、`--format <パス>` で渡す）。
