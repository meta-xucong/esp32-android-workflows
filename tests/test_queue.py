import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from phoneflow import runtime
from phoneflow.device.commands import BudgetExpired, Control, StopRequested
from phoneflow.device.queue import Foreground
from phoneflow.runner import Action

HOLDER = """
import sys, time
from pathlib import Path
from phoneflow.device.commands import Control
from phoneflow.device.queue import Foreground
folder = Path(sys.argv[1])
lock = Foreground('one', folder)
lock.acquire(Control())
(folder / 'ready').touch()
time.sleep(20)
"""


class QueueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_cross_process_contention_stop_and_release_on_crash(self):
        owner = subprocess.Popen([sys.executable, "-c", HOLDER, str(self.root)])
        same = Foreground("one", self.root)
        other = Foreground("two", self.root)
        try:
            deadline = time.monotonic() + 8
            while not (self.root / "ready").exists():
                self.assertIsNone(owner.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
            self.assertEqual(same.observed_state(), "occupied")
            self.assertEqual(other.observed_state(), "clear")
            self.assertFalse(other.path.exists())
            other.acquire(Control(run_timeout=1))
            other.release()
            with self.assertRaises(BudgetExpired):
                same.acquire(Control(run_timeout=0.15))
            stop = Control(run_timeout=2)
            timer = threading.Timer(0.1, stop.stop.set)
            timer.start()
            self.addCleanup(timer.cancel)
            with self.assertRaises(StopRequested):
                same.acquire(stop)
        finally:
            owner.kill()
            owner.wait(timeout=3)
            other.release()
            same.release()
        # A killed Windows owner can still be closing its OS handles.
        # Do not assert that its lease is clear until acquisition proves release.
        same.acquire(Control(run_timeout=1))
        same.release()
        self.assertEqual(same.observed_state(), "clear")

    def test_lease_observation_never_claims_or_repairs_an_unknown_lock(self):
        lock=Foreground("broken", self.root)
        self.assertEqual(lock.observed_state(), "clear")
        self.assertFalse(lock.path.exists())
        lock.path.write_bytes(b"not a SQLite database")
        original=lock.path.read_bytes()
        self.assertEqual(lock.observed_state(), "unknown")
        self.assertEqual(lock.path.read_bytes(), original)
        self.assertIsNone(lock.owner)

    def test_navigation_and_read_hold_the_screen_but_export_does_not(self):
        contender = Foreground("one", self.root)
        observed = []

        def check(ctx):
            try:
                contender.acquire(Control(run_timeout=0.08))
            except BudgetExpired:
                observed.append("occupied")
            else:
                observed.append("free")
                contender.release()
            return {}

        registry = {"open": Action(check, device=True), "read": Action(check, device=True),
                    "export": Action(check)}
        flow = {"name": "test", "steps": [{"action": n, "id": n} for n in registry]}
        result = runtime.execute(self.root, snapshot={"flow": flow},
                                 build_actions=lambda _: registry,
                                 foreground=Foreground("one", self.root))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(observed, ["occupied", "occupied", "free"])

    def test_waiting_for_a_busy_device_does_not_dispatch_or_consume_an_attempt(self):
        owner = Foreground("one", self.root)
        owner.acquire(Control())
        calls = []
        args = dict(build_actions=lambda _: {"open": Action(lambda ctx: calls.append(1) or {},
                                                             device=True, retry_safe=False)},
                    foreground=Foreground("one", self.root))
        flow = {"name": "test", "steps": [{"action": "open", "id": "open"}]}
        try:
            first = runtime.execute(self.root, snapshot={"flow": flow}, control=Control(run_timeout=0.1),
                                    **args)
            self.assertEqual(first["status"], "interrupted")
            self.assertEqual(calls, [])
        finally:
            owner.release()
        final = runtime.execute(self.root, run_id=first["run_id"], **args)
        self.assertEqual(final["status"], "completed")
        self.assertEqual(calls, [1])
