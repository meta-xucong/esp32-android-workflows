import json

from test_m191 import OfflineCase

from phoneflow.assistant import knowledge, records


class Profiles(OfflineCase):
    def test_snapshot_survives_profile_edits(self):
        save = lambda **data: records.preferences(self.work, "save-profile", {"name": "研究", **data})
        save(revision=0, persona="读者", style="简洁", memory="用中文", rules="不作承诺")
        request = {
            "run_id": self.run_fixture(),
            "goal": "找出实际问题",
            "profile": "研究",
            "instruction": "只在此次用英文",
        }
        task = records.create(self.work, request)
        save(revision=1, style="详细", memory=None)
        with self.assertRaises(records.StaleRevision):
            save(revision=1, style="过期修改")
        with records.database(self.work) as db:
            frozen = records.job(db, task["id"])["settings"]
            self.assertEqual(frozen["memory"], "用中文")
            self.assertEqual(frozen["style"], "简洁")
            current = records.profile(db, "研究")
            self.assertNotIn("instruction", current)
            self.assertNotIn("memory", current)
        records.preferences(self.work, "delete-profile", {"name": "研究", "revision": 2})
        self.assertFalse(records.preferences(self.work, "profiles", {})["profiles"])
        with records.database(self.work) as db:
            self.assertEqual(records.job(db, task["id"])["settings"], frozen)

    def test_defaults_and_no_publish_fields(self):
        request = {"run_id": self.run_fixture(), "goal": "Find useful observations"}
        created = records.create(self.work, request)
        self.assertEqual(created["policy"], "discover")
        self.assertFalse(created["can_publish"])
        for extra in ({"policy": "send"}, {"permit": "x"}, {"limit": -1}, {"memory": "偷偷保存"}):
            with self.assertRaises(ValueError):
                records.create(self.work, {**request, **extra})

    def test_disconnected_knowledge(self):
        result = knowledge.Disconnected().lookup(knowledge.Query("金额", "公开", "2026-12-21"))
        self.assertEqual(result.status, "unavailable")
        self.assertFalse(result.facts)

    def test_private_body_is_not_cloned(self):
        rid = self.run_fixture("wechat_recent", target="项目讨论组", kind="group")
        task = records.create(self.work, {"run_id": rid, "kind": "message", "private": True, "goal": "整理"})
        with records.database(self.work) as db:
            dump = "\n".join(db.iterdump())
        self.assertNotIn("排期已更新", dump)
        self.assertNotIn("项目讨论组", json.dumps(task, ensure_ascii=False))
        self.assertTrue(task["total"])
