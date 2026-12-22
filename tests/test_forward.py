import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest.mock import patch
from phoneflow.adapters import forward as f
from phoneflow import share_probe
from phoneflow.publishing import TargetUnavailable
from phoneflow.device.android import LayoutUnavailable

P="com.ss.android.ugc.aweme"
X="com.xingin.xhs"

def node(parent,package,k,box,word="",click=False):
    return ET.SubElement(parent,"node",{"package":package,"class":"android.widget."+k,"bounds":box,
                                       "text":word,"clickable":str(click).lower(),"enabled":"true"})

def base(package):
    root=ET.Element("hierarchy")
    return root,node(root,package,"FrameLayout","[0,0][1000,2000]")

def panel(package):
    root,frame=base(package)
    n=node(frame,package,"ViewGroup","[100,1500][300,1750]",click=True)
    node(n,package,"TextView","[120,1670][280,1730]","私信" if package==P else "私信好友")
    return root

def picker(package,names):
    root,frame=base(package)
    node(frame,package,"EditText","[100,250][900,340]","搜索",True)
    if package==X: node(frame,package,"TextView","[5,80][100,135]","取消",True)
    for i,name in enumerate(names):
        top=500+i*180
        row=node(frame,package,"ViewGroup" if package==P else "RelativeLayout",f"[0,{top}][1000,{top+160}]",click=True)
        node(row,package,"TextView",f"[220,{top+20}][520,{top+100}]",name)
        if package==P:
            button=node(row,package,"LinearLayout",f"[800,{top+35}][970,{top+115}]",click=True)
            node(button,package,"TextView",f"[820,{top+50}][950,{top+100}]","分享")
    return root

def confirm(name,package=X,heading="发送给："):
    root,frame=base(package)
    dialog=node(frame,package,"LinearLayout","[180,650][820,1230]")
    node(dialog,package,"TextView","[200,680][500,740]",heading)
    node(dialog,package,"TextView","[210,760][500,830]",name)
    node(dialog,package,"Button","[560,1080][790,1170]","发送",True)
    return root

class Phone:
    def __init__(self,*pages):self.pages=iter(pages);self.taps=[]
    def layout(self):return next(self.pages)
    def tap(self,*pt):self.taps.append(pt)
    def pause(self,_):pass

class ForwardTests(unittest.TestCase):
    def test_douyin_click_is_deferred_and_bound_to_exact_row(self):
        phone=Phone(picker(P,["同名带尾巴","测试联系人"]))
        adapter=f.Forward(SimpleNamespace(phone=phone),"douyin",P)
        with patch.object(share_probe,"open_panel",return_value=panel(P)):
            send=adapter.prepare(None,target={"platform":"douyin"},recipient="测试联系人")
        self.assertEqual(phone.taps,[(200,1625)])
        send()
        self.assertEqual(phone.taps,[(200,1625),(885,755)])
    def test_search_and_duplicates_not_clickable(self):
        phone=Phone(picker(P,["无匹配"]),picker(P,["测试联系人","测试联系人"]))
        adapter=f.Forward(SimpleNamespace(phone=phone),"douyin",P)
        with patch.object(share_probe,"open_panel",return_value=panel(P)),patch.object(f,"prepare_text",return_value=lambda:None):
            with self.assertRaises(TargetUnavailable):
                adapter.prepare(None,target={"platform":"douyin"},recipient="测试联系人")
        self.assertEqual(len(phone.taps),2)
    def test_xhs_no_recipient_tap_before_commit_and_named_dialog(self):
        phone=Phone(picker(X,["测试联系人"]),confirm("测试联系人"))
        adapter=f.Forward(SimpleNamespace(phone=phone),"xhs",X)
        with patch.object(share_probe,"open_panel",return_value=panel(X)):
            send=adapter.prepare(None,target={"platform":"xhs"},recipient="测试联系人")
        self.assertEqual(phone.taps,[(200,1625)])
        send()
        self.assertEqual(phone.taps,[(200,1625),(500,580),(675,1125)])
    def test_xhs_unknown_wrong_or_unlabelled_confirmation(self):
        for screen in (confirm("其他人"),confirm("测试联系人",heading="其他标题")):
            with self.subTest(screen=screen):
                phone=Phone(picker(X,["测试联系人"]),screen)
                adapter=f.Forward(SimpleNamespace(phone=phone),"xhs",X)
                with patch.object(share_probe,"open_panel",return_value=panel(X)):
                    send=adapter.prepare(None,target={"platform":"xhs"},recipient="测试联系人")
                with self.assertRaises(TargetUnavailable):send()
                self.assertEqual(len(phone.taps),2)
