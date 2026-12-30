"""New test watches must not inherit a paused device revision's grants."""
from copy import deepcopy
from unittest import TestCase
from phoneflow.assistant import scheduler,dispatch,model
from tests import test_m60_xhs_incoming as fixture


class Versioned(TestCase):
    def setup_plan(self,*,paused=True):
        c=fixture.XhsWatch()
        self.addCleanup(c.doCleanups)
        self.root,self.phone,self.sch,self.plan,_,_=c.setup_watch(old=True,media=True)
        self.key=self.plan["id"]
        if paused:self.sch.enable(self.key,False)
        self.fresh=self.sch.spec(self.key)
        self.old=deepcopy(self.fresh)
        self.old["bound"]["binding"]["revision"]="earlier"
        self.save_old()

    def save_old(self):
        with scheduler.database(self.root,True) as db:
            db.execute("UPDATE plans SET spec=? WHERE id=?",(scheduler.encode(self.old),self.key))

    def create(self):
        auto=deepcopy(self.fresh["auto"])
        auto.pop("mode")
        auto["xhs_incoming"]["baseline"]={}
        return self.sch.create_mobile_agent(self.root/"fake.toml","lab",["xhs"],dict(interval_minutes=1),auto=auto)


class Product(Versioned):
    def test_original_is_retained_and_new_plan_gets_current_baseline(self):
        self.setup_plan()
        item=self.create()
        self.assertNotEqual(item["id"],self.key)
        self.assertFalse(item["enabled"])
        self.assertTrue(self.old["auto"]["xhs_incoming"]["baseline"])
        self.assertEqual(self.sch.spec(item["id"])["auto"]["xhs_incoming"]["baseline"],{})
        self.assertEqual(self.sch.spec(self.key),self.old)
        self.assertEqual(self.sch.get(self.key)["state"],"paused")
        self.assertEqual(item["sent_attempts"],0)
        self.sch.enable(item["id"],True,authorized=True,configuration=model.load_settings(self.root))
        self.assertFalse(self.sch.get(self.key)["enabled"])


class Compatibility(Versioned):
    def test_same_revision_and_duplicate_current_revision_still_blocked(self):
        self.setup_plan()
        self.create()
        with self.assertRaises(ValueError):self.create()

    def test_registered_media_keeps_its_independent_slot(self):
        self.setup_plan()
        for plan in (self.old,self.fresh):
            plan["platforms"]=["douyin"]
            plan["auto"]=dict(decider="codex_session",media_targets=["a"])
        self.assertTrue(dispatch.separate_inbox_versions(self.old,self.fresh))
        self.old["auto"].pop("media_targets")
        self.assertFalse(dispatch.separate_inbox_versions(self.old,self.fresh))


class Counterexamples(Versioned):
    def test_do_not_supersede_live_or_still_running_plan(self):
        self.setup_plan(paused=False)
        with self.assertRaises(ValueError):self.create()
        with scheduler.database(self.root,True) as db:
            db.execute("UPDATE plans SET state='paused',enabled=0 WHERE id=?",(self.key,))
            db.execute("INSERT INTO occurrences(id,plan,due,epoch,resource,status) VALUES('lease',?,0,1,'r','running')",(self.key,))
        with self.assertRaises(ValueError):self.create()

    def test_mismatched_phone_or_missing_binding_cannot_unlock_slot(self):
        self.setup_plan()
        for field,value in (("physical_key","other"),("binding",{}),("binding",dict(self.old["bound"]["binding"],stable=False))):
            plan=deepcopy(self.old)
            plan["bound"][field]=value
            self.assertFalse(dispatch.separate_inbox_versions(plan,self.fresh))
        with self.assertRaises(scheduler.ScopeChanged):
            self.sch.enable(self.key,True,authorized=True,configuration=model.load_settings(self.root))
