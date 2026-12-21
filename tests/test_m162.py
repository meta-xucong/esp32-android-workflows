import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from phoneflow import local, offline, workflows
from phoneflow.device.commands import Control
from phoneflow.storage import open_store


class BranchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def execute(self, when):
        flow = {"name": "route", "params": {"n": 2, "state": "empty", "budget": 8, "min": 3,
                                           "missing": None, "stats": {"gaps": 1}},
                "budget": {"seconds": "$params.budget"}, "steps": [
                    {"id": "take", "action": "data.merge", "args": {"sources": [[]]}, "when": when},
                    {"id": "next", "action": "data.merge", "args": {"sources": [[]]}},
                ]}
        workflows.options(flow)
        result = offline.execute(self.root, snapshot={"flow": flow, "fixture": {}}, control=Control(run_timeout=30))
        with open_store(self.root) as store:
            rows = store.outcomes(result["run_id"])
            self.assertIn(("next", "-"), rows)
        self.assertEqual(result["status"], "completed")
        return ("take", "-") in rows

    def test_field_count_gap_and_time_logic(self):
        rules = [dict(field="$params.n", op="gte", value=2),
                 dict(field="$params.stats.gaps", op="gt", value=0),
                 dict(field="$params.state", op="in", value=["empty", "partial"])]
        self.assertTrue(self.execute(dict(all=rules, min_seconds="$params.min")))
        self.assertFalse(self.execute(dict(all=rules, min_seconds=100)))
        rules.append(dict(field="$params.stats.gaps", op="gte", value="$params.min"))
        self.assertFalse(self.execute(dict(all=rules)))
        self.assertTrue(self.execute(dict(any=rules)))

    def test_absent_is_not_zero_null_or_false(self):
        for field, op, value, expected in (("absent", "ne", 1, False), ("absent", "exists", False, True),
                                          ("missing", "eq", None, True), ("missing", "exists", True, True),
                                          ("missing", "gte", 0, False), ("n", "gt", "$params.absent", False)):
            self.assertEqual(self.execute({"all": [dict(field="$params." + field, op=op, value=value)]}), expected)

    def test_budget_fields_follow_actual_loop_consumption(self):
        self.assertTrue(self.execute({"all": [dict(field="$budget.seconds", op="lte", value=8),
                                              dict(field="$budget.items", op="exists", value=False)]}))
        gate = {"all": [dict(field="$budget.items", op="gte", value=1)]}
        flow = {"name": "quota", "budget": {"items": "$params.cap"},
                "params": {"cap": 1, "rows": [{"ref": "one"}]}, "steps": [
                    {"id": "before", "action": "data.merge", "args": {"sources": []}, "when": gate},
                    {"id": "consume", "action": "data.merge", "foreach": "$params.rows", "args": {"sources": []}},
                    {"id": "after", "action": "data.merge", "args": {"sources": []}, "when": gate}]}
        workflows.options(flow)
        result = offline.execute(self.root, snapshot={"flow": flow, "fixture": {}})
        self.assertEqual(result["status"], "completed")
        with open_store(self.root) as store:
            self.assertEqual(set(store.outcomes(result["run_id"])), {("before", "-"), ("consume", "one")})

    def test_only_declarative_operators_and_root_budget(self):
        for rules in ([], "anything", [dict(field="$params.a", op="python", value="text")],
                      [dict(field="anything", op="eq", value=1)]):
            with self.assertRaises(ValueError):
                workflows.options({"steps": [{"when": {"all": rules}}]})
        with self.assertRaises(ValueError):
            workflows.options({"steps": [], "budget": {"seconds": "$step.n"}})

    def test_coverage_uses_completed_reads_and_never_conflates_empty_with_failure(self):
        item = dict(platform="douyin", ref="v", author_ref="a")
        cases = [(None, None, "unavailable"), ([], None, "empty"), ([item], None, "unread"),
                 ([item], [dict(item, comments=[], comments_total=0)], "zero"),
                 ([item], [dict(item, comments=[dict(id="one")])], "sampled")]
        for items, notes, state in cases:
            groups = [dict(platform="douyin", items=items, notes=notes)]
            data = local.research(None, groups=groups, coverage=True)
            status = data["coverage"]["douyin"]
            self.assertEqual(status["state"], state)
            partial = local.research(SimpleNamespace(interrupted=True), groups=groups, coverage=True)
            self.assertEqual(partial["coverage"]["douyin"]["state"],
                             "interrupted" if state in ("unavailable", "unread") else state)

    def test_supplement_refreshes_coverage_without_double_counting(self):
        item = dict(platform="douyin", ref="v", author_ref="a", title="demo")
        base = local.research(None, groups=[dict(platform="douyin", items=[item])], coverage=True)
        note = dict(item, comments=[dict(id="m", text="hello")])
        result = local.supplement(None, **base, groups=[dict(platform="douyin", targets=[item], notes=[note])])
        self.assertEqual(result["coverage"]["douyin"]["state"], "sampled")
        self.assertEqual(result["coverage"]["douyin"]["comments"], 1)
        self.assertEqual(base["coverage"]["douyin"]["state"], "unread")
