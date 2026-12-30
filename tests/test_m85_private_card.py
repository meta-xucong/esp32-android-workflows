"""Exercise the actual worker tick, grant table and native fence in a temporary owner."""
from contextlib import ExitStack, nullcontext
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from phoneflow import live, ownership, social_media_reply as media, social_private_once as social
from phoneflow.assistant import mobile_agent as agent, model, private_card as job, scheduler
from phoneflow.adapters.private_media_common import Ready
from phoneflow.device.commands import PhoneCallActive
from phoneflow.publishing import TargetUnavailable
import test_social_paged_pressure as paged


class Fixture(unittest.TestCase):
    def setUp(self):
        patcher = ExitStack()
        self.addCleanup(patcher.close)
        root = Path(patcher.enter_context(TemporaryDirectory()))
        self.root = root
        app, _, contacts = paged.PagedPressure.setup_case(self,root,patcher,"douyin",2)
        config = root/"fake.toml"
        settings = live.binding(config,"lab")[0]
        settings.update(device=dict(driver="cast"),ble_navigation={})
        self.binding = settings["_binding"]
        patcher.enter_context(patch("phoneflow.device.hid_profile.binding_scope",return_value={"hid_profile":"board"}))
        patcher.enter_context(patch.object(agent,"application",return_value=app))
        item = contacts[0]
        self.scope = item.scope
        self.target = agent.target_key("douyin",item.account,item.contact)
        self.clock = 1780000000
        self.sch = scheduler.Scheduler(root,lambda:self.clock)
        prior = self.sch.create_mobile_agent(config,"lab",["douyin"],{},
                auto=dict(policy="test",targets=[self.target],media_targets=[self.target],max_sends=1))
        source = json.dumps([["customer","text","test","","",False]])
        request = social.source_request_id(item.scope,source)
        evidence = dict(request_id=request,outgoing_text="test "+social.TEST_MARKER,
                        prepared_context=dict(epoch=item.epoch,auto=dict(media=True,target=self.target,plan=prior["id"])))
        media.remember_unread(root,item.scope,1,identity_verified=True)
        media.mark(root,item.scope,"pending",source,json.dumps(evidence))
        with scheduler.database(root,True) as db:
            db.execute("INSERT INTO send_grants VALUES(?,?,?,?,?,'submitted',1)",
                       ("old",prior["id"],"past",self.target,request))
        self.old = media.get_pending(root,item.scope)
        self.spec,self.resource = job.make_spec(root,config,"lab",item.scope,request,["a"*64,"b"*64])
        self.phone = Mock(cast_only=True,owner_stamp=4)
        self.phone.state.return_value=dict(touch=0,package="launcher",home="launcher/Home")
        patcher.enter_context(patch.object(social,'go_inbox'))
        patcher.enter_context(patch.object(social,'park_idle_inbox',return_value=True))
        patcher.enter_context(patch.object(social,"session",side_effect=lambda *a,**kw:nullcontext((self.phone,self.binding,None))))
        patcher.enter_context(patch.object(job.hid_control,"require_binding"))
        self.own = patcher.enter_context(patch.object(job.native,"own_inbox",return_value=(item.account,None)))
        patcher.enter_context(patch.object(job,"recipient",return_value=item.name))
        self.open = patcher.enter_context(patch.object(social,"open_contact"))
        self.send = Mock()
        def submit(reserve):
            reserve()
            self.send()
        self.select = patcher.enter_context(patch.object(job.private_photo,"select",
                    return_value=Ready(dict(kind="test_card"),lambda:submit)))

    def plan(self):
        task = self.sch.create_spec(self.spec,self.resource,dict(max_runs=1,interval_minutes=1))
        self.sch.enable(task["id"],True,authorized=True,configuration=model.load_settings(self.root))
        return task["id"]

    def once(self):
        ident = self.plan()
        self.sch.tick(plan_id=ident)
        return self.sch.get(ident)


class Product(Fixture):
    def test_scheduler_commits_once_without_changing_history(self):
        state = self.once()
        self.assertEqual(state["send_status"],{"submitted":1},state["last"])
        self.assertEqual(state["state"],"completed")
        self.assertEqual(media.get_pending(self.root,self.scope),self.old)
        self.assertTrue(ownership.spent(self.root,self.binding,job.revision(self.spec)))
        self.send.assert_called_once_with()
        self.assertEqual(self.once()["send_status"],{})
        self.send.assert_called_once_with()


class Compatibility(Fixture):
    def test_call_preserves_unspent_job(self):
        self.own.side_effect = PhoneCallActive()
        state = self.once()
        self.assertEqual(state["last"]["status"],"device_wait")
        self.assertFalse(state["send_status"])
        self.own.side_effect = None
        self.clock = state["next"]
        self.sch.tick(plan_id=state["id"])
        self.assertEqual(self.sch.get(state["id"])["send_status"],{"submitted":1},self.sch.get(state["id"]))
        self.send.assert_called_once_with()

    def test_timeout_during_submission_cannot_be_replayed(self):
        self.send.side_effect = TimeoutError()
        self.assertEqual(self.once()["send_status"],{"unknown":1})
        self.assertEqual(self.once()["send_status"],{})
        self.send.assert_called_once_with()


