"""No device. An unchanged auxiliary page can offer one physical return gesture."""
import copy
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from phoneflow.assistant import public_evidence as ev, public_review as pub
from tests import test_m56_public as base


def page():
    t=base.scene("", "附加页", "公开查询")
    slot,title,query=t.find("node")
    slot.attrib.update({"class":"android.widget.LinearLayout","bounds":"[0,87][144,255]","clickable":"true"})
    title.set("bounds","[501,143][630,198]")
    query.set("bounds","[669,291][984,362]")
    return t


@contextmanager
def sample(test):
    j=base.Job("test_human_and_existing_editor_are_never_overwritten")
    j.setUp()
    test.addCleanup(j.doCleanups)
    j.s.update(stage="seek",keyword="公开查询",round=1)
    tree=page()
    frame=pub.replace(j.frame,sample=bytes(384))
    with j.job.device(),patch.object(j.p,"layout",return_value=tree),\
            patch.object(j.p.hid,"display",return_value=base.DISPLAY),\
            patch.object(j.p.hid,"pointer") as move,patch.object(pub.vision,"observe",return_value=frame),\
            patch.object(pub.vision,"_act",return_value=(None,"escape")):
        j.p.cast_only=True
        j.p.foreground=lambda:(base.XHS,".AuxiliaryActivity")
        j.provider.calls=[("ui.leave",{}),("ui.edge_back",{}),("ui.wait",{})]
        yield j,tree,move


def offers(j):
    return {t["id"] for t in j.provider.requests[-1]["available_tools"]}


class Product(TestCase):
    def test_failed_key_then_edge_once(self):
        with sample(self) as (j,tree,move):
            j.job.interrupt("LayoutUnavailable",tree=tree)
            self.assertNotIn("ui.edge_back",offers(j))
            self.assertFalse(j.job._back_attempt[-1].image)
            j.job.interrupt("LayoutUnavailable",tree=tree)
            self.assertNotIn("ui.leave",offers(j))
            self.assertEqual(move.call_args.args[:2],("drag",0))
            self.assertEqual(j.s["stage"],"seek")
            j.job.interrupt("LayoutUnavailable",tree=tree)
            self.assertNotIn("ui.edge_back",offers(j))
            move.assert_called_once()


class Compatibility(TestCase):
    def test_window_change_or_masked_word(self):
        with sample(self) as (j,tree,move):
            j.job.interrupt("LayoutUnavailable",tree=tree)
            j.provider.calls=[("ui.wait",{})]
            tree.find("node")[2].set("showing-hint-text","true")
            j.job.interrupt("LayoutUnavailable",tree=tree)
            self.assertNotIn("ui.edge_back",offers(j))
            move.assert_not_called()
    def test_multiple_screens(self):
        for scale in (.75,1.0,1.3):
            tree=page()
            for n in tree.find("node"):
                l,t,r,b=(round(v*scale) for v in ev.bounds(n))
                n.set("bounds",f"[{l},{t}][{r},{b}]")
            display=base.Display(round(1080*scale),round(2400*scale),410,902,26)
            self.assertIsNotNone(ev.query_header(ev.visible(tree,base.XHS),display,"公开查询"))


class Counterexamples(TestCase):
    def test_reject_ambiguous_editable_or_mismatched(self):
        for key,val in (("text","删除"),("class","android.widget.EditText"),("password","true"),
                        ("clickable","false"),("enabled","false"),("bounds","[480,84][630,230]")):
            tree=page()
            tree.find("node")[0].set(key,val)
            self.assertIsNone(ev.query_header(ev.visible(tree,base.XHS),base.DISPLAY,"公开查询"))
        tree=page()
        self.assertIsNone(ev.query_header(ev.visible(tree,base.XHS),base.DISPLAY,"不同查询"))
        tree.find("node").append(copy.deepcopy(tree.find("node")[0]))
        self.assertIsNone(ev.query_header(ev.visible(tree,base.XHS),base.DISPLAY,"公开查询"))
    def test_reflow_after_model_cannot_send_gesture(self):
        with sample(self) as (j,tree,move):
            j.job.interrupt("LayoutUnavailable",tree=tree)
            live=copy.deepcopy(tree)
            live.find("node")[2].set("text","他人输入")
            j.p.layout.return_value=live
            with self.assertRaisesRegex(pub.LinkError,"scene_changed"):
                j.job.interrupt("LayoutUnavailable",tree=tree)
            move.assert_not_called()
