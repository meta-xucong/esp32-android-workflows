"""Historical live read scope: no real transport, phone, service or publishing."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phoneflow import live, runtime, repair
from phoneflow.console.service import Console
from phoneflow.device.android import Android
from phoneflow.device.commands import Scripted, StopRequested
from phoneflow.device.queue import Foreground
from phoneflow.storage import open_store
from phoneflow.templates import RequestError


class HistoryScopeTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config=self.root/"a.toml"
        self.configure()
        self.home={"flow":{"name":"scope_fixture","steps":[{"id":"home","action":"android.home"}]}}
        self.input={"mode":"adb_compat","generation":1}
        self.accounts={"wechat":"main","xhs":"account-xhs","douyin":"account-dy"}
        self.enterContext(patch("phoneflow.live.Foreground",side_effect=lambda key:Foreground(key,self.root/"locks")))

    def configure(self,generation=1,serial="physical-a",xhs="account-xhs",dy="account-dy"):
        self.config.write_text(f'[device]\nalias="a"\ndriver="adb"\nserial="{serial}"\ninput_generation={generation}\n'
                               f'[apps.xhs]\nprofile="{xhs}"\n[apps.douyin]\nprofile="{dy}"\n',encoding="utf8")

    def execute(self,*,snapshot=None,run_id=None,script=None):
        with patch("phoneflow.live.Android.adb",side_effect=lambda path,serial,control,**kw:Android(script,control)):
            return live.execute(self.root,alias="a",config=self.config,snapshot=snapshot,run_id=run_id)

    def save(self,platform="xhs",**changes):
        ident=live.binding(self.config,"a")[0]["_binding"]
        base={"mode":"adb","device":"a","binding":ident,"source_input":dict(self.input),
              "source_profiles":dict(self.accounts),"flow":{"name":"xhs_note_review","steps":[{"id":"read","action":platform+".search"}]}}
        with open_store(self.root) as store:return store.create({**base,**changes})

    def test_new_read_writes_scope_and_same_generation_resume_succeeds(self):
        first=self.execute(snapshot=self.home,script=Scripted(StopRequested()))
        self.assertEqual(first["status"],"interrupted")
        with open_store(self.root) as store:
            old=store.snapshot(first["run_id"])
        self.assertEqual(old["source_input"],self.input)
        resumed=Scripted(b"")
        self.assertEqual(self.execute(run_id=first["run_id"],script=resumed)["status"],"completed")
        self.assertEqual(len(resumed.calls),1)

    def test_generation_change_or_absent_scope_blocks_resume_before_android(self):
        first=self.execute(snapshot=self.home,script=Scripted(StopRequested()))
        self.configure(generation=2)
        with patch("phoneflow.live.Android.adb") as android:
            with self.assertRaises(runtime.DeviceMismatch):live.execute(self.root,alias="a",config=self.config,run_id=first["run_id"])
            android.assert_not_called()
        self.configure()
        for invalid in (None,{"mode":"adb_compat","generation":True},{"mode":"adb_compat","generation":"1"}):
            rid=self.save(source_input=invalid)
            with patch("phoneflow.live.Android.adb") as android:
                with self.assertRaises(runtime.DeviceMismatch):live.execute(self.root,alias="a",config=self.config,run_id=rid)
                android.assert_not_called()
        with open_store(self.root) as store:
            self.assertEqual(store.snapshot(first["run_id"])["source_input"],self.input)

    def test_old_account_missing_and_reassigned_alias_fail_before_android(self):
        missing=self.save(source_profiles={"douyin":"account-dy"})
        wrong=self.save(source_profiles={"xhs":"former-account"})
        ordinary=self.save()
        self.configure(serial="new-phone")
        with patch("phoneflow.live.Android.adb") as android:
            for rid in (missing,wrong,ordinary):
                with self.assertRaises(runtime.DeviceMismatch):live.execute(self.root,alias="a",config=self.config,run_id=rid)
            android.assert_not_called()
        self.configure()
        with patch("phoneflow.live.Android.adb") as android:
            for rid in (missing,wrong):
                with self.assertRaises(runtime.DeviceMismatch):live.execute(self.root,alias="a",config=self.config,run_id=rid)
            android.assert_not_called()

    def test_child_cannot_launder_unrelated_root_account_into_follow_up(self):
        parent=self.save(platform="douyin",source_profiles={**self.accounts,"douyin":"former-account"})
        child=self.save(platform="xhs",source_run_id=parent)
        proposed={"source_run_id":child,"flow":{"name":"repair_gaps","steps":[{"id":"read","action":"douyin.review"}]}}
        with patch("phoneflow.live.Android.adb") as android:
            with self.assertRaises(runtime.DeviceMismatch):live.execute(self.root,alias="a",config=self.config,snapshot=proposed)
            android.assert_not_called()
        # Only the selected platform is constrained; a same-account xhs read
        # linked through the same root passes preflight.
        with open_store(self.root) as store:
            runtime.check_history_chain(store,store.snapshot(child),live.binding(self.config,"a")[0]["_binding"],
                                        self.accounts,self.input,"a",{"xhs"})

    def test_direct_repair_requires_scope_when_it_has_new_read_targets(self):
        source=self.save(source_input=None)
        note={"platform":"xhs","ref":"item","gaps":["comments"],"title":"fixture","keyword":"fixture",
              "screen":1,"search_screens":1}
        with patch("phoneflow.repair.archive.snapshot",return_value={"data":{}}), \
             patch("phoneflow.repair.quality.notes",return_value=[note]),patch("phoneflow.live.Android.adb") as android:
            with self.assertRaises(runtime.DeviceMismatch):repair.start(self.root,source,device="a",config=self.config)
            android.assert_not_called()
        # Re-export-only old reports retain normal local access, with no live work.
        with patch("phoneflow.repair.archive.snapshot",return_value={"data":{}}), \
             patch("phoneflow.repair.quality.notes",return_value=[]),patch("phoneflow.repair.combine",return_value={}), \
             patch("phoneflow.repair.archive.export",return_value={"status":"completed"}),patch("phoneflow.live.Android.adb") as android:
            self.assertEqual(repair.start(self.root,source,device="a",config=self.config)["status"],"completed")
            android.assert_not_called()

    def test_console_preflight_stops_before_access_ready_and_keeps_old_record(self):
        app=Console(self.root,[self.config]);source=self.save(source_input=None)
        with open_store(self.root) as store: snapshot=store.snapshot(source)
        for act,state in (("resume","interrupted"),("repair","completed")):
            info={"mode":"adb","device":"a","status":state,"workflow":"xhs_note_review"}
            with patch.object(app,"_load",return_value=(info,snapshot)),patch.object(app.access,"ready") as ready:
                with self.assertRaisesRegex(RequestError,"原记录仍可查看和导出"):
                    app.action(act,{"device":"a","run_id":source,"ref":"item","platform":"xhs"})
                ready.assert_not_called()
        with open_store(self.root) as store:self.assertEqual(store.snapshot(source),snapshot)

    def test_history_readiness_is_local_and_per_platform_without_exposing_scope(self):
        app=Console(self.root,[self.config])
        source=self.save(source_profiles={**self.accounts,"douyin":"old-account"})
        missing=self.save(source_input=None)
        with patch.object(app.access,"ready") as ready,patch("phoneflow.device.screen.connected_phone") as connected,open_store(self.root) as store:
            overall,platforms=app._history_readiness(store,store.snapshot(source),{"douyin","xhs"})
            self.assertIs(overall,True)  # source flow uses xhs only
            self.assertEqual(platforms,{"douyin":False,"xhs":True})
            self.assertEqual(app._history_readiness(store,store.snapshot(missing),{"xhs"}),(False,{"xhs":False}))
            ready.assert_not_called();connected.assert_not_called()

    def test_history_chain_rejects_cycle_missing_parent_and_wrong_alias(self):
        missing=self.save(source_run_id="missing")
        wrong=self.save(device="b")
        selfref=self.save()
        import json
        with open_store(self.root) as store:
            row=store.snapshot(selfref);row["source_run_id"]=selfref
            with store.db:store.db.execute("UPDATE runs SET snapshot=? WHERE run_id=?",(json.dumps(row),selfref))
        with patch("phoneflow.live.Android.adb") as android:
            for rid in (missing,wrong,selfref):
                with self.assertRaises(runtime.DeviceMismatch):live.execute(self.root,alias="a",config=self.config,run_id=rid)
            android.assert_not_called()


if __name__=="__main__":unittest.main()
