import unittest
from phoneflow.device import hardware_capabilities as c


class ProductionCapabilityTests(unittest.TestCase):
    def test_three_platforms_distinguish_media_and_editor(self):
        wx=c.missing("wechat")
        self.assertIn("double_tap",wx)
        for platform in ("wechat","douyin","xhs"):
            self.assertIn("human_priority",c.missing(platform))
            self.assertIn("safe_park",c.missing(platform))
            self.assertIn("media_navigation",c.missing(platform))
            self.assertNotIn("unicode_editor",c.missing(platform))
            self.assertIn("unicode_editor",c.missing(platform,edit=True))
            self.assertIn("normal_unlock",c.missing(platform,locked=True))
    def test_neutral_probe_does_not_enable_production(self):
        view=c.status()
        view["ready"]=True
        view["capabilities"]["tap"]="verified"
        self.assertFalse(c.production_hardware_ready())
        self.assertEqual(c.status()["capabilities"]["tap"],"unverified")
    def test_invalid_request_does_not_reduce_requirements(self):
        for arg in ("other", None, 1):
            with self.assertRaises(ValueError):
                c.missing(arg)
        with self.assertRaises(ValueError):
            c.missing("wechat",edit="false")
