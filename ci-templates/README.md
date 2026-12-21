# CI の雛形（解析対象に写す）

codebase-atlas を導入した解析対象のリポジトリで、確認の台帳を回すための GitHub Actions の雛形。
`atlas_run.py init` はこのフォルダをツールの写し（`codebase-atlas/tool/ci-templates/`）に入れるだけで、
解析対象の `.github/workflows/` には書かない（解析対象のコードは変えない）。写すのは人。

```bash
python3 codebase-atlas/tool/tools/atlas_run.py ci-template                     # 雛形の一覧
python3 codebase-atlas/tool/tools/atlas_run.py ci-template atlas-audit > .github/workflows/atlas-audit.yml
python3 codebase-atlas/tool/tools/atlas_run.py ci-template atlas-pr-review > .github/workflows/atlas-pr-review.yml
```

`ci-template` は本線のブランチ名（`atlas/<名前>`）を埋める。中身を読んでからコミットする。

| 雛形 | 起動 | すること |
|------|------|----------|
| `atlas-audit` | 週次・`v*` のタグ・手動 | `review audit` で古さを検出し、報告（`review/audit/<日付>.md`）と台帳を本線に積む。作り直す単位の作業リストを成果物に残す |
| `atlas-pr-review` | PR を開く・更新する・マージする、手動 | 確認をお願いしたい単位を PR にコメントし、マージしたら PR のコメントの `/atlas-review` 行を書いた人の名前で台帳に積む |

PR のコメントでの確認の書き方（1 行 1 件。コードブロックの中の行は読まない）:

```
/atlas-review <単位> confirmed [一言]
/atlas-review <単位> corrected <どう直したか>
/atlas-review <単位> disputed <fix|remove|regenerate> <理由>
/atlas-review <単位> not_applicable <outside_scope|config_excluded|dead_code|generated_code|superseded> [一言]
```

- どちらも LLM を呼ばない。動かすのは本線にあるツールの写しだけで、PR のコードは取り出さない。
- PR のコメントのほか、PR のレビューの本文に書いた行も読む。
- 書いた後にコミットが積まれた行は、見ていない変更を確認したことになるので記録しない（ジョブが失敗して知らせる）。
  マージした中身を見てもう一度コメントし、手動（`workflow_dispatch`）で記録し直す（同じ人が同じ単位を後で確認し
  直していれば、古い行は知らせない）。
- コミットが積まれた時刻は、`map` のジョブが動いた時刻で見る。積んですぐ（ジョブが終わる前）のコメントと、この版の
  テンプレートを入れる前から開いていた PR のコメントは記録されない。PR のレビューで書けば、GitHub がコミットを
  覚えているので、時刻によらず記録される。
- ボットと、リポジトリの権限（OWNER・MEMBER・COLLABORATOR）が無い人のコメントは読まない。
- 本線へ積む前に `check-mainline` を通す。本線へ積むジョブは `concurrency` で 1 つずつ走る。
- 確認・否認の率は `atlas_run.py review stats` で数える。

設計は [review-status-and-audit.md](../docs/designs/review-status-and-audit.md)。
