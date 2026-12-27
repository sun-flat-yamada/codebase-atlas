"""tools/atlas_weight.py（知らずに直すと壊れる事実を先に見せる。#256）と、事実の全文を 1 回だけ載せる章の単体テスト。

選べる数に上限があること、見た事実を全部記録に残すこと、選んだ事実が人間用の章で先に来ること、
どの事実の根拠つきの行も人間用の章に 1 回だけ載り、ほかの章からのリンクがその行に届くことを確かめる。
"""

from __future__ import annotations

import posixpath
import re
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_human  # noqa: E402
import atlas_run  # noqa: E402
import atlas_weight as aw  # noqa: E402


def fact(n: int, path: str = "db/a.cc", kind: str = "invariant", part: str = "db", presence: str = "") -> dict:
    refs = [{"path": path, "start": n, "end": n + 1}]
    text = f"事実 {n} の文。" + "長い説明" * 20
    return {"id": f"F-{part}-{n:010x}", "kind": kind, "claim": text, "refs": refs, "presence": presence}


class RecordTest(unittest.TestCase):
    def setUp(self) -> None:
        self.facts = [fact(n) for n in range(1, 21)]
        self.body, self.aliases = aw.context(self.facts, [])

    def test_choice_is_capped_and_every_shown_fact_is_recorded(self) -> None:
        heavy = [{"fact": f"f{n:04d}", "breaks": "state"} for n in (5, 5, 99, 4, 3, 2, 1)]
        rows = aw.accept({"heavy": heavy}, self.aliases, "m")
        self.assertEqual(len(rows), 20)
        chosen = sorted((r["rank"], i) for i, r in rows.items() if r["breaks"])
        self.assertEqual(aw.quota(20), 3)
        self.assertEqual([i for _, i in chosen], [self.facts[n]["id"] for n in (4, 3, 2)])
        self.assertIn("3 件まで", self.body)

    def test_wrong_output_is_refused(self) -> None:
        for bad in (
            {"heavy": [{"fact": "f0001", "breaks": "いろいろ"}]},
            {"heavy": [{"fact": "x", "breaks": "state"}]},
        ):
            with self.assertRaises(aw.WeightError):
                aw.accept(bad, self.aliases, "m")
        self.assertEqual(len(aw.accept({"heavy": []}, self.aliases, "m")), 20)  # 1 つも無いのは正しい答え

    def test_records_round_trip_and_bad_lines_are_reported(self) -> None:
        rows = aw.accept({"heavy": [{"fact": "f0001", "breaks": "stuck"}]}, self.aliases, "m")
        self.assertEqual(aw.parse(aw.dump(rows)), (rows, []))
        line = aw.dump({k: rows[k] for k in list(rows)[:1]})
        self.assertEqual(len(aw.parse(line + line + "{\n" + '{"id": "F-a", "breaks": "state"}\n')[1]), 2)

    def test_two_branches_that_chose_differently_merge_to_one_choice(self) -> None:
        rows = [
            aw.accept({"heavy": [{"fact": f, "breaks": b}]}, self.aliases, "m")
            for f, b in (("f0001", "stuck"), ("f0002", "state"))
        ]
        one, two = (aw.parse(aw.dump(a) + aw.dump(b)) for a, b in (rows, rows[::-1]))
        self.assertEqual(one, two)
        self.assertEqual((one[1], sum(1 for r in one[0].values() if r["breaks"])), ([], 2))

    def test_batches_split_by_size_only(self) -> None:
        facts = [*self.facts, fact(1, "net/x.cc", part="net")]
        self.assertEqual([len(b) for b in aw.batches(facts, 10**6)], [21])
        small = aw.batches(facts, 300)
        self.assertGreater(len(small), 2)
        self.assertEqual(sum(map(len, small)), 21)


