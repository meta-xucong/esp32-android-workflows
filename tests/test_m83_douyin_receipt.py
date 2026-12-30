"""A previous receipt can confirm continuity, never authorize another send."""
import json
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch
from phoneflow import social_private_once as sp
from phoneflow.assistant import mobile_agent as ma, scheduler
from tests import test_m65_auto as q


class Chat(TestCase):
    def setUp(self):
        c=q.Lease()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.root=c.root
        self.item=sp.Contact("douyin","one","new","account","person","example","one",test=True,epoch="new-consent")
        key=ma.target_key("douyin","account","person")
        spec=c.seed("old")
        spec["bound"].update(binding=dict(device_id="one",revision="old",stable=True),
                             contacts={"douyin":[["account","person","example","old-consent",True]]})
        spec["auto"]["media_targets"]=[key]
        self.auth=dict(plan="new",target=key,media=True,decider="codex_session",epoch=1)
        self.policy=dict(epoch="old-consent",auto=dict(self.auth,plan="old"))
        base=[q.bubble("operator","example"),q.bubble("customer","question")]
        self.rows=base+[q.bubble("operator","old answer"),q.bubble("customer","new question")]
        src=json.dumps(base)
        rid=sp.source_request_id(self.item.scope,src)
        self.ev=dict(request_id=rid,prepared_context=self.policy,outgoing_text="old answer",
                     agent_preview=dict(policy=self.policy,text="old answer"))
        self.pending=dict(status="pending",source=src)
        with scheduler.database(self.root,True) as db:
            db.execute("UPDATE plans SET spec=? WHERE id='old'",(scheduler.encode(spec),))
            db.execute("INSERT INTO occurrences(id,plan,due,epoch,resource,status) VALUES('r','old',1,1,'one','partial')")
            db.execute("INSERT INTO send_grants VALUES('g','old','r',?,?,'submitted',1)",(key,rid))

    def accepted(self,*,rows=None,item=None,auth=None,status=None):
        with patch.object(sp,"observed_rows",return_value=([],None)),patch.object(sp,"editor_busy",return_value=False), \
             patch.object(sp.media,"signature",return_value=tuple(self.rows if rows is None else rows)):
            pending=dict(self.pending,evidence=json.dumps(self.ev),status=status or "pending")
            return sp.renewed_receipt(self.root,item or self.item,pending,auth or self.auth,None)


class Product(Chat):
    def test_fresh_native_history_with_a_new_message(self):
        self.assertTrue(self.accepted())
        with scheduler.database(self.root) as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT plan,status FROM send_grants")],[("old","submitted")])

    def test_incoming_picture_after_a_confirmed_turn(self):
        self.assertTrue(self.accepted(rows=self.rows[:-1]+[("customer","image","preview","","",False)]))


class Compatibility(Chat):
    def test_same_revision_or_old_sender_cannot_be_renewed(self):
        self.assertFalse(self.accepted(item=replace(self.item,revision="old")))
        self.assertFalse(self.accepted(item=replace(self.item,contact="someone")))
        self.assertFalse(self.accepted(item=replace(self.item,epoch="old-consent")))
        self.assertFalse(self.accepted(item=replace(self.item,account="elsewhere")))

    def test_no_recovery_of_an_empty_or_replaced_turn(self):
        self.assertFalse(self.accepted(rows=self.rows[:-1]))
        self.assertFalse(self.accepted(rows=self.rows+[q.bubble("operator","other")]))
        self.assertFalse(self.accepted(rows=self.rows[1:]))
        self.assertFalse(self.accepted(rows=[q.bubble("operator","different")]+self.rows[1:]))


class Counterexamples(Chat):
    def test_uncertainty_and_old_grants_never_cross_consent(self):
        for state in ("unknown","submitting","submitted","manual_closed","needs_review","revoked"):
            self.assertFalse(self.accepted(status=state))
        self.assertFalse(self.accepted(auth=dict(self.auth,plan="old")))
        self.assertFalse(self.accepted(auth=dict(self.auth,media=False)))
        self.assertFalse(self.accepted(auth=dict(self.auth,target="other")))
        with scheduler.database(self.root,True) as db:
            db.execute("UPDATE send_grants SET status='unknown'")
        self.assertFalse(self.accepted())

    def test_mismatched_receipt_or_draft(self):
        self.ev["agent_preview"]["text"]="different"
        self.assertFalse(self.accepted())
        self.ev["agent_preview"]["text"]="old answer"
        self.ev["request_id"]="wrong"
        self.assertFalse(self.accepted())
