import json
import os
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from phoneflow.device.bench_native_ascii_window import Bracket, assess, parse_ascii_fixture
from phoneflow.device.bench_visibility import VisibilityError

ROOT=Path(__file__).resolve().parents[1]
N="1"*32

def fixture(after=False):
    epoch=6 if after else 0
    ns=3_000_000_000 if after else 1_000_000_000
    seq=3 if after else 1
    keys=6 if after else 0
    def state(s,t):
        return f"Row: 0 version=1, source_kind=native_lab_prototype, instance_nonce={N}, sequence={s}, native_elapsed_ns={t}, epoch={epoch}, callbacks_registered=1, continuity_verified=0, awake=1, display_on=1, secure=0, unlocked=1, foreground=1, visible=1, mouse_moves=0, mouse_buttons=0, touch_pen=0, unclassified={keys}, positive_x=0, zero={int(not after)}"
    v=dict(version=1,source_kind="synthetic_ascii_sequence",instance_nonce=N,epoch=epoch,native_elapsed_ns=ns+10_000_000,
           down=keys//2,up=keys//2,matched=keys//2,invalid=0,source_changes=0,active=0,editor_observed=int(after),
           editor_matches=int(after),composing=0,editor_focused=int(after),strict_receipt_eligible=0,execution_authorized=0)
    c=f"Row: 0 version=1, source_kind=native_lab_categories, instance_nonce={N}, native_elapsed_ns={ns+20_000_000}, epoch={epoch}, unclassified={keys}, hover_enter=0, hover_exit=0, scroll=0, key={keys}, other_mouse=0, other_source=0, mouse_source_changes=0, consistent=1"
    return Bracket(state(seq,ns),json.dumps(v),c,state(seq+1,ns+30_000_000))

class AsciiWindowTests(unittest.TestCase):
    def no_authority(self,r):
        for key in ("certified","physical_provenance","execution_authorized","strict_receipt_eligible","production_ready","continuity_verified","authenticated_native_source"):
            self.assertFalse(r[key])
        self.assertEqual(r["native_receipt"],"not_verified")
        self.assertNotIn("instance_nonce",r)

    def test_exact_fixed_synthetic_sequence(self):
        r=assess(fixture(),fixture(True));self.assertTrue(r["simulation_candidate"]);self.no_authority(r)

    def test_missing_duplicate_or_wrong_source_fields_do_not_promote(self):
        b=fixture(True)
        for changes in ({"source_kind":"native_ascii_sequence"},{"invalid":1},{"source_changes":1},{"active":1},{"matched":2},
                        {"editor_matches":0},{"editor_focused":0},{"editor_observed":0},{"composing":1},{"down":4},{"strict_receipt_eligible":1},
                        {"execution_authorized":1},{"instance_nonce":"2"*32},{"epoch":99},{"native_elapsed_ns":2_000_000_000},{"text":"abc"},
                        {"down":True}):
            row=json.loads(b.ascii_fixture);row.update(changes)
            r=assess(fixture(),replace(b,ascii_fixture=json.dumps(row)));self.assertFalse(r["simulation_candidate"]);self.no_authority(r)
        with self.assertRaises(VisibilityError):parse_ascii_fixture(b.ascii_fixture.replace('"version": 1','"version": 1, "version": 1'))
        self.assertFalse(assess(fixture(True),b)["simulation_candidate"])
        self.assertFalse(assess(fixture(),replace(b,end_state=b.end_state.replace("foreground=1","foreground=0")))["simulation_candidate"])
        self.assertFalse(assess(fixture(),replace(b,categories=b.categories.replace("key=6","key=5").replace("scroll=0","scroll=1")))["simulation_candidate"])

    def test_compiled_java_fixture_and_existing_reducers_interoperate(self):
        home=os.environ.get("JAVA_HOME")
        local=Path(home)/"bin" if home else ROOT/".local/input/jdk/bin"
        javac=shutil.which("javac",path=str(local)) or shutil.which("javac")
        java=shutil.which("java",path=str(local)) or shutil.which("java")
        if not javac or not java:self.skipTest("optional JDK unavailable")
        src=ROOT/"android/bench-neutral/src/org/phoneflow/benchneutral"
        tests=ROOT/"android/bench-neutral/test/org/phoneflow/benchneutral"
        with tempfile.TemporaryDirectory() as out:
            subprocess.run([javac,"--release","8","-encoding","UTF-8","-d",out,str(src/"NeutralEpoch.java"),str(src/"NeutralCategories.java"),
                            str(tests/"NeutralAsciiSequence.java"),str(tests/"NeutralAsciiReplayFixture.java")],check=True,capture_output=True,timeout=30)
            for mode in ("valid","wrong_key","repeat","modifier","wrong_source","virtual","foreign","missing_up","focus","lifecycle","duplicate","mismatch","composing"):
                with self.subTest(mode=mode):
                    raw=subprocess.check_output([java,"-cp",out,"org.phoneflow.benchneutral.NeutralAsciiReplayFixture",mode],text=True,timeout=10).splitlines()
                    self.assertEqual(len(raw),8)
                    r=assess(Bracket(*raw[:4]),Bracket(*raw[4:]))
                    self.assertEqual(r["simulation_candidate"],mode=="valid");self.no_authority(r)
