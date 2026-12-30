"""Anonymized dual-layer DM headers. No message contents or contact identities."""
from unittest import TestCase
from unittest.mock import Mock
from xml.etree.ElementTree import Element,SubElement
from phoneflow.adapters import social_identity as nav
from tests.test_social_private_native import n


def scene(w=1080,h=2400,version="v6i"):
    root=Element("hierarchy")
    def add(parent,kind,x1,y1,x2,y2,key="",text="",click=False):
        b=f"[{round(w*x1)},{round(h*y1)}][{round(w*x2)},{round(h*y2)}]"
        return n(parent,nav.DOUYIN.package,"android.widget."+kind,b,key,text,click=click)
    p=add(root,"FrameLayout",0,0,1,1)
    add(p,"Button",0,.03,.12,.08,text="消息",click=True)
    bar=add(p,"LinearLayout",0,.04,1,.09)
    cell=add(bar,"FrameLayout",0,.04,.15,.09)
    icon=add(cell,"ImageView",0,.04,.11,.09,click=True)
    add(cell,"TextView",.08,.05,.14,.07,text="1")
    group=add(bar,"FrameLayout",.15,.04,.75,.09)
    avatar=add(group,"ImageView",.16,.04,.25,.09)
    title=add(group,"TextView",.28,.05,.54,.08,"vwp" if version=="v6i" else "vvx","示例")
    add(bar,"Button",.82,.04,1,.09,text="更多",click=True)
    add(p,"RecyclerView",0,.1,1,.88,version)
    add(p,"EditText",.14,.91,.7,.98,"msg_et")
    return root,icon,avatar,title,cell


class Product(TestCase):
    def test_leave_only_foreground_chat_with_inbox_behind(self):
        tree,icon,*_=scene()
        p=Mock(cast_only=True)
        nav.leave_chat(p,"douyin",tree)
        p.tap.assert_called_once_with(*nav.centre(icon))
        p.key.assert_not_called()


class Compatibility(TestCase):
    def test_two_versions_and_screen_sizes(self):
        for w,h,v in ((720,1600,"v6i"),(1216,2688,"v5d"),(1440,3040,"v6i")):
            tree,icon,*_=scene(w,h,v)
            self.assertEqual(nav.douyin_chat_back(tree),nav.centre(icon))

    def test_hover_role_changes_without_changing_the_chat_back_target(self):
        tree,icon,*_=scene()
        pt=nav.douyin_chat_back(tree)
        icon.set("class","android.widget.Button")
        self.assertEqual(nav.douyin_chat_back(tree),pt)
        icon.set("content-desc","通话")
        self.assertIsNone(nav.douyin_chat_back(tree))

    def test_no_cast_retains_previous_key_behavior(self):
        tree,*_=scene()
        p=Mock(cast_only=False)
        nav.leave_chat(p,"douyin",tree)
        p.key.assert_called_once_with("BACK")
        p.tap.assert_not_called()


class Counterexamples(TestCase):
    def test_wrong_header_or_avatar_cannot_turn_into_back(self):
        for i,key,value in [(1,"content-desc","视频通话"),(1,"enabled","false"),
                            (1,"visible-to-user","false"),(1,"package","other"),(3,"resource-id","other"),
                            (2,"bounds","[20,112][122,200]"),(4,"bounds","[30,80][190,216]")]:
            with self.subTest(i=i,key=key):
                values=scene()
                values[i].set(key,value)
                self.assertIsNone(nav.douyin_chat_back(values[0]))

    def test_ambiguous_control_or_missing_composer(self):
        tree,icon,_,_,cell=scene()
        SubElement(cell,"node",icon.attrib)
        self.assertIsNone(nav.douyin_chat_back(tree))
        tree,*_=scene()
        tree[0].remove(tree[0][-1])
        self.assertIsNone(nav.douyin_chat_back(tree))
