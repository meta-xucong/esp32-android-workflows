"""Board routing: no real serial, ADB, firmware flash or model calls."""
import json,tempfile,time,unittest
from pathlib import Path
from threading import Barrier,Event,Lock
from unittest.mock import Mock,patch
from phoneflow import board_routing as routing,board_profiles,buttons,live,runtime
from phoneflow.console.service import Console
from phoneflow.templates import RequestError,device_catalog
from phoneflow.storage import open_store

def frame(seq,stop=None):
    common={"v":1,"origin":"button","boot":"test-boot","seq":seq}
    return {**common,"event":"start","workflow":"douyin_feed"} if stop is None else {**common,"event":"stop","start_seq":stop}

class BoardFleetTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.a=self.config("A",board=True)
        self.b=self.config("B")
        self.devices,_,_=device_catalog([self.a,self.b])
        self.profile={"id":"one","title":"测试板","enabled":True,"slots":["douyin_feed","weekly_feedback"],"double_ms":350}
    def config(self,alias,board=False):
        p=self.root/f"local.{alias}.toml"
        text=f'[device]\nalias="{alias}"\ndriver="adb"\nserial="fictional-{alias}"\nlabel="手机{alias}"\n[apps.wechat]\nprofile="acct-{alias}"\n'
        if board:text+='[trigger]\nboard_id="one"\nport="virtual-port"\nenabled=true\nworkflow="douyin_feed"\n'
        p.write_text(text,encoding="utf8")
        return p
    def route(self,mode="multi",aliases=None):
        return routing.capture({"mode":mode,"targets":aliases or ["A","B"]},self.devices)
    def test_console_modes_and_persisted_private_route_not_exposed(self):
        app=Console(self.root,[self.a,self.b])
        panel=app.board_panel
        with patch("phoneflow.buttons.open_port",side_effect=AssertionError),patch("phoneflow.live.execute",side_effect=AssertionError):
            panel.change("board-create",{**self.profile,"routing":{"mode":"multi","targets":["A","B"]}})
            public=panel.overview()["profiles"][0]
            self.assertEqual(public["routing"],{"mode":"multi","targets":["A","B"]})
            self.assertNotIn("fictional",str(public));self.assertNotIn("config",str(public));self.assertNotIn("binding",str(public))
            self.assertEqual(panel.overview()["board_anchors"],{"one":"A"})
            profile=board_profiles.Profiles(self.root).get("one")
            self.assertEqual(profile["routing"]["targets"][1]["config"],str(self.b.resolve()))
            panel.change("board-save",{**self.profile,"routing":{"mode":"single","targets":["B"]}})
            self.assertEqual(panel.overview()["profiles"][0]["routing"],{"mode":"single","targets":["B"]})
            panel.change("board-save",{**self.profile,"title":"保留设备绑定"})
            self.assertEqual(panel.overview()["profiles"][0]["routing"]["targets"],["B"])
            panel.change("board-remove",{"id":"one"});self.assertEqual(panel.overview()["profiles"],[])
    def test_invalid_routes_cannot_expand_scope_or_inject_configs(self):
        app=Console(self.root,[self.a,self.b]);panel=app.board_panel
        for raw in ({"mode":"single","targets":["A","B"]},{"mode":"multi","targets":["A"]},
                    {"mode":"multi","targets":["A","A"]},{"mode":"multi","targets":["A","C"]},
                    {"mode":"single","targets":[{"alias":"A","config":"evil.toml"}]},
                    {"mode":"multi","targets":["A","B"],"config":"evil.toml"}):
            with self.assertRaises(RequestError):panel.change("board-create",{**self.profile,"routing":raw})
        self.assertIsNone(board_profiles.Profiles(self.root).get("one"))
        self.b.write_text(self.b.read_text(encoding="utf8").replace("fictional-B","new-physical"),encoding="utf8")
        with self.assertRaises(RequestError):
            panel.change("board-create",{**self.profile,"routing":{"mode":"multi","targets":["A","B"]}})
    def test_group_parallel_unique_task_ids_and_same_batch_cancel(self):
        batch=routing.Dispatch(self.root,self.route(),"a"*32);gate=Barrier(2,timeout=3);calls=[];guard=Lock();stop=Event()
        def launch(work,**kw):
            with guard:calls.append(kw)
            gate.wait()
            return {"status":"completed","run_id":kw["reserved_id"]}
        result=batch.run("douyin_feed",stop,launcher=launch)
        self.assertEqual(result["status"],"completed")
        self.assertEqual({c["device"] for c in calls},{"A","B"})
        self.assertEqual(len({c["reserved_id"] for c in calls}),2)
        self.assertEqual(len({id(c["stop"]) for c in calls}),2)
        self.assertTrue(all(c["stop"].parent.parent is stop for c in calls))
        self.assertEqual({c["expected_profiles"]["wechat"] for c in calls},{"acct-A","acct-B"})
    def test_changed_device_or_account_skipped_without_replacing_target(self):
        for field,old,new in (("physical","fictional-B","replacement"),("account","acct-B","changed")):
            self.b=self.config("B")
            route=self.route()
            self.b.write_text(self.b.read_text(encoding="utf8").replace(old,new),encoding="utf8")
            launcher=Mock(side_effect=lambda *a,**k:{"status":"completed","run_id":k["reserved_id"]})
            result=routing.Dispatch(self.root,route,"b"*32).run("douyin_feed",Event(),launcher=launcher)
            self.assertEqual(result["status"],"partial")
            self.assertEqual(launcher.call_count,1);self.assertEqual(launcher.call_args.kwargs["device"],"A")
            self.assertEqual(result["children"][1]["reason"],"binding_changed")
    def test_stop_during_group_prevents_queued_phone_start(self):
        paths=[self.config(str(i)) for i in range(5)]
        devices,_,_=device_catalog(paths)
        route=routing.capture({"mode":"multi","targets":[str(i) for i in range(5)]},devices)
        stop=Event();calls=[];gate=Barrier(4,timeout=3);guard=Lock()
        def launch(work,**kw):
            with guard:calls.append(kw["device"])
            gate.wait();stop.set()
            return {"status":"interrupted","run_id":kw["reserved_id"]}
        result=routing.Dispatch(self.root,route,"c"*32).run("douyin_feed",stop,launcher=launch)
        self.assertEqual(result["status"],"interrupted")
        self.assertEqual(set(calls),{"0","1","2","3"})
        self.assertEqual(result["children"][-1]["status"],"not_started")
    def test_legacy_listener_remains_single_and_multi_hot_switch_freezes_active_group(self):
        from threading import Event
        running=Event();released=Event();seen=[]
        profiles=board_profiles.Profiles(self.root)
        profiles.save({**self.profile,"routing":self.route()})
        with open_store(self.root) as store:
            def launch(choice,stop):
                seen.append((choice,[t["alias"] for t in control.active_routing["targets"]],stop))
                running.set()
                if len(seen)==1:stop.wait(3)
                released.set()
                return {"status":"interrupted" if stop.is_set() else "completed"}
            control=buttons.Buttons(store,"board-source","douyin_feed",launch,profile=profiles.get("one"),profile_loader=lambda:profiles.get("one"))
            control.accept(frame(1),now=1);control.tick(1.4)
            self.assertTrue(running.wait(1))
            profiles.save({**self.profile,"routing":self.route("single",["B"])})
            control.accept(frame(2,stop=0),now=2)
            self.assertFalse(control.cancel.is_set())
            control.accept(frame(3,stop=1),now=2.2)
            self.assertTrue(released.wait(1));control.worker.join(1)
            self.assertEqual(seen[0][1],["A","B"])
            control.accept(frame(4),now=3);control.tick(3.4);control.worker.join(1)
            self.assertEqual(seen[1][1],["B"]);self.assertFalse(seen[1][2].is_set())
    def test_real_listener_entry_with_fake_serial_fans_out_and_uses_original_sequence(self):
        profiles=board_profiles.Profiles(self.root);profiles.save({**self.profile,"routing":self.route()})
        def monitor(control,*args,**kwargs):
            control.accept(frame(1),now=1);control.tick(1.4);control.worker.join(2)
            self.assertFalse(control.worker.is_alive())
            return "jobs_finished"
        def launch(work,**kw):return {"status":"completed","run_id":kw["reserved_id"]}
        with patch("phoneflow.buttons.monitor",side_effect=monitor),patch("phoneflow.entry.launch",side_effect=launch) as runner:
            result=buttons.listen(self.root,self.a,"A",5,jobs=1,reconnect_s=0)
        self.assertEqual(result["events"]["started"],1)
        self.assertEqual({c.kwargs["device"] for c in runner.call_args_list},{"A","B"})
        self.assertEqual(len(result["last"]["children"]),2)
        self.assertNotIn("fictional",str(result));self.assertNotIn("config",str(result))
    def test_expected_account_checked_before_any_android_construction(self):
        cfg=live.binding(self.a,"A")[0]["_binding"]
        with patch("phoneflow.live.Android.adb") as android:
            with self.assertRaises(runtime.DeviceMismatch):
                live.execute(self.root,alias="A",config=self.a,snapshot={"flow":{"name":"probe","steps":[]}},
                             expected_binding=cfg,expected_profiles={"wechat":"wrong","xhs":"current","douyin":"current"})
            android.assert_not_called()

    def test_individual_child_stop_cannot_cancel_sibling_or_parent(self):
        route=self.route();batch=routing.Dispatch(self.root,route,"d"*32)
        parent=Event();gate=Barrier(2,timeout=3);a_stopped=Event();seen={}
        def launch(work,**kw):
            own=kw["stop"];gate.wait()
            if kw["device"]=="A":
                # Same effect as an individual task-center StopSignal setting its event.
                own.set();a_stopped.set();seen["A"]=own.is_set()
                return {"status":"interrupted","run_id":kw["reserved_id"]}
            self.assertTrue(a_stopped.wait(1));seen["B"]=own.is_set()
            return {"status":"completed","run_id":kw["reserved_id"]}
        result=batch.run("douyin_feed",parent,launcher=launch)
        self.assertEqual(seen,{"A":True,"B":False});self.assertFalse(parent.is_set())
        self.assertEqual(result["status"],"partial")
        parent.set()
        childA=routing.ChildStop(parent);childB=routing.ChildStop(parent)
        self.assertTrue(childA.is_set());self.assertTrue(childB.wait(.01))

    def test_template_is_frozen_once_for_all_children(self):
        from phoneflow import board_profiles
        stop=Event();batch=routing.Dispatch(self.root,self.route(),"e"*32)
        with patch.object(board_profiles,"launch_settings",return_value={"preset":"douyin_feed","params":{"count":3}}) as settings:
            launcher=Mock(side_effect=lambda *a,**k:{"status":"completed","run_id":k["reserved_id"]})
            batch.run("douyin_feed",stop,launcher=launcher)
            settings.assert_called_once()
            self.assertEqual([x.kwargs["params"]["count"] for x in launcher.call_args_list],[3,3])

    def test_status_group_not_overwritten_by_first_child_success(self):
        from phoneflow.board_status import Pulse,overview
        with open_store(self.root) as store:
            snap={"mode":"adb","device":"A","flow":{"name":"douyin_feed","steps":[]}}
            a=store.create(snap,"1"*32);b=store.create({**snap,"device":"B"},"2"*32)
            with store.db:
                store.db.execute("UPDATE runs SET status='completed' WHERE run_id=?",(a,))
                store.db.execute("UPDATE runs SET status='failed' WHERE run_id=?",(b,))
        p=Pulse(self.root,"one","serial","adb")
        p({"link":"connected","state":"partial","enabled":True,"workflow":"douyin_feed","slots":["douyin_feed"],"selected":"douyin_feed","active":"douyin_feed","run_id":a,"events":{},
           "routing_mode":"multi","targets":["A","B"],"children":[{"device":"A","run_id":a,"status":"completed"},{"device":"B","run_id":b,"status":"failed"}]})
        row=overview(self.root)["states"][0]
        self.assertEqual(row["state"],"partial")
        self.assertEqual([c["status"] for c in row["children"]],["completed","failed"])

    def test_all_replaced_targets_report_failure_not_success_or_false_stop(self):
        route=self.route()
        for path in (self.a,self.b):
            path.write_text(path.read_text(encoding="utf8").replace('serial="fictional-','serial="other-'),encoding="utf8")
        launcher=Mock()
        result=routing.Dispatch(self.root,route,"f"*32).run("douyin_feed",Event(),launcher=launcher)
        launcher.assert_not_called();self.assertEqual(result["status"],"failed")

    def test_console_exact_batch_marker_cancels_group_and_not_another_batch(self):
        from phoneflow.board_status import Pulse
        app=Console(self.root,[self.a,self.b]);batch_id="7"*32
        batch=routing.Dispatch(self.root,self.route(),batch_id)
        other=routing.Dispatch(self.root,self.route(),"8"*32)
        parent=Event();gate=Barrier(2,timeout=3)
        pulse=Pulse(self.root,"one","serial","adb")
        def launch(work,**kw):
            gate.wait();pulse({"link":"connected","state":"running","enabled":True,"workflow":"douyin_feed","slots":["douyin_feed"],"selected":"douyin_feed","active":"douyin_feed","run_id":batch_id,"events":{},
                               "routing_mode":"multi","targets":["A","B"],"batch_id":batch_id,"children":batch.state()})
            self.assertTrue(kw["stop"].wait(2))
            return {"status":"interrupted","run_id":kw["reserved_id"]}
        # The status file is updated by the physical listener, not by a simulated UI action.
        from threading import Thread
        result={}
        th=Thread(target=lambda:result.update(batch.run("douyin_feed",parent,launcher=launch)));th.start()
        deadline=time.monotonic()+2
        while not pulse.path.exists() and time.monotonic()<deadline:time.sleep(.01)
        with self.assertRaises(RequestError):app.board_panel.change("board-stop-batch",{"id":"one","batch_id":other.batch_id})
        self.assertEqual(app.board_panel.change("board-stop-batch",{"id":"one","batch_id":batch_id})["status"],"stop_requested")
        th.join(3);self.assertFalse(th.is_alive());self.assertEqual(result["status"],"interrupted")
        self.assertFalse(parent.is_set());self.assertFalse(other.marker.exists());self.assertFalse(batch.marker.exists())

    def test_manually_resumed_old_child_not_owned_by_finished_board_batch(self):
        from phoneflow.board_status import Pulse,overview
        app=Console(self.root,[self.a,self.b])
        with open_store(self.root) as store:
            snap={"mode":"adb","device":"A","flow":{"name":"douyin_feed","steps":[]}}
            rid=store.create(snap,"9"*32)
            with store.db:store.db.execute("UPDATE runs SET status='running' WHERE run_id=?",(rid,))
        p=Pulse(self.root,"one","serial","adb")
        p({"link":"connected","state":"completed","enabled":True,"workflow":"douyin_feed","slots":["douyin_feed"],"selected":"douyin_feed","active":"douyin_feed","run_id":rid,"events":{},
           "routing_mode":"single","targets":["A"],"batch_id":rid,"children":[{"device":"A","run_id":rid,"status":"completed"}]})
        row=overview(self.root)["states"][0]
        self.assertEqual(row["state"],"resumed")
        self.assertFalse(row["batch_active"])
        with self.assertRaises(RequestError):app.board_panel.change("board-stop-batch",{"id":"one","batch_id":rid})
        self.assertFalse(routing.batch_marker(self.root,rid).exists())
