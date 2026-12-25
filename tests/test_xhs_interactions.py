import unittest
import xml.etree.ElementTree as ET
from phoneflow.adapters.xhs_interactions import candidate,hollow
from phoneflow.publishing import TargetUnavailable


def view(desc,selected="false",checked="false"):
    root=ET.Element("hierarchy")
    base=ET.SubElement(root,"node",{"bounds":"[0,0][1000,2000]"})
    ET.SubElement(base,"node",{"package":"com.xingin.xhs","bounds":"[440,1850][670,2000]","class":"android.widget.Button",
         "content-desc":desc,"clickable":"true","selected":selected,"checked":checked})
    return root

class XhsLikeTests(unittest.TestCase):
    def test_positive_control_only(self):
        self.assertIsNotNone(candidate(view("点赞 19556")))
        for tree in (view("点赞 19556","true"),view("取消点赞"),view("收藏 19556")):
            with self.assertRaises(TargetUnavailable):candidate(tree)
    def test_like_rechecks_exact_post_and_inactive_state_before_tap(self):
        from unittest.mock import Mock
        from phoneflow.adapters.xhs_interactions import Likes
        app=Mock()
        target={"platform":"xhs","keyword":"word","ref":"ref","author_name":"person","title":"title","search_screens":1}
        for changed in (TargetUnavailable(),(view("取消点赞"),None)):
            app.reset_mock();app.verified_detail.side_effect=[(view("未点赞，点赞 10"),None),changed]
            dispatch=Likes(app).prepare(None,target=target)
            with self.assertRaises(TargetUnavailable):dispatch()
            app.phone.tap.assert_not_called()

    def test_hollow_icon_and_red_are_distinct(self):
        w,h=100,100;data=bytearray(bytes((17,17,17,255))*(w*h))
        box=(0,0,85,100);iw=round(85*.55);cx=round(iw*.48);cy=50
        for y in range(100):
            for x in range(100):
                rad=((x-cx)**2+(y-cy)**2)**.5
                if 15<=rad<=19:
                    i=(y*w+x)*4;data[i:i+4]=bytes((190,190,190,255))
        self.assertTrue(hollow(w,h,data,box))
        for y in range(40,60):
            for x in range(15,30):
                i=(y*w+x)*4;data[i:i+4]=bytes((35,40,200,255))
        self.assertFalse(hollow(w,h,data,box))

class XhsSplitCaptionTests(unittest.TestCase):
    def test_short_headline_and_body_verify_exact_card_prefix(self):
        from unittest.mock import Mock,patch
        from phoneflow.adapters.xhs_live import Xiaohongshu
        package="com.xingin.xhs"
        def tree(body):
            root=ET.Element("hierarchy")
            b=ET.SubElement(root,"node",{"bounds":"[0,0][1000,2000]"})
            ET.SubElement(b,"node",{"package":package,"text":"作者甲","bounds":"[100,100][250,150]"})
            ET.SubElement(b,"node",{"package":package,"text":"风景好看","bounds":"[40,1300][950,1380]"})
            ET.SubElement(b,"node",{"package":package,"text":body,"bounds":"[40,1410][950,1700]"})
            return root
        phone=Mock();app=Xiaohongshu(phone,{});app.width=1000;app.height=2000
        target={"author_name":"作者甲","title":"风景好看 这是实际原文以及唯一完整的标题"}
        with patch("phoneflow.adapters.xhs_live.ui.detail",return_value=((1,2),(3,4),None,False)):
            phone.layout.return_value=tree("这是实际原文以及唯一完整的标题 后面更多正文")
            nodes,panel=app.comment_detail(target)
            self.assertEqual(panel,(3,4));phone.swipe.assert_not_called()
            phone.layout.return_value=tree("这是实际原文以及完全不同的另一条")
            with self.assertRaises(TargetUnavailable):app.comment_detail(target)
            phone.swipe.assert_not_called()

    def test_notification_offer_only_cancel_and_only_once_in_search(self):
        from unittest.mock import Mock
        from phoneflow.adapters.xhs_live import Xiaohongshu
        root=ET.Element("hierarchy");base=ET.SubElement(root,"node",{"bounds":"[0,0][1000,2000]"})
        for word,clickable in (("允许通知",False),("打开推送通知",False),("及时收到你更多感兴趣的内容",False),("取消",True),("确认",True)):
            ET.SubElement(base,"node",{"package":"com.xingin.xhs","text":word,"clickable":str(clickable).lower(),
                                       "bounds":"[100,100][200,200]" if word=="取消" else "[700,100][900,200]"})
        phone=Mock();app=Xiaohongshu(phone,{})
        self.assertIs(app.address_tree(root),phone.layout.return_value)
        phone.tap.assert_called_once_with(150,150)
        self.assertIs(app.address_tree(root),root)
        phone.tap.assert_called_once()
