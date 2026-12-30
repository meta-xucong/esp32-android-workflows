"""Later independent text after two separately observed, unopened files."""
from contextlib import ExitStack, nullcontext
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
from phoneflow import live,social_private_once as once,social_media_reply as media
from phoneflow import social_followup_receipts as child
from phoneflow.adapters import social_identity as native
from phoneflow.assistant import records,model
from phoneflow.publishing import TargetUnavailable
from test_social_scenario_stress import Handset,BIND


def encode(rows):
    return json.dumps(rows,ensure_ascii=False,separators=(",",":"))


A=("customer","text","older","","",False)
F1=("customer","file","文件消息：one.pdf","","",False)
F2=("customer","file","[文件]","a"*64,"",False)
B=("customer","text","new","","",False)
OLD=encode([A,F1])
NEXT=encode([A,F1,F2])


class Product(TestCase):
    def test_separate_files_then_text_through_real_entry(self):
        for platform in ("xhs","douyin"):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as td,ExitStack() as stack:
                work=Path(td)
                ph=Handset(platform)
                ph.reset_round("old","text")
                ph.awake=True
                ph.locked=False
                ph.rows[-1]={"actor":"customer","kind":"direct","text":F1[2]}
                proof=native.ContactProof(platform,ph.account,ph.contact,ph.name,(b"0",b"chat"))
                item=once.save_contact(work,platform,"lab",BIND,proof,authorized=True,test=True)
                ph.page="chat"
                rows,_=media.observed_rows(ph.layout(),ph.name,native.SPECS[platform])
                source=encode(media.signature(rows))
                media.remember_unread(work,item.scope,1,identity_verified=True)
                media.mark(work,item.scope,"media_review",source,encode({"reason":"unverified_content","types":["file"]}))
                app=SimpleNamespace(work=work,access=Mock())
                app.access.binding.return_value={"config":"fake"}
                records.preferences(work,"save-profile",{"name":"test","revision":0,"style":"short","use_by_default":True})
                cfg=model.Settings("local://harness","fixture",provider="harness",allow_private=True)
                provider=Mock()
                provider.complete.return_value={"items":[{"number":1,"text":"可以"}]}
                stack.enter_context(patch.object(once,"session",return_value=nullcontext((ph,BIND,Mock()))))
                stack.enter_context(patch.object(live,"binding",return_value=({"device":{},"_binding":BIND},"fake",None)))
                stack.enter_context(patch.object(model,"load_settings",return_value=cfg))
                stack.enter_context(patch.object(model,"create_provider",return_value=provider))
                def observe(kind,content):
                    ph.page="inbox"
                    ph.rows.append({"actor":"customer","kind":kind,"text":content})
                    ph.unread=1
                    once.run(app,platform,"lab",send=False)
                    current=media.get_pending(work,item.scope)
                    self.assertEqual((current["source"],current["status"],ph.sent),(source,"media_review",[]))
                    return json.loads(current["evidence"])
                files=observe("direct","文件消息：two.pdf")
                provider.complete.assert_not_called()
                later=observe("text","下午有空吗")
                self.assertEqual(provider.complete.call_count,1)
                self.assertNotIn(".pdf",str(provider.complete.call_args))
                self.assertIn("下午有空吗",str(provider.complete.call_args))
                self.assertEqual(later["followup_anchor"],files["file_checkpoint"])
                self.assertNotIn("file_checkpoint",later)
                self.assertEqual(later["types"],["file"])


class Compatibility(TestCase):
    def test_held_checkpoint_after_interruption_beats_old_preview(self):
        from phoneflow.assistant import xhs_incoming
        old=dict(followup_source=OLD,file_checkpoint=NEXT,followup_pending=True,
                 followup_agent_preview={"policy":{"epoch":"plan"}})
        pending={"status":"media_review","source":OLD,"evidence":encode(old)}
        rows=[dict(actor=r[0],kind=r[1],text=r[2],title=r[3]) for r in (A,F1,F2,B)]
        self.assertEqual(xhs_incoming._followups(None,pending,(),"plan",rows),1)
        self.assertFalse(xhs_incoming._followups(None,pending,(),"other",rows))
        rows[-1]=dict(actor="customer",kind="file",text=F1[2])
        self.assertEqual(xhs_incoming._followups(None,pending,(),"plan",rows),1)
        rows.append(dict(actor="customer",kind="text",text="same arrival"))
        self.assertIsNone(xhs_incoming._followups(None,pending,(),"plan",rows))

    def test_uniquely_overlapping_suffix_and_further_files(self):
        self.assertTrue(once.appended_review_files(OLD,(F1,F2)))
        self.assertTrue(once.appended_review_files(NEXT,(F2,F1)))
        self.assertEqual(once.appended_review_text(NEXT,(F1,F2,B)),(B,))
        self.assertFalse(once.appended_review_text(OLD,(A,F1,F2,B)))


