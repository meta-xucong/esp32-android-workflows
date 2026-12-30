"""Physical IME recovery is pre-submit, scope bound and never a second send."""
from unittest import TestCase
from unittest.mock import Mock,patch
from xml.etree import ElementTree as E
import json
from phoneflow import social_media_reply as m, social_private_once as sp
from phoneflow.assistant import mobile_agent as ma, scheduler as sch
from phoneflow.publishing import TargetUnavailable
from test_social_media_reply import n,OP,TEXT,TARGET,DOUYIN
from test_m83_douyin_receipt import Chat

HINT=" 发消息或按住说话..."


def hint(field):
    field.attrib.update({"text":HINT,"hint":HINT,"focused":"true","showing-hint-text":"true","enabled":"true"})
    return field


class Native(TestCase):
    def exercise(self,case):
        pkg=DOUYIN.package
        root=E.Element("hierarchy");base=n(root,pkg,"android.widget.FrameLayout","[0,0][1216,2688]")
        ed=n(base,pkg,"android.widget.EditText","[100,2527][799,2658]","msg_et","")
        ed.set("focused","false")
        n(base,pkg,"android.widget.Button","[1020,2527][1170,2658]",text="发送",click=True)
        p=Mock(cast_only=True)
        p.hid.link={"keyboard":"managed"}
        p.keyboard_visible.return_value=False
        p.layout.return_value=root
        rows=[OP,TEXT]
        def tap(x,y):
            if x<900:hint(ed)
        p.tap.side_effect=tap
        def write(*,verified_field):
            self.assertIs(verified_field,ed)
            if case=="occupied":ed.set("text","human")
            if case=="false_hint":ed.set("showing-hint-text","false")
            if case=="new":rows.append(dict(TEXT,text="new"))
            if case=="normal":
                ed.set("text","reply");ed.set("showing-hint-text","false")
        def refresh(package):
            if case=="ok":
                ed.set("text","reply");ed.set("showing-hint-text","false")
        p.renew_window.side_effect=refresh
        writer=Mock(side_effect=write)
        with patch.object(m,"observed_rows",return_value=(rows,ed)), \
             patch("phoneflow.device.hid_ime.selected_decoder"), \
             patch("phoneflow.device.hid_control.controller",return_value=p.hid), \
             patch("phoneflow.device.text_input.prepare_text",return_value=writer):
            selected=m.select(root,"douyin",TARGET)
            verify=lambda _: None if case=="switch" and writer.called else "stable"
            def prepare():
                return m.prepare_reply(p,"douyin",selected,"reply",verify_identity=verify,conversation_ref="stable",evidence={})
            if case in ("ok","normal"):
                dispatch=prepare()
                self.assertEqual(p.tap.call_count,1)
                dispatch()
                self.assertEqual(p.tap.call_count,2)
            else:
                with self.assertRaises(TargetUnavailable):prepare()
                self.assertEqual(p.tap.call_count,1)
            self.assertEqual(writer.call_count,1)
            self.assertEqual(p.renew_window.call_count,int(case in ("ok","empty","new")))


class Interrupted(Chat):
    def setUp(self):
        super().setUp()
        self.auth=dict(self.auth,plan="old")
        context=dict(epoch=self.item.epoch,auto=self.auth,policy={})
        self.preview=dict(text="draft",policy=context,auto_eligible=True,refs=[],reply_kind="general")
        self.data=dict(prepared_context=context,prepared_text="draft",agent_preview=self.preview)
        self.visible=tuple(tuple(x) for x in self.rows)
        self.pending["source"]=json.dumps(self.visible)
        self.revision=sp.source_request_id(self.item.scope,self.pending["source"])
        self.phone=Mock(cast_only=True)
        self.phone.hid.link={"keyboard":"managed"}
        self.phone.keyboard_visible.return_value=False
        self.field=hint(E.Element("node",{"class":"android.widget.EditText","resource-id":DOUYIN.package+":id/msg_et"}))
        with sch.database(self.root,True) as db:
            db.execute("UPDATE send_grants SET context_revision=?",(self.revision,))
        self.state("not_submitted")
    def state(self,status,n=2):
        with sch.database(self.root,True) as db:
            db.execute("UPDATE send_grants SET status=?,attempts=?",(status,n))
    def recover(self,*,fence=True,source=None):
        pending=dict(status="understood",source=source or self.pending["source"],evidence=json.dumps(self.data))
        with patch.object(sp,"observed_rows",return_value=([],self.field)), \
                patch.object(m,"signature",return_value=self.visible),patch.object(ma,"fence_available",return_value=fence), \
                patch.object(sp.native,"leave_chat") as leave,patch.object(sp.native,"require_ready"), \
                patch.object(sp.native,"chat_view",return_value=None),patch.object(sp,"still_allowed",return_value=True), \
                patch.object(sp,"open_contact") as enter:
            result=sp.recover_empty_editor(self.root,self.phone,{},self.item,pending,self.auth,None,Mock())
            self.assertEqual(leave.call_count, int(bool(result)))
            self.assertEqual(enter.call_count, int(bool(result)))
            return result


    def written(self,*,policy=None,epoch=3,occupied=False,refs=None,fence=True):
        self.field.set("text","not ours" if occupied else "draft")
        self.field.set("showing-hint-text","false")
        o=Mock()
        o.scheduler.work=self.root
        o.run=dict(epoch=epoch,plan="old",spec={"bound":{"binding":{"device_id":"one"}},
                 "auto":dict(mode="social_dynamic",targets=[self.auth["target"]],media_targets=[self.auth["target"]],
                             decider="codex_session",policy="chat")})
        self.auth["policy"]="chat"
        if refs is not None:self.data["knowledge_refs"]=refs
        pending=dict(status="understood",source=self.pending["source"],evidence=json.dumps(self.data))
        m.remember_unread(self.root,self.item.scope,1,identity_verified=True)
        m.mark(self.root,self.item.scope,"understood",pending["source"],pending["evidence"])
        with patch.object(m,"signature",return_value=self.visible),patch.object(ma,"fence_available",return_value=fence), \
             patch.object(sp,"still_allowed",return_value=True):
            return sp.resume_written_draft(o,self.item.scope,[],self.field,pending,policy or {},registered=self.item)


