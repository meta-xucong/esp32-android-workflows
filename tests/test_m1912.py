import json
from unittest.mock import patch

from phoneflow import replies
from phoneflow.assistant import api, records, sources
from phoneflow.storage import open_store
from test_m194 import TaskCase


class Continuity(TaskCase):
    def setUp(self):
        super().setUp()
        self.rid = self.run_fixture(posts=5)

    def build(self, *people, platform="xhs", **options):
        rows = [{"platform": platform, "post_ref": "same", "id": key, "text": f"提问{key}",
                 "commenter_ref": author, "commenter_name": "同名"} for key, author in people]
        with patch.object(sources.archive, "snapshot", return_value={"data": {"rows": rows}}):
            self.make(run_id=self.rid, **options)

    def write(self, key, author="a"):
        self.build((key, author), policy="draft")
        self.choose()
        self.submit("draft", [{"number": 1, "text": f"本机草稿{key}"}])

    def test_explicit_context_is_bounded_scoped_and_only_in_pending_pages(self):
        for i in (0, 1, 2, 3, 3):
            self.write(i)
        self.build((4, "a"), (5, None), (6, "z"), recall=True)
        items = self.read("session")["items"]
        prior = items[0]["earlier_work"]
        self.assertEqual([h["draft_excerpt"] for h in prior], ["本机草稿3", "本机草稿2", "本机草稿1"])
        self.assertTrue(all(h["state"] == "drafted" and not h["same_comment"] for h in prior))
        self.assertNotIn("earlier_work", str(items[1:]))
        self.assertNotIn("本机草稿", str(self.read("items")))
        self.assertNotIn("本机草稿", str(self.read("events")))
        self.build((7, "a"), platform="douyin", recall=True)
        self.assertNotIn("earlier_work", str(self.read()))
        self.build((7, "a"))
        self.assertNotIn("earlier_work", str(self.read()))

    def test_only_new_covers_drafts_but_never_assumes_a_nickname_is_a_person(self):
        self.write(0)
        self.build((0, "a"), (1, "a"), (2, None), (3, "b"), only_new=True, by_author=True)
        self.assertEqual(self.task["counts"], {"seen": 2, "new": 2})
        self.build((0, "a"), (1, "a"), (2, None), only_new=True)
        self.assertEqual(self.task["counts"], {"seen": 1, "new": 2})

    def test_no_later_job_or_dismissed_text_leaks_into_continuation(self):
        self.build((0, "a"), recall=True)
        first = self.task["id"]
        self.write(0)
        item = api.execute(self.work, "next", {"id": first})["items"][0]
        self.assertNotIn("previous", item)
        self.assertNotIn("earlier_work", item)
        api.execute(self.work, "review", {"id": self.task["id"], "revision": self.task["revision"],
                                           "number": 1, "choice": "dismiss"})
        self.build((0, "a"), recall=True)
        self.assertEqual(self.read()["items"][0]["earlier_work"], [{"same_comment": True, "state": "dismissed"}])

    def test_no_recall_for_private_or_non_comment_tasks(self):
        with self.assertRaises(ValueError):
            self.make(kind="post", recall=True)
        rid = self.run_fixture("wechat_recent", kind="group", target="项目讨论组")
        with self.assertRaises(ValueError):
            self.make(kind="message", private=True, run_id=rid, recall=True)

    def test_cross_report_unknown_is_protected_without_crossing_account_or_binding(self):
        ask = {"v": 1, "event": "reply.requested", "request_id": "old", "platform": "xhs",
               "account_ref": "main", "target_ref": "xhs-01", "comment_ref": "c1", "context": "fixture"}
        replies.request(self.work, self.rid, ask)
        with open_store(self.work) as store, store.db:
            store.db.execute("UPDATE reply_events SET status='unknown'")
        self.make(policy="draft")
        self.assertNotEqual(self.task["run_id"], self.rid)
        self.assertEqual(self.task["counts"]["protected"], 1)
        self.assertEqual(self.read("items", state="protected")["items"][0]["content"]["previous_reply"], "unknown")
        for patch_data in ({"source_profiles": {"xhs": "other"}}, {"binding": "different"}):
            rid = self.run_fixture(posts=5)
            with open_store(self.work) as store, store.db:
                raw = store.db.execute("SELECT snapshot FROM runs WHERE run_id=?", (rid,)).fetchone()[0]
                store.db.execute("UPDATE runs SET snapshot=? WHERE run_id=?",
                                 (json.dumps({**json.loads(raw), **patch_data}), rid))
            self.make(run_id=rid, policy="draft")
            self.assertNotIn("protected", self.task["counts"])

    def test_upgrade_from_four_preserves_drafts(self):
        self.write(1)
        with records.database(self.work, write=True) as db:
            db.execute("DROP INDEX old_authors")
            db.execute("PRAGMA user_version=4")
        self.assertEqual(self.read("items")["items"][0]["draft"], "本机草稿1")
        with records.database(self.work) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertTrue(db.execute("SELECT name FROM sqlite_master WHERE name='old_authors'").fetchone())

    def test_real_report_without_platform_account_is_local_to_its_run(self):
        src = {"mode": "adb", "profiles": {"douyin": "main"}, "run_id": "first"}
        self.assertNotEqual(sources.account_for(src, "xhs"),
                            sources.account_for({**src, "run_id": "second"}, "xhs"))
        self.assertEqual(sources.account_for(src, "douyin"), "main")
