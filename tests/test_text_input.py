"""Offline input checks. No connected phone, installed SDK, or real send."""

import base64
import hashlib
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from threading import Event
from unittest.mock import patch

from phoneflow import input_test
from phoneflow.__main__ import dispatch, parse_args
from phoneflow.device.android import Android
from phoneflow.device.commands import (CommandTimeout, Control, DeviceOffline, Process,
                                       Scripted, StopRequested)
from phoneflow.device.queue import Foreground
from phoneflow.device.text_input import (EditorUnavailable, InputHelperUnavailable,
                                         prepare_text)
from tools import build_input_helper

OK = b"Warning: deprecated\r\n.\r\nOK (1 test)\r\n"
ACTIVITY = b"priority=0\ncom.android.settings.intelligence/.search.SearchActivity\n"
WINDOW = b"mCurrentFocus=Window{com.android.settings.intelligence/.search.SearchActivity}"


class BuildTests(unittest.TestCase):
    def test_pinned_build_download_cache_and_unexpected_content(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        digest = hashlib.sha256(b"stub").hexdigest()
        with patch.object(build_input_helper, "SDK", root), patch.object(
                build_input_helper, "DIGESTS", {"android.jar": digest, "r8.jar": digest}), patch(
                "urllib.request.urlopen", side_effect=[io.BytesIO(base64.b64encode(b"stub")),
                                                       io.BytesIO(b"stub"), io.BytesIO(b"wrong")]) as get:
            build_input_helper.fetch_sdk()
            build_input_helper.fetch_sdk()
            self.assertEqual(get.call_count, 2)
            (root / "r8.jar").unlink()
            with self.assertRaises(ValueError):
                build_input_helper.fetch_sdk()
            self.assertFalse((root / "r8.jar").exists())


class InputTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.jar = self.root / "test.jar"
        self.jar.write_bytes(b"stub")
        self.enterContext(patch("phoneflow.device.text_input.HELPER", self.jar))

    def test_unicode_single_bound_stdin_command_without_ui_reads(self):
        text = "中文　中英 42，🌙 & %s ' \" $(ignored)"
        transport = Scripted(OK)
        phone = Android(transport, Control())
        write = prepare_text(phone, "demo.app", text)
        self.assertEqual(transport.calls, [])
        write()
        self.assertEqual(len(transport.calls), 1)
        shell, flag, command = transport.calls[0]
        self.assertEqual((shell, flag), ("shell", "-T"))
        for token in (text, "demo.app", "ignored", "-e local", "input tap", "keyevent", "clipboard"):
            self.assertNotIn(token, command)
        self.assertIn("trap ", command)
        self.assertEqual(transport.inputs, [base64.b64encode(b"stub") + b"\ndemo.app\n"
                                            + text.encode() + b"\n"])
        self.assertEqual(phone.control.metrics, {"device_calls": 1})

    def test_missing_helper_does_not_break_ascii_or_launch_a_fallback(self):
        self.jar.unlink()
        transport = Scripted()
        phone = Android(transport, Control())
        with self.assertRaises(InputHelperUnavailable):
            prepare_text(phone, "app", "中文")
        prepare_text(phone, "app", "hello 42")()
        self.assertEqual(transport.calls, [("shell", "input text hello%s42")])
        self.assertEqual(transport.inputs, [None])

    def test_preserves_single_line_framing(self):
        for text in ("", "　", "a%sb", "中\n文", "问\r答", "测\0试", "分\u2028行", True):
            with self.subTest(text=text), self.assertRaises(ValueError):
                prepare_text(None, "app", text)
        with self.assertRaises(ValueError):
            prepare_text(None, "app\nother", "中文")

    def test_junit_failure_with_exit_zero_timeout_and_stop_never_repeat_input(self):
        for response, error in ((b"FAILURES!!!", EditorUnavailable), (b"", EditorUnavailable),
                                (b"prefix OK (1 test)", EditorUnavailable),
                                (CommandTimeout(), CommandTimeout), (DeviceOffline(), DeviceOffline),
                                (StopRequested(), StopRequested)):
            transport = Scripted(response, OK)
            with self.assertRaises(error):
                prepare_text(Android(transport, Control()), "app", "不重写")()
            self.assertEqual(len(transport.calls), 1)

    def test_process_stdin_exact_bytes_and_bounded_when_child_does_not_read(self):
        data = "中文 🌙\n".encode() * 16000
        process = Process(sys.executable, "-c")
        echo = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
        self.assertEqual(process.run((echo,), Control(), stdin=data).output, data)
        with self.assertRaises(CommandTimeout):
            process.run(("import time; time.sleep(5)",), Control(call_timeout=.25), stdin=data)


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.root / "example.toml"
        self.config.write_text('[device]\ndriver="adb"\nalias="test"\nserial="example"\n',
                               encoding="utf-8")
        jar = self.root / "input.jar"
        jar.write_bytes(b"stub")
        self.enterContext(patch("phoneflow.device.text_input.HELPER", jar))
        self.enterContext(patch.object(Control, "pause"))
        self.lock = Foreground("example", self.root)
        self.enterContext(patch("phoneflow.input_test.Foreground", return_value=self.lock))
        self.transport = Scripted()
        self.enterContext(patch("phoneflow.device.android.Process", return_value=self.transport))

    def test_explicit_binding_and_settings_only_diagnostic(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_args(["input-test"])
        n = len(input_test.SAMPLES)
        self.transport.responses.extend([ACTIVITY, b"", *([OK] * n), WINDOW, b""])
        result = dispatch(parse_args(["input-test", "--configured", "--config", str(self.config)]))
        self.assertEqual(result, {"status": "completed", "passed": n, "total": n})
        self.assertEqual(self.transport.calls[-1], ("shell", "input keyevent KEYCODE_HOME"))
        self.assertEqual(sum("-e local true" in c[-1] for c in self.transport.calls), n)
        self.assertFalse(any("tap " in c[-1] or "ENTER" in c[-1] for c in self.transport.calls))
        self.assertIsNone(self.lock.owner)

    def test_stops_on_first_failure_and_does_not_navigate_out_of_another_app(self):
        n = len(input_test.SAMPLES)
        for answers, passed in (([b"unrelated/.Search"], 0),
                                ([ACTIVITY, b"", OK, b"FAILURES!!!"], 1),
                                ([ACTIVITY, b"", *([OK] * n), b"mCurrentFocus=other/.App"], n)):
            self.transport.responses.extend(answers)
            result = input_test.run(self.config, "test")
            self.assertEqual((result["status"], result.get("passed", 0)), ("failed", passed))
            self.assertIsNone(self.lock.owner)
        self.assertFalse(any("KEYCODE_" in c[-1] for c in self.transport.calls))

    def test_busy_and_cancelled_release_the_foreground(self):
        with patch.object(self.lock, "try_acquire", return_value=False):
            self.assertEqual(input_test.run(self.config, "test")["error"], "DeviceBusy")
        stop = Event()
        stop.set()
        self.assertEqual(input_test.run(self.config, "test", stop=stop)["status"], "interrupted")
        self.assertIsNone(self.lock.owner)
        self.assertFalse(self.transport.calls)
