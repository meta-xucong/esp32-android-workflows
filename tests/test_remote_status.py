import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from threading import Lock
from unittest.mock import patch
from phoneflow.storage import open_store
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
