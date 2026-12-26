"""C2/C3 finite neutral correlation — all data are synthetic, no device or output."""
from dataclasses import replace
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from phoneflow.device.bench_native_gesture_window import Bracket,Scenario,assess
from phoneflow.device.bench_native_replay import FIELDS as STATE_FIELDS,COUNTERS as ACTIVITY_COUNTERS
from phoneflow.device.bench_native_gestures import FIELDS as GESTURE_FIELDS,COUNTERS as GESTURE_COUNTERS
from phoneflow.device.bench_native_categories import FIELDS as CATEGORY_FIELDS,SUBTYPES

N="1"*32
ROOT=Path(__file__).resolve().parents[1]


def row(fields,values):
    return "Row: 0 "+", ".join(f"{key}={values[key]}" for key in fields)


def fixture(scenario=None, *, sequence=1, epoch=8, ns=1_000_000_000, **options):
    g=dict.fromkeys(GESTURE_COUNTERS,0);c=dict.fromkeys((*SUBTYPES,"mouse_source_changes"),0)
    a=dict.fromkeys(ACTIVITY_COUNTERS,0)
    if scenario is not None:
        g[scenario.value]=1
        if scenario in (Scenario.CLICK,Scenario.HOLD,Scenario.DRAG):
            g.update(down=1,up=1,button_press=1,button_release=1)
            if scenario is Scenario.DRAG:g["moves"]=2
        else:c["scroll"]=1
    g.update(options.get("gestures",{}));c.update(options.get("categories",{}));a.update(options.get("activity",{}))
    a["mouse_buttons"]=sum(g[k] for k in ("down","up","button_press","button_release","moves"))
    a["unclassified"]=sum(c[k] for k in SUBTYPES)
    epoch+=sum(a[k] for k in ("mouse_moves","mouse_buttons","touch_pen","unclassified"))+options.get("extra_epoch",0)
    v=dict(version=1,source_kind="native_lab_prototype",instance_nonce=N,sequence=sequence,native_elapsed_ns=ns,epoch=epoch,
           callbacks_registered=1,continuity_verified=0,awake=1,display_on=1,secure=0,unlocked=1,foreground=1,visible=1,
           **a,zero=int(not any(a.values())))
    v.update(options.get("state_extra",{}));
    g.update(version=1,source_kind="native_lab_gestures",instance_nonce=v["instance_nonce"],epoch=epoch,native_elapsed_ns=ns+10_000_000,
             active=0,exhausted=0,strict_receipt_eligible=0,execution_authorized=0)
    g.update(options.get("gesture_extra",{}))
    c.update(version=1,source_kind="native_lab_categories",instance_nonce=v["instance_nonce"],epoch=epoch,native_elapsed_ns=ns+20_000_000,
             unclassified=a["unclassified"],consistent=1)
    c.update(options.get("category_extra",{}))
    b=dict(v,sequence=sequence+1,native_elapsed_ns=ns+30_000_000);b.update(options.get("end_extra",{}))
    return Bracket(row(STATE_FIELDS,v),row(GESTURE_FIELDS,g),row(CATEGORY_FIELDS,c),row(STATE_FIELDS,b))


