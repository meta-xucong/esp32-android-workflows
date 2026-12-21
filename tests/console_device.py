"""Offline adapter for exercising the console's real binding and runner code."""
import json
from unittest.mock import patch

from phoneflow import entry, live, offline
from phoneflow.console.service import Console
from phoneflow.device.queue import Foreground


def fixture_actions(preset):
    name = entry.CATALOG[preset].fixture
    data = json.loads((entry.EXAMPLES / "fixtures" / name).read_text(encoding="utf-8"))
    return offline.registry({"fixture": data})


def fixture_phone(case, work):
    config = work / "fixture.toml"
    config.write_text('[device]\ndriver="adb"\nalias="test"\nserial="fixture-only"\n', encoding="utf-8")
    app = Console(work, [config])
    binding = live.binding(config, "test")[0]["_binding"]
    case.enterContext(patch.object(app.access, "ready", return_value=binding))
    case.enterContext(patch("phoneflow.device.commands.Process.run", side_effect=AssertionError("No ADB")))
    case.enterContext(patch("phoneflow.live.Foreground", lambda key: Foreground(key, work / ".local/locks")))
    return app, case.enterContext(patch("phoneflow.live.registry"))
