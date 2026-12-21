"""Contract checks for installed shortcuts, CLI, source identity and replay costs."""
import json
import runpy
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from phoneflow import __version__, entry, fleet, shortcut, tasks
from phoneflow.__main__ import main
from phoneflow.storage import open_store
from phoneflow.summary import compact
from tools.install_skill import install


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        installed = install(self.root)
        self.skill = runpy.run_path(str(installed / "scripts" / "phone.py"))["main"]

    def test_summary_carries_safe_recovery_counts(self):
        fields = dict(time_deferred=2, round=2, cumulative_added=3, remaining_targets=1,
                      previous_run_id="b" * 32)
        row = compact({"status": "partial", **fields, "params": {"secret": "private"}})
        self.assertEqual(row, {"status": "partial", **fields})

    def test_skill_does_not_grant_publish_options(self):
        with patch("subprocess.call") as call, redirect_stdout(StringIO()):
            for args in (["run", "other.yaml"], ["resume", "x", "--permit", "unused"],
                         ["resume", "x", "--perm=unused"], ["quick", "unknown"]):
                self.assertEqual(self.skill(args), 1)
            call.assert_not_called()

    def test_same_interrupted_result_through_three_entries(self):
        plan = self.root / "plan.json"
        plan.write_text(json.dumps({"devices": {"a": "test"}, "jobs": [
            {"device": "a", "preset": "douyin_feed"}] * 4}), encoding="utf8")
        with patch("phoneflow.entry.launch", side_effect=KeyboardInterrupt):
            saved = fleet.run(self.root, plan)
        args = ["fleet-status", saved["fleet_id"], "--work-dir", str(self.root)]
        with redirect_stdout(StringIO()) as cli:
            self.assertEqual(main([*args, "--summary"]), 0)
        view = json.loads(cli.getvalue())
        self.assertEqual((view["status"], view["remaining"]), ("interrupted", 4))
        self.assertEqual(view["resume_hint"], "fleet-resume " + saved["fleet_id"])

        def forward(argv, **kwargs):
            self.assertEqual(argv[1:3], ["-m", "phoneflow"])
            return main(argv[3:])

        with patch("subprocess.call", side_effect=forward), redirect_stdout(StringIO()) as output:
            self.assertEqual(self.skill(args), 0)
        self.assertEqual(view, json.loads(output.getvalue()))
        with patch("sys.argv", ["shortcut", *args]), redirect_stdout(StringIO()) as out:
            self.assertEqual(shortcut.main(), 0)
        self.assertEqual(out.getvalue().strip(), shortcut.describe(view))
        self.assertIn(view["resume_hint"], out.getvalue())
        with patch("subprocess.call", side_effect=forward), redirect_stdout(StringIO()) as details:
            self.assertEqual(self.skill([*args, "--details"]), 0)
        self.assertEqual(len(json.loads(details.getvalue())["jobs"]), 4)

    def test_build_identity_is_per_attempt_and_legacy_is_unknown(self):
        result = entry.launch(self.root, preset="bounded_review")
        rid = result["run_id"]
        with open_store(self.root) as store, store.db:
            self.assertIn("when", store.snapshot(rid)["requires"])
            store.db.execute("DELETE FROM run_builds WHERE run_id=?", (rid,))
        entry.launch(self.root, run_id=rid)
        old, latest = tasks.stats(self.root, rid)["attempts"]
        self.assertEqual(old["commit"], "unknown")
        self.assertEqual(latest["version"], __version__)
        self.assertRegex(latest["commit"], r"^(unknown|[0-9a-f]{40,64})$")
        self.assertIn("budget", latest["capabilities"])
        self.assertIn("when", latest["capabilities"])
        self.assertEqual(tasks.stats(self.root, rid)["device_calls"], 0)

    def test_partial_conditional_loop_cannot_start_more_reads_below_minimum(self):
        from phoneflow import runtime
        from phoneflow.device.commands import Control
        from phoneflow.runner import Action

        flow = {"name": "conditional", "params": {"items": [{"ref": "one"}, {"ref": "two"}]},
                "steps": [{"id": "reviews", "action": "read", "when": {"min_seconds": 5},
                           "foreach": "$params.items"}]}
        seen = []

        def read(ctx):
            seen.append(ctx.item_key)
            if len(seen) == 2:
                raise KeyboardInterrupt
            return {"rows": [ctx.item_key]}

        def build(_):
            return {"read": Action(read)}

        first = runtime.execute(self.root, build_actions=build, snapshot={"flow": flow})
        rid = first["run_id"]
        short = runtime.execute(self.root, build_actions=build, run_id=rid, control=Control(run_timeout=3))
        self.assertEqual(seen, ["one", "two"])
        self.assertEqual((short["status"], short["time_deferred"]), ("interrupted", 1))
        self.assertEqual(runtime.execute(self.root, build_actions=build, run_id=rid)["status"], "completed")
        self.assertEqual(seen, ["one", "two", "two"])

    def test_read_only_catalog_is_shared_and_separated_from_publish(self):
        from phoneflow import buttons, catalog
        from tools.check_materials import check_entries

        self.assertEqual(check_entries(), len(entry.PRESETS))
        self.assertEqual(entry.PRESETS, catalog.presets_for("cli"))
        self.assertEqual(buttons.BUTTON_PRESETS, set(catalog.presets_for("esp32")))
        self.assertEqual(fleet.PRESETS, set(catalog.presets_for("fleet")))
        probe = catalog.Preset("probe.yaml", True, frozenset({"cli"}))
        with patch.dict(catalog.PRESETS, probe=probe, other=probe._replace(read_only=False)):
            self.assertIn("probe", catalog.presets_for("cli"))
            self.assertNotIn("other", catalog.presets_for("cli"))
            for channel in ("fleet", "esp32", "windows", "skill"):
                self.assertNotIn("probe", catalog.presets_for(channel))

    def test_revision_handles_detached_heads_and_packed_refs(self):
        from phoneflow import build_info

        git = self.root / ".git"
        git.mkdir()
        (git / "HEAD").write_text("a" * 40 + "\n", encoding="utf8")
        self.assertEqual(build_info.checkout_commit(self.root), "a" * 40)
        (git / "HEAD").write_text("ref: refs/heads/test\n", encoding="utf8")
        (git / "packed-refs").write_text("b" * 40 + " refs/heads/test\n", encoding="utf8")
        self.assertEqual(build_info.checkout_commit(self.root), "b" * 40)
