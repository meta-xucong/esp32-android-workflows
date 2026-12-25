"""Synthetic contracts only; not proof of Douyin's actual current UI markup."""
import unittest
from xml.etree import ElementTree as E
from phoneflow.adapters.douyin_private import inbox_rows,conversation,PACKAGE
from phoneflow.publishing import TargetUnavailable


def node(parent,cls,region,text='',desc='',click=False):
    return E.SubElement(parent,'node',{'package':PACKAGE,'class':'android.widget.'+cls,'bounds':region,
        'text':text,'content-desc':desc,'clickable':str(click).lower(),'enabled':'true'})


def base(title):
    root=E.Element('hierarchy'); phone=node(root,'FrameLayout','[0,0][1000,2000]')
    node(phone,'TextView','[300,100][700,180]',title)
    return root,phone


def list_tree(duplicate=False):
    root,phone=base('消息'); view=node(phone,'RecyclerView','[0,220][1000,1800]')
    for idx,name in enumerate(['测试朋友','其他人']+(['测试朋友'] if duplicate else [])):
        top=250+200*idx
        r=node(view,'LinearLayout',f'[0,{top}][1000,{top+160}]',click=True)
        node(r,'TextView',f'[120,{top+10}][700,{top+60}]',name)
        node(r,'TextView',f'[120,{top+70}][900,{top+130}]','测试朋友' if name=='其他人' else '预览')
        node(r,'View',f'[900,{top+20}][970,{top+70}]',desc='2条未读消息')
    return root

class PrivateCandidateTests(unittest.TestCase):
    def test_scope_and_exact_title_not_preview(self):
        rows=inbox_rows(list_tree(),['测试朋友'])
        self.assertEqual([(r.name,r.unread) for r in rows],[('测试朋友',2)])
        self.assertEqual(inbox_rows(list_tree(True),['测试朋友']),[])
        with self.assertRaises(TargetUnavailable):inbox_rows(list_tree(),[])
    def test_share_picker_not_messages(self):
        root=list_tree();node(root[0],'TextView','[0,20][300,80]','分享给')
        with self.assertRaises(TargetUnavailable):inbox_rows(root,['测试朋友'])
    def test_explicit_directions_and_gap(self):
        root,phone=base('测试朋友');view=node(phone,'RecyclerView','[0,200][1000,1600]')
        node(phone,'EditText','[100,1600][850,1750]')
        r=node(view,'LinearLayout','[0,300][1000,500]');node(r,'TextView','[50,350][600,450]',desc='对方发送：你好')
        r=node(view,'LinearLayout','[0,510][1000,700]');node(r,'TextView','[400,550][900,650]',desc='我发送：你好呀')
        r=node(view,'LinearLayout','[0,720][1000,840]');node(r,'TextView','[50,740][500,820]','无发送人标签')
        c=conversation(root,'测试朋友')
        self.assertEqual([m['actor'] for m in c['messages']],['customer','operator']);self.assertEqual(c['unclassified_rows'],1)
        with self.assertRaises(TargetUnavailable):conversation(root,'另一个人')

    def test_xhs_package_and_probe_isolation(self):
        from phoneflow.adapters import xhs_private
        root=list_tree()
        with self.assertRaises(TargetUnavailable):xhs_private.inbox_rows(root,['测试朋友'])
        for n in root.iter('node'):n.set('package',xhs_private.PACKAGE)
        self.assertEqual([r.name for r in xhs_private.inbox_rows(root,['测试朋友'])],['测试朋友'])
        with self.assertRaises(TargetUnavailable):inbox_rows(root,['测试朋友'])

    def test_probe_only_reads_and_refuses_wrong_app(self):
        from unittest.mock import Mock,patch
        from contextlib import nullcontext
        from phoneflow.social_private_probe import inspect
        phone=Mock();phone.layout.return_value=list_tree()
        app=Mock();app.access.target.return_value=nullcontext((phone,{'stable':True}))
        with patch('phoneflow.device.screen.read_screen',return_value=Mock(status='ready')):
            result=inspect(app,'douyin','lab','inbox',['测试朋友'])
        self.assertEqual(result['items'],[{'name':'测试朋友','unread':2}]);self.assertTrue(result['not_verified_unread_total'])
        phone.require_focus.assert_called_once_with(PACKAGE)
        phone.tap.assert_not_called();phone.text.assert_not_called();phone.key.assert_not_called();phone.start.assert_not_called()