class GestureWindowTests(unittest.TestCase):
    def after(self,scenario,**kw):return fixture(scenario,sequence=3,ns=3_000_000_000,**kw)
    def assert_not_authority(self,result):
        for k in ("strict_receipt_eligible","execution_authorized","physical_provenance","certified","continuity_verified","authenticated_native_source"):
            self.assertIs(result[k],False)
        self.assertNotIn("instance_nonce",result)
    def test_each_fixed_candidate_and_dual_callbacks_not_two_actions(self):
        for scenario in Scenario:
            with self.subTest(scenario=scenario):
                result=assess(scenario,fixture(),self.after(scenario));self.assertTrue(result["candidate_observation"])
                self.assertEqual(result["observed_candidates"],1);self.assert_not_authority(result)
        result=assess(Scenario.CLICK,fixture(),self.after(Scenario.CLICK,gestures={"button_press":0,"button_release":0}))
        self.assertTrue(result["candidate_observation"]);self.assertEqual(result["callback_pattern"],"touch_stream_only")
        result=assess(Scenario.CLICK,fixture(),self.after(Scenario.CLICK,categories={"hover_enter":1,"hover_exit":1}))
        self.assertTrue(result["candidate_observation"]);self.assertEqual(result["bounded_hover_callbacks"],2);self.assert_not_authority(result)

    def test_stale_mixed_or_changed_brackets_never_admit(self):
        variants=(self.after(Scenario.CLICK,state_extra={"instance_nonce":"2"*32}),
                  self.after(Scenario.CLICK,end_extra={"epoch":99}),self.after(Scenario.CLICK,end_extra={"sequence":99}),
                  self.after(Scenario.CLICK,gesture_extra={"native_elapsed_ns":2_900_000_000}),
                  self.after(Scenario.CLICK,category_extra={"native_elapsed_ns":9_900_000_000}),
                  self.after(Scenario.CLICK,state_extra={"foreground":0}),self.after(Scenario.CLICK,end_extra={"visible":0}),
                  self.after(Scenario.CLICK,state_extra={"secure":1}),self.after(Scenario.CLICK,state_extra={"callbacks_registered":0}),
                  self.after(Scenario.CLICK,extra_epoch=1),self.after(Scenario.CLICK,category_extra={"consistent":0}),
                  fixture(Scenario.CLICK,sequence=8,ns=3_000_000_000),fixture(Scenario.CLICK,sequence=3,ns=20_000_000_000))
        for variant in variants:
            with self.subTest(variant=variants.index(variant)):
                result=assess(Scenario.CLICK,fixture(),variant);self.assertFalse(result["candidate_observation"]);self.assert_not_authority(result)
        self.assertFalse(assess(Scenario.CLICK,fixture(Scenario.CLICK),self.after(Scenario.CLICK))["candidate_observation"])
        self.assertFalse(assess(Scenario.CLICK,fixture(gesture_extra={"active":1}),self.after(Scenario.CLICK))["candidate_observation"])

    def test_orphan_generic_edges_movement_and_zero_never_become_click(self):
        variants=(self.after(Scenario.CLICK,gestures={"button_release":0}),self.after(Scenario.CLICK,gestures={"button_press":2,"button_release":2}),
                  self.after(Scenario.CLICK,gestures={"moves":1}),self.after(Scenario.CLICK,gestures={"click_candidate":0}),
                  self.after(Scenario.CLICK,gestures={"invalid":1}),self.after(Scenario.CLICK,gesture_extra={"active":1}),
                  self.after(Scenario.CLICK,categories={"mouse_source_changes":1}),self.after(Scenario.CLICK,categories={"key":1}),
                  self.after(Scenario.CLICK,categories={"other_source":1}),self.after(Scenario.CLICK,categories={"other_mouse":1}),
                  self.after(Scenario.CLICK,activity={"touch_pen":1}),self.after(Scenario.CLICK,activity={"mouse_moves":1,"positive_x":1}),
                  self.after(Scenario.CLICK,categories={"hover_enter":2}),self.after(Scenario.CLICK,gestures={"scroll_up":1},categories={"scroll":1}),
                  self.after(Scenario.CLICK,gesture_extra={"execution_authorized":1}),self.after(Scenario.CLICK,state_extra={"mouse_buttons":5}),
                  self.after(Scenario.CLICK,end_extra={"mouse_buttons":5}))
        for variant in variants:
            with self.subTest(variant=variants.index(variant)):
                result=assess(Scenario.CLICK,fixture(),variant);self.assertFalse(result["candidate_observation"]);self.assert_not_authority(result)
        self.assertFalse(assess(Scenario.DRAG,fixture(),self.after(Scenario.DRAG,gestures={"moves":0}))["candidate_observation"])
        self.assertFalse(assess(Scenario.DRAG,fixture(),self.after(Scenario.DRAG,gestures={"moves":65}))["candidate_observation"])
        self.assertFalse(assess(Scenario.SCROLL_UP,fixture(),self.after(Scenario.SCROLL_DOWN))["candidate_observation"])
        with self.assertRaises(ValueError):assess("click",fixture(),self.after(Scenario.CLICK))

    def test_compiled_existing_java_reducers_feed_exact_python_contract(self):
        home=os.environ.get("JAVA_HOME")
        local=Path(home)/"bin" if home else ROOT/".local/input/jdk/bin"
        javac=shutil.which("javac",path=str(local)) or shutil.which("javac")
        java=shutil.which("java",path=str(local)) or shutil.which("java")
        if not javac or not java:self.skipTest("optional JDK unavailable")
        src=ROOT/"android/bench-neutral/src/org/phoneflow/benchneutral"
        generator=ROOT/"android/bench-neutral/test/org/phoneflow/benchneutral/NeutralGestureReplayFixture.java"
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run([javac,"--release","8","-encoding","UTF-8","-d",directory,*[str(src/(x+".java")) for x in ("NeutralEpoch","NeutralCategories","NeutralGestures")],str(generator)],check=True,capture_output=True,timeout=30)
            mapping={s.name.lower():s for s in Scenario}
            for name in (*mapping,"generic_only","mixed","foreign","lifecycle"):
                raw=subprocess.run([java,"-cp",directory,"org.phoneflow.benchneutral.NeutralGestureReplayFixture",name],check=True,capture_output=True,timeout=15,text=True).stdout.splitlines()
                self.assertEqual(len(raw),8)
                result=assess(mapping.get(name,Scenario.CLICK),Bracket(*raw[:4]),Bracket(*raw[4:]))
                self.assertEqual(result["candidate_observation"],name in mapping,name);self.assert_not_authority(result)
