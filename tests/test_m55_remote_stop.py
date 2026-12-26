"""The remote stop affordance must reach each in-memory social worker."""
import tempfile
import unittest
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch
from phoneflow.console import social_private, remote_status
from phoneflow.console.catalog import RequestError
from phoneflow.storage import open_store
from phoneflow import social_private_once as once
from phoneflow.adapters.social_identity import ContactProof

BIND={"stable":True,"device_id":"fixture-device","revision":"r1"}


class RemoteSocialStopTests(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app=SimpleNamespace(work=self.work,devices={"A":None,"B":None},device_labels={"A":"A","B":"B"},
            busy={},lock=Lock(),social_jobs={},social_last={},access=Mock())
        self.app.access.ready.return_value=BIND
        with open_store(self.work):pass

    def launch(self,platform,operation,device="A"):
        body={"device":device,"platform":platform}
        if operation=="preview":
            once.save_contact(self.work,platform,device,BIND,ContactProof(platform,"own","contact","fixture",()),authorized=True)
            body.update(account="own",contact="contact")
        elif operation=="bind":
            body.update(name="fixture",authorized=True,test=False)
        with patch.object(social_private,"binding",return_value=BIND),patch.object(social_private,"Thread"):
            return social_private.start(self.app,body,operation)["run_id"]

    def test_stop_event_for_all_social_operation_types_on_both_platforms(self):
        for platform in ("xhs","douyin"):
            for operation in ("notice","preview","bind"):
                with self.subTest(platform=platform,operation=operation):
                    rid=self.launch(platform,operation)
                    row=next(r for r in remote_status.view(self.app)["active"] if r["run_id"]==rid)
                    self.assertTrue(row["can_stop"])
                    self.assertFalse(row["detail_available"])
                    with patch.object(remote_status.tasks,"stop") as db_stop:
                        result=remote_status.stop(self.app,{"device":"A","run_id":rid})
                        db_stop.assert_not_called()
                    self.assertEqual(result,{"run_id":rid,"status":"stop_requested"})
                    self.assertTrue(self.app.social_jobs[rid]["stop"].is_set())
                    row=next(r for r in remote_status.view(self.app)["active"] if r["run_id"]==rid)
                    self.assertEqual(row["status"],"stop_requested")
                    self.assertFalse(row["can_stop"])
                    # Simulate worker cleanup; no worker/device was actually launched.
                    self.app.social_jobs[rid]["status"]="interrupted"
                    self.app.busy.pop("A")

    def test_wrong_device_unknown_run_and_terminal_are_not_stopped(self):
        a=self.launch("xhs","notice","A")
        b=self.launch("douyin","preview","B")
        with patch.object(remote_status.tasks,"stop") as db_stop:
            for body in ({"device":"B","run_id":a},{"device":"A","run_id":b},
                         {"device":"A","run_id":"not-this-run"},{"device":"unknown","run_id":a}):
                with self.assertRaises(RequestError):
                    remote_status.stop(self.app,body)
            self.assertFalse(self.app.social_jobs[a]["stop"].is_set())
            self.assertFalse(self.app.social_jobs[b]["stop"].is_set())
            self.assertEqual(remote_status.stop(self.app,{"device":"A","run_id":a})["status"],"stop_requested")
            self.assertTrue(self.app.social_jobs[a]["stop"].is_set())
            self.assertFalse(self.app.social_jobs[b]["stop"].is_set())
            with self.assertRaises(RequestError):
                remote_status.stop(self.app,{"device":"A","run_id":a})
            self.app.social_jobs[b]["status"]="completed"
            self.app.busy.pop("B")
            with self.assertRaises(RequestError):
                remote_status.stop(self.app,{"device":"B","run_id":b})
            self.assertFalse(self.app.social_jobs[b]["stop"].is_set())
            db_stop.assert_not_called()

    def test_racing_terminal_job_never_falls_back_to_db_stop(self):
        rid=self.launch("douyin","notice")
        snapshot=remote_status.view(self.app)
        self.app.social_jobs[rid]["status"]="completed"
        self.app.busy.pop("A")
        with patch.object(remote_status,"view",return_value=snapshot),patch.object(remote_status.tasks,"stop") as db_stop:
            self.assertEqual(remote_status.stop(self.app,{"device":"A","run_id":rid}),{"status":"too_late"})
            db_stop.assert_not_called()
        self.assertFalse(self.app.social_jobs[rid]["stop"].is_set())


if __name__=="__main__":
    unittest.main()
