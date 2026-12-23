import unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace
from contextlib import contextmanager
from xml.etree import ElementTree as ET
from phoneflow.adapters.douyin_live import Douyin
from phoneflow.adapters.xhs_live import Xiaohongshu
from phoneflow.adapters import douyin_ui as dy,xhs_ui as xhs
from phoneflow.adapters.composer import title_matches
from phoneflow.adapters.cards import NoteUnavailable
from phoneflow.device.android import LayoutUnavailable
from phoneflow.device.commands import Control
from phoneflow.console.access import AccessError
from phoneflow.console import wechat_inbox as wx


def tree(nodes='',package=''):
    return ET.fromstring(f'<hierarchy><node package="{package}" bounds="[0,0][1000,2000]">{nodes}</node></hierarchy>')


class PlatformM25(unittest.TestCase):
    def phone(self,view):
        p=Mock();p.control=Control();p.layout.return_value=view;return p

    def test_foreign_foreground_is_error_not_zero_search_or_comment(self):
        for cls in (Douyin,Xiaohongshu):
            p=self.phone(tree(package='com.android.dialer'));app=cls(p,{})
            with self.assertRaises(LayoutUnavailable):app.read_list()
            with self.assertRaises(LayoutUnavailable):app.read_panel()
            self.assertIsNone(app.visible);p.tap.assert_not_called()

    def test_full_caption_not_twelve_char_prefix(self):
        self.assertFalse(title_matches('abcdefghijklm-原作品','abcdefghijklm-其他作品'))
        self.assertFalse(title_matches('abcdefghijklm-原作品','abcdefghijklm…'))
        self.assertTrue(title_matches('准确标题','准确标题和后续内容'))

    def test_ref_alone_cannot_override_supplied_identity(self):
        for cls in (Douyin,Xiaohongshu):
            p=self.phone(tree(package=cls.package));app=cls(p,{})
            app.position=1;app.ambiguous=set();app.legacy={};app.visible={'ref':({'ref':'ref','title':'original','author_name':'A'},(1,2))}
            with self.assertRaises(NoteUnavailable):app.select(SimpleNamespace(item={'ref':'ref','title':'other','author_name':'A','screen':1,'search_screens':1,'keyword':'k'},attempt=1),'ref')
            p.tap.assert_not_called()

    def test_ambiguous_douyin_controls_not_last_wins(self):
        rows='<node text="@demo" bounds="[20,1000][200,1100]"/><node text="内容" resource-id="x:id/desc" bounds="[20,1100][300,1200]"/><node clickable="true" content-desc="评论1" bounds="[850,800][950,900]"/><node clickable="true" content-desc="评论2" bounds="[850,950][950,1050]"/><node text="no bounds"/>'
        data,panel=dy.feed(tree(rows,Douyin.package));self.assertEqual(data['title'],'内容');self.assertIsNone(panel);self.assertIsNone(data['comments_total'])
        self.assertEqual(dy.feed(tree(rows+'<node text="另一作品" resource-id="x:id/desc" bounds="[30,1300][400,1400]"/>',Douyin.package))[0]['title'],'')

    def test_xhs_ambiguous_comment_and_author(self):
        rows='<node clickable="true" content-desc="作者：A" bounds="[20,100][100,180]"/><node clickable="true" content-desc="评论1" bounds="[850,1700][950,1800]"/><node clickable="true" content-desc="评论2" bounds="[850,1850][950,1950]"/>'
        view=tree(rows,Xiaohongshu.package);prof,panel,total,video=xhs.detail(view,'A');self.assertTrue(video);self.assertIsNone(panel);self.assertIsNone(total)
        self.assertTrue(xhs.video_author_matches(view,'A'));self.assertFalse(xhs.video_author_matches(view,'B'))

    def test_lock_preparation_releases_lease_and_reuses_existing_challenge(self):
        phone=Mock();active=[];binding={'id':'dummy'};app=Mock()
        @contextmanager
        def lease(*a,**k):
            active.append(True)
            try:yield phone,binding
            finally:active.pop()
        app.access.target.side_effect=lease
        def ready(*a):self.assertFalse(active);raise AccessError('locked','test','challenge')
        app.access.ready.side_effect=ready
        with patch.object(wx.wechat_inbox,'identity',return_value='ident'),patch('phoneflow.device.screen.read_screen',return_value=SimpleNamespace(status='locked')):
            with self.assertRaises(AccessError) as e:
                with wx.media_target(app,'lab',binding,'ident',{},60):self.fail('unexpected capture')
        self.assertEqual(e.exception.token,'challenge');app.access.ready.assert_called_once();self.assertFalse(active)

    def test_ready_media_has_no_extra_preparation(self):
        phone=Mock();binding={'id':'dummy'};app=Mock()
        @contextmanager
        def lease(*a,**k):yield phone,binding
        app.access.target.side_effect=lease
        with patch.object(wx.wechat_inbox,'identity',return_value='ident'),patch('phoneflow.device.screen.read_screen',return_value=SimpleNamespace(status='ready')):
            with wx.media_target(app,'lab',binding,'ident',{},60) as found:self.assertIs(found,phone)
        app.access.ready.assert_not_called();app.access.target.assert_called_once()

    def test_browse_time_includes_dwell_and_restores_parent_budget(self):
        phone=self.phone(tree(package=Douyin.package));app=Douyin(phone,{})
        app.open_feed=Mock();phone.pause=phone.control.pause
        original=phone.control.deadline
        data=app.browse(None,count=10,seconds=.02,dwell_ms=500,match="城市")
        self.assertEqual(data["visited"],1);self.assertEqual(phone.control.deadline,original)
        phone.layout.assert_not_called();phone.swipe.assert_not_called()

    def test_partial_panel_read_never_backs_out_of_unknown_screen(self):
        for cls in (Douyin,Xiaohongshu):
            p=self.phone(tree(package=cls.package));app=cls(p,{});app.position=3;app.visible={"old":1}
            post={"ref":"p","platform":"douyin" if cls is Douyin else "xhs","comment_limit":3,"comments_total":10}
            def interrupted(a,b,**kw):b["comment_stop"]="error";return [{"id":"1","text":"保留"}]
            module="phoneflow.adapters.douyin_live" if cls is Douyin else "phoneflow.adapters.xhs_live"
            with patch(module+".scan",side_effect=interrupted):
                rows=app.read_comments(post,(99,99),1) if cls is Douyin else app.read_comments(post,(99,99),10,True,1)
            self.assertEqual(len(rows),1);self.assertEqual(app.position,0);self.assertIsNone(app.visible)
            p.key.assert_not_called()

    def test_creator_discovery_capability_requires_exact_public_account(self):
        from phoneflow.adapters.cards import addressable
        target={"platform":"douyin","ref":"p","title":"原题目","author_name":"A","origin":"creator","author_ref":"account","search_screens":2}
        self.assertTrue(addressable(target));self.assertFalse(addressable({**target,"author_ref":None}))
        self.assertFalse(addressable({**target,"origin":"feed"}));self.assertTrue(addressable({**target,"origin":"search","keyword":"主题"}))

    def test_creator_known_account_search_and_duplicate_disambiguation(self):
        from phoneflow.adapters.douyin_discovery import Discovery
        page=tree('<node resource-id="a:id/text1" text="用户" bounds="[20,60][90,110]"/>',Douyin.package)
        rows=tree('<node class="RecyclerView" bounds="[0,200][1000,1200]"><node bounds="[0,200][1000,500]"><node text="抖音号：id_other"/></node><node bounds="[0,500][1000,900]"><node text="抖音号：id_exact"/></node></node>',Douyin.package)
        profile=tree('<node text="抖音号：id_exact"/>',Douyin.package)
        phone=self.phone(page);phone.layout.side_effect=[page,rows,profile];app=Douyin(phone,{});app.open_search=Mock();discovery=Discovery(app)
        with patch.object(discovery,"names",return_value=[(350,300),(350,620)]):
            actual,account=discovery.profile("同名","id_exact",1)
        self.assertIs(actual,profile);self.assertEqual(account,"id_exact");app.open_search.assert_called_once_with("id_exact")
        self.assertEqual(phone.tap.call_args_list[-1].args,(350,620))
        self.assertEqual(Discovery.account_points(rows,[(350,300),(350,620)],"missing"),[])
