"""Identity, transport and irreversible-action boundaries using only synthetic drivers."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from phoneflow import live, runtime
from phoneflow.device.commands import DeviceOffline, StopRequested
from phoneflow.device.queue import Foreground
from phoneflow.publishing import Permit
from phoneflow.runner import Action
from phoneflow.storage import open_store

HOME = {"flow": {"name": "n", "steps": [{"id": "s", "action": "android.home"}]}}
SEND = {"flow": {"name": "p", "steps": [{"id": "p", "action": "local.counter"}]}}


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.root / "lab.toml"
        self.key = Mock()
        self.enterContext(patch("phoneflow.live.Android.adb", return_value=Mock(key=self.key)))
        self.lock = self.enterContext(patch("phoneflow.live.Foreground",
            side_effect=lambda k: Foreground(k, self.root / "locks")))
        self.configure("usb-A")

    def configure(self, serial, extra=""):
        self.config.write_text(f'[device]\nalias="lab"\ndriver="adb"\nserial="{serial}"\n' + extra,
                               encoding="utf8")

    def execute(self, run_id=None, **kw):
        return live.execute(self.root, config=self.config, alias="lab", run_id=run_id, snapshot=HOME, **kw)

    def test_changed_binding_cannot_resume_or_recollect(self):
        self.key.side_effect = DeviceOffline()
        first = self.execute()
        self.assertEqual(first["status"], "interrupted")
        self.key.reset_mock(side_effect=True)
        self.configure("usb-B")
        with self.assertRaises(runtime.DeviceMismatch):
            self.execute(first["run_id"])
        with self.assertRaises(runtime.DeviceMismatch):
            live.execute(self.root, config=self.config, alias="lab",
                         snapshot={**HOME, "source_run_id": first["run_id"]})
        self.key.assert_not_called()

    def test_wireless_port_and_linked_usb_share_owner(self):
        mapping = 'wireless_service="serviceA"\nusb_serial="usb-A"\ndevice_id="desk-1"\n'
        self.configure("127.0.0.1:5555", mapping)
        self.key.side_effect = StopRequested()
        first = self.execute()
        self.key.reset_mock(side_effect=True)
        self.configure("127.0.0.1:6666", mapping)
        self.assertEqual(self.execute(first["run_id"])["status"], "completed")
        self.configure("usb-A", mapping)
        self.execute(first["run_id"])
        self.assertEqual(len({c.args[0] for c in self.lock.call_args_list}), 1)
        with open_store(self.root) as store:
            snapshot, _ = store.load(first["run_id"])
        self.assertTrue(snapshot["binding"]["device_id"])
        for private in ["usb-A", "127.0.0.1", "serviceA"]:
            self.assertNotIn(private, json.dumps(snapshot))
        self.configure("usb-B", mapping.replace("usb-A", "usb-B"))
        with self.assertRaises(runtime.DeviceMismatch):
            self.execute(first["run_id"])

    def test_no_automatic_resume_from_ephemeral_address(self):
        self.configure("127.0.0.1:4444")
        first = self.execute()
        with self.assertRaises(runtime.DeviceMismatch):
            self.execute(first["run_id"])

    def test_legacy_read_is_bound_explicitly_only_once(self):
        with open_store(self.root) as store:
            rid = store.create({**HOME, "device": "lab", "mode": "adb"})
        with self.assertRaises(runtime.DeviceMismatch):
            self.execute(rid)
        live.bind_legacy(self.root, self.config, "lab", rid)
        # A one-time legacy physical association is not evidence of the old
        # execution mode/generation. Leave it available as an archive only.
        with self.assertRaises(runtime.DeviceMismatch):
            self.execute(rid)
        self.configure("usb-B")
        with self.assertRaises(runtime.DeviceMismatch):
            live.bind_legacy(self.root, self.config, "lab", rid)
        self.key.assert_not_called()

    def test_concurrent_fence_reservation_only_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from phoneflow import ownership
        self.enterContext(patch.object(ownership, "authority_path", return_value=self.root / "ledger.sqlite3"))
        identity = live.binding(self.config, "lab")[0]["_binding"]
        grant = Permit(str(uuid4()), "probe", {}, scope=live.enroll(self.root, self.config, "lab")["scope"])
        fence = ownership.Fence(self.root, identity, grant)
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(lambda _: fence.available(reserve=True), range(12))), 1)

    def test_owner_directory_backup_and_consumed_request(self):
        from phoneflow import ownership
        self.enterContext(patch.object(ownership, "authority_path", return_value=self.root / "ledger.sqlite3"))
        initial = live.enroll(self.root, self.config, "lab")
        self.assertEqual(initial, live.enroll(self.root, self.config, "lab"))
        permit = Permit(str(uuid4()), "local.counter", {}, scope=initial["scope"])
        tap = Mock(side_effect=StopRequested)
        prepare = Mock(return_value=tap)
        self.enterContext(patch("phoneflow.live.registry", return_value={
            "local.counter": Action(prepare, device=True, publish=True)}))

        def send(root, **kw):
            return live.execute(root, alias="lab", config=self.config, snapshot=SEND, permit=permit, **kw)

        with self.assertRaises(PermissionError):
            send(self.root / "another")
        self.configure("usb-B")
        with self.assertRaises(PermissionError):
            send(self.root)
        self.configure("usb-A")
        first = send(self.root)
        self.assertEqual(first["unknown"], 1)
        self.assertEqual(send(self.root, run_id=first["run_id"])["unknown"], 1)
        # Model a restore from before the dispatch. The independent record survives.
        with open_store(self.root) as store, store.db:
            store.db.execute("DELETE FROM dispatches")
        self.assertEqual(send(self.root)["errors"], {"request_used": 1})
        tap.assert_called_once()
        prepare.assert_called_once()
