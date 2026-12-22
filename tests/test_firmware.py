"""Compile actual button logic on a host compiler, then decode the emitted frames."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from phoneflow.buttons import Frames, valid
from phoneflow.entry import PRESETS


class FirmwareTests(unittest.TestCase):
    def test_button_produces_one_correlated_start_and_stop(self):
        source = Path(__file__).with_name("button_host.cpp").resolve()
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "button.exe"
            if shutil.which("g++"):
                command = ["g++", "-std=c++11", str(source), "-o", str(output)]
            elif shutil.which("cl"):
                command = ["cl", "/nologo", "/EHsc", "/utf-8", str(source), "/Fe:" + str(output)]
            else:
                self.skipTest("No C++ host compiler")
            built = subprocess.run(command, cwd=temp, capture_output=True, timeout=45)
            self.assertEqual(built.returncode, 0, (built.stdout + built.stderr).decode(errors="replace"))
            frames = subprocess.check_output([str(output)], timeout=5)
        start, stop = list(Frames().feed(frames))
        self.assertTrue(valid(start) and valid(stop))
        self.assertEqual((start["event"], stop["event"]), ("start", "stop"))
        self.assertIn(start["workflow"], PRESETS)
        self.assertEqual(start["boot"], stop["boot"])
        self.assertEqual(start["seq"], stop["start_seq"])
