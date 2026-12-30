import unittest
from unittest.mock import Mock,patch
from xml.etree import ElementTree as ET

from phoneflow.adapters import xhs_private_media as lib
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import n


def fixture(w=1080,h=2400):
    tree=ET.Element("hierarchy")
    def add(parent,kind,rect,text="",click=False):
        l,t,r,b=rect
        box=f"[{round(l*w/1080)},{round(t*h/2400)}][{round(r*w/1080)},{round(b*h/2400)}]"
        return n(parent,lib.PACKAGE,"android.widget."+kind,box,text=text,click=click)
    root=add(tree,"FrameLayout",(0,0,1080,2400))
    ed=add(root,"EditText",(128,1392,746,1520))
    for i,s in enumerate(("emoji_tab","","live_emoji_tab","测试包","另一包")):
        x=166+i*156
        tab=add(root,"ActionBar$Tab",(x,1548,x+156,1680),click=True)
        tab.set("selected","true" if i==3 else "false")
        add(tab,"ImageView",(x+17,1558,x+110,1660),s)
    grid=add(root,"RecyclerView",(0,1682,1080,2400))
    add(grid,"TextView",(36,1720,260,1780),"测试包")
    add(grid,"TextView",(800,1720,998,1780),"测试包",True)
    for i,s in enumerate(("挥手","笑","加油","收到")):
        x=44+i*260
        v=add(grid,"LinearLayout",(x,1814,x+204,2078),click=True)
        add(v,"ImageView",(x+12,1826,x+192,2006))
        add(v,"TextView",(x,2018,x+204,2059),s)
    return tree,ed,grid


def setup():
    tree,ed,grid=fixture()
    obj=object.__new__(lib.Library)
    obj.phone=Mock(cast_only=True)
    obj.phone.keyboard_visible.return_value=False
    obj.phone.focused_component.return_value="conversation"
    obj.proof=Mock(component="conversation")
    obj.item=Mock()
    obj.read=Mock(return_value=tree)
    obj.chat=Mock(return_value=ed)
    obj.tap=Mock(side_effect=AssertionError("should not open a modal or send"))
    obj.panel_open=False
    return obj,tree,ed,grid


class Product(unittest.TestCase):
    def test_real_shape_stays_in_conversation_until_dispatch(self):
        obj,tree,ed,grid=setup()
        choose=Mock(return_value=0)
        with patch.object(lib,"observed_rows",return_value=([],ed)),patch.object(lib,"samples",return_value=[b"a",b"b",b"c",b"d"]):
            ready=obj.sticker(tree,"收到",choose)
        self.assertEqual(choose.call_args.args[1][0]["caption"],"收到")
        self.assertEqual(ready.details["kind"],"sticker")
        send=ready.prepare()
        obj.phone.tap.assert_not_called()
        send()
        obj.phone.tap.assert_called_once_with(926,1946)

    def test_no_selection_is_not_an_action(self):
        obj,tree,ed,_=setup()
        choose=Mock(return_value=None)
        with patch.object(lib,"samples",side_effect=lambda p,pkg,t,boxes:[b"a"]*len(boxes)):
            self.assertIsNone(obj.chat_pack(tree,lib.pack_tabs(tree,ed),"词",choose))
        self.assertEqual(choose.call_count,2)
        obj.phone.tap.assert_not_called()


class Compatibility(unittest.TestCase):
    def test_scale_and_missing_marker(self):
        tree,ed,grid=fixture(1440,3200)
        self.assertEqual(len(lib.pack_cells(tree,ed,"测试包")),4)
        tree.find("node")[3][0].set("text","")
        self.assertFalse(lib.pack_tabs(tree,ed))

    def test_clipped_cells_and_grid_controls_excluded(self):
        tree,ed,grid=fixture()
        grid[-1].set("bounds","[824,1814][1028,2522]")
        grid[-2][1].set("clickable","true")
        self.assertEqual([s for b,s in lib.pack_cells(tree,ed,"测试包")],["挥手","笑"])


