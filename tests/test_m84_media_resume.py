import json

from phoneflow import social_private_once as sp, social_media_reply as media
from test_m83_inbox_visual import Scenario


class Receipts(Scenario):
    def media_reply(self,kind):
        ev=dict(request_id=self.ev["request_id"],outgoing_kind=kind)
        chosen={"kind":"sticker" if kind=="sticker" else "video"}
        if kind=="sticker":
            chosen.update(preview="a"*64)
            self.visible[2].update(kind="image",text="自定义表情包")
        else:
            card=dict(work_ref="unit",author="a",title="title")
            chosen.update(card)
            ev.update(card)
            self.visible[2].update(kind="video_attachment",text="",author="a",title="title")
        ev["media_plan"]=dict(policy=self.policy,selected=chosen,proposal=dict(kind=chosen["kind"]))
        media.mark(self.root,self.item.scope,"submitted",self.pending["source"],json.dumps(ev))
        self.pending=media.get_pending(self.root,self.item.scope)

    def test_sticker_then_more(self):
        self.media_reply("sticker")
        self.assertIsNotNone(self.follow(opened=True))
        self.assertEqual(media.get_pending(self.root,self.item.scope)["unread"],1)

    def test_video_then_more(self):
        self.media_reply("video_attachment")
        self.assertIsNotNone(self.follow(opened=True))
        self.assertEqual(media.get_pending(self.root,self.item.scope)["status"],"pending")

    def test_focused_hint_on_return(self):
        from test_m83_cast_composer import hint
        self.media_reply("sticker")
        self.field.attrib.update({"class":"android.widget.EditText","resource-id":sp.native.SPECS["douyin"].package+":id/msg_et"})
        hint(self.field)
        self.assertIsNone(self.follow(opened=True))
        self.assertIn("confirmed_media",self.leave.call_args.kwargs)
        self.assertEqual(media.get_pending(self.root,self.item.scope)["unread"],1)

    def test_missing_selection_not_a_receipt(self):
        self.media_reply("sticker")
        ev=json.loads(self.pending["evidence"])
        del ev["media_plan"]["selected"]["preview"]
        self.pending["evidence"]=json.dumps(ev)
        self.assertFalse(sp._same_plan_reply(self.root,self.item,self.pending,self.auth))

    def test_no_substitution(self):
        self.media_reply("video_attachment")
        self.visible[2]["author"]="other"
        with self.assertRaises(sp.TargetUnavailable):self.follow(opened=True)
        self.assertEqual(media.get_pending(self.root,self.item.scope),self.pending)
        self.leave.assert_not_called()
