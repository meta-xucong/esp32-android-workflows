from unittest import TestCase
from unittest.mock import Mock,patch
from phoneflow.adapters import douyin_private_media as lib
from phoneflow.publishing import TargetUnavailable
from test_m84_douyin_toolbar import buttons
from test_social_private_native import n


def pack():
    tree,ed,btn=buttons()
    p=lib.PACKAGE
    root=tree.find("node")
    bar=n(root,p,"androidx.recyclerview.widget.RecyclerView","[156,1369][1080,1501]","iyc")
    for i,title in enumerate(("经典表情","自定义表情","互动表情","已选中，插画")):
        x=156+i*156
        t=n(bar,p,"android.widget.Button",f"[{x},1369][{x+156},1501]","1am",desc=title,click=True)
        t.set("selected","true" if i==3 else "false")
    g=n(root,p,"androidx.recyclerview.widget.RecyclerView","[48,1569][1032,2400]","rjg")
    for i,word in enumerate(("到了","不错","收到","鼓掌","嗯","加油","开心","回应")):
        x=48+(i%4)*260
        y=1569+(i//4)*312
        v=n(g,p,"android.widget.LinearLayout",f"[{x},{y}][{x+204},{y+264}]",desc=word+", 按钮",click=True)
        rect=f"[{x},{y}][{x+204},{y+204}]"
        f=n(v,p,"android.widget.FrameLayout",rect)
        n(f,p,"android.widget.ImageView",rect,"h_k")
        n(v,p,"android.widget.TextView",f"[{x+25},{y+216}][{x+180},{y+264}]","vu2",text=word)
    return tree,bar,g


def prepare_panel(choose):
    t,bar,g=pack()
    obj=object.__new__(lib.Library)
    obj.phone=Mock(cast_only=True)
    obj.phone.keyboard_visible.return_value=False
    obj.phone.focused_component.return_value="own"
    obj.proof=Mock(component="own")
    obj.check_chat=Mock()
    obj.tap=Mock(side_effect=AssertionError("must not toggle an open panel"))
    obj.read=Mock(return_value=t)
    with (patch.object(lib,"_samples",side_effect=lambda p,t,boxes:[b"preview"]*len(boxes)) as samples,
          patch.object(lib,"observed_rows",return_value=([],t.find("node")[0]))):
        obj.item=Mock()
        ready=obj.sticker(t,"应答",choose,set())
        samples.assert_called_once()
    return obj,ready,bar,g


class Product(TestCase):
    def test_visual_choice_can_reach_last_pack_cell(self):
        choose=Mock(side_effect=[None,None,1])
        obj,ready,bar,g=prepare_panel(choose)
        self.assertEqual(choose.call_count,3)
        self.assertEqual(choose.call_args.args[1][1]["caption"],"回应")
        send=ready.prepare()
        obj.phone.tap.assert_not_called()
        send()
        obj.phone.tap.assert_called_once_with(930,2013)


class Compatibility(TestCase):
    def test_obsolete_title_and_clipping(self):
        t,bar,g=pack()
        bar[-1].set("content-desc","插画")
        g[-1].set("bounds","[828,1881][1032,1980]")
        self.assertEqual(len(lib.pack_cells(t,"插画")),7)
        bar[2].set("content-desc","不同")
        self.assertFalse(lib.pack_tabs(t))


class Counterexamples(TestCase):
    def test_guard_on_changed_caption_or_chat(self):
        for reason in ("actor","caption","position","component","image","custom"):
            obj,ready,bar,g=prepare_panel(Mock(return_value=0))
            if reason=="actor":obj.check_chat.side_effect=TargetUnavailable
            if reason=="caption":g[0][1].set("text","其他")
            if reason=="component":obj.phone.focused_component.return_value="else"
            if reason=="position":g[0][0][0].set("bounds","[0,0][10,10]")
            if reason=="image":g[0][0][0].set("package","other")
            if reason=="custom":bar[-1].set("selected","false")
            with self.assertRaises(TargetUnavailable):ready.prepare()
            obj.phone.tap.assert_not_called()

    def test_out_of_range_not_a_tap(self):
        for i in (-1,4,True):
            with self.assertRaises(TargetUnavailable):prepare_panel(Mock(return_value=i))