class Counterexamples(unittest.TestCase):
    def test_new_message_invalidates_original_turn(self):
        obj,tree,ed,_=setup()
        with patch.object(lib,"samples",side_effect=lambda p,pkg,t,boxes:[b"a"]*len(boxes)):
            ready=obj.chat_pack(tree,lib.pack_tabs(tree,ed),"词",lambda *a:0)
        obj.chat.side_effect=TargetUnavailable
        with self.assertRaises(TargetUnavailable):ready.prepare()
        obj.phone.tap.assert_not_called()

    def test_changed_tab_caption_component_or_keyboard(self):
        for change in ("tab","caption","component","keyboard","foreign","overlap"):
            obj,tree,ed,grid=setup()
            with patch.object(lib,"samples",side_effect=lambda p,pkg,t,boxes:[b"a"]*len(boxes)):
                ready=obj.chat_pack(tree,lib.pack_tabs(tree,ed),"词",lambda *a:0)
            if change=="tab":tree.find("node")[4].set("selected","false")
            if change=="caption":grid[2][1].set("text","其他")
            if change=="keyboard":obj.phone.keyboard_visible.return_value=True
            if change=="foreign":grid[2][0].set("package","other")
            if change=="component":obj.phone.focused_component.return_value="other"
            if change=="overlap":grid.append(grid[2])
            with self.assertRaises(TargetUnavailable,msg=change):ready.prepare()
            obj.phone.tap.assert_not_called()

def bubble(terminal="ImageView"):
    pkg=lib.PACKAGE
    row=ET.Element("node")
    shell=n(row,pkg,"android.widget.FrameLayout","[0,843][1080,1203]")
    group=n(shell,pkg,"android.widget.ViewGroup","[93,867][1032,1179]")
    avatar=n(group,pkg,"android.widget.RelativeLayout","[924,867][1032,981]")
    n(avatar,pkg,"android.widget.ImageView","[924,873][1032,981]",click=True)
    box="[588,867][900,1179]"
    v=n(group,pkg,"android.widget.FrameLayout",box,click=True)
    v.set("long-clickable","true")
    for kind in ("LinearLayout","LinearLayout","FrameLayout","FrameLayout",terminal):
        v=n(v,pkg,"android.widget."+kind,box)
    return row,v


class StickerTurns(unittest.TestCase):
    def test_exit_keeps_new_turn_when_badge_is_already_cleared(self):
        from test_m61_xhs_media import Media
        from phoneflow.assistant import xhs_incoming as xi
        from phoneflow.adapters import social_private_native as pn
        ph,sch,p,tick,phases,sent=Media.fixture(self,"sticker")
        def leave():
            ph.active.page="inbox"
            ph.active.unread=0
            ph.active.rows.append(dict(actor="customer",kind="text",text="又想到一个问题"))
            return ph.active.rows[:-1]+[pn.xhs_row(bubble()[0],1080),ph.active.rows[-1]]
        lib.Library.return_value.leave_sticker.side_effect=leave
        result=tick()
        self.assertEqual(sent,["sticker"],result)
        self.assertEqual(len(xi._queue(sch.work,p["id"])),1,result)
        result=tick()
        self.assertEqual((sent,ph.sends),(["sticker"],1),result)
        self.assertEqual(sch.get(p["id"])["send_status"],{"submitted":2})

    def test_only_the_nested_unlabelled_view_can_be_a_sticker(self):
        from phoneflow.adapters.social_private_native import xhs_row
        for kind in ("View","ImageView"):
            row,leaf=bubble(kind)
            self.assertTrue(xhs_row(row,1080)["sticker"])
            self.assertEqual(xhs_row(row,1080)["actor"],"operator")
        for attr,val in (("resource-id","p:id/photo"),("text","图片"),("clickable","true"),
                         ("bounds","[590,867][900,1179]"),("package","other")):
            row,leaf=bubble()
            leaf.set(attr,val)
            self.assertFalse((xhs_row(row,1080) or {}).get("sticker"),attr)

    def test_old_or_unattributed_bubble_is_not_a_turn(self):
        from phoneflow.assistant import xhs_incoming as xi
        from phoneflow import social_media_reply as media
        a=dict(actor="customer",kind="text",text="原文")
        b=dict(actor="operator",kind="image",text="[表情]",sticker=True)
        c=dict(actor="customer",kind="text",text="新消息")
        before=[dict(actor="operator",kind="text",text="R"),a,b,a]
        selected=dict(kind="sticker")
        for rows in (before[1:],before[1:]+[c],[a,b,c]):
            self.assertFalse(xi._after_selection(media.signature(before),rows,selected))
        self.assertEqual(xi._after_selection(media.signature([a]),[a,b,a],selected),1)
        self.assertEqual(xi._after_selection(media.signature([a]),[a,b,c,c],selected),2)
        for rows in ([a,b],[b,c],[a,dict(b,sticker=False),c],[a,b,dict(c,truncated=True)]):
            self.assertFalse(xi._after_selection(media.signature([a]),rows,dict(kind="sticker")))
