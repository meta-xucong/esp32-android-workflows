from unittest.mock import patch

from test_m191 import OfflineCase
from phoneflow.assistant import api, sources, records


def reply(task, *picks):
    return {"id": task["id"], "revision": task["revision"], "items": [
        {"number": item["number"], "choice": "candidate" if item["number"] in picks else "skip",
         "reason": f"证据{item['number']}", "priority": item["number"], "basis": "direct"}
        for item in task["items"]]}


def draft(task):
    return {"id": task["id"], "revision": task["revision"], "items": [
        {"number": i["number"], "text": "随手写的草稿"} for i in task["items"]]}


class Handoff(OfflineCase):
    def setUp(self):
        super().setUp()
        self.source = self.run_fixture(posts=5)
        self.first = {"goal": "挑几个问题", "run_id": self.source}
        self.last = {"goal": "只给挑出的留言拟稿", "policy": "draft", "from_selected": 1}

    def start(self, *parts):
        self.data = api.execute(self.work, "sequence", {"start": list(parts)})
        return self.data["current"]

    def step(self, **payload):
        self.data = api.execute(self.work, "sequence", {"id": self.data["id"], **payload})
        return self.data["current"]

    def test_shortlist_to_two_personas_no_second_scan_or_overcount(self):
        a = self.start(self.first, {**self.last, "limit": 1, "only_new": True, "recall": True},
                       {**self.last, "this_time": {"persona": "读者"}})
        with patch.object(sources.archive, "snapshot", side_effect=AssertionError("reopened")):
            b = self.step(reply=reply(a, 2, 6))
            self.assertEqual(b["action"], "draft")
            self.assertEqual(b["items"][0]["content"], a["items"][5]["content"])
            self.assertEqual(b["items"][0]["reason"], "证据6")
            self.assertNotIn("earlier_work", b["items"][0])
            self.assertNotIn("previous", b["items"][0])
            self.assertIsNone(self.step(command="pause"))
            b2 = self.step(command="resume")
            self.assertEqual(b["items"], b2["items"])
            c = self.step(reply=draft(b2))
            self.assertEqual(c["settings"]["persona"], "读者")
            self.assertEqual(c["settings"]["shared_reply_style"], records.SHARED_REPLY_STYLE)
            self.assertEqual(len(c["items"]), 2)
            self.assertIsNone(self.step(reply=draft(c)))
        self.assertEqual(self.data["totals"], {"comments": 7, "posts": 0, "drafts": 3})
        self.assertFalse(self.data["can_publish"])
        self.assertIn("7 条评论", self.data["message"])
        self.assertEqual(self.data["state"], "finished")

    def test_post_then_specific_comments_then_only_their_drafts(self):
        a = self.start({**self.first, "kind": "post"},
                       {"goal": "每篇挑一条", "from_selected": 1, "targeting": {"per_post": 1}},
                       {**self.last, "from_selected": 2})
        selected = next(x for x in a["items"] if x["content"]["ref"] == "xhs-01")
        b = self.step(reply=reply(a, selected["number"]))
        self.assertEqual(b["action"], "decide")
        self.assertTrue(b["items"])
        self.assertTrue(all(x["platform"] == "xhs" and x["content"]["post_ref"] == "xhs-01"
                            for x in b["items"]))
        c = self.step(reply=reply(b, *range(1, 10)))
        self.assertEqual(c["action"], "draft")
        self.assertEqual(len(c["items"]), 1)
        self.assertEqual(c["items"][0]["content"], b["items"][-1]["content"])
        self.assertIsNone(self.step(reply=draft(c)))
        self.assertEqual(self.data["totals"]["comments"], len(b["items"]))
        self.assertEqual(self.data["totals"]["posts"], len(a["items"]))

    def test_new_criteria_require_new_decision_no_guessing(self):
        a = self.start(self.first, {**self.last, "criteria": "特指费用", "targeting": {"direct_only": True}})
        b = self.step(reply=reply(a, 2))
        self.assertEqual(b["action"], "decide")
        self.assertEqual(len(b["items"]), 1)
        self.assertIsNone(self.step(reply=reply(b)))
        self.assertEqual(self.data["totals"]["drafts"], 0)

    def test_platform_without_selected_posts_never_opens_wider_report(self):
        a = self.start({**self.first, "kind": "post", "platform": "xhs"},
                       {**self.last, "platform": "douyin"})
        with patch.object(sources.archive, "snapshot", side_effect=AssertionError("unneeded source")):
            self.assertIsNone(self.step(reply=reply(a, 1)))
        self.assertEqual(self.data["parts"][1]["phase"], "empty")
        self.assertEqual(self.data["totals"]["comments"], 0)

    def test_no_match_not_a_failure_does_not_open_another_report(self):
        a = self.start(self.first, self.last, {**self.last, "from_selected": 2}, self.first)
        b = self.step(reply=reply(a))
        self.assertEqual(b["position"], 4)
        self.assertTrue(self.data["parts"][1]["not_needed"])
        self.assertTrue(self.data["parts"][2]["not_needed"])
        self.assertIsNone(self.step(reply=reply(b)))
        self.assertEqual(self.data["state"], "finished")
        self.assertEqual(len(api.execute(self.work, "jobs", {})["jobs"]), 2)

    def test_no_cross_source_private_or_draft_chaining(self):
        a = self.start(self.first, {**self.last, "recent": {}}, {**self.last, "run_id": self.source},
                       {**self.last, "kind": "message"}, {**self.last, "depends_on": 1},
                       {**self.last, "publish": True}, self.last, {**self.last, "from_selected": 7}, self.first)
        b = self.step(reply=reply(a, 1))
        self.assertEqual(b["position"], 7)
        c = self.step(reply=draft(b))
        self.assertEqual(c["position"], 9)
        self.assertEqual(self.data["issues"], 6)

    def test_missing_observations_isolate_only_the_dependent_part(self):
        a = self.start({**self.first, "kind": "post"}, self.last, self.first)
        original = sources.archive.snapshot
        with patch.object(sources.archive, "snapshot", side_effect=[FileNotFoundError(),
                                                                  original(self.work, self.source)]):
            c = self.step(reply=reply(a, 1))
        self.assertEqual(c["position"], 3)
        self.assertEqual(self.data["issues"], 1)
        self.assertIsNone(self.step(reply=reply(c)))
        self.assertEqual(self.data["state"], "partial")

    def test_prior_m7_target_cannot_become_a_draft_when_passed_on(self):
        a = self.start(self.first, self.last)
        row = a["items"][0]["content"]
        protected = {(row["platform"], row["post_ref"], row["id"]): "unknown"}
        with patch("phoneflow.assistant.history.protected_replies", return_value=protected):
            self.assertIsNone(self.step(reply=reply(a, 1)))
        self.assertEqual(self.data["parts"][1]["skipped"], 1)
        self.assertEqual(self.data["totals"]["drafts"], 0)

    def test_pass_all_picks_even_when_there_are_more_than_ten(self):
        rows = [{"platform": "xhs", "id": i, "post_ref": "p", "text": "示例"} for i in range(13)]
        with patch.object(sources.archive, "snapshot", return_value={"data": {"rows": rows}}):
            a = self.start({**self.first, "limit": 13}, self.last)
        b = self.step(reply=reply(a, *range(1, 14)))
        self.assertEqual(len(b["items"]), 13)
        self.assertIsNone(self.step(reply=draft(b)))
        self.assertEqual(self.data["totals"]["drafts"], 13)

    def test_recent_search_to_panel_on_frozen_public_source(self):
        from test_m197 import isolated
        from phoneflow.console.assistant import panel

        with isolated() as (server, work, fixture):
            self.work = work
            source = fixture("cross_platform_review", keyword="城市骑行", posts=5)
            a = self.start({"recent": {"keyword": "城市 骑行"}, "goal": "挑出问题", "limit": 2},
                           {**self.last, "only_new": True})
            self.assertEqual(a["run_id"], source)
            fixture("cross_platform_review", keyword="城市骑行", posts=5)
            b = self.step(reply=reply(a, 1, 4))
            self.assertEqual(b["run_id"], source)
            self.assertIsNone(self.step(reply=draft(b)))
            shown = panel(server.local, {"id": b["id"], "state": "drafted"})
            self.assertEqual(len(shown["items"]), 2)
            self.assertFalse(shown["can_publish"])
            self.assertTrue(all(row["draft"] == "随手写的草稿" for row in shown["items"]))
