import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from threading import Lock
from unittest.mock import patch
from phoneflow.storage import open_store
from phoneflow.device.queue import Foreground
from phoneflow.device.commands import Control
from phoneflow.console import remote_status
from phoneflow.console.catalog import RequestError

class RemoteStatusTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app=SimpleNamespace(work=self.work,devices={'A':None,'B':None},device_labels={'A':'测试机'},busy={},lock=Lock())
        with open_store(self.work) as store:
            self.real=store.create({'mode':'adb','device':'A','permit_digest':'fixture','flow':{'name':'public_interaction','steps':[{'id':'submit','action':'douyin.reply'}]},'secret':'不得展示'})
            self.mock=store.create({'mode':'mock','device':'B','flow':{'name':'douyin_review'}})
        self.active=[({'run_id':self.real,'workflow':'public_interaction','device':'A','status':'running'},'generation'),({'run_id':self.mock,'workflow':'douyin_review','device':'B','status':'running'},'generation')]

    def test_status_minimal_and_private_safe(self):
        self.app.busy={'B':{'run_id':'preparing','device':'B'}}
        with patch.object(remote_status.tasks,'records',return_value=iter(self.active)):
            results=remote_status.view(self.app)['active']
        self.assertEqual([r['run_id'] for r in results],[self.real,'preparing'])
        self.assertEqual(results[0]['title'],'抖音回复')
        self.assertFalse(results[0]['detail_available']);self.assertTrue(results[0]['can_stop'])
        self.assertFalse(results[1]['can_stop']);self.assertNotIn('不得展示',str(results))

    def test_stop_only_exact_active_device(self):
        with patch.object(remote_status.tasks,'records',side_effect=lambda *a,**k:iter(self.active)),patch.object(remote_status.tasks,'stop',return_value={'status':'stop_requested'}) as stop:
            with self.assertRaises(RequestError): remote_status.stop(self.app,{'run_id':self.real,'device':'B'})
            with self.assertRaises(RequestError): remote_status.stop(self.app,{'run_id':self.mock,'device':'B'})
            stop.assert_not_called()
            self.assertEqual(remote_status.stop(self.app,{'run_id':self.real,'device':'A'})['status'],'stop_requested')
            stop.assert_called_once_with(self.work,self.real,device='A')

    def test_other_work_directory_shared_physical_lease_is_not_idle_or_stoppable(self):
        # This console has no task records for the exact physical lock owner.
        # Both aliases are synthetic, with independent physical serials.
        for alias in ("A","B"):
            config=self.work/(alias+".toml")
            config.write_text(f'[device]\ndriver="adb"\nalias="{alias}"\nserial="synthetic-{alias}"\n',encoding="utf-8")
            self.app.devices[alias]=(config,alias)
        shared=self.work/"shared-physical-locks"
        owner=Foreground("synthetic-A",shared)
        owner.acquire(Control())
        try:
            with patch.object(remote_status,"Foreground",side_effect=lambda key:Foreground(key,shared)),patch.object(remote_status.tasks,"records",return_value=iter(())):
                rows=remote_status.view(self.app)["active"]
                self.assertEqual(len(rows),1)
                row=rows[0]
                self.assertEqual((row["device"],row["external_lease"],row["can_stop"],row["detail_available"]),("A","occupied",False,False))
                self.assertNotIn("synthetic-A",str(row))
                with patch.object(remote_status.tasks,"stop") as stop:
                    with self.assertRaises(RequestError):remote_status.stop(self.app,{"device":"A","run_id":row["run_id"]})
                    stop.assert_not_called()
                self.assertFalse(Foreground("synthetic-B",shared).path.exists())
                self.assertFalse(Foreground("synthetic-A",shared).try_acquire())
                # The exact same physical identity through legacy Wi-Fi ADB
                # must observe the same lock, with no network/device call.
                self.app.devices["A"][0].write_text('[device]\ndriver="adb"\nalias="A"\nserial="192.0.2.10:5555"\nusb_serial="synthetic-A"\n',encoding="utf-8")
                self.assertEqual(remote_status.view(self.app)["active"][0]["external_lease"],"occupied")
                owner.release()
                self.assertEqual(remote_status.view(self.app)["active"],[])
        finally:owner.release()

    def test_local_active_row_takes_precedence_and_unknown_lock_is_visible(self):
        config=self.work/"A.toml"
        config.write_text('[device]\ndriver="adb"\nalias="A"\nserial="synthetic-A"\n',encoding="utf-8")
        self.app.devices["A"]=(config,"A")
        shared=self.work/"shared-physical-locks";shared.mkdir()
        owner=Foreground("synthetic-A",shared)
        owner.path.write_bytes(b"not a SQLite database")
        with patch.object(remote_status,"Foreground",side_effect=lambda key:Foreground(key,shared)) as probe:
            with patch.object(remote_status.tasks,"records",return_value=iter([self.active[0]])):
                self.assertEqual([r["run_id"] for r in remote_status.view(self.app)["active"]],[self.real])
                probe.assert_not_called()
            with patch.object(remote_status.tasks,"records",return_value=iter(())):
                row=remote_status.view(self.app)["active"][0]
                self.assertEqual((row["external_lease"],row["can_stop"]),("unknown",False))

    def test_changed_device_binding_is_not_probed_or_shown_as_idle(self):
        config=self.work/"A.toml"
        config.write_text('[device]\ndriver="adb"\nalias="A"\nserial="synthetic-A"\n',encoding="utf-8")
        self.app.devices["A"]=(config,"A")
        self.app.device_metadata={"A":{"identity":{"stable":True,"device_id":"previous","revision":"previous"}}}
        with patch.object(remote_status,"Foreground") as probe,patch.object(remote_status.tasks,"records",return_value=iter(())):
            row=remote_status.view(self.app)["active"][0]
            self.assertEqual((row["device"],row["external_lease"],row["can_stop"]),("A","unknown",False))
            probe.assert_not_called()