class ViewTest(unittest.TestCase):
    def setUp(self) -> None:
        facts = [fact(n) for n in range(1, 6)] + [
            fact(6, "db/b.cc", "flow", presence="cfg-a"),
            fact(7, "db/b.cc", "api"),
        ]
        rows = {facts[4]["id"]: {"breaks": "silent", "rank": 1}, facts[6]["id"]: {"breaks": "state", "rank": 2}}
        self.facts = aw.attach(facts, rows)
        ids = [f["id"] for f in facts]
        self.items = [
            {"id": "AIK-db-1", "part": "db", "title": "t", "summary": "s", "type": "module", "presence": ""}
            | {"derived_from": ids, "path": "ai-knowledge/items/db/A.md"}
        ]

    def render(self) -> dict[str, str]:
        return atlas_human.render(self.facts, self.items, None, ["cfg-a"], Counter(), atlas_run.make_id)

    def check(self, out: dict[str, str]) -> None:
        self.assertEqual(atlas_human.human_problems(out, out, self.facts, self.items), [])
        text = "\n".join(out.values())
        for f in self.facts:
            r = f["refs"][0]
            self.assertEqual(text.count(f"（{r['path']}:{r['start']}-{r['end']}）"), 1, f["id"])  # 根拠つきの行は 1 回
        links = 0
        for rel, body in out.items():
            for to in re.findall(r"\]\(([^)#]+\.md(?:#[^)]*)?)\)", body):
                path, _, mark = to.partition("#")
                target = posixpath.normpath(posixpath.join(posixpath.dirname(rel), path))
                self.assertIn(target, out, rel)
                if mark:
                    links += 1
                    self.assertIn(f'<a id="{mark}"></a>', out[target])
        self.assertGreaterEqual(links, 3)

    def test_each_fact_is_written_once_and_links_resolve(self) -> None:
        out = self.render()
        self.check(out)
        page = out[f"{atlas_human.PARTITIONS_DIR}/db.md"]
        self.assertLess(page.index("事実 5 の文"), page.index("事実 1 の文"))
        first = out[atlas_human.FIRST]
        self.assertLess(first.index("事実 7 の文"), first.index("事実 5 の文"))  # 状態が壊れるものが先
        self.assertIn("00-first.md", out[atlas_human.ENTRY])
        self.assertIn("| db | [db/b.cc](02-partitions/db.md) | 1 |", out[atlas_human.BEHAVIOR])

    def test_large_partition_is_split_into_pages(self) -> None:
        with mock.patch.object(atlas_human, "PAGE_BYTES", 1500):
            out = self.render()
        self.assertIn(f"{atlas_human.PARTITIONS_DIR}/db/02.md", out)
        self.assertIn("| [db/a.cc](db/01.md) | 5 | 1 |", out[f"{atlas_human.PARTITIONS_DIR}/db.md"])
        self.check(out)

    def test_warnings_stay_and_disputed_facts_are_not_first(self) -> None:
        self.facts[4].update(caution="suspicious", impact="unique", scope="db/")
        first = self.render()[atlas_human.FIRST]
        self.assertIn("〔要注意: 誤りの疑い〕", first)
        self.assertIn("検証範囲: db/", first)
        places = atlas_human.Places()
        places.page[self.facts[4]["id"]] = "human-knowledge/02-partitions/db.md"
        code = {**self.facts[4], "claim": "あ" * 55 + "`long_name<T>` を返す"}
        line = places.brief("human-knowledge/10-nlr.md", code)
        self.assertIn("`long`…", line)
        self.assertIn("〔高影響〕〔要注意: 誤りの疑い〕", line)
        states = {"AIK-db-1": "disputed"}
        out = atlas_human.render(self.facts, self.items, None, [], Counter(), atlas_run.make_id, states)
        self.assertNotIn(atlas_human.FIRST, out)

    def test_without_weights_nothing_is_called_first(self) -> None:
        self.facts = [{k: v for k, v in f.items() if k not in ("breaks", "rank")} for f in self.facts]
        out = self.render()
        self.assertNotIn(atlas_human.FIRST, out)
        self.assertNotIn("00-first.md", out[atlas_human.ENTRY])


if __name__ == "__main__":
    unittest.main()
