import sqlite3
from contextlib import closing
from test_m194 import TaskCase
from phoneflow.assistant.api import execute
from phoneflow.assistant import records


class Preferences(TaskCase):
    def call(self, op, **obj):
        return execute(self.work,op,obj)

    def test_reply_style_is_shared_not_a_profile_edit(self):
        self.call("remember", name="甲", style="沉稳", use_by_default=True)
        self.call("remember", name="乙", style="俏皮")
        expected = records.SHARED_REPLY_STYLE
        for phrase in ("能短就短", "半角空格", "双引号", "能吐槽就吐槽", "不灌鸡汤"):
            self.assertIn(phrase, expected)
        for options, style in (({}, "沉稳"), ({"profile":"乙"}, "俏皮"),
                               ({"profile":None}, None), ({"this_time":{"style":"正式"}}, "正式")):
            self.make(policy="draft", **options)
            settings = self.read("session")["settings"]
            self.assertEqual(settings.get("style"), style)
            self.assertEqual(settings["shared_reply_style"], expected)
        self.make(policy="discover")
        self.assertNotIn("shared_reply_style", self.read()["settings"])
        self.assertTrue(all("shared_reply_style" not in p for p in self.call("profiles")["profiles"]))

    def test_default_and_one_off_changes_are_separate(self):
        saved=self.call("remember", persona="户外爱好者", style="口语", avoid="不留联系方式", rules="先听需求")
        self.assertTrue(saved["default"])
        self.make(this_time={"style":"正式一些","avoid":"这次也不提品牌"})
        frozen=self.read()["settings"]
        self.assertEqual(frozen["style"], "正式一些")
        self.assertEqual(frozen["avoid"], "不留联系方式\n这次也不提品牌")
        self.call("remember", style="只写一句")
        self.assertEqual(frozen,self.read()["settings"])
        self.make()
        self.assertEqual(self.read()["settings"]["style"],"只写一句")
        self.assertEqual(self.read()["settings"]["avoid"],"不留联系方式")
        self.make(profile=None)
        self.assertEqual(self.read()["settings"], {})

    def test_switch_default_clear_field_delete_and_no_silent_replacement(self):
        self.call("remember",name="甲",style="简短",use_by_default=True)
        self.call("remember",name="乙",style="详细",avoid="不提日期")
        self.call("remember",name="乙",use_by_default=True)
        self.call("remember",avoid=None)
        saved=self.call("profiles")["profiles"]
        self.assertEqual([p["default"] for p in saved],[True, False])
        self.assertNotIn("avoid",saved[0])
        self.call("delete-profile", name="乙",revision=saved[0]["revision"])
        self.make()
        self.assertNotIn("name",self.read()["settings"])

    def test_no_implicit_memory_or_actions(self):
        for invalid in ({"memory":"存起来"},{"permit":"是"},{"action":"回复"}):
            with self.assertRaises(ValueError):
                self.make(this_time=invalid)
        self.assertFalse(self.call("profiles")["profiles"])
        with self.assertRaises(ValueError):
            self.call("remember",style="简短",use_by_default="自动")

    def test_upgrade_keeps_existing_profiles_and_reviews(self):
        self.call("save-profile",name="旧偏好",revision=0,style="自然")
        self.make(profile="旧偏好")
        before=self.read()
        with closing(sqlite3.connect(self.work/".local/assistant.sqlite3")) as db, db:
            db.executescript("DROP TABLE default_profile; DROP TABLE draft_edits; PRAGMA user_version=0;")
        self.assertEqual(before,self.read())
        self.assertFalse(self.call("profiles")["profiles"][0]["default"])
        with self.assertRaises(records.StaleRevision):
            self.call("save-profile",name="旧偏好",revision=0,style="覆盖")
