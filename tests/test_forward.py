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
    def require_focus(self,_):pass

class ForwardTests(unittest.TestCase):
    def test_current_video_uses_one_exact_recent_contact_at_commit(self):
        target=dict(platform="douyin",ref="item",kind="video",title="test clip",author_name="author",
                    keyword="topic",search_screens=1)
        def recent(*names):
            tree=picker(P,names)
            for n in tree.iter("node"):
                if n.get("text") in names:n.set("resource-id",P+":id/title")
            return tree
        with patch.object(share_probe,"verify",return_value=object()),patch.object(
                share_probe,"reveal_panel",return_value=panel(P)):
            phone=Phone(recent("other","target"))
            fwd=f.Forward(SimpleNamespace(phone=phone),"douyin",P)
            commit=fwd.prepare_current_video(target,"target",object())
            self.assertEqual(phone.taps,[(200,1625)])
            commit()
            with self.assertRaises(TargetUnavailable):commit()
            self.assertEqual(phone.taps,[(200,1625),(885,755)])
            for tree in (recent("target","target"),recent("target2"),picker(P,["target"])):
                phone=Phone(tree)
                commit=f.Forward(SimpleNamespace(phone=phone),"douyin",P).prepare_current_video(
                    target,"target",object())
                with self.assertRaises(TargetUnavailable):commit()
                self.assertEqual(phone.taps,[(200,1625)])
            for bad in ({"kind":"note"},{"platform":"xhs"},{"detail_title":"other clip"}):
                with self.assertRaises(TargetUnavailable):
                    fwd.prepare_current_video({**target,**bad},"target",object())

    def test_xhs_recent_chip_is_exact_and_deferred(self):
        tree=panel(X);frame=tree.find("node")
        strip=node(frame,X,"RecyclerView","[0,1000][1000,1300]")
        wrap=node(strip,X,"Button","[100,1000][280,1300]","test")
        real=node(wrap,X,"ViewGroup","[100,1000][280,1300]",click=True)
        node(real,X,"TextView","[110,1180][270,1240]","test")
        phone=Phone(tree,confirm("test"))
        with patch.object(share_probe,"open_panel",return_value=tree):
            send=f.Forward(SimpleNamespace(phone=phone),"xhs",X).prepare(None,target={"platform":"xhs"},recipient="test")
        self.assertEqual(phone.taps,[])
        send()
        self.assertEqual(phone.taps,[(190,1150),(675,1125)])
        node(strip,X,"Button","[400,1000][580,1300]","test")
        with self.assertRaises(TargetUnavailable):f.xhs_recent(tree,X,"test")

    def test_xhs_inline_confirm_requires_one_recipient_and_blank_note(self):
        root,frame=base(X)
        node(frame,X,"TextView","[400,1100][600,1200]","\u5206\u4eab\u81f3")
        for i,name in enumerate(("test","\u9080\u8bf7\u597d\u53cb")):
            chip=node(frame,X,"Button",f"[{100+i*210},1250][{280+i*210},1500]",name)
            node(chip,X,"TextView",f"[{110+i*210},1400][{270+i*210},1460]",name)
        node(frame,X,"EditText","[60,1530][700,1720]","\u8ddf\u670b\u53cb\u8bf4\u70b9\u4ec0\u4e48\u5427\u2026",True)
        node(frame,X,"TextView","[40,1800][960,1950]","\u53d1\u9001",True)
        self.assertEqual(f.xhs_confirm(root,X,"test"),(500,1875))
        node(frame,X,"Button","[600,1250][780,1500]","other")
        with self.assertRaises(TargetUnavailable):f.xhs_confirm(root,X,"test")
    def test_xhs_note_is_written_and_read_back_before_single_confirm(self):
        def sheet(value):
            root,frame=base(X)
            node(frame,X,"TextView","[400,1100][600,1200]","分享至")
            for i,name in enumerate(("test","邀请好友")):
                chip=node(frame,X,"Button",f"[{100+i*210},1250][{280+i*210},1500]",name)
                node(chip,X,"TextView",f"[{110+i*210},1400][{270+i*210},1460]",name)
            node(frame,X,"EditText","[60,1530][700,1720]",value,True)
            node(frame,X,"TextView","[40,1800][960,1950]","发送",True)
            return root
        note="ESP32芯片测试"
        for actual in (note,"错误备注"):
            phone=Phone(sheet("跟朋友说点什么吧…"),sheet(actual))
            phone.keyboard_visible=lambda:False
            writes=[]
            dispatch=f.Forward(SimpleNamespace(phone=phone),"xhs",X).xhs_dispatch(lambda:(190,1150),"test",note,lambda:writes.append(note))
            if actual==note:
                dispatch()
                self.assertEqual(phone.taps,[(190,1150),(380,1625),(500,1875)])
            else:
                with self.assertRaises(TargetUnavailable):dispatch()
                self.assertEqual(phone.taps,[(190,1150),(380,1625)])
            self.assertEqual(writes,[note])

    def test_duplicate_semantic_wrapper_is_not_a_second_control(self):
        root,frame=base(X)
        wrap=node(frame,X,"Button","[100,1500][300,1750]","\u79c1\u4fe1\u597d\u53cb")
        real=node(wrap,X,"ViewGroup","[100,1500][300,1750]",click=True)
        node(real,X,"TextView","[120,1670][280,1730]","\u79c1\u4fe1\u597d\u53cb")
        self.assertEqual(f.option(root,X,"\u79c1\u4fe1\u597d\u53cb"),(200,1625))
        node(frame,X,"Button","[400,1500][600,1750]","\u79c1\u4fe1\u597d\u53cb")
        with self.assertRaises(TargetUnavailable):f.option(root,X,"\u79c1\u4fe1\u597d\u53cb")
    def test_douyin_click_is_deferred_and_bound_to_exact_row(self):
        phone=Phone(picker(P,["同名带尾巴","测试联系人"]),picker(P,["同名带尾巴","测试联系人"]))
        adapter=f.Forward(SimpleNamespace(phone=phone),"douyin",P)
        with patch.object(share_probe,"open_panel",return_value=panel(P)):
            send=adapter.prepare(None,target={"platform":"douyin"},recipient="测试联系人")
        self.assertEqual(phone.taps,[(200,1625)])
        send()
        self.assertEqual(phone.taps,[(200,1625),(885,755)])
    def test_reordered_douyin_picker_uses_fresh_exact_recipient(self):
        initial=picker(P,["测试联系人","其他人"])
        moved=picker(P,["其他人","测试联系人"])
        phone=Phone(initial,moved)
        with patch.object(share_probe,"open_panel",return_value=panel(P)):
            dispatch=f.Forward(SimpleNamespace(phone=phone),"douyin",P).prepare(None,target={"platform":"douyin"},recipient="测试联系人")
        dispatch()
        self.assertEqual(phone.taps,[(200,1625),(885,755)])

    def test_replaced_or_duplicate_picker_never_uses_old_position(self):
        for pkg,platform in ((P,"douyin"),(X,"xhs")):
            for names in (["其他人"],["测试联系人","测试联系人"]):
                with self.subTest(platform=platform,names=names):
                    phone=Phone(picker(pkg,["测试联系人"]),picker(pkg,names))
                    with patch.object(share_probe,"open_panel",return_value=panel(pkg)):
                        dispatch=f.Forward(SimpleNamespace(phone=phone),platform,pkg).prepare(None,target={"platform":platform},recipient="测试联系人")
                    with self.assertRaises(TargetUnavailable):dispatch()
                    self.assertEqual(phone.taps,[(200,1625)])

    def test_search_and_duplicates_not_clickable(self):
        phone=Phone(picker(P,["无匹配"]),picker(P,["测试联系人","测试联系人"]))
        adapter=f.Forward(SimpleNamespace(phone=phone),"douyin",P)
        with patch.object(share_probe,"open_panel",return_value=panel(P)),patch.object(f,"prepare_text",return_value=lambda:None):
            with self.assertRaises(TargetUnavailable):
                adapter.prepare(None,target={"platform":"douyin"},recipient="测试联系人")
        self.assertEqual(len(phone.taps),2)
    def test_xhs_no_recipient_tap_before_commit_and_named_dialog(self):
        phone=Phone(picker(X,["测试联系人"]),picker(X,["测试联系人"]),confirm("测试联系人"))
        adapter=f.Forward(SimpleNamespace(phone=phone),"xhs",X)
        with patch.object(share_probe,"open_panel",return_value=panel(X)):
            send=adapter.prepare(None,target={"platform":"xhs"},recipient="测试联系人")
        self.assertEqual(phone.taps,[(200,1625)])
        send()
        self.assertEqual(phone.taps,[(200,1625),(500,580),(675,1125)])
    def test_named_dialog_with_second_recipient_is_not_single_target(self):
        root=confirm("测试联系人")
        dialog=root.find("node").find("node")
        node(dialog,X,"TextView","[210,840][500,900]","另外一人")
        with self.assertRaises(TargetUnavailable):f.xhs_confirm(root,X,"测试联系人")

    def test_xhs_unknown_wrong_or_unlabelled_confirmation(self):
        for screen in (confirm("其他人"),confirm("测试联系人",heading="其他标题")):
            with self.subTest(screen=screen):
                phone=Phone(picker(X,["测试联系人"]),picker(X,["测试联系人"]),screen)
                adapter=f.Forward(SimpleNamespace(phone=phone),"xhs",X)
                with patch.object(share_probe,"open_panel",return_value=panel(X)):
                    send=adapter.prepare(None,target={"platform":"xhs"},recipient="测试联系人")
                with self.assertRaises(TargetUnavailable):send()
                self.assertEqual(len(phone.taps),2)
