"""Physical button profiles remain editable. Retired simulation endpoints stay closed."""
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from phoneflow.console.__main__ import Desktop
from phoneflow.console.service import Console
from phoneflow.templates import RequestError
from test_m181 import PROFILE


class BoardConsoleTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.work / "test.toml"
        self.config.write_text('[device]\ndriver="adb"\nalias="phone"\nserial="private-device"\n'
                               '[trigger]\nport="private-port"\nboard_id="desk-a"\nworkflow="douyin_feed"\n',
                               encoding="utf8")
        self.app = Console(self.work, [self.config])
        self.panel = self.app.board_panel
        self.port = self.enterContext(patch("phoneflow.buttons.open_port", side_effect=AssertionError))
        self.phone = self.enterContext(patch("phoneflow.live.execute", side_effect=AssertionError))
        self.panel.change("board-create", PROFILE)

    def tearDown(self):
        self.port.assert_not_called()
        self.phone.assert_not_called()

    def test_settings_persist_with_no_serial_or_phone_fields(self):
        ui = Console(self.work, [self.config]).boards()
        self.assertEqual(ui["wires"], {"desk-a": "douyin_feed"})
        self.assertNotIn("private", json.dumps(ui))
        self.assertEqual(ui["profiles"], [PROFILE])
        self.assertEqual(Console(self.work / "other").boards()["wires"], {})
        with self.assertRaises(RequestError):
            self.panel.change("board-create", PROFILE)
        self.panel.change("board-save", dict(PROFILE, slots=list(reversed(PROFILE["slots"]))))
        self.assertEqual(self.app.boards()["profiles"][0]["slots"][0], "open_primary_wechat")
        self.panel.change("board-remove", {"id": "desk-a"})
        self.assertEqual(self.app.boards()["profiles"], [])

    def test_no_gesture_can_launch_a_simulation(self):
        for gesture in ("short", "double", "long"):
            with self.assertRaises(RequestError):
                self.panel.change("board-gesture", {"id": "desk-a", "gesture": gesture})
        self.assertFalse(self.app.history()["runs"])

    def test_http_gestures_are_unavailable(self):
        with Desktop(self.work, [self.config], 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def send(route, data=None):
                    client = HTTPConnection("127.0.0.1", server.server_port, timeout=6)
                    try:
                        client.request("POST" if data else "GET", "/api/" + route,
                                       body=json.dumps(data) if data else None,
                                       headers={"Content-Type":"application/json", "X-PhoneFlow":"console"})
                        result = client.getresponse()
                        return result.status, json.loads(result.read())
                    finally:
                        client.close()
                self.assertEqual(send("demo/boards")[0], 404)
                for path in ("board-gesture", "demo/board-gesture"):
                    self.assertEqual(send(path, {"id":"desk-a","gesture":"short"})[0], 404)
                self.assertEqual(send("history")[1]["runs"], [])
            finally:
                server.shutdown()
                thread.join(2)