class Product(Native,Interrupted):
    def test_reauthorize_exact_on_screen_text_same_plan(self):
        self.assertEqual(self.written(),"draft")
        ev=json.loads(m.get_pending(self.root,self.item.scope)["evidence"])
        self.assertEqual(ev["prepared_context"]["auto"]["epoch"],3)
        self.assertEqual(ev["agent_preview"]["policy"],ev["prepared_context"])
    def test_normal_then_stale_tree_one_write_and_one_submit_only(self):
        self.exercise("normal")
        self.exercise("ok")
    def test_stale_bottom_row_only_refreshes_never_reopens(self):
        self.visible=self.visible[:-1]+(("unknown","unreadable","","", "",False),)
        with patch.object(sp,"observed_rows",return_value=([],self.field)), patch.object(m,"signature",return_value=self.visible), \
             patch.object(sp.native,"leave_chat") as leave, patch.object(sp,"open_contact") as enter:
            pending=dict(status="understood",source=self.pending["source"],evidence=json.dumps(self.data))
            current=sp.recover_empty_editor(self.root,self.phone,{},self.item,pending,self.auth,None,Mock())
            self.assertIs(current,self.phone.layout.return_value)
            self.phone.renew_window.assert_called_once_with(DOUYIN.package)
            leave.assert_not_called()
            enter.assert_not_called()
    def test_interrupted_unspent_exact_chat_can_reopen(self):
        self.assertIs(self.recover(),self.phone.layout.return_value)


class Compatibility(Native,Interrupted):
    def test_resume_only_if_current_and_persona_unchanged(self):
        for kw in ({"epoch":0},{"occupied":True},{"policy":{"profile":"new"}},{"refs":["stale"]}):
            self.assertIsNone(self.written(**kw))
    def test_second_empty_and_changed_conversation_stop(self):
        for case in ("empty","new","switch"):self.exercise(case)
    def test_no_foreign_draft_or_partial_input(self):
        for case in ("occupied","false_hint"):self.exercise(case)
    def test_physical_hint_only(self):
        self.phone.cast_only=False;self.assertIsNone(self.recover())
        self.phone.cast_only=True;self.phone.keyboard_visible.return_value=True;self.assertIsNone(self.recover())
        self.phone.keyboard_visible.return_value=False
        self.field.set("hint","");self.assertIsNone(self.recover())


class Counterexamples(Interrupted):
    def test_screen_text_cannot_replace_unspent_grant(self):
        self.assertIsNone(self.written(fence=False))
        for status in ("reserved","submitted","unknown"):
            self.state(status);self.assertIsNone(self.written())
        self.state("not_submitted",3);self.assertIsNone(self.written())
    def test_never_retry_unknown_reserved_spent_or_exhausted(self):
        self.assertIsNone(self.recover(fence=False))
        for status in ("submitted","reserved","unknown"):
            self.state(status);self.assertIsNone(self.recover())
        self.state("not_submitted",3);self.assertIsNone(self.recover())
    def test_cannot_migrate_turn_or_policy(self):
        # A changed source can only request a fresh read, no navigation.
        with patch.object(sp,"observed_rows",return_value=([],self.field)),patch.object(m,"signature",return_value=self.visible):
            pending=dict(status="understood",source=json.dumps(self.rows[:-1]),evidence=json.dumps(self.data))
            self.assertIs(sp.recover_empty_editor(self.root,self.phone,{},self.item,pending,self.auth,None,Mock()),
                          self.phone.layout.return_value)
            self.phone.tap.assert_not_called()
        self.data["agent_preview"]["text"]="changed"
        self.assertIsNone(self.recover())
        self.preview["text"]="draft"
        self.auth=dict(self.auth,plan="another")
        self.assertIsNone(self.recover())
    def test_allowance_limited_to_exact_revision_and_contact(self):
        t=self.auth["target"];r=self.revision
        run=dict(_written_cast_editor=(t,r),spec=dict(kind="mobile_agent",platforms=["douyin"],auto=dict(media_targets=[t])))
        self.assertEqual(sch.attempt_limit(run,t,r),3)
        for a,b in ((t,r+"x"),("other",r)):
            self.assertEqual(sch.attempt_limit(run,a,b),2)
        run["spec"]["platforms"]=["xhs"]
        self.assertEqual(sch.attempt_limit(run,t,r),2)
