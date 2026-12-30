"""Native search labels are navigation evidence, never permission to erase."""
from copy import deepcopy
from xml.etree import ElementTree as ET
from unittest.mock import patch

from tests import test_m69_public_search as base

pub=base.pub
LEAVE=("ui.leave",{})


def occupied(value=base.OLD,action="搜索",separator=", "):
    tree=base.toolbar(word=action+separator+value)
    back,field,erase,submit=tree.find("node")
    back.attrib.update({"class":"android.widget.Button","text":"","bounds":"[0,87][114,243]"})
    ET.SubElement(back,"node",{"class":"android.widget.ImageView","content-desc":"返回",
        "package":base.base.XHS,"enabled":"true","bounds":"[48,132][114,198]"})
    field.set("bounds","[180,99][670,231]")
    erase.attrib.update({"class":"android.widget.Button","content-desc":"全部删除"})
    submit.set("text",action)
    return tree


class Product(base.Fixture):
    def test_real_shape_exit_and_resume_original_task(self):
        self.phone.layout.return_value=occupied()
        before=self.s["id"]
        with patch.object(self.phone,"tap",wraps=self.phone.tap) as tap:
            self.recover(LEAVE)
            tap.assert_called_once_with(81,165)
        req=self.b.provider.requests[0]
        self.assertEqual({t["id"] for t in req["available_tools"]},{"ui.leave","ui.wait"})
        self.assertEqual(req["context"]["previous_query"],base.OLD)
        self.assertEqual((self.s["stage"],self.s["id"],self.s["keyword"]),("seek",before,base.NEW))
        self.assertEqual(self.s["events"][-1]["event"],"leave_previous_query")
        self.assertNotIn("reset_round",self.s)
        self.assertEqual([a[0] for a in self.radio.ops],["tap"])
        self.assertEqual(self.s["sent"],0)

    def test_background_sees_occupied_on_seek_then_drafts(self):
        b=self.b
        b.opts.keyword=base.NEW
        b.opts.rounds=1
        b.enable()
        b.provider.calls=[LEAVE,base.prior.CHOOSE,base.prior.DRAFT]
        self.phone.layout.return_value=occupied()
        send=self.phone.tap
        def tap(x,y):
            result=send(x,y)
            if (x,y)==(81,165):self.phone.layout.return_value=base.toolbar(word="")
            return result
        self.phone.tap=tap
        result=b.sch.tick(lambda _:b.provider,plan_id=b.ident)
        self.assertEqual(result["outcome"],"done",result)
        self.assertEqual([r["context"]["stage"] for r in b.provider.requests],["seek","choose","draft"])
        self.assertEqual(len({r["task_id"] for r in b.provider.requests}),1)
        self.assertEqual(b.sch.get(b.ident)["sent_attempts"],0)


class Compatibility(base.Fixture):
    def test_translated_and_fullwidth_search_labels(self):
        for field in (occupied(action="Search"),occupied(separator="，")):
            source,controls=self.job.query_proposal(field)
            self.assertTrue(controls.leave_only)
            self.assertEqual((source[0],controls.word),(self.previous,base.OLD))

    def test_lost_observation_preserves_pending_then_wait_then_leave(self):
        self.phone.layout.side_effect=[occupied(),pub.LayoutUnavailable()]
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.recover(LEAVE)
        self.phone.layout.side_effect=None
        self.phone.layout.return_value=occupied()
        self.recover(base.WAIT)
        self.assertFalse(self.radio.ops)
        self.recover(LEAVE)
        self.assertEqual(len(self.radio.ops),1)
        self.assertFalse(self.job.query_proposal(occupied()))

    def test_button_changed_after_inference(self):
        tree=occupied()
        self.phone.layout.return_value=tree
        self.switch(lambda:tree.find("node")[0][0].set("content-desc","分享"))
        self.recover(LEAVE)
        self.assertEqual(self.s["events"][-1]["event"],"query_changed")
        self.assertFalse(self.radio.ops)


class Counterexamples(base.Fixture):
    def test_no_substring_or_query_substitution(self):
        for word in (" "+base.OLD,base.OLD+" ",base.OLD+"新",base.NEW,"搜索, "+base.OLD,"未知"):
            self.assertFalse(self.job.query_proposal(occupied(word)))
        for sep in ("：其他",",  ",", 123","|"):
            self.assertFalse(self.job.query_proposal(occupied(separator=sep)))
        self.assertFalse(self.radio.ops)

    def test_exit_only_even_if_clear_control_is_present(self):
        tree=occupied()
        tree.find("node")[2].set("content-desc","清空")
        self.phone.layout.return_value=tree
        with self.assertRaisesRegex(pub.LinkError,"invalid_decision"):self.recover(base.RESET,base.RESET)
        self.assertFalse(self.radio.ops)

    def test_missing_ambiguous_or_conflicting_back(self):
        for name in ("","清除","删除","全部删除","确认","分享"):
            tree=occupied()
            tree.find("node")[0][0].set("content-desc",name)
            self.assertFalse(self.job.query_proposal(tree))
        tree=occupied()
        tree.find("node").append(deepcopy(tree.find("node")[0]))
        self.assertFalse(self.job.query_proposal(tree))
        tree=occupied()
        tree.find("node")[0].set("text","保存")
        self.assertFalse(self.job.query_proposal(tree))

    def test_change_receipt_during_wait(self):
        self.phone.layout.return_value=occupied()
        self.switch(lambda:self.marker.write_text("{}","utf8"))
        self.recover(LEAVE)
        self.assertFalse(self.radio.ops)
        self.assertNotIn("left_query_round",self.s)
