"""Bounded exercises of the offline soak harness, never hours of sleeps in CI."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import soak_offline as soak


class SoakTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "measurement"

    def test_quick_normal_and_injected_gap(self):
        result = soak.run(self.root, [("short", (5, 0, 0))])
        phase = result["phases"][0]
        self.assertEqual((phase["completed"], phase["partial"], phase["comments"]), (4, 1, 1888))
        self.assertEqual((phase["status"], phase["calls"], phase["database"]), ("passed", 0, "ok"))
        with self.assertRaises(FileExistsError):
            soak.run(self.root, [])

    def test_failure_never_starts_next_phase(self):
        with patch.object(soak, "check_batch", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            soak.run(self.root, [("first", (1, 0, 0)), ("next", (1, 0, 0))])
        self.assertFalse((self.root / "next").exists())
        self.assertEqual(json.loads((self.root / "status.json").read_text("utf8"))["status"], "failed")

    def test_offline_fault_jobs_and_trends(self):
        self.root.mkdir()
        self.assertEqual(len(soak.faults(self.root)), 4)
        samples = [{"elapsed_s": 600, "threads": 3}, {"elapsed_s": 28500, "threads": 3}]
        self.assertEqual(soak.trend(samples, 28800), {"threads": 0})
        samples[-1]["threads"] = 30
        with self.assertRaises(RuntimeError):
            soak.trend(samples, 28800)

    def test_child_recognizes_same_directory_but_rejects_another_or_nonempty_one(self):
        self.root.mkdir()
        other = self.root.parent / "separate"
        other.mkdir()
        cwd = self.root
        if sys.platform == "win32":
            import ctypes
            alias = ctypes.create_unicode_buffer(32768)
            if ctypes.windll.kernel32.GetShortPathNameW(str(self.root), alias, len(alias)):
                cwd = Path(alias.value)

        def probe(path):
            return subprocess.run(
                [sys.executable, str(Path(soak.__file__).resolve()), "--child", str(path)],
                cwd=cwd, capture_output=True, timeout=20,
            ).returncode

        self.assertEqual(probe(other), 2)
        self.assertFalse(any(other.iterdir()))
        self.assertEqual(probe(cwd), 73)
        self.assertEqual(probe(cwd), 2)
