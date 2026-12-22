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
