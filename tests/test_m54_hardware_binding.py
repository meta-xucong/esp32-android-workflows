import unittest
from dataclasses import replace
from phoneflow.device.hardware_binding import Binding, propose_mode, plan_control_scope


class BindingTests(unittest.TestCase):
    def test_board_device_pair_generation_all_frozen(self):
        b=Binding("phone-1","board-1","peer-1","v2",1)
        self.assertTrue(b.matches(b))
        for key,val in (("device_id","phone-2"),("board_id","board-2"),("paired_identity","peer-2"),("firmware","different"),("generation",2)):
            self.assertFalse(b.matches(replace(b,**{key:val})))
    def test_mode_change_no_automatic_resume(self):
        args=dict(current="adb_compat",desired="hardware",expected_mode="adb_compat",current_generation=2,expected_generation=2,stopped=True)
        self.assertEqual(propose_mode(**args),{"mode":"hardware","generation":3,"ready":False,"resume":False})
        with self.assertRaises(ValueError):
            propose_mode(**{**args,"stopped":False})
        with self.assertRaises(ValueError):
            propose_mode(**{**args,"expected_generation":1})
        with self.assertRaises(ValueError):
            propose_mode(**{**args,"expected_generation":True})
        with self.assertRaises(ValueError):
            propose_mode(**{**args,"expected_mode":"hardware"})
        self.assertEqual(propose_mode(**{**args,"current":"hardware","expected_mode":"hardware","desired":"adb_compat"})["resume"],False)


    def test_scope_default_compat_and_new_generation_never_resumes_old(self):
        self.assertEqual(plan_control_scope({"device":{}}),{})
        self.assertEqual(plan_control_scope({"device":{"input_mode":"adb_compat","input_generation":3}}),{"input_control":{"mode":"adb_compat","generation":3}})
        with self.assertRaises(ValueError):
            plan_control_scope({"device":{"input_mode":"hardware","input_generation":2}})

    def test_existing_three_platform_plan_rejects_mode_and_new_generation(self):
        from contextlib import ExitStack
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from phoneflow import live
        from phoneflow.assistant import mobile_agent, wechat_watch
        from phoneflow.assistant.scheduler import ScopeChanged
        from test_m52_unified_device import UnifiedTests
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            sch, plan, *_ = UnifiedTests().fixture(Path(tmp), stack)
            spec=sch.spec(plan["id"])
            settings=live.binding.return_value[0]
            self.assertEqual(mobile_agent.unchanged(Path(tmp),spec),spec["bound"])
            settings["device"].update(input_mode="hardware",input_generation=2)
            with self.assertRaises(ScopeChanged):
                mobile_agent.unchanged(Path(tmp),spec)
            with self.assertRaises(ScopeChanged):
                wechat_watch.unchanged(Path(tmp),spec["bound"]["wechat"])
            settings["device"].update(input_mode="adb_compat",input_generation=3)
            with self.assertRaises(ScopeChanged):
                mobile_agent.unchanged(Path(tmp),spec)
            with self.assertRaises(ScopeChanged):
                wechat_watch.unchanged(Path(tmp),spec["bound"]["wechat"])