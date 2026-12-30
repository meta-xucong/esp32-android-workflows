"""Native continuation bubbles in an anonymized flat conversation layout."""
from unittest import TestCase
from xml.etree import ElementTree as E
from phoneflow.adapters import social_private_native as native
from phoneflow import social_media_reply as media
from test_social_private_native import n,TARGET
from test_m83_inbox_return import scene

PKG=native.DOUYIN.package


def chat(w=1080,h=2400):
    tree,_,_,title,_=scene(w,h,"v5d")
    title.set("text",TARGET)
    block=next(a for a in tree.iter("node") if native.rid(a)=="v5d")
    return tree,block


def bubble(parent,text,y,*,avatar=True,owner=False,w=1080,offset=0,height=107):
    def box(l,t,r,b):
        a=[round(x*w/1080) for x in (l,t,r,b)]
        return "[{},{}][{},{}]".format(*a)
    def add(p,typ,rect,text="",desc="",click=False):
        return n(p,PKG,"android.widget."+typ,rect,text=text,desc=desc,click=click)
    row=add(parent,"ViewGroup",box(0,y,1080,y+height))
    if avatar:
        x=945 if owner else 36
        add(row,"Button",box(x,y,x+99,y+99),desc=("operator" if owner else TARGET)+"的头像",click=True)
    width=72+len(text)*32
    x=(921-width if owner else 159)+offset
    rect=box(x,y,x+width,y+height)
    add(row,"View",rect).set("long-clickable","true")
    add(row,"View",rect)
    add(row,"View",rect)
    add(row,"ImageView",rect,desc="图片")
    add(row,"TextView",box(x+36,y+24,x+width-36,y+height-24),desc=text)
    return row


def messages(tree):
    return native.observed_rows(tree,TARGET,native.DOUYIN)[0]


class Product(TestCase):
    def test_two_followups_after_evidenced_receipt(self):
        tree,block=chat()
        bubble(block,"earlier reply",350,owner=True)
        bubble(block,"hello",615)
        prior=media.signature(messages(tree))
        bubble(block,"previous",850,owner=True,height=168)
        bubble(block,"one",1100)
        bubble(block,"next",1217,avatar=False)
        rows=messages(tree)
        self.assertEqual([r["text"] for r in media.current_turn(rows)],["one","next"])
        self.assertEqual(media.receipt_index(media.signature(rows),prior,"previous"),2)
    def test_operator_chain_is_not_inbound(self):
        tree,block=chat()
        bubble(block,"hello",350,owner=True)
        bubble(block,"second",467,avatar=False,owner=True)
        self.assertEqual([r["actor"] for r in messages(tree)],["operator","operator"])


class Compatibility(TestCase):
    def test_last_message_cropped_by_focused_owned_editor(self):
        tree,block=chat()
        bubble(block,"one",350)
        row=bubble(block,"next",467,avatar=False)
        saved=media.signature(messages(tree))
        for node in (row,*row):
            rect=native.bounds(node)
            node.set("bounds",f"[{rect[0]},{rect[1]}][{rect[2]},541]")
        # Use a full-height list with the same 33px crop at its bottom.
        for node in block.iter("node"):
            if node is block:continue
            l,t,r,b=native.bounds(node)
            dy=native.bounds(block)[3]-541
            node.set("bounds",f"[{l},{t+dy}][{r},{b+dy}]")
        self.assertEqual(messages(tree)[-1]["actor"],"unknown")
        ed=next(n for n in tree.iter("node") if native.cls(n)=="EditText")
        ed.attrib.update({"focused":"true","showing-hint-text":"false","text":"draft"})
        self.assertEqual(media.signature(messages(tree)),saved)
        row[-1].set("content-desc","another")
        self.assertNotEqual(media.signature(messages(tree)),saved)
    def test_scales_and_multiline(self):
        for w,h in ((720,1600),(1080,2400),(1216,2688),(1440,3040)):
            tree,block=chat(w,h)
            bubble(block,"start",640,w=w)
            bubble(block,"longer",757,avatar=False,w=w,height=168)
            bubble(block,"end",935,avatar=False,w=w)
            self.assertEqual([r["actor"] for r in messages(tree)],["customer"]*3)
    def test_missing_avatar_on_first_bubble_or_gap(self):
        tree,block=chat()
        bubble(block,"start",640,avatar=False)
        bubble(block,"real",800)
        bubble(block,"gap",1000,avatar=False)
        self.assertEqual([r["actor"] for r in messages(tree)],["unknown","customer","unknown"])


class Counterexamples(TestCase):
    def test_unknown_element_breaks_group(self):
        for mode in ("other","click","another","foreign","nohold","side","padding","hidden"):
            tree,block=chat()
            bubble(block,"hello",350)
            row=bubble(block,"item",467,avatar=False,owner=mode=="side",offset=22 if mode=="padding" else 0)
            if mode=="other":row[1].set("class","android.widget.Button")
            if mode=="click":row[0].set("clickable","true")
            if mode=="another":E.SubElement(row,"node",dict(row[-1].attrib))
            if mode=="foreign":row[-1].set("package","another.package")
            if mode=="nohold":row[0].set("long-clickable","false")
            if mode=="hidden":row[0].set("visible-to-user","false")
            bubble(block,"last",584,avatar=False)
            self.assertEqual([r["actor"] for r in messages(tree)],["customer","unknown","unknown"],mode)
    def test_app_notice_resets_anchor(self):
        tree,block=chat()
        bubble(block,"hello",350)
        n(block,PKG,"android.widget.ViewGroup","[0,457][1080,466]")
        bubble(block,"item",467,avatar=False)
        self.assertEqual(messages(tree)[-1]["actor"],"unknown")
