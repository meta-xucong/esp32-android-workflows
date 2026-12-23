import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from phoneflow import live, runtime
from phoneflow.__main__ import main
from phoneflow.device.android import Android, LayoutUnavailable
from phoneflow.device.commands import Control, DeviceOffline, Process, Scripted
from phoneflow.storage import open_store

ROOT = Path(__file__).resolve().parents[1]


class AndroidTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = self.root / "demo.toml"
        self.config.write_text('[device]\nalias="desk"\ndriver="adb"\nserial="synthetic-only"\n',
                               encoding="utf-8")

    def cli(self, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            code = main([*map(str, args), "--config", str(self.config), "--work-dir", str(self.root)])
        return code, json.loads(output.getvalue())

    def test_cli_explicit_binding_and_resume_do_not_store_serial_or_read_offline_sources(self):
        fake = Scripted()
        with patch("phoneflow.device.android.Process", return_value=fake) as process, \
                patch("phoneflow.live.Foreground") as lock, patch.object(Control, "pause"):
            code, result = self.cli("run", ROOT / "examples/device.yaml", "--device", "desk")
            self.assertEqual(code, 0)
            process.assert_called_once_with("adb", "-s", "synthetic-only")
            lock.assert_called_once_with("synthetic-only")
            self.assertEqual(fake.calls, [
                ("shell", "am start -a android.settings.SETTINGS"),
                ("shell", "input keyevent KEYCODE_HOME"),
            ])
            run_id = result["run_id"]
            with open_store(self.root) as store:
                snapshot, _ = store.load(run_id)
                self.assertEqual(snapshot["device"], "desk")
                self.assertNotIn("fixture", snapshot)
                self.assertNotIn("synthetic-only", json.dumps(snapshot))
            self.assertEqual(self.cli("resume", run_id)[1]["error"], "DeviceMismatch")
            self.assertEqual(self.cli("resume", run_id, "--device", "desk"), (0, result))
            self.assertEqual(len(fake.calls), 2)

    def test_device_workflow_cannot_implicitly_enable_adb(self):
        with patch.object(Process, "run") as call:
            code, result = self.cli("run", ROOT / "examples/device.yaml")
            self.assertEqual((code, result["mode"], result["skipped"]), (0, "mock", 0))
            with open_store(self.root) as store:
                _, saved = store.load(result["run_id"])
                self.assertEqual([s.output["status"] for s in saved.values()], ["simulated"] * 2)
            code, result = self.cli("run", ROOT / "examples/device.yaml", "--device", "wrong")
            self.assertEqual((code, result["error"]), (1, "DeviceNotConfigured"))
            call.assert_not_called()

    def test_ime_visibility_and_exact_foreground_component(self):
        fake=Scripted(b"mInputShown=true",b"mInputShown=false",
                      b"mInputShown=true mInputShown=false",b"not a state",
                      b"mCurrentFocus=Window{abc u0 com.tencent.mm/.ui.LauncherUI}",
                      b"mCurrentFocus=Window{abc u10 com.tencent.mm.other/.ui.LauncherUI}")
        phone=Android(fake,Control())
        self.assertIs(phone.keyboard_visible(),True);self.assertIs(phone.keyboard_visible(),False)
        self.assertIsNone(phone.keyboard_visible());self.assertIsNone(phone.keyboard_visible())
        self.assertEqual(phone.focused_component("com.tencent.mm"),(b"0",b".ui.LauncherUI"))
        with self.assertRaises(LayoutUnavailable):phone.focused_component("com.tencent.mm")

    def test_navigation_and_a_single_business_read(self):
        fake = Scripted(b"", b"", b"", b'<?xml version="1.0"?><hierarchy><node text="demo"/>'
                                      b'</hierarchy>UI hierarchy dumped to /dev/tty')
        phone = Android(fake, Control())
        phone.tap(12, 34)
        phone.swipe(70, 80, 90, 10)
        phone.key("BACK")
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(phone.layout().find("node").get("text"), "demo")
        self.assertEqual(len(fake.calls), 4)
        self.assertEqual(fake.calls[-1], ("shell", "-tt", "uiautomator dump /dev/tty"))
        with self.assertRaises(LayoutUnavailable):
            phone.layout()

    def test_only_reconnect_on_error_and_only_once(self):
        calls = []
        fake = Scripted(DeviceOffline(), DeviceOffline())
        phone = Android(fake, Control(), lambda: calls.append(1))
        flow = {"name": "nav", "steps": [{"action": "android.home", "id": "home"}]}
        result = runtime.execute(self.root, snapshot={"flow": flow}, control=phone.control,
                                 build_actions=lambda _: live.registry(phone, {}))
        self.assertEqual(result["reason"], "DeviceOffline")
        self.assertEqual(calls, [1])
        self.assertEqual(len(fake.calls), 2)

    def test_shell_arguments_are_literal_data(self):
        fake = Scripted()
        Android(fake, Control()).text("a b & echo more")
        self.assertEqual(fake.calls, [("shell", "input text 'a%sb%s&%secho%smore'")])