class Counterexamples(Fixture):
    def test_wrong_account_or_unreadable_photo(self):
        self.own.return_value=("different",None)
        self.assertFalse(self.once()["send_status"])
        self.open.assert_not_called()

    def test_unreadable_photo(self):
        self.select.side_effect=TargetUnavailable()
        self.assertFalse(self.once()["send_status"])
        self.send.assert_not_called()

    def test_no_text_model_or_fake_decisions(self):
        run = self.sch.claim(self.plan())
        self.assertIsNone(agent.authorization(run,None))
        for kind in ("general","native_media"):
            self.assertFalse(self.sch.reserve_send(run,self.target,job.revision(self.spec),job.CARD,
                                                  reply_kind=kind,refs=[],auto_eligible=True))
        self.assertFalse(self.sch.get(run["plan"])["send_status"])

    def test_consent_and_scope_change(self):
        for section,key,value in [("auto","max_sends",2),("auto","targets",["other"]),
                                  ("test_card","tail",[]),("test_card","previous","new"),
                                  ("bound","hid_profile","other")]:
            actual=deepcopy(self.spec)
            actual[section][key]=value
            with self.assertRaises(scheduler.ScopeChanged):agent.unchanged(self.root,actual)
        with social.db(self.root,True) as db:db.execute("UPDATE consent SET held=1")
        with self.assertRaises(scheduler.ScopeChanged):agent.unchanged(self.root,self.spec)

    def test_inaccessible_ledger_is_not_a_submission(self):
        with patch.object(agent,"fence_available",return_value=False):
            state = self.once()
        self.assertEqual(state["last"]["status"],"device_wait")
        self.assertFalse(state["send_status"])
        self.own.assert_not_called()

    def test_interrupted_after_selection_before_click(self):
        original = self.select.return_value
        self.select.return_value=Ready(dict(kind="test_card"),lambda:Mock(side_effect=PhoneCallActive()))
        state=self.once()
        self.assertEqual(state["send_status"],{"not_submitted":1})
        self.assertFalse(ownership.spent(self.root,self.binding,job.revision(self.spec)))
        self.clock=state["next"]
        self.select.return_value=original
        self.sch.tick(plan_id=state["id"])
        self.assertEqual(self.sch.get(state["id"])["send_status"],{"submitted":1})
        self.send.assert_called_once_with()

    def test_already_submitted_only_hands_back(self):
        with patch.object(social,"go_inbox",side_effect=PhoneCallActive()):
            state=self.once()
        self.assertEqual(state["send_status"],{"submitted":1})
        self.clock=state["next"]
        self.sch.tick(plan_id=state["id"])
        self.assertEqual(self.sch.get(state["id"])["state"],"completed")
        self.open.assert_called_once()
        self.send.assert_called_once_with()

    def test_human_touch_prevents_album_recovery(self):
        self.select.side_effect=PhoneCallActive()
        state=self.once()
        self.clock=state["next"]
        self.phone.state.return_value.update(touch=9,package=job.native.SPECS["douyin"].package)
        self.sch.tick(plan_id=state["id"])
        self.assertFalse(self.sch.get(state["id"])["send_status"])
        self.open.assert_called_once()
        self.send.assert_not_called()
        waiting=self.sch.get(state["id"])
        self.assertEqual(waiting["last"]["status"],"device_wait")
        self.clock=waiting["next"]
        self.phone.state.return_value.update(package="launcher",touch=10)
        self.select.side_effect=None
        self.sch.tick(plan_id=state["id"])
        self.assertEqual(self.sch.get(state["id"])["send_status"],{"submitted":1})
        self.send.assert_called_once_with()

    def test_launcher_after_human_use_reopens_original_scope(self):
        self.select.side_effect=PhoneCallActive()
        state=self.once()
        self.clock=state["next"]
        self.phone.state.return_value["touch"]=3
        self.select.side_effect=None
        self.sch.tick(plan_id=state["id"])
        self.assertEqual(self.own.call_count,2)
        self.send.assert_called_once_with()

    def test_lost_handoff_then_unparkable_then_launcher(self):
        with patch.object(social,"go_inbox",side_effect=TargetUnavailable()):
            state=self.once()
        self.assertEqual(state["last"]["status"],"device_wait")
        self.clock=state["next"]
        self.phone.state.return_value["package"]=job.native.SPECS["douyin"].package
        with patch.object(job.native,"nodes",return_value=[]),patch.object(social,"park_idle_inbox",return_value=False):
            self.sch.tick(plan_id=state["id"])
        state=self.sch.get(state["id"])
        self.assertEqual(state["last"]["status"],"device_wait")
        self.clock=state["next"]
        self.phone.state.return_value.update(package="launcher",touch=8)
        self.sch.tick(plan_id=state["id"])
        self.assertEqual(self.sch.get(state["id"])["state"],"completed")
        self.send.assert_called_once_with()
        self.open.assert_called_once()
