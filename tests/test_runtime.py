import json
import tempfile
import unittest
from pathlib import Path

from phoneflow import local, runtime
from phoneflow.device.commands import CommandTimeout, Control, DeviceOffline
from phoneflow.runner import Action
from phoneflow.storage import open_store


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.steps = []
        self.actions = local.registry()

    def start(self, *, run_id=None, control=None):
        return runtime.execute(
            self.root, snapshot={"flow": {"name": "test", "steps": self.steps}},
            build_actions=lambda saved: self.actions, control=control,
            run_id=run_id, mode="simulated", alias="lab",
        )

    def test_disconnect_exports_available_rows_then_rebuilds_on_resume(self):
        calls = []

        def read(ctx):
            calls.append(ctx.item_key)
            if ctx.item_key == "c" and len(calls) <= 4:
                raise DeviceOffline
            return {"rows": [{"text": ctx.item_key}]}

        self.steps = [
            {"id": "posts", "action": "posts"},
            {"id": "comments", "action": "read", "foreach": "$posts.items"},
            {"id": "all", "action": "data.merge", "args": {"sources": ["$comments.rows"]}},
            {"id": "out", "action": "report.json", "args": {"rows": "$all.rows"}},
        ]
        self.actions.update({
            "posts": Action(lambda ctx: {"items": [{"ref": n} for n in "abcd"]}, device=True),
            "read": Action(read, device=True),
        })
        partial = self.start()
        self.assertEqual(partial["status"], "interrupted")
        self.assertEqual((partial["reason"], partial["rows"]), ("DeviceOffline", 2))
        self.assertEqual(calls, ["a", "b", "c", "c"])
        with open_store(self.root) as store:
            saved, items = store.load(partial["run_id"])
            self.assertEqual((saved["mode"], saved["device"]), ("simulated", "lab"))
            self.assertEqual(items["comments", "c"].status, "deferred")
            self.assertNotIn(("comments", "d"), items)
            self.assertEqual(items["out", "-"].status, "provisional")
        with self.assertRaises(runtime.DeviceMismatch):
            runtime.execute(self.root, run_id=partial["run_id"], build_actions=lambda _: {})
        final = self.start(run_id=partial["run_id"])
        self.assertEqual(calls, ["a", "b", "c", "c", "c", "d"])
        self.assertEqual(final["status"], "completed")
        rows = json.loads(Path(final["path"]).read_text(encoding="utf-8"))
        self.assertEqual([r["text"] for r in rows], list("abcd"))

    def test_gesture_timeout_never_repeats_even_on_resume(self):
        calls = []

        def slide(ctx):
            calls.append("slide")
            raise CommandTimeout

        self.steps = [{"action": "move", "id": "one"}, {"action": "other", "id": "two"}]
        self.actions.update({
            "move": Action(slide, device=True, retry_safe=False),
            "other": Action(lambda ctx: calls.append("other") or {}),
        })
        result = self.start()
        self.assertEqual(result["unknown"], 1)
        self.assertEqual(result, self.start(run_id=result["run_id"]))
        self.assertEqual(calls, ["slide", "other"])

    def test_stop_prevents_recovery_and_further_actions(self):
        calls = []

        def read(ctx):
            calls.append("read")
            ctx.control.stop.set()
            raise CommandTimeout

        self.steps = [{"action": "read", "id": n} for n in ("a", "b")]
        self.actions["read"] = Action(read, device=True)
        self.assertEqual(self.start()["status"], "interrupted")
        self.assertEqual(calls, ["read"])

    def test_expired_budget_releases_current_item_without_skipping_it(self):
        self.steps = [{"action": "long", "id": "once"}]
        self.actions["long"] = Action(lambda ctx: ctx.control.pause(10), device=True)
        result = self.start(control=Control(run_timeout=0.05))
        self.assertEqual(result["reason"], "BudgetExpired")
        self.assertEqual(result["skipped"], 0)
        self.actions["long"] = Action(lambda ctx: {}, device=True)
        self.assertEqual(self.start(run_id=result["run_id"])["status"], "completed")
