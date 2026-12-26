"""T15. Local entry points, command budgets and simulated wireless recovery."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import archive, entry, live, runtime, tasks
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.device.android import Android, bound_service
from phoneflow.device.commands import Control, DeviceOffline, Scripted, StopRequested
from phoneflow.storage import open_store
from tools.install_skill import install


ROOT = Path(__file__).resolve().parents[1]
HOME = {"flow": {"name": "home", "steps": [{"id": "nav", "action": "android.home"}]}}
SERVICE = b"fixture _adb-tls-connect._tcp. target:second\n"
ONLINE = b"List of devices attached\ntarget:second\tdevice\n"


class OperationsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def simulate(self, services=SERVICE, devices=ONLINE, *, stale=None, snapshot=HOME):
        self.stale = stale or Scripted(DeviceOffline())
        self.host, self.new = Scripted(services, devices), Scripted()
        transports = {(): self.host, ("-s", "old"): self.stale, ("-s", "target:second"): self.new}
        control = Control()
        with patch("phoneflow.device.android.Process", side_effect=lambda _, *args: transports[args]), \
                patch.object(Control, "pause"):
            phone = Android.adb("synthetic", "old", control, wireless_service="fixture")
            return runtime.execute(self.root, snapshot=snapshot, control=control,
                                   build_actions=lambda _: live.registry(phone, {}))

    def test_saved_tls_name_can_recover_to_its_online_endpoint_without_config_change(self):
        name = "fixture._adb-tls-connect._tcp"
        self.assertEqual(bound_service(name + "."), "fixture")
        for raw in ("usb", "new:port", "fixture._adb-tls-pairing._tcp", name + ".other"):
            self.assertIsNone(bound_service(raw))
        config = self.root / "demo.toml"
        config.write_text('[device]\ndriver="adb"\nalias="lab"\nserial="' + name + '"\n', encoding="utf-8")
        host, stale, new = Scripted(SERVICE, ONLINE), Scripted(DeviceOffline()), Scripted()
        transports = {(): host, ("-s", name): stale, ("-s", "target:second"): new}
        with patch("phoneflow.device.android.Process", side_effect=lambda _, *args: transports[args]), \
                patch("phoneflow.live.Foreground") as lock:
            result = live.execute(self.root, alias="lab", config=config, snapshot=HOME)
        self.assertEqual((result["status"], result["recovered"]), ("completed", 1))
        self.assertEqual(host.calls, [("mdns", "services"), ("devices",)])
        self.assertEqual(stale.calls, new.calls)
        lock.assert_called_once_with("fixture")

    def test_port_change_only_on_failure_and_counters_accumulate_on_resume(self):
        result = self.simulate(services=SERVICE + b"other _adb-tls-connect._tcp. other:port\n",
                               devices=ONLINE + b"other:port\tdevice\n")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.host.calls, [("mdns", "services"), ("devices",)])
        self.assertEqual(self.stale.calls, [("shell", "input keyevent KEYCODE_HOME")])
        self.assertEqual(self.new.calls, self.stale.calls)
        rid = result["run_id"]
        stats = tasks.stats(self.root)
        self.assertEqual((stats["invocations"], stats["retries"], stats["reconnects"]), (1, 1, 1))
        self.assertEqual((stats["device_calls"], stats["host_calls"], stats["layout_reads"],
                          stats["screenshots"]), (2, 2, 0, 0))
        self.assertEqual(runtime.execute(self.root, run_id=rid,
                                         build_actions=lambda _: live.registry(None, {})), result)
        total = tasks.stats(self.root, rid)
        self.assertGreaterEqual(total["elapsed_ms"], stats["elapsed_ms"])
        self.assertEqual((total["invocations"], total["device_calls"], total["retries"]), (2, 2, 1))
        with open_store(self.root) as store, store.db:
            store.db.execute("DELETE FROM run_stats")
        self.assertEqual(tasks.stats(self.root, rid), {"status": "completed", "run_id": rid, "invocations": 0})

    def test_ambiguous_missing_or_unavailable_device_never_changes_target(self):
        for services, devices in (
            (SERVICE + b"fixture _adb-tls-connect._tcp. third:port\n", ONLINE),
            (SERVICE, ONLINE + b"fixture._adb-tls-connect._tcp\tdevice\n"),
            (SERVICE.replace(b"fixture", b"fixture-other"), ONLINE),
            (SERVICE.replace(b"connect", b"pairing"), ONLINE),
            (SERVICE, b"target:second\tunauthorized\nother:port\tdevice\n"),
            (SERVICE, b"target:second\toffline\n"),
            (b"", b""),
        ):
            with self.subTest(services=services, devices=devices):
                result = self.simulate(services, devices)
                self.assertEqual((result["status"], result["reason"]), ("interrupted", "DeviceOffline"))
                self.assertEqual(len(self.host.calls), 2)
                self.assertEqual(len(self.stale.calls), 1)
                self.assertFalse(self.new.calls)
                self.assertEqual(tasks.stats(self.root)["reconnects"], 1)

    def test_stop_during_discovery_releases_task_without_more_calls(self):
        result = self.simulate(services=StopRequested())
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(self.host.calls, [("mdns", "services")])
        self.assertFalse(self.new.calls)
        self.assertEqual(tasks.status(self.root, active=True)["active"], [])
        self.assertEqual(self.simulate(stale=Scripted())["status"], "completed")

    def test_no_probe_or_screen_capture_for_plain_browse(self):
        flow = {"name": "feed", "steps": [{"id": "watch", "action": "douyin.browse", "args": {"count": 4}}]}
        result = self.simulate(stale=Scripted(), snapshot={"flow": flow})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(self.stale.calls), 4)
        self.assertTrue(all("input swipe" in args[-1] for args in self.stale.calls[1:]))
        self.assertFalse(self.host.calls)
        stats = tasks.stats(self.root)
        self.assertEqual(stats["device_calls"], 4)
        self.assertFalse(any(stats[k] for k in ("layout_reads", "screenshots", "retries", "reconnects")))
        control = Control()
        phone = Android(Scripted(b"<hierarchy><node/></hierarchy>"), control)
        phone.layout()
        self.assertEqual(dict(control.metrics), {"device_calls": 1, "layout_reads": 1})

    def test_clock_rollback_never_selects_older_task_or_report(self):
        # Actual offline runs persist wall timestamps for display but latest
        # means insertion order even if Windows/WSL adjusts its clock.
        with patch("phoneflow.storage.timestamp",return_value="2026-12-26T08:00:00+00:00"):
            first=entry.launch(self.root,preset="xhs_note_review")["run_id"]
        with patch("phoneflow.storage.timestamp",return_value="2026-12-26T07:59:00+00:00"):
            second=entry.launch(self.root,preset="xhs_note_review")["run_id"]
        with patch("phoneflow.storage.timestamp",return_value="2026-12-26T07:58:00+00:00"):
            third=entry.launch(self.root,preset="xhs_note_review",mock_alias="mock/other")["run_id"]
        self.assertEqual(tasks.status(self.root)["run_id"],third)
        self.assertEqual(tasks.status(self.root,brief=True)["run_id"],third)
        self.assertEqual(tasks.status(self.root,device="mock")["run_id"],second)
        self.assertEqual(archive.latest(self.root),third)
        self.assertEqual(archive.latest(self.root,device="mock"),second)
        page=archive.history(self.root,limit=2)["runs"]
        self.assertEqual([r["run_id"] for r in page],[third,second])
        self.assertEqual(page[0]["created_at"],"2026-12-26T07:58:00+00:00")
        self.assertEqual([r["run_id"] for r in archive.history(self.root,before=second)["runs"]],[first])
        self.assertEqual([r["run_id"] for r in archive.history(self.root,device="mock")["runs"]],[second,first])

    def test_skill_cli_and_shortcut_return_same_offline_counts(self):
        skill = install(self.root / "codex") / "scripts" / "phone.py"
        plan = ["batch", "--plan", str(ROOT / "examples/batch.json")]
        def launch(*args):
            proc = subprocess.run([sys.executable, *args], cwd=ROOT, timeout=45, capture_output=True,
                                  encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1",
                                                        "PHONEFLOW_WORK_DIR": str(self.root)})
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            return proc.stdout

        def cli(*args):
            return dispatch(parse_args([*args, "--work-dir", str(self.root)]))

        with self.assertRaises(LookupError):
            cli("export", "--latest")
        direct = json.loads(launch("-m", "phoneflow", *plan, "--work-dir", str(self.root)))
        installed = json.loads(launch(str(skill), *plan, "--work-dir", str(self.root)))
        text = launch("-m", "phoneflow.shortcut", *plan)
        shortcut = tasks.status(self.root)
        self.assertIn("离线模拟", text)
        self.assertIn("6/6", text)
        self.assertIn(shortcut["run_id"], text)
        for result in (direct, installed, shortcut):
            self.assertEqual((result["mode"], result["posts"], result["comments"]), ("mock", 5, 5))
        for result in (direct, installed):
            self.assertNotIn("parts", result)
            self.assertEqual((result["part_count"], result["parts_completed"]), (6, 6))
            self.assertEqual(len(cli("status", result["run_id"])["parts"]), 6)
        self.assertEqual(len(shortcut["parts"]), 6)
        self.assertEqual(len(cli("history")["runs"]), 3)
        self.assertEqual(cli("stats")["device_calls"], 0)
        self.assertEqual(cli("gaps", "--latest")["gaps"], direct["gaps"])
        self.simulate(stale=Scripted())
        self.assertEqual(archive.latest(self.root), shortcut["run_id"])
        self.assertEqual(cli("export", "--latest")["comments"], direct["comments"])
