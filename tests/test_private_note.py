import unittest
from unittest.mock import Mock
from xml.etree import ElementTree as ET
from phoneflow.adapters.private_note import prepare
from phoneflow.publishing import TargetUnavailable

PACKAGE="com.ss.android.ugc.aweme"
def tree(name="测试联系人",text="ESP32芯片测试",enabled="true",duplicate=False):
    root=ET.Element("hierarchy")
    base=ET.SubElement(root,"node",{"bounds":"[0,0][1000,2000]"})
    ET.SubElement(base,"node",{"package":PACKAGE,"text":name,"class":"android.widget.TextView","bounds":"[300,100][600,180]"})
    ET.SubElement(base,"node",{"package":PACKAGE,"text":text,"class":"android.widget.EditText","focused":"true","bounds":"[90,1200][800,1350]"})
    for _ in range(2 if duplicate else 1):
        ET.SubElement(base,"node",{"package":PACKAGE,"content-desc":"发送","class":"android.widget.ImageView","clickable":"true","enabled":enabled,"bounds":"[850,1200][970,1350]"})
    return root

class PrivateNoteTests(unittest.TestCase):
    def test_only_exact_prepared_recipient_and_text(self):
        p=Mock();p.layout.return_value=tree()
        submit=prepare(p,PACKAGE,recipient="测试联系人",text="ESP32芯片测试")
        p.tap.assert_not_called();submit();p.tap.assert_called_once_with(910,1275)
        for t in (tree(name="其他人"),tree(text="另一条草稿"),tree(enabled="false"),tree(duplicate=True)):
            p.tap.reset_mock();p.layout.return_value=t
            with self.assertRaises(TargetUnavailable):prepare(p,PACKAGE,recipient="测试联系人",text="ESP32芯片测试")
            p.tap.assert_not_called()


    def test_changed_note_or_recipient_after_prepare_does_not_submit(self):
        for changed in (tree(name="其他人"),tree(text="另一条草稿"),tree(duplicate=True)):
            p=Mock();p.layout.side_effect=[tree(),changed]
            submit=prepare(p,PACKAGE,recipient="测试联系人",text="ESP32芯片测试")
            with self.assertRaises(TargetUnavailable):submit()
            p.tap.assert_not_called()