class Counterexamples(TestCase):
    def test_new_file_freezes_old_draft_until_independent_text(self):
        old=dict(self.data,followup_pending=False,followup_source=encode([A,F1,B]),followup_anchor=OLD,
                 followup_draft="draft",followup_agent_preview={"old":True})
        saved=media.review_followup(self.work,self.scope,self.first,old)
        reading=media.review_followup(self.work,self.scope,saved,dict(old,followup_pending=True))
        boundary=encode([A,F1,B,F2])
        held=media.review_followup(self.work,self.scope,reading,dict(old,file_checkpoint=boundary))
        self.assertEqual(once.review_metadata(held)["followup_draft"],"draft")
        with self.assertRaises(TargetUnavailable):
            child.prepare_record(self.work,self.scope,parent_source=OLD,source=old["followup_source"],reply_text="draft",
                                 consent_epoch="1"*32,binding_revision="old",policy_digest="a"*64)
        with self.assertRaises(TargetUnavailable):
            media.review_followup(self.work,self.scope,held,dict(old,file_checkpoint=boundary,followup_draft="different"))

    def test_watch_only_permits_identical_native_file_preview(self):
        from phoneflow.adapters import xhs_private_inbox as xhs
        from test_m83_grouped_text import chat
        from xml.etree.ElementTree import Element
        item=dict(actor="customer",kind="file",text="文件消息：one.pdf")
        tree,_=chat()
        entry=xhs.Arrival("test",1,item["text"],None)
        for edits in (dict(text="文件消息：two.pdf"),dict(text="文件消息：one .pdf"),
                      dict(actor="operator"),dict(truncated=True),dict(preview_rect=(0,0,100,100))):
            with patch.object(xhs.native,"observed_rows",return_value=([{**item,**edits}],Element("node"))):
                with self.assertRaises(TargetUnavailable):xhs.verify_turn(tree,entry)

    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work=Path(folder.name)
        self.scope=("douyin","unit","self","peer")
        self.data={"types":["file"],"reason":"unverified_content","followup_pending":True}
        media.remember_unread(self.work,self.scope,1,identity_verified=True)
        media.mark(self.work,self.scope,"media_review",OLD,encode(self.data))
        self.first=media.get_pending(self.work,self.scope)
        self.checkpoint=dict(self.data,file_checkpoint=NEXT,followup_pending=False)

    def test_unbound_hidden_mixed_and_ambiguous_suffixes(self):
        for seq in ((F2,), (F1,), (A,F1,B,F2), (A,F1,F2,B), (A,F1,("operator",*F2[1:])),
                    (A,F1,(*F2[:5],True)), (A,F1,("unknown","unreadable","","","",False))):
            self.assertFalse(once.appended_review_files(OLD,seq))
        self.assertFalse(once.appended_review_files(encode([F1,F1]),(F1,F1,F2)))
        gap=("unknown","unreadable","","","",False)
        self.assertFalse(once.appended_review_files(encode([A,gap]),(A,F1,F2)))
        self.assertFalse(once.appended_review_files(encode([A,gap]),(gap,F2)))

    def test_no_forged_draft_anchor_or_replay_from_checkpoint(self):
        for change in (dict(file_checkpoint=None),dict(followup_pending=True),dict(file_checkpoint=encode([F2])),dict(followup_draft="stale"),
                       dict(followup_anchor=NEXT,followup_source=encode([A,F1,F2,B]))):
            with self.assertRaises(TargetUnavailable):
                media.review_followup(self.work,self.scope,self.first,{**self.checkpoint,**change})
        saved=media.review_followup(self.work,self.scope,self.first,self.checkpoint)
        with self.assertRaises(TargetUnavailable):
            media.review_followup(self.work,self.scope,self.first,self.checkpoint)
        for change in (dict(followup_pending=False),dict(followup_anchor=OLD,followup_source=encode([A,F1,B]))):
            with self.assertRaises(TargetUnavailable):
                media.review_followup(self.work,self.scope,saved,{**self.data,**change})
        self.assertEqual(media.get_pending(self.work,self.scope)["source"],OLD)

    def test_active_child_keeps_ledger_intact(self):
        changes=dict(self.data,followup_pending=False,followup_source=encode([A,F1,B]),followup_anchor=OLD,followup_draft="draft")
        old=media.review_followup(self.work,self.scope,self.first,changes)
        task=child.prepare_record(self.work,self.scope,parent_source=OLD,source=changes["followup_source"],reply_text="draft",
                                  consent_epoch="1"*32,binding_revision="old",policy_digest="a"*64)
        pending=media.review_followup(self.work,self.scope,old,dict(changes,followup_pending=True))
        with self.assertRaises(TargetUnavailable):
            media.review_followup(self.work,self.scope,pending,dict(changes,file_checkpoint=encode([A,F1,B,F2])))
        self.assertEqual(child.active(self.work,self.scope),task)
        self.assertNotIn("file_checkpoint",once.review_metadata(media.get_pending(self.work,self.scope)))
