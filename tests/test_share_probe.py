import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch
from types import SimpleNamespace
from phoneflow import share_probe as share
from phoneflow.publishing import TargetUnavailable
from phoneflow.device.android import LayoutUnavailable


def tree(package,items):
    root=ET.Element("hierarchy")
    frame=ET.SubElement(root,"node",{"bounds":"[0,0][1000,2000]","package":package})
    for name,box,click in items:
        ET.SubElement(frame,"node",{"bounds":box,"package":package,"content-desc":name,
                                     "clickable":str(click).lower(),"enabled":"true"})
    return root

class Phone:
    def __init__(self,*pages):
        self.pages=iter(pages);self.taps=[];self.keys=[]
    def tap(self,*pt):self.taps.append(pt)
    def key(self,name):self.keys.append(name)
    def pause(self,s):pass
    def layout(self):return next(self.pages)

class ShareProbeTests(unittest.TestCase):
    def test_douyin_hid_late_panel_reads_again_without_repeating_share(self):
        pkg=share.APPS["douyin"][1]
        detail=tree(pkg,[("转发","[800,700][900,800]",True)])
        panel=tree(pkg,[(word,"[30,900][400,980]",True) for word in ("分享给","分享链接","私信","取消")])
        phone=Phone(detail,panel);phone.hid=True
        self.assertIs(share.reveal_panel(phone,"douyin",detail),panel)
        self.assertEqual(phone.taps,[(850,750)])
        phone=Phone(detail,detail,panel);phone.hid=True
        with self.assertRaises(LayoutUnavailable):share.reveal_panel(phone,"douyin",detail)
        self.assertEqual(phone.taps,[(850,750)])
        self.assertEqual(phone.keys,[])

    def test_control_and_panel_reject_similar_body_or_unknown_state(self):
        package=share.APPS["xhs"][1]
        page=tree(package,[
            ("分享攻略","[700,200][800,300]",True)])
        with self.assertRaises(TargetUnavailable):share.point(page,package,"xhs")
        page=tree(package,[("分享按钮","[700,200][800,300]",True),
                           ("分享按钮","[800,400][900,500]",True)])
        with self.assertRaises(TargetUnavailable):share.point(page,package,"xhs")
        self.assertFalse(share.panel(tree(package,[("复制链接","[0,900][100,1000]",True)]),package))

    def test_open_cancel_no_destination_tap(self):
        package=share.APPS["xhs"][1]
        original=tree(package,[("分享按钮","[700,200][800,300]",True)])
        panel=tree(package,[("复制链接","[0,900][100,1000]",True),("微信好友","[200,900][300,1000]",True)])
        phone=Phone(original,panel,original)
        details=[]
        app=SimpleNamespace(phone=phone,address_post=lambda t,**kw:None,verified_detail=lambda t:(details.append(t) or phone.layout(),None),comment_detail=lambda t:details.append(t))
        with patch.object(share,"verify") as verify:
            result=share.exercise(app,"xhs",{"ref":"fixed","title":"public caption"})
        self.assertEqual(result,{"opened":True,"cancelled":True,"same_work":True,"sent":False,"copied":False})
        self.assertEqual(phone.taps,[(750,250)])
        self.assertEqual(phone.keys,["BACK"])
        self.assertEqual(len(details),2)

    def test_unknown_panel_no_other_gesture(self):
        package=share.APPS["xhs"][1]
        phone=Phone(tree(package,[("分享按钮","[700,200][800,300]",True)]),tree(package,[]))
        with patch.object(share,"verify"):
            with self.assertRaises(LayoutUnavailable):
                share.exercise(SimpleNamespace(phone=phone,address_post=lambda t,**kw:None,verified_detail=lambda t:(phone.layout(),None),comment_detail=lambda t:None),"xhs",{"title":"test"})
        self.assertEqual(len(phone.taps),1)
        self.assertEqual(phone.keys,[])
