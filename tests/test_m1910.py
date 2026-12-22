from unittest.mock import patch

from phoneflow.assistant import api, sources
from test_m194 import TaskCase


class Shortlist(TaskCase):
    def prepare(self, **options):
        rows = [{"platform": platform, "post_ref": ref, "commenter_ref": author, "id": i,
                 "text": f"留言{i}", "commenter_name": "同名"} for i, (platform, ref, author) in enumerate([
                     ("xhs", "p", "a"), ("xhs", "p", "b"), ("xhs", "q", "b"),
                     ("xhs", "r", None), ("douyin", "p", "a"), ("xhs", "s", "a")])]
        run = self.run_fixture()
        with patch.object(sources.archive, "snapshot", return_value={"data": {"rows": rows}}):
            self.make(run_id=run, **options)
        return [dict(number=i, choice="candidate", reason="本人提到场景", basis="direct", priority=100-i)
                for i in range(1, 7)]

    def test_full_post_does_not_consume_a_person_or_a_different_platform(self):
        items = self.prepare(targeting={"per_post": 1, "known_only": True}, limit=5)
        self.submit("decide", items[:2])
        self.submit("decide", items[2:])
        self.assertEqual(self.task["counts"], {"chosen": 3, "skip": 1, "reserve": 1, "repeated": 1})
        self.assertEqual(self.task["authors"], {"known": 3, "unknown": 0})
        self.assertEqual([x["number"] for x in self.read("items", state="chosen")["items"]], [1, 3, 5])
        self.assertIn("账号", self.read("items", state="skip")["items"][0]["reason"])

    def test_direct_only_and_no_filling_with_guesses(self):
        items = self.prepare(targeting={"direct_only": True}, policy="draft")
        for item in items:
            item.pop("basis")
        items[0]["basis"] = "context"
        items[-1]["basis"] = "direct"
        self.submit("decide", items)
        self.assertEqual(self.task["counts"], {"selected": 1, "skip": 5})
        self.assertEqual(self.read()["items"][0]["number"], 6)

    def test_clarifying_does_not_replace_old_pick_or_exceed_per_post(self):
        items = self.prepare(targeting={"per_post": 1}, limit=6)
        self.submit("decide", [{**items[0], "choice": "hold"}, *items[1:]])
        self.task = api.execute(self.work, "review", {"id": self.task["id"], "revision": self.task["revision"],
                                                      "choice": "clarify", "number": 1, "text": "补充信息"})
        self.submit("decide", items[:1])
        self.assertEqual([x["number"] for x in self.read("items", state="reserve")["items"]], [1])

    def test_rules_limited_to_public_comments(self):
        for rule in ({"per_post": 0}, {"per_post": True}, {"known_only": "yes"}, {"send": True}):
            with self.assertRaises(ValueError):
                self.prepare(targeting=rule)
        with self.assertRaises(ValueError):
            self.make(kind="post", targeting={"direct_only": True})
