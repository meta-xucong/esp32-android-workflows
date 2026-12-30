"""Cross-version tests with temporary stores, fake HID and no phone or API."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from phoneflow import live, runtime, social_private_once as private
from phoneflow.assistant import codex_session, goal_plan, mobile_agent
from phoneflow.device import adb_observation, goal_parking, input_port
from phoneflow.device.android import Android
from phoneflow.adapters import hid_navigation
from phoneflow.device.commands import Control, DeviceOffline, PhoneOwnerActive
from phoneflow.device.foreground_focus import DISPLAY_FOCUS_QUERY
from phoneflow.device.hid_control import Controller, HidUnavailable
import test_m52_unified_device as unified
from test_m52_orchestrator import Provider, decision
from test_m53_hid import LINK


def cast_phone():
    phone=Mock(cast_only=True,owner_state=None,_hid_modal_hint=False)
    phone.shell.side_effect=AssertionError("cast handoff cannot invoke ADB")
    phone.state.return_value=dict(primary=True,awake=True,locked=False)
    phone.home.return_value=("org.launcher",".Home")
    phone.foreground.side_effect=[("com.xingin.xhs",".Inbox"),("org.launcher",".Home")]
    phone.hid=Mock(spec=Controller)
    phone.hid.package="com.xingin.xhs"
    return phone


def public_page(platform="xhs"):
    p=cast_phone()
    p.owner_package=None
    p._social_private=False
    p.keyboard_visible.return_value=False
    p.control.metrics={"hid_home_gestures":0}
    p.hid.phone=p
    p.hid.package=hid_navigation.APPS[platform]
    p.foreground.side_effect=None
    p.foreground.return_value=(p.hid.package,"pkg.DetailActivity")
    p.hid.link={"pointer":{"scale":1}}
    p.hid.display.return_value=Mock(width=1080,height=2340)
    return p


class Product(TestCase):
    def test_scheduled_public_handoff_uses_one_calibrated_stroke(self):
        p=public_page()
        self.assertTrue(hid_navigation.park_public(p,"xhs"))
        p.hid.display().gesture.assert_called_once_with("drag",540,2339,end=(540,int(2340*.53)),ms=305)
        p.hid.run.assert_called_once_with((p.hid.display().gesture.return_value,),_origin=p.foreground.return_value)
        p.key.assert_not_called()
        p.shell.assert_not_called()

    def test_local_codex_goal_selects_both_platforms_without_any_send(self):
        with TemporaryDirectory() as d, ExitStack() as st:
            root=Path(d)
            scheduler,old,*_,cfg=unified.UnifiedTests().fixture(root,st)
            scheduler.cancel(old["id"])
            settings=live.binding(root/"fake.toml","lab")[0]
            settings["ble_navigation"]=dict(LINK)
            from phoneflow.console import plans
            console=SimpleNamespace(work=root,devices={"lab":(root/"fake.toml",{})},
                device_metadata={"lab":{"esp32_configured":True,"identity":"private-binding"}},
                access=SimpleNamespace(binding=lambda alias,**kw:{"config":root/"fake.toml"}))
            self.assertEqual(plans.view(console)["devices"],[{"alias":"lab","label":"lab","esp32_configured":True}])
            response=plans.change(console,{"op":"create-mobile-goal","device":"lab",
                "platforms":["douyin","xhs"],"goal":"仅拟稿","codex":True})
            plan=next(p for p in response["plans"] if p.get("goal"))
            self.assertFalse(plan["enabled"])
            self.assertTrue(plan["local_codex"])
            self.assertIsNone(plan["auto"])
            scheduler.enable(plan["id"],True,authorized=True,configuration=cfg)
            app=SimpleNamespace(work=root,access=SimpleNamespace(status=lambda _: "ready"))
            st.enter_context(patch.object(mobile_agent,"application",return_value=app))
            order=[]
            def inspect(app,platform,alias,**kw):
                self.assertFalse(kw["send"])
                self.assertEqual(alias,"lab")
                self.assertEqual(kw["occurrence"].provider.platform,platform)
                order.append(platform)
                return {"results":[{"status":"drafted"}],"status":"partial","coverage":"all_registered","parked":True}
            st.enter_context(patch.object(private,"run",side_effect=inspect))
            def choose(req):
                self.assertTrue(req["context"]["no_send"])
                self.assertEqual(req["platform"],"douyin")
                if order:self.assertEqual(req["last_result"][0]["platform"],"xhs")
                return decision(req,("inspect.douyin" if order else "inspect.xhs",{}))
            def local(work,config,platform,active):
                model=Provider(choose)
                model.platform=platform
                return model
            st.enter_context(patch.object(codex_session,"local",side_effect=local))
            scheduler.tick(lambda _:Mock(complete=Mock(side_effect=AssertionError("no provider fallback"))))
            current=scheduler.get(plan["id"])
            self.assertEqual(order,["xhs","douyin"],current["last"])
            self.assertEqual([r["drafted"] for r in current["goal_steps"]],[1,1])
            self.assertTrue(current["local_codex"])
            self.assertEqual(current["sent_attempts"],0)

    def test_pure_cast_goal_uses_only_the_esp32_home_action(self):
        p=cast_phone()
        self.assertTrue(goal_parking.send_home_once(p,goal_parking.home_target(p),"com.xingin.xhs",
                                                   confirm_empty=lambda:True))
        p.key.assert_called_once_with("HOME")
        p.shell.assert_not_called()

    def test_vivo_uses_edge_only_when_consumer_rejected_before_dispatch(self):
        p=cast_phone()
        p.key.side_effect=HidUnavailable("consumer_unavailable")
        p.hid.link={"pointer":{"scale":1}}
        p.hid.display.return_value=SimpleNamespace(width=1080,height=2340)
        self.assertTrue(goal_parking.send_home_once(p,goal_parking.home_target(p),"com.xingin.xhs",
                                                   confirm_empty=lambda:True))
        p.key.assert_called_once_with("HOME")
        p.hid.pointer.assert_called_once_with("drag",540,2339,end=(540,int(2340*.53)),ms=305)


class Compatibility(TestCase):
    def test_public_handoff_other_dimensions_and_non_cast_use_their_own_route(self):
        p=public_page("douyin")
        p.hid.display.return_value=Mock(width=1220,height=2712)
        self.assertTrue(hid_navigation.park_public(p,"douyin"))
        p.hid.display().gesture.assert_called_once_with("drag",610,2711,end=(610,int(2712*.53)),ms=305)
        p=public_page()
        p.cast_only=False
        self.assertTrue(hid_navigation.park_public(p,"xhs"))
        p.key.assert_called_once_with("HOME")
        p.hid.run.assert_not_called()

    def test_old_hid_snapshot_requires_exact_controller_and_account(self):
        binding={"stable":True,"device_id":"device"}
        settings={"device":{},"ble_navigation":dict(LINK)}
        initial=input_port.input_scope(settings)
        saved=dict(mode="adb",binding=binding,hid_profile=initial["hid_profile"],source_profiles={"xhs":"a"})
        def run(scope):
            runtime.check_historical_scope(saved,binding,{"xhs":"a"},scope,["xhs"])
        run(initial)
        self.assertEqual(initial["mode"],"esp32")
        for scope in (dict(initial,generation=2),dict(initial,hid_profile="0"*64),
                      {"mode":"adb_compat","generation":1},dict(initial,generation=True)):
            with self.subTest(scope=scope["mode"]),self.assertRaises(runtime.DeviceMismatch):run(scope)
        saved["source_profiles"]["xhs"]="b"
        with self.assertRaises(runtime.DeviceMismatch):run(initial)

    def test_no_route_on_secondary_or_obscured_display(self):
        p=cast_phone()
        p.state.return_value.update(primary=False)
        self.assertIsNone(goal_parking.home_target(p))
        p.state.return_value.update(primary=True)
        p._hid_modal_hint=True
        self.assertFalse(goal_parking.send_home_once(p,goal_parking.home_target(p),"com.xingin.xhs",
                                                    confirm_empty=lambda:True))
        p.key.assert_not_called()

    def test_ambiguous_hid_ack_never_retries(self):
        p=cast_phone()
        p.key.side_effect=DeviceOffline()
        self.assertFalse(goal_parking.send_home_once(p,goal_parking.home_target(p),"com.xingin.xhs",
                                                    confirm_empty=lambda:True))
        p.key.assert_called_once()
        p.hid.pointer.assert_not_called()

    def test_reclaimed_device_wins_over_goal(self):
        p=cast_phone()
        p.guard_call.side_effect=PhoneOwnerActive()
        with self.assertRaises(PhoneOwnerActive):
            goal_parking.send_home_once(p,goal_parking.home_target(p),"com.xingin.xhs",confirm_empty=lambda:True)
        p.key.assert_not_called()


class Counterexamples(TestCase):
    def test_public_handoff_never_leaves_an_editor_or_another_app(self):
        for condition in ("modal","other","editor","keyboard","private","unknown","unbound"):
            p=public_page()
            if condition=="modal":p._hid_modal_hint=True
            if condition=="other":p.foreground.return_value=("other","pkg.DetailActivity")
            if condition=="editor":p.foreground.return_value=(p.hid.package,"pkg.EditOrActivity")
            if condition=="keyboard":p.keyboard_visible.return_value=True
            if condition=="private":p._social_private=True
            if condition=="unknown":p.foreground.return_value=None
            if condition=="unbound":p.hid.link={}
            self.assertFalse(hid_navigation.park_public(p,"xhs"),condition)
            p.key.assert_not_called()
            p.hid.run.assert_not_called()
        p=public_page()
        p.hid.run.side_effect=HidUnavailable("hid_unknown")
        with self.assertRaises(HidUnavailable):hid_navigation.park_public(p,"xhs")
        p.hid.run.assert_called_once()
        p.key.assert_not_called()

    def test_cast_goal_cannot_broaden_platform_or_gain_send(self):
        base={"goal":"draft","goal_decider":"codex_session","platforms":["xhs"],"bound":{"hid_profile":"a"*64}}
        self.assertEqual(goal_plan.validate(base),"draft")
        for changes in ({"platforms":["wechat"]},{"auto":{}},{"service_plan":True},
                        {"bound":{}},{"goal_decider":"external"},{"max_runs":2}):
            with self.subTest(keys=list(changes)),self.assertRaises(ValueError):
                goal_plan.validate(dict(base,**changes))

    def test_adb_read_only_including_new_display_and_launcher_queries(self):
        transport=Mock(adb_observation_only=True)
        transport.run.return_value.output=b""
        phone=Android(transport,Control(),guard_calls=False)
        phone.shell("sh","-c",DISPLAY_FOCUS_QUERY)
        phone.shell("am","get-current-user")
        phone.shell("cmd","package","resolve-activity","--brief","--user","0","-a",
                    "android.intent.action.MAIN","-c","android.intent.category.HOME")
        self.assertEqual(transport.run.call_count,3)
        for action in (lambda:phone.tap(1,2),lambda:phone.key("HOME"),lambda:phone.swipe(1,2,3,4),
                       lambda:phone.text("test"),lambda:phone.shell("sh","-c",DISPLAY_FOCUS_QUERY+"; input tap 1 2"),
                       lambda:phone.shell("am","start","-a","android.settings.SETTINGS"),
                       lambda:phone._send(("shell","-T","command"),stdin=b"test")):
            with self.assertRaises(adb_observation.ObservationOnly):action()
        self.assertEqual(transport.run.call_count,3)

    def test_edited_board_cannot_take_over_an_admitted_run(self):
        settings={"device":{"driver":"cast"},"ble_navigation":dict(LINK)}
        initial=input_port.input_scope(settings)
        settings["ble_navigation"]["board_sha256"]="1"*64
        self.assertNotEqual(input_port.input_scope(settings),initial)
        with TemporaryDirectory() as tmp,patch.object(live,"binding",return_value=(settings,"fixture",None)), \
             patch("phoneflow.device.cast.configured") as opened,self.assertRaises(runtime.DeviceMismatch):
            try:live.execute(Path(tmp),alias="fixture",config="unused",snapshot={},expected_input=initial)
            finally:opened.assert_not_called()

    def test_waiting_attachment_only_allows_independent_text(self):
        import time
        from phoneflow.assistant import agent_reply
        with TemporaryDirectory() as tmp:
            for platform in ("xhs","douyin"):
                provider=Provider(lambda r:decision(r,("conversation.draft",{
                    "text":"hello","grounded":False,"auto_eligible":False,"independent_text":True})))
                agent_reply.draft(Path(tmp),task_id="fixture",epoch=1,platform=platform,
                    context=[],profile={},inspect=None,provider=provider,active=lambda:True,
                    deadline=time.monotonic()+20,independent_latest=True,automatic_policy="only new text")
                self.assertEqual([t["id"] for t in provider.requests[0]["available_tools"]],["conversation.draft"])

    def test_lab_observer_rejects_arbitrary_commands_and_files(self):
        from phoneflow.device.bench_native_vivo import NativeVivoReader
        from phoneflow.device.bench_visibility import VisibilityError
        runner=Mock()
        reader=NativeVivoReader("adb",1,"a"*16,"b"*32,runner=runner)
        for args in (("shell","input tap 1 1"),("install","test.apk"),("exec-out","cat","/data/file"),
                     ("shell","getprop","ro.serialno",";","input")):
            with self.subTest(args=args),self.assertRaises(VisibilityError):reader._call(*args,binary=True)
        runner.assert_not_called()

    def test_unverified_device_identity_cannot_recover_pre_generation_history(self):
        binding={"stable":True,"device_id":"device"}
        scope=input_port.input_scope({"device":{},"ble_navigation":LINK})
        for extra in ({},{"hid_profile":"0"*64},{"hid_profile":scope["hid_profile"],"source_input":None}):
            snapshot=dict(mode="adb",binding=binding,source_profiles={"xhs":"self"},**extra)
            with self.assertRaises(runtime.DeviceMismatch):
                runtime.check_historical_scope(snapshot,binding,{"xhs":"self"},scope,["xhs"])
