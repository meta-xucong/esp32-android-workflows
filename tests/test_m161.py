import tempfile
import unittest
from pathlib import Path

from phoneflow import offline, pipeline
from phoneflow.runner import resolve
from phoneflow.storage import open_store


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.rows = [dict(platform=p, post_ref="p", id="same", text="城市骑行", stats={"likes": n})
                     for p, n in (("xhs", 7), ("douyin", 10))]
        self.rows.append(dict(platform="xhs", post_ref="p", id="next", text="其他", stats={}))

    def test_nested_and_indexed_paths_are_data_only(self):
        scope = {"s": {"items": self.rows, "weird": "$s.items.0.text", "file": {"path": "result.xlsx"}}}
        self.assertEqual(resolve("$s.items.1.stats.likes", scope), 10)
        self.assertEqual(resolve("$s.weird", scope), "$s.items.0.text")
        self.assertEqual(resolve("$s.file.path", scope), "result.xlsx")
        for value in ("$s.items.5", "$s.items.-1", "$s.items.__class__", "$s.items.2.stats.likes"):
            self.assertIsNone(resolve(value, scope, allow_missing=True))
            with self.assertRaises(KeyError):
                resolve(value, scope)

    def test_filter_before_top_and_projection_preserves_identity(self):
        result = pipeline.select(None, source=self.rows, where=[{"field": "text", "op": "contains", "value": "骑行"}],
                                 sort_by="stats.likes", limit=1, fields=["stats.likes"],
                                 group_by="platform", sum_by="stats.likes")
        self.assertEqual((result["count"], result["selected"], result["sum"]), (2, 1, 17))
        self.assertEqual([g["sum"] for g in result["groups"]], [7, 10])
        self.assertEqual(result["items"][0], {"platform": "douyin", "post_ref": "p", "id": "same",
                                                "stats.likes": 10})
        self.assertEqual(resolve("$s.items.0.stats.likes", {"s": result}), 10)
        self.assertIn("text", self.rows[1])

    def test_empty_zero_and_unknown_sort(self):
        for order in ("asc", "desc"):
            found = pipeline.select(None, source=self.rows, sort_by="stats.likes", order=order)
            self.assertEqual(found["items"][-1]["id"], "next")
        self.assertEqual(pipeline.select(None, source=self.rows, limit=0)["items"], [])
        self.assertEqual(pipeline.select(None, source=[], limit=5)["count"], 0)
        for params in (dict(limit=-1), dict(order="eval"), dict(where=[dict(field="text", op="eval", value="x")])):
            with self.assertRaises(ValueError):
                pipeline.select(None, source=[], **params)

    def test_compound_loop_keys_do_not_collide_across_platforms(self):
        flow = {"name": "pick", "params": {"rows": self.rows}, "steps": [
            {"id": "pick", "action": "data.select", "args": {"source": "$params.rows", "limit": 2}},
            {"id": "by_comment", "action": "data.merge", "foreach": "$pick.items",
             "key_fields": ["platform", "post_ref", "id"], "args": {"sources": [[{"name": "$item.platform"}]]}},
            {"id": "joined", "action": "data.merge", "args": {"sources": ["$by_comment.rows"]}},
        ]}
        r = offline.execute(self.root, snapshot={"flow": flow, "fixture": {}})
        with open_store(self.root) as store:
            steps = store.outcomes(r["run_id"])
        self.assertEqual(steps["joined", "-"].output["rows"], [{"name": "xhs"}, {"name": "douyin"}])
        self.assertEqual(len([k for k, _ in steps if k == "by_comment"]), 2)
