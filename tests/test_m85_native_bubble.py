"""Native photo, without relying on filename, resource ID, colour or a fixed width."""
import unittest
from xml.etree import ElementTree as ET
from phoneflow.adapters import social_private_native as view
from test_social_private_native import n


def bubble(own=True, width=1080):
    def add(p,kind,rect,click=False):
        a,b,c,d=(int(i*width/1080) for i in rect)
        return n(p,view.XHS.package,"android.widget."+kind,f"[{a},{b}][{c},{d}]",click=click)
    row=add(ET.Element("hierarchy"),"LinearLayout",(0,1438,1080,2055),True)
    shell=add(row,"FrameLayout",(0,1527,1080,2055))
    group=add(shell,"ViewGroup",(93,1551,1032,2031) if own else (48,1551,987,2031))
    avatar=(924,1551,1032,1665) if own else (48,1551,156,1665)
    icon=add(group,"RelativeLayout",avatar)
    add(icon,"ImageView",avatar,True)
    add(icon,"View",avatar)
    rect=(420,1551,900,2031) if own else (180,1551,660,2031)
    parent=group
    for role in ("FrameLayout","ViewGroup","FrameLayout"):
        parent=add(parent,role,rect)
    pic=add(parent,"ImageView",rect,True)
    mask=add(parent,"View",rect)
    return row,pic,mask


class Product(unittest.TestCase):
    def test_native_not_attachment_or_sticker(self):
        row,_,_=bubble()
        self.assertEqual(view.xhs_row(row,1080),dict(actor="operator",kind="image",text="图片",truncated=False))


class Compatibility(unittest.TestCase):
    def test_mirrored_layout_and_relative_size(self):
        for width in (720,1080,1440):
            row,pic,_=bubble(False,width)
            item=view.xhs_row(row,width)
            self.assertEqual((item["actor"],item["preview_rect"]),("customer",tuple(view.bounds(pic))))


class Counterexamples(unittest.TestCase):
    def test_no_mask_nested_card_clipping_or_foreign_view(self):
        for attr,v in (("class","android.widget.Button"),("text","打开"),("package","other"),
                       ("visible-to-user","false"),("bounds","[10,25][40,60]"),("clickable","true")):
            row,pic,mask=bubble()
            mask.set(attr,v)
            self.assertIsNone(view.xhs_row(row,1080))
        row,pic,mask=bubble()
        row[0][0][1][0][0].remove(mask)
        self.assertIsNone(view.xhs_row(row,1080))

    def test_crop_inside_list_and_consistent_preview(self):
        from phoneflow.adapters import xhs_private_inbox as inbox
        from phoneflow.publishing import TargetUnavailable
        root=ET.Element("hierarchy")
        pkg=view.XHS.package
        rid="0_resource_name_obfuscated"
        screen=n(root,pkg,"android.widget.FrameLayout","[0,0][1080,2400]")
        n(screen,pkg,"android.widget.TextView","[260,105][540,185]",rid,"测试好友")
        box=n(screen,pkg,"androidx.recyclerview.widget.RecyclerView","[0,252][1080,1850]",rid)
        composer=n(screen,pkg,"android.widget.EditText","[180,1850][795,1970]",rid)
        row,_,_=bubble(False)
        box.append(row)
        rows,_=view.observed_rows(root,"测试好友",view.XHS)
        self.assertEqual(rows[-1]["kind"],"image")
        self.assertNotIn("preview_rect",rows[-1])
        row.set("visible-to-user","false")
        rows,_=view.observed_rows(root,"测试好友",view.XHS)
        self.assertNotIn("preview_rect",rows[-1])
        row.set("visible-to-user","true")
        box.set("bounds","[0,252][1080,2100]")
        composer.set("bounds","[180,2140][795,2260]")
        for text in ("[表情]","[表情包]"):
            with self.assertRaises(TargetUnavailable):
                inbox.verify_turn(root,inbox.Arrival("测试好友",1,text,(0,0)))
        inbox.verify_turn(root,inbox.Arrival("测试好友",1,"[图片]",(0,0)))

def outgoing(width):
    p=view.DOUYIN.package
    def add(parent,kind,rect,desc="",click=False):
        a,b,c,d=(int(i*width/1080) for i in rect)
        return n(parent,p,"android.widget."+kind,f"[{a},{b}][{c},{d}]",desc=desc,click=click)
    row=add(ET.Element("hierarchy"),"ViewGroup",(0,1604,1080,2082))
    add(row,"TextView",(485,1604,595,1655),"刚刚")
    add(row,"Button",(945,1677,1044,1776),"本人的头像",True)
    for click in (False,False,True):
        add(row,"View",(516,1677,921,2082),click=click)
    add(row,"ImageView",(516,1677,921,2082),"图片")
    return row


class DouyinPhoto(unittest.TestCase):
    def test_product(self):
        self.assertEqual(view.dy_flat_row(outgoing(1080),"测试好友",1080),
                         dict(actor="operator",kind="image",text="图片",truncated=False))

    def test_compatible(self):
        row=outgoing(1440)
        row.remove(row[0])
        self.assertEqual(view.dy_flat_row(row,"测试好友",1440)["actor"],"operator")

    def test_counterexamples(self):
        for i,k,v in ((1,"content-desc","测试好友的头像"),(2,"clickable","true"),(3,"content-desc","视频"),
                      (4,"clickable","false"),(5,"content-desc","文件"),(0,"clickable","true")):
            row=outgoing(1080)
            row[i].set(k,v)
            self.assertIsNone(view.dy_flat_row(row,"测试好友",1080))
