"""M28 offline fleet acceptance. No physical Android or ESP32 calls."""
import tempfile,unittest,time
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock,patch
from phoneflow import runtime,ownership,resident_keepalive as resident
from phoneflow.console.service import Console
from phoneflow.console.access import Access
from phoneflow.device.commands import DeviceOffline
from phoneflow.device.queue import Foreground
from phoneflow.storage import open_store
from phoneflow.templates import device_catalog

class FleetAcceptance(unittest.TestCase):
    def setUp(self):
        self.work=Path(self.enterContext(tempfile.TemporaryDirectory()))
    def cfg(self,name,serial,extra="",*,label=None,profile="main",posts=3):
        p=self.work/(name+".toml")
        p.write_text(f'[device]\ndriver="adb"\nalias="{name}"\nserial="{serial}"\nlabel="{label or name}"\n{extra}\n[apps.wechat]\nprofile="{profile}"\n[presets.xhs_note_review]\nposts={posts}\n',encoding="utf8")
        return p
    def test_duplicate_physical_id_even_with_different_aliases_and_routes(self):
        a=self.cfg("a","physical-a",'device_id="logical-a"')
        b=self.cfg("b","192.0.2.1:5555",'usb_serial="physical-a"\ndevice_id="logical-b"')
        c=self.cfg("c","physical-c")
        bad=self.cfg("bad","192.0.2.5:5555")
        files,meta,issues=device_catalog([a,b,c,bad])
        self.assertEqual(set(files),{"c"});self.assertEqual(set(meta),{"c"})
        self.assertEqual(len(issues),3)
        self.assertNotIn("physical-a",str(issues))
        self.assertEqual(ownership.route({"serial":"physical-a","device_id":"logical-a"})[2],
                         ownership.route({"serial":"192.0.2.1:5555","usb_serial":"physical-a","device_id":"logical-b"})[2])
        self.assertNotEqual(ownership.route({"serial":"physical-c"})[2],ownership.route({"serial":"physical-a"})[2])
    def test_malformed_and_duplicate_alias_do_not_disable_unrelated_phone(self):
        a=self.cfg("a","serial-a")
        b=self.cfg("b","serial-b");b.write_text(b.read_text(encoding="utf8").replace('alias="b"','alias="a"'),encoding="utf8")
        malformed=self.work/"broken.toml";malformed.write_text("not a toml",encoding="utf8")
        c=self.cfg("c","serial-c")
        files,_,issues=device_catalog([a,b,c,malformed])
        self.assertEqual(list(files),["c"]);self.assertEqual(len(issues),3)
    def test_device_defaults_readonly_metadata_and_explicit_overrides(self):
        a=self.cfg("a","private-serial-a",profile="main",posts=2)
        b=self.cfg("b","private-serial-b",profile="business",posts=8)
        app=Console(self.work,[a,b]);view=app.options()
        self.assertEqual([d["defaults"]["xhs_note_review"]["posts"] for d in view["devices"]],[2,8])
        self.assertEqual([d["profiles"]["wechat"] for d in view["devices"]],["main","business"])
        self.assertNotIn("private-serial",str(view));self.assertNotIn("identity",str(view))
        with patch.object(app,"_enqueue",side_effect=lambda rid,alias,callback:callback(app.device_metadata[alias]["identity"])),patch("phoneflow.console.service.entry.launch",return_value={"ok":True}) as launch:
            app.start({"device":"a","preset":"xhs_note_review","params":{"keyword":"测试"}})
            self.assertEqual(launch.call_args.kwargs["params"]["posts"],2)
            app.start({"device":"b","preset":"xhs_note_review","params":{"keyword":"测试"}})
            self.assertEqual(launch.call_args.kwargs["params"]["posts"],8)
            app.start({"device":"b","preset":"xhs_note_review","params":{"keyword":"测试","posts":4}})
            self.assertEqual(launch.call_args.kwargs["params"]["posts"],4)
    def test_account_switch_does_not_touch_old_phone_and_other_remains_usable(self):
        a=self.cfg("a","private-a",profile="main")
        b=self.cfg("b","private-b",profile="business")
        app=Console(self.work,[a,b])
        a.write_text(a.read_text(encoding="utf8").replace('profile="main"','profile="new"'),encoding="utf8")
        with patch("phoneflow.console.access.screen.connected_phone") as connected:
            with self.assertRaises(runtime.DeviceMismatch):app.access.ready("a")
            self.assertEqual(app.access.status("a"),"changed")
            connected.assert_not_called()
            self.assertEqual(app.access.binding("b")["device"],"b")
    def test_changed_first_phone_does_not_break_other_phone_global_access(self):
        from phoneflow.console.access import AccessError
        a=self.cfg("a","private-a",profile="main")
        b=self.cfg("b","private-b",profile="business")
        app=Console(self.work,[a,b])
        a.write_text(a.read_text(encoding="utf8").replace('profile="main"','profile="new"'),encoding="utf8")
        with patch("phoneflow.console.access.screen.connected_phone",return_value=Mock()) as connected:
            app.access.require_connection()
            connected.assert_called_once()
            self.assertEqual(connected.call_args.args[1],"private-b")
        with patch("phoneflow.console.access.screen.connected_phone",side_effect=DeviceOffline):
            with self.assertRaises(AccessError) as exc:app.access.require_connection()
            self.assertEqual(exc.exception.status,"offline")

    def test_status_reads_concurrently_and_preserves_alias_order(self):
        access=Access({"a":None,"b":None,"c":None})
        gate=Barrier(3,timeout=2)
        def status(name):
            gate.wait()
            return {"a":"offline","b":"ready","c":"locked"}[name]
        with patch.object(access,"status",side_effect=status):
            self.assertEqual(access.phones(),[{"alias":"a","status":"offline"},{"alias":"b","status":"ready"},{"alias":"c","status":"locked"}])
    def test_profile_guard_resume_and_child_precedes_any_phone_actions(self):
        binding=ownership.route({"serial":"physical-a"})[3]
        snap={"mode":"adb","device":"a","binding":binding,"source_profiles":{"xhs":"a-account","douyin":"old"},
              "flow":{"name":"xhs_note_review","steps":[{"id":"s","action":"xhs.search"}]}}
        with open_store(self.work) as store:rid=store.create(snap)
        build=Mock()
        with self.assertRaises(runtime.DeviceMismatch):
            runtime.execute(self.work,run_id=rid,mode="adb",alias="a",binding=binding,profiles={"xhs":"other"},build_actions=build)
        with self.assertRaises(runtime.DeviceMismatch):
            runtime.execute(self.work,snapshot={**snap,"source_run_id":rid},mode="adb",alias="a",binding=binding,
                            profiles={"xhs":"other"},build_actions=build)
        build.assert_not_called()
        runtime.check_profiles(snap,{"xhs":"a-account","douyin":"new"})
    def test_two_heartbeat_profiles_are_independent_and_legacy_does_not_touch_other_device(self):
        a=self.cfg("a","paired._adb-tls-connect._tcp")
        b=self.cfg("b","192.0.2.1:5555",'usb_serial="physical-b"')
        obj=resident.Resident(self.work);phoneA=Mock();phoneB=Mock()
        with patch.object(resident,"Foreground",side_effect=lambda key:Foreground(key,self.work)),patch.object(obj,"_launch"),patch.object(resident.screen,"connected_phone",side_effect=[phoneA,phoneB]) as conn:
            obj.toggle(a,"a",True);obj.toggle(b,"b",True)
            tokA=obj.row("a")["token"];tokB=obj.row("b")["token"]
            self.assertEqual(resident.tick(obj,a,"a",tokA),"running")
            self.assertEqual(resident.tick(obj,b,"b",tokB),"running")
            self.assertEqual(conn.call_args_list[1].args[1:],("192.0.2.1:5555",None))
            obj.toggle(b,"b",False)
            self.assertTrue(obj.current("a",tokA));self.assertFalse(obj.current("b",tokB))
            phoneA.shell.assert_called_once_with("true");phoneB.shell.assert_called_once_with("true")
    def test_legacy_reconnect_validates_configured_phone_only(self):
        b=self.cfg("b","192.0.2.1:5555",'usb_serial="physical-b"')
        obj=resident.Resident(self.work);phone=Mock();candidate=Mock()
        with patch.object(resident,"Foreground",side_effect=lambda key:Foreground(key,self.work)),patch.object(obj,"_launch"),patch.object(resident.screen,"connected_phone",side_effect=[DeviceOffline(),phone]),patch("phoneflow.device.android.Android.adb",return_value=candidate) as adb:
            obj.toggle(b,"b",True);token=obj.row("b")["token"]
            self.assertEqual(resident.tick(obj,b,"b",token),"running")
            self.assertEqual(adb.call_args.args[1],"192.0.2.1:5555")
            self.assertEqual(adb.call_args.kwargs["usb_serial"],"physical-b")
            candidate.reconnect_once.assert_called_once_with(4)
            phone.shell.assert_called_once_with("true")

    def test_same_contact_different_personas_and_late_A_result_cannot_touch_B(self):
        from phoneflow.assistant import model,records
        from phoneflow.console import one_shot,wechat_inbox as console
        from phoneflow.adapters import wechat_inbox as inbox
        a=self.cfg("a","usb-a",'reply_profile="A客服"')
        b=self.cfg("b","usb-b",'reply_profile="B客服"')
        app=Console(self.work,[a,b])
        records.preferences(self.work,"remember",{"name":"A客服","persona":"只处理甲业务"})
        records.preferences(self.work,"remember",{"name":"B客服","persona":"只处理乙业务","use_by_default":True})
        bodyA={"device":"a","name":"同名客户","confirmed":True};bodyB={**bodyA,"device":"b"}
        for device in ("a","b"):console.save(app,{"device":device,"names":["同名客户"]})
        idA,accountA,name=console.selected(app,bodyA);idB,accountB,_=console.selected(app,bodyB)
        self.assertNotEqual(idA,idB)
        revA=inbox.store_context(self.work,idA,accountA,name,{"messages":[{"speaker":"customer","text":"甲产品数量10"}]})
        revB=inbox.store_context(self.work,idB,accountB,name,{"messages":[{"speaker":"customer","text":"乙产品数量99"}]})
        bodyA.update(revision=revA,expected_draft=inbox.get_context(self.work,idA,accountA,name)["draft"])
        cfg=model.save_settings(self.work,{"endpoint":"local://harness","provider":"harness","model":"fake","allow_private":True})
        from phoneflow.assistant import reply_context
        self.assertEqual(reply_context.for_alias(app,"b")["profile_name"],"B客服")
        provider=Mock()
        def complete(req,deadline):
            self.assertEqual(req["settings"]["persona"],"只处理甲业务")
            self.assertIn("甲产品",str(req));self.assertNotIn("乙产品",str(req))
            inbox.save_draft(self.work,idB,accountB,name,revB,"乙业务独立草稿",[])
            b.write_text(b.read_text(encoding="utf8").replace('reply_profile="B客服"','reply_profile="A客服"'),encoding="utf8")
            return {"items":[{"number":1,"text":"甲业务草稿","reply_kind":"general"}]}
        provider.complete.side_effect=complete
        with patch.object(model,"create_provider",return_value=provider):
            r=one_shot.generate(app,bodyA,private=True)
        self.assertEqual(r["text"],"甲业务草稿")
        self.assertEqual(inbox.get_context(self.work,idB,accountB,name)["draft"],"乙业务独立草稿")
        self.assertEqual(inbox.get_context(self.work,idA,accountA,name)["draft"],bodyA["expected_draft"])
        from phoneflow.console.catalog import RequestError
        self.assertEqual(console.selected(app,bodyB),(idB,accountB,name))
        self.assertEqual(reply_context.for_alias(app,"b")["profile_name"],"B客服")
        self.assertIsNone(console.submission(app,idA,accountA,name,revA))
        self.assertIsNone(console.submission(app,idB,accountB,name,revB))
    def test_two_plans_same_name_pause_one_preserves_other(self):
        from phoneflow.assistant import model,scheduler,wechat_watch
        from phoneflow.console import wechat_inbox as console
        a=self.cfg("a","usb-a");b=self.cfg("b","usb-b")
        app=Console(self.work,[a,b]);sch=scheduler.Scheduler(self.work)
        cfg=model.save_settings(self.work,{"endpoint":"http://127.0.0.1:9000/v1/chat/completions","model":"fake","allow_private":True})
        plans=[]
        for alias,config in (("a",a),("b",b)):
            console.save(app,{"device":alias,"names":["同名客户"]})
            spec,identity=wechat_watch.make_spec(self.work,config,alias,None)
            p=sch.create_spec(spec,identity,{"interval_minutes":1});sch.enable(p["id"],True,authorized=True,configuration=cfg);plans.append(p)
        sch.enable(plans[0]["id"],False)
        self.assertFalse(sch.get(plans[0]["id"])["enabled"])
        self.assertTrue(sch.get(plans[1]["id"])["enabled"])
    def test_disabled_or_duplicate_board_does_not_override_other_phone(self):
        from phoneflow.console.boards import configured_details
        a=self.cfg("a","usb-a");b=self.cfg("b","usb-b");c=self.cfg("c","usb-c")
        def trigger(path,ident,port,enabled=True):
            with path.open("a",encoding="utf8") as f:f.write(f'\n[trigger]\nenabled={str(enabled).lower()}\nboard_id="{ident}"\nport="{port}"\nworkflow="douyin_feed"\n')
        trigger(a,"board-a","port-a");trigger(b,"board-a","port-b",False);trigger(c,"board-c","port-c")
        wires,assignments,errors=configured_details([a,b,c])
        self.assertEqual(assignments,{"board-a":"a","board-c":"c"});self.assertEqual(errors,[])
        b.write_text(b.read_text(encoding="utf8").replace("enabled=false","enabled=true"),encoding="utf8")
        wires,assignments,errors=configured_details([a,b,c])
        self.assertEqual(assignments,{"board-c":"c"});self.assertEqual(len(errors),2)

    def test_same_display_name_still_has_distinct_ui_labels(self):
        a=self.cfg("a","physical-a",label="前台")
        b=self.cfg("b","physical-b",label="前台")
        _,meta,issues=device_catalog([a,b])
        self.assertEqual(issues,[])
        self.assertEqual([item["label"] for item in meta.values()],["前台（a）","前台（b）"])

    def test_existing_opt_in_migrates_only_same_binding_and_old_worker_is_fenced(self):
        a=self.cfg("a","paired._adb-tls-connect._tcp")
        obj=resident.Resident(self.work)
        from phoneflow.live import binding
        old=binding(a,"a")[0]["_binding"]["revision"]
        with obj.db(write=True) as db:
            db.execute("INSERT INTO keepalive VALUES (?,?,?,?,?,?)",("a",old,"old","running",time.time(),time.time()))
        with patch.object(resident,"Foreground",side_effect=lambda key:Foreground(key,self.work)),patch.object(obj,"_launch") as start,patch.object(resident.screen,"connected_phone") as conn:
            status=obj.status(a,"a")
            self.assertTrue(status["enabled"])
            self.assertNotEqual(obj.row("a")["token"],"old")
            self.assertFalse(obj.current("a","old"))
            self.assertIsNone(resident.tick(obj,a,"a","old"));conn.assert_not_called()
            start.assert_called_once()
            a.write_text(a.read_text(encoding="utf8").replace("paired.","other."),encoding="utf8")
            self.assertFalse(obj.status(a,"a")["enabled"])

    def test_scheduler_worker_can_progress_two_independent_plans_concurrently(self):
        from phoneflow import assistant_worker as worker
        from threading import Event,Lock
        gate=Barrier(2,timeout=3);guard=Lock();seen=[]
        sch=Mock()
        def tick():
            gate.wait()
            with guard:seen.append("done")
        def plans():
            with guard:return [{"enabled":len(seen)<2},{"enabled":len(seen)<2}]
        sch.tick.side_effect=tick;sch.list.side_effect=plans;sch.recover_abandoned_worker.return_value=0
        lock=Mock();lock.try_acquire.return_value=True
        clock=[0]
        def monotonic():
            clock[0]+=15
            return clock[0]
        with patch.object(worker,"Scheduler",return_value=sch),patch.object(worker,"ownership",return_value=lock),patch.object(worker.time,"monotonic",side_effect=monotonic),patch.object(worker.time,"sleep",side_effect=lambda _:Event().wait(.02)):
            worker.run(self.work)
        self.assertEqual(seen,["done","done"]);self.assertEqual(sch.tick.call_count,2)
        lock.release.assert_called_once()
