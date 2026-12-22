"""Device commands tested with synthetic responses and owned Python children."""

import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from phoneflow.device.commands import (
    BudgetExpired, CommandError, CommandTimeout, Control, DeviceOffline,
    Process, Scripted, StopRequested,
)


class Commands(unittest.TestCase):
    def test_navigation_only_executes_requested_commands(self):
        fake = Scripted(b"", b"", b"", b"business content")
        control = Control()
        moves = [("open",), ("swipe",), ("back",)]
        for move in moves:
            fake.run(move, control)
        self.assertEqual(fake.calls, moves)
        result = fake.run(("read",), control)
        self.assertEqual(fake.calls, moves + [("read",)])
        self.assertEqual(result.output, b"business content")

    def test_cancellation_blocks_even_the_next_command(self):
        fake = Scripted(DeviceOffline())
        control = Control()
        with self.assertRaises(DeviceOffline):
            fake.run(("read",), control)
        control.stop.set()
        with self.assertRaises(StopRequested):
            fake.run(("next",), control)
        self.assertEqual(fake.calls, [("read",)])

    def test_child_output_and_failure_categories(self):
        child = Process(sys.executable, "-c")
        result = child.run(("print('hello')",), Control())
        self.assertEqual(result.output.strip(), b"hello")
        self.assertGreater(result.elapsed_s, 0)
        for reason, expected in (("device offline", DeviceOffline),
                                 ("device 'sample' not found", DeviceOffline),
                                 ("private text", CommandError)):
            with self.subTest(reason=reason), self.assertRaises(expected) as caught:
                child.run((f"import sys; sys.exit({reason!r})",), Control())
            self.assertEqual(type(caught.exception), expected)
            self.assertNotIn(reason, str(caught.exception))

    def test_control_can_interrupt_a_wait(self):
        control = Control()
        timer = threading.Timer(0.05, control.stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        start = time.monotonic()
        with self.assertRaises(StopRequested):
            control.pause(15)
        self.assertLess(time.monotonic() - start, 3)
        with self.assertRaises(BudgetExpired):
            Control(run_timeout=0.02).pause(15)

    def test_interrupted_process_is_reaped_and_not_retried(self):
        popen = subprocess.Popen
        for reason, expected in (("call", CommandTimeout), ("stop", StopRequested),
                                 ("budget", BudgetExpired)):
            children = []
            control = Control(call_timeout=0.25 if reason == "call" else 8,
                              run_timeout=0.25 if reason == "budget" else 15)

            def launch(*args, **kwargs):
                child = popen(*args, **kwargs)
                children.append(child)
                if reason == "stop":
                    timer = threading.Timer(0.05, control.stop.set)
                    timer.start()
                    self.addCleanup(timer.cancel)
                return child

            with self.subTest(reason=reason), patch("subprocess.Popen", launch):
                start = time.monotonic()
                with self.assertRaises(expected):
                    Process(sys.executable, "-c").run(("import time; time.sleep(30)",), control)
                self.assertLess(time.monotonic() - start, 4)
                self.assertEqual(len(children), 1)
                self.assertIsNotNone(children[0].returncode)
