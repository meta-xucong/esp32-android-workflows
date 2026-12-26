"""Offline contract for future cooperative cross-project device ownership."""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from phoneflow.device.queue import Foreground
from phoneflow.ownership import route


class ForegroundCoordinationTest(unittest.TestCase):
    def test_canonical_identity_and_process_exit(self):
        usb = "examplephysical123"
        direct = route({"serial": usb})[2]
        wireless = route({"serial": "192.0.2.2:5555", "usb_serial": usb})[2]
        self.assertEqual(direct, wireless)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = Foreground(direct, root)
            peer = Foreground(wireless, root)
            self.assertEqual(local.path, peer.path)
            child_code = """import sys
from pathlib import Path
from phoneflow.device.queue import Foreground
lock=Foreground(sys.argv[1],Path(sys.argv[2]))
print('held' if lock.try_acquire() else 'blocked',flush=True)
if lock.owner is not None: sys.stdin.read(); lock.release()
"""
            for abnormal in (False, True):
                with subprocess.Popen([sys.executable, '-u', '-c', child_code, wireless, tmp],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      text=True) as child:
                    try:
                        self.assertEqual(child.stdout.readline().strip(), 'held')
                        self.assertFalse(local.try_acquire())
                    finally:
                        if abnormal: child.kill()
                        else: child.stdin.close()
                        child.wait(timeout=10)
                    deadline = time.monotonic() + 5
                    while not peer.try_acquire() and time.monotonic() < deadline:
                        time.sleep(.05)
                    self.assertIsNotNone(peer.owner)
                    peer.release()
                    self.assertTrue(local.try_acquire())
                    local.release()
            # Uncooperative live workers are not fenced by an advisory SQLite lock.
            # The lock alone cannot verify an external project's terminal handoff.


    def test_free_advisory_lock_does_not_prove_external_worker_ended(self):
        with tempfile.TemporaryDirectory() as tmp:
            lease = Foreground("examplephysical123", Path(tmp))
            code = "import sys; print('alive',flush=True); sys.stdin.read()"
            with subprocess.Popen([sys.executable, '-u', '-c', code],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True) as worker:
                try:
                    self.assertEqual(worker.stdout.readline().strip(), 'alive')
                    self.assertTrue(lease.try_acquire())
                    self.assertIsNone(worker.poll())
                finally:
                    lease.release()
                    worker.stdin.close()
                    worker.wait(timeout=10)

if __name__ == '__main__':
    unittest.main()
