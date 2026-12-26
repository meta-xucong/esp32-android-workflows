"""Queued multi-device startup and resume must honor their frozen local scope."""
import json
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

from phoneflow import board_routing, entry, fleet, fleet_store, live, runtime
from phoneflow.templates import device_catalog, RequestError
from phoneflow.storage import open_store


class FleetScopeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.a = self.config("a")
        self.b = self.config("b")
        self.plan = self.root / "fleet.json"
        self.jobs = [{"device": a, "preset": "douyin_feed"} for a in ("a", "b")]
        self.plan.write_text(json.dumps({"devices": {a: a+".toml" for a in ("a", "b")},
                                         "jobs": self.jobs}), encoding="utf8")

    def config(self, alias, *, account=None, mode="adb_compat", generation=1):
        p = self.root / (alias+".toml")
        p.write_text(f'[device]\nalias="{alias}"\ndriver="adb"\nserial="physical-{alias}"\n'
                     f'input_mode="{mode}"\ninput_generation={generation}\n'
                     f'[apps.douyin]\nprofile="{account or ("account-"+alias)}"\n', encoding="utf8")
        return p

    def freeze(self):
        with patch.object(fleet, "resume", side_effect=lambda _, fid, **kw: fid):
            fid = fleet.run(self.root, self.plan, configured=True)
        with open_store(self.root) as store:
            _, saved = fleet_store.load(store, fid)
        return saved

    def execute(self, plan, index=0, *, previous=None, stopped=False):
        job = plan["jobs"][index]
        event=Event()
        if stopped: event.set()
        return fleet.execute(self.root, job, plan["profiles"][job["device"]], previous,
                             (str(index+1))*32, event, self.root/"stop", plan.get("templates"))

    def test_frozen_accounts_and_mode_preserve_each_phone_independently(self):
        plan=self.freeze()
        self.assertEqual(plan["profiles"]["a"]["accounts"]["douyin"],"account-a")
        self.assertEqual(plan["profiles"]["b"]["accounts"]["douyin"],"account-b")
        real=entry.launch
        self.config("a", account="changed")
        def launch(work,**kw):
            if kw["device"]=="a": return real(work,**kw)
            return {"run_id":kw["reserved_id"],"status":"completed"}
        with patch("phoneflow.entry.launch",side_effect=launch) as call, patch("phoneflow.live.Android.adb") as android:
            self.assertEqual(self.execute(plan),{"status":"interrupted","error":"DeviceMismatch"})
            self.assertEqual(self.execute(plan,1)["status"],"completed")
            self.assertEqual(call.call_args.kwargs["expected_profiles"]["douyin"],"account-b")
            android.assert_not_called()

    def test_changed_input_mode_or_same_mode_new_generation_fails_before_android(self):
        plan=self.freeze()
        for mode, generation in (("hardware",2),("adb_compat",3)):
            self.config("a", mode=mode,generation=generation)
            with patch("phoneflow.live.Android.adb") as android:
                self.assertEqual(self.execute(plan),{"status":"interrupted","error":"DeviceMismatch"})
                android.assert_not_called()
        # A forged boolean must not equal generation integer 1.
        self.config("a")
        plan["profiles"]["a"]["input"]["generation"]=True
        with patch("phoneflow.live.Android.adb") as android:
            self.assertEqual(self.execute(plan),{"status":"interrupted","error":"DeviceMismatch"})
            android.assert_not_called()

    def test_legacy_unfrozen_plan_and_stopped_job_do_not_adopt_current_account(self):
        plan=self.freeze()
        plan["profiles"]["a"].pop("accounts")
        plan["profiles"]["a"].pop("input")
        with patch("phoneflow.entry.launch") as call:
            self.assertEqual(self.execute(plan),{"status":"interrupted","error":"DeviceMismatch"})
            self.assertEqual(self.execute(plan,previous="1"*32),{"status":"interrupted","error":"DeviceMismatch"})
            self.assertEqual(self.execute(plan,1,stopped=True),{"status":"interrupted","reason":"QueueCancelled"})
            call.assert_not_called()

    def test_atomic_entry_rechecks_scope_even_if_config_changed_after_fleet_launch(self):
        plan=self.freeze()
        real=entry.launch
        def switch(*args,**kw):
            self.config("a", generation=2)
            return real(*args,**kw)
        with patch("phoneflow.entry.launch",side_effect=switch),patch("phoneflow.live.Android.adb") as android:
            self.assertEqual(self.execute(plan),{"status":"interrupted","error":"DeviceMismatch"})
            android.assert_not_called()


    def test_console_admitted_form_cannot_adopt_config_edited_before_worker(self):
        from phoneflow.console.service import Console
        app=Console(self.root,[self.a,self.b])
        identity=app.device_metadata["a"]["identity"]
        def enqueue(rid,alias,callback):
            self.config("a", generation=2)
            return callback(identity)
        with patch.object(app,"_enqueue",side_effect=enqueue),patch("phoneflow.live.Android.adb") as android:
            with self.assertRaises(runtime.DeviceMismatch):
                app.start({"device":"a","preset":"xhs_note_review","params":{"keyword":"fixture"}})
            android.assert_not_called()
        # Another selected phone retains only its own scope and parameters.
        with patch.object(app,"_enqueue",side_effect=lambda rid,alias,callback:callback(app.device_metadata[alias]["identity"])), \
             patch("phoneflow.console.service.entry.launch",return_value={"status":"completed"}) as launch:
            self.assertEqual(app.start({"device":"b","preset":"xhs_note_review","params":{"keyword":"fixture"}})["status"],"completed")
            self.assertEqual(launch.call_args.kwargs["device"],"b")
            self.assertEqual(launch.call_args.kwargs["expected_profiles"]["douyin"],"account-b")
            self.assertEqual(launch.call_args.kwargs["expected_input"],{"mode":"adb_compat","generation":1})

    def test_real_sqlite_lease_queue_revalidates_scope_before_first_action(self):
        from phoneflow.device.android import Android
        from phoneflow.device.commands import Control, Scripted
        from phoneflow.device.queue import Foreground
        flow={"flow":{"name":"queue-test","steps":[{"id":"home","action":"android.home"}]}}
        for changed in (False,True):
            self.config("a")
            waiting=Event()
            lockdir=self.root/("changed" if changed else "same")
            blocker=Foreground("physical-a",lockdir)
            blocker.acquire(Control())
            class Watched(Foreground):
                def try_acquire(self):
                    acquired=super().try_acquire()
                    if not acquired: waiting.set()
                    return acquired
            scripted=Scripted(b"")
            results=[]
            def launch():
                try:results.append(live.execute(self.root,alias="a",config=self.a,snapshot=flow))
                except BaseException as exc:results.append(exc)
            with patch("phoneflow.live.Foreground",side_effect=lambda key:Watched(key,lockdir)), \
                 patch("phoneflow.live.Android.adb",side_effect=lambda path,serial,control,**kw:Android(scripted,control)):
                worker=Thread(target=launch)
                worker.start()
                try:
                    self.assertTrue(waiting.wait(3))
                    if changed:self.config("a",generation=2)
                finally:blocker.release()
                worker.join(3)
                self.assertFalse(worker.is_alive())
            self.assertEqual(len(results),1)
            self.assertIsInstance(results[0],dict)
            if changed:
                self.assertEqual(results[0]["status"],"failed")
                self.assertEqual(results[0]["error"],"DeviceMismatch")
                self.assertEqual(scripted.calls,[])
            else:
                self.assertEqual(results[0]["status"],"completed")
                self.assertEqual(len(scripted.calls),1)
            # Failed validation released the SQLite lease; another independent
            # entry can immediately acquire that same physical key.
            subsequent=Foreground("physical-a",lockdir)
            self.assertTrue(subsequent.try_acquire());subsequent.release()

    def test_disconnect_reacquire_does_not_continue_with_changed_scope(self):
        from phoneflow.device.android import Android
        from phoneflow.device.commands import DeviceOffline, Scripted
        from phoneflow.device.queue import Foreground
        text='[device]\nalias="a"\ndriver="adb"\nserial="paired._adb-tls-connect._tcp"\n'
        self.a.write_text(text,encoding="utf8")
        scripted=Scripted(DeviceOffline(),b"")
        reconnected=[]
        def factory(path,serial,control,**kw):
            def reconnect(seconds=0):
                reconnected.append(seconds)
                self.a.write_text(text+'input_generation=2\n',encoding="utf8")
            return Android(scripted,control,reconnect)
        flow={"flow":{"name":"recovery-test","steps":[{"id":"one","action":"android.home"}]}}
        with patch("phoneflow.live.Foreground",side_effect=lambda key:Foreground(key,self.root/"locks")), \
             patch("phoneflow.live.Android.adb",side_effect=factory):
            out=live.execute(self.root,alias="a",config=self.a,snapshot=flow)
        self.assertEqual(out["status"],"failed")
        self.assertEqual(out["error"],"DeviceMismatch")
        self.assertEqual(reconnected,[15])
        self.assertEqual(len(scripted.calls),1)

    def test_board_frozen_mode_does_not_follow_changed_phone_and_old_route_requires_resave(self):
        devices,_,_=device_catalog([self.a,self.b])
        routing=board_routing.capture({"mode":"multi","targets":["a","b"]},devices)
        self.assertEqual(routing["targets"][0]["input"],{"mode":"adb_compat","generation":1})
        self.config("a",generation=2)
        with patch("phoneflow.entry.launch",side_effect=lambda work,**kw:{"status":"completed","run_id":kw["reserved_id"]}) as launch:
            result=board_routing.Dispatch(self.root,routing,"a"*32).run("douyin_feed",Event())
            self.assertEqual(result["status"],"partial")
            self.assertEqual(result["children"][0]["reason"],"binding_changed")
            self.assertEqual(launch.call_args.kwargs["device"],"b")
        # Old records remain readable and display unchanged, but cannot silently
        # rebind to whichever execution mode is configured today.
        for target in routing["targets"]: target.pop("input")
        self.assertEqual(board_routing.public(board_routing.stored(routing)),{"mode":"multi","targets":["a","b"]})
        profile=board_routing.public_profile({"id":"old","routing":routing})
        self.assertIs(profile["requires_rebind"],True)
        self.assertNotIn("generation",str(profile))
        with patch("phoneflow.entry.launch") as launch:
            result=board_routing.Dispatch(self.root,routing,"b"*32).run("douyin_feed",Event())
            self.assertEqual(result["status"],"failed")
            launch.assert_not_called()
        fresh=board_routing.capture({"mode":"multi","targets":["a","b"]},devices)
        self.assertIs(board_routing.public_profile({"id":"new","routing":fresh})["requires_rebind"],False)
        fresh["targets"][0]["input"]["generation"]=True
        with self.assertRaises(RequestError):board_routing.stored(fresh)


if __name__ == "__main__":
    unittest.main()
