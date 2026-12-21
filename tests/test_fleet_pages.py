"""Stable navigation of a changing local fleet listing, without running any jobs."""
import tempfile
import unittest
from pathlib import Path

from phoneflow import fleet_store as fleets, tasks
from phoneflow.__main__ import dispatch, parse_args, exit_code
from phoneflow.shortcut import describe
from phoneflow.storage import open_store
from phoneflow.summary import compact


class PageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(open_store(self.root))
        self.ids = [self.create() for _ in range(3)]
        self.complete(self.ids[1:])

    def create(self):
        return fleets.create(self.store, {"jobs": [{"device": "mock"}]}, "mock")

    def complete(self, ids):
        with self.store.db as db:
            db.executemany("UPDATE fleet_jobs SET state='completed' WHERE fleet_id=?", [(i,) for i in ids])

    def page(self, **kwargs):
        return fleets.status(self.root, limit=1, **kwargs)

    def assert_stale(self, page):
        self.assertEqual(page["status"], "refresh_required")
        self.assertEqual(compact(page)["status"], "refresh_required")
        self.assertNotIn("next_cursor", page)
        self.assertIn("首页", describe(page))
        self.assertEqual(exit_code("fleet-status", page), 2)

    def test_completion_moves_oldest_to_last(self):
        first = self.page()
        self.assertEqual(first["remaining_count"], 2)
        self.complete(self.ids[:1])
        self.assert_stale(self.page(cursor=first["next_cursor"]))
        self.assertEqual([r["fleet_id"] for r in fleets.status(self.root)["fleets"]], self.ids[::-1])

    def test_stop_and_filter_transition(self):
        with tasks.ownership(self.root, "fleet/" + self.ids[0]):
            fleets.set_generation(self.store, self.ids[0], "a" * 32)
            first = self.page()
            fleets.stop(self.root, self.ids[0])
            self.assert_stale(self.page(cursor=first["next_cursor"]))
            self.assertEqual(self.page()["fleets"][0]["status"], "stop_requested")

    def test_insert_and_filter_change_do_not_look_like_end_of_list(self):
        first = self.page(state="completed")
        self.assert_stale(self.page(cursor=first["next_cursor"]))
        new_id = self.create()
        # An unrelated inserted plan doesn't move the filtered page.
        self.assertEqual(self.page(state="completed", cursor=first["next_cursor"])["remaining_count"], 0)
        self.complete([new_id])
        self.assert_stale(self.page(state="completed", cursor=first["next_cursor"]))

    def test_compact_cursor_and_legacy_navigation(self):
        more = [self.create() for _ in range(6)]
        expected = more[::-1] + [self.ids[0], self.ids[2], self.ids[1]]
        first = compact(fleets.status(self.root))
        self.assertEqual(first["remaining_count"], 4)
        self.assertIn("--cursor " + first["next_cursor"], describe(first))
        second = compact(dispatch(parse_args(["fleet-status", "--cursor", first["next_cursor"],
                                             "--work-dir", str(self.root), "--summary"])))
        legacy = fleets.status(self.root, before=first["next_before"])
        self.assertEqual([r["fleet_id"] for r in first["fleets"] + second["fleets"]], expected)
        self.assertEqual(second["fleets"], compact(legacy)["fleets"])
        self.assertNotIn("next_cursor", second)
        with self.assertRaises(LookupError):
            self.page(before="missing")

    def test_static_one_by_one_across_all_priorities(self):
        self.create()
        with tasks.ownership(self.root, "fleet/" + self.ids[1]):
            fleets.set_generation(self.store, self.ids[1], "c" * 32)
            expected = fleets.status(self.root)["fleets"]
            cursor = None
            for index, row in enumerate(expected):
                page = self.page(cursor=cursor)
                self.assertEqual(page["fleets"], [row])
                self.assertEqual(page["remaining_count"], len(expected) - 1 - index)
                cursor = page.get("next_cursor")
            self.assertIsNone(cursor)

    def test_corrupt_cursor_has_no_side_effects(self):
        self.assert_stale(self.page(cursor="bad"))
        self.assertEqual(self.page()["total"], 3)
        with self.assertRaises(ValueError):
            fleets.status(self.root, self.ids[0], cursor="bad")

    def test_deep_anchor_and_progress_in_same_tier(self):
        extra = [self.create() for _ in range(9)]
        state = "interrupted"
        front = fleets.status(self.root, limit=6, state=state)
        with self.store.db as db:
            db.execute("UPDATE fleet_jobs SET state='interrupted' WHERE fleet_id=?", (extra[0],))
        next_page = fleets.status(self.root, state=state, limit=2, cursor=front["next_cursor"])
        self.assertEqual([r["fleet_id"] for r in next_page["fleets"]], [extra[2], extra[1]])
        last = fleets.status(self.root, state=state, limit=4, cursor=next_page["next_cursor"])
        self.assertEqual([r["fleet_id"] for r in last["fleets"]], [extra[0], self.ids[0]])
        self.assertEqual(last["remaining_count"], 0)
