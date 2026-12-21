from test_m194 import TaskCase
from phoneflow.assistant import api, sources


class Rewrite(TaskCase):
    def start(self):
        self.make(policy="draft")
        self.choose()
        self.submit("draft", [{"number":6,"text":"可以说说哪一段吗？"}, {"number":7,"text":"别的草稿"}])

    def edit(self, choice, **info):
        self.task = api.execute(self.work, "review", {"id":self.task["id"],"revision":self.task["revision"],
                                                     "number":6,"choice":choice,**info})

    def test_rewrite_only_one_and_restore_kept(self):
        self.start()
        self.edit("keep")
        self.edit("rewrite", text="更直接一些")
        request = self.read("session")
        self.assertEqual([i["number"] for i in request["items"]], [6])
        self.assertEqual(request["recent_drafts"], ["别的草稿"])
        self.assertEqual(request["items"][0]["rewrite"], "更直接一些")
        self.submit("draft", [{"number":6,"text":"哪段路？"}])
        self.assertTrue(self.read("items", state="drafted")["items"][0]["can_restore"])
        self.edit("restore")
        self.assertEqual(self.read("items", state="kept")["items"][0]["draft"], "可以说说哪一段吗？")
        self.assertEqual(self.read("items", state="drafted")["items"][0]["draft"], "别的草稿")

    def test_rewrite_keeps_shared_voice_and_restores_manual_punctuation(self):
        self.start()
        manual = '我说“收到”，请保留 "OK"。'
        self.edit("keep", text=manual)
        self.edit("rewrite", text="短一点")
        request = self.read("session")
        self.assertIn("能吐槽就吐槽", request["settings"]["shared_reply_style"])
        self.submit("draft", [{"number":6,"text":"收到 这下真收到了"}])
        self.edit("restore")
        self.assertEqual(self.read("items",state="kept")["items"][0]["draft"], manual)

    def test_missing_facts_keep_feedback_and_old_draft(self):
        self.start()
        self.edit("rewrite", text="补充时间和地点")
        for q,answer in (("几点？","九点"),("哪里？","公园门口")):
            self.submit("draft", [{"number":6,"fact":q}])
            self.assertEqual(self.read("items",state="hold")["items"][0]["draft"], "可以说说哪一段吗？")
            self.edit("clarify", text=answer)
        item = self.read()["items"][0]
        self.assertEqual(item["details"], ["九点","公园门口"])
        self.assertEqual(item["rewrite"], "补充时间和地点")
        self.submit("draft", [{"number":6,"skip":"不能确定"}])
        self.assertEqual(self.read("items")["items"][5]["draft"], "可以说说哪一段吗？")

    def test_context_does_not_mix_same_ids_across_platforms(self):
        rows=[{"platform":"xhs","post_ref":"p","id":0,"text":"这儿能骑吗？"},
              {"platform":"douyin","post_ref":"p","id":0,"text":"另一个话题"},
              {"platform":"xhs","post_ref":"p","parent_id":0,"text":"这里可以"}]
        data={"items":[{"platform":"xhs","ref":"p","title":"湖边","description":"风景"*400}],"rows":rows}
        chosen=list(sources.public_rows(data,"comment"))[-1]
        self.assertEqual(chosen["parent"]["text"], "这儿能骑吗？")
        self.assertEqual(chosen["post_title"], "湖边")
        self.assertEqual(len(chosen["post_excerpt"]), 360)

    def test_cannot_rewrite_analysis_or_move_target(self):
        self.make()
        self.choose()
        with self.assertRaises(ValueError):
            self.edit("rewrite",text="变成回复")
        self.start()
        with self.assertRaises(ValueError):
            self.edit("rewrite",text="改写",target="更换对象")
