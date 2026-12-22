"""The resident worker owns a wireless heartbeat, never Android UI or business tasks."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from phoneflow import resident_keepalive as module
from phoneflow.console.catalog import RequestError
from phoneflow.console.service import Console
from phoneflow.device.commands import DeviceOffline
from phoneflow.device.queue import Foreground


class ResidentTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.work / "phone.toml"
        self.config.write_text('[device]\ndriver="adb"\nalias="lab"\n'
                               'serial="paired._adb-tls-connect._tcp"\n', encoding="utf8")
        self.resident = module.Resident(self.work)
        self.enterContext(patch.object(module, "Foreground", side_effect=lambda k: Foreground(k, self.work)))
        self.launch = self.enterContext(patch.object(module.Resident, "_launch"))
        self.connection = self.enterContext(patch.object(module.screen, "connected_phone"))

    def enable(self):
        self.resident.toggle(self.config, "lab", True)
        return self.resident.row("lab")["token"]

    def test_opt_in_idle_and_persistence_across_console_instances(self):
        self.assertEqual(self.resident.status(self.config, "lab")["state"], "off")
        self.launch.assert_not_called()
        token = self.enable()
        second = module.Resident(self.work)
        self.assertTrue(second.status(self.config, "lab")["enabled"])
        self.assertEqual(self.enable(), token)
        self.launch.assert_called_once_with(self.config, "lab", token)

    def test_waiting_recovers_only_on_the_paired_wireless_transport(self):
        token = self.enable()
        phone = Mock(spec=["shell"])
        self.connection.side_effect = [DeviceOffline(), phone]
        state = module.tick(self.resident, self.config, "lab", token)
        self.assertEqual(state, "waiting")
        self.resident.record("lab", token, state)
        self.assertIsNone(self.resident.row("lab")["last_ok"])
        state = module.tick(self.resident, self.config, "lab", token)
        self.assertEqual(state, "running")
        self.assertEqual(self.connection.call_args.args[1:], ("paired._adb-tls-connect._tcp", "paired"))
        self.assertEqual(self.connection.call_args.kwargs, {"timeout":4})
        phone.shell.assert_called_once_with("true")
        self.resident.record("lab", token, state)
        self.assertGreater(self.resident.row("lab")["last_ok"], 0)

    def test_skips_console_tasks_and_legacy_keepalive(self):
        token = self.enable()
        for key in ("paired", "keepalive/paired"):
            lock = Foreground(key, self.work)
            self.assertTrue(lock.try_acquire())
            try:
                self.assertEqual(module.tick(self.resident, self.config, "lab", token), "busy")
            finally:
                lock.release()
        self.connection.assert_not_called()

    def test_manual_off_fences_late_state_or_pulse_and_reenable_is_new(self):
        old = self.enable()
        self.resident.toggle(self.config, "lab", False)
        self.resident.record("lab", old, "running")
        self.assertEqual(self.resident.status(self.config, "lab")["state"], "off")
        self.assertIsNone(module.tick(self.resident, self.config, "lab", old))
        self.connection.assert_not_called()
        newest = self.enable()
        self.assertNotEqual(newest, old)
        self.resident.record("lab", old, "running")
        self.assertEqual(self.resident.row("lab")["token"], newest)
        self.assertIsNone(self.resident.row("lab")["last_ok"])

    def test_off_after_transport_ready_still_skips_heartbeat(self):
        token = self.enable()
        phone = Mock(spec=["shell"])

        def switch_off(*args, **kwargs):
            self.resident.toggle(self.config, "lab", False)
            return phone

        self.connection.side_effect = switch_off
        self.assertIsNone(module.tick(self.resident, self.config, "lab", token))
        phone.shell.assert_not_called()

    def test_reassigned_phone_cannot_inherit_existing_opt_in(self):
        token = self.enable()
        self.config.write_text(self.config.read_text(encoding="utf8").replace("paired.", "replacement."), encoding="utf8")
        self.assertIsNone(module.tick(self.resident, self.config, "lab", token))
        self.assertFalse(self.resident.status(self.config, "lab")["enabled"])
        self.connection.assert_not_called()
        self.launch.assert_called_once()

    def test_disable_available_when_transport_and_config_are_missing(self):
        token = self.enable()
        self.config.unlink()
        result = self.resident.toggle(self.config, "lab", False)
        self.assertFalse(result["enabled"])
        self.assertFalse(self.resident.current("lab", token))
        self.connection.assert_not_called()

    def test_console_needs_explicit_switch_and_known_alias(self):
        app = Console(self.work, [self.config])
        for invalid in ({"device":"wrong","enabled":True}, {"device":"lab","enabled":"true"}):
            with self.assertRaises(RequestError):
                app.toggle_keepalive(invalid)
        app.keepalive_states()
        self.launch.assert_not_called()
        self.assertTrue(app.toggle_keepalive({"device":"lab","enabled":True})["enabled"])
        self.assertFalse(app.toggle_keepalive({"device":"lab","enabled":False})["enabled"])
        self.connection.assert_not_called()

    def test_windows_launch_uses_pythonw_and_console_fallback_is_hidden(self):
        from contextlib import ExitStack
        exe = self.work / "python.exe"
        windowless = exe.with_name("pythonw.exe")
        with ExitStack() as patches:
            patches.enter_context(patch.object(module.sys, "platform", "win32"))
            patches.enter_context(patch.object(module.sys, "executable", str(exe)))
            for key, value in (("DETACHED_PROCESS", 8), ("CREATE_NEW_PROCESS_GROUP", 512),
                               ("CREATE_NO_WINDOW", 134217728)):
                patches.enter_context(patch.object(module.subprocess, key, value, create=True))
            self.assertEqual(module.background_python(), (str(exe), {"creationflags": 134218240}))
            windowless.touch()
            self.assertEqual(module.background_python(), (str(windowless), {"creationflags": 520}))

    def test_worker_retries_after_offline_and_stops_after_switch(self):
        token = self.enable()
        states = iter(["waiting", "running"])
        sleeps = 0

        def sleep(_):
            nonlocal sleeps
            sleeps += 1
            if sleeps == 2:
                self.resident.toggle(self.config, "lab", False)

        with patch.object(module, "tick", side_effect=lambda *a: next(states)) as tick, patch.object(
            module, "PERIOD", {"waiting":.01, "running":.01}
        ), patch.object(module.time, "monotonic", side_effect=lambda:sleeps*.01), patch.object(
            module.time, "sleep", side_effect=sleep
        ):
            module.run(self.work, self.config, "lab", token)
        self.assertEqual(tick.call_count, 2)
        self.assertEqual(self.resident.row("lab")["state"], "off")
