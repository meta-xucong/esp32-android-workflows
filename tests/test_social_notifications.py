"""Observed native notice headings; no fabricated nonempty comment identity."""
import unittest
from unittest.mock import Mock,patch
from pathlib import Path
from types import SimpleNamespace
from contextlib import nullcontext
from xml.etree import ElementTree as E
from phoneflow import social_notifications as n
from phoneflow.adapters.social_identity import ContactProof
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import n as node,native_inbox,TARGET
from phoneflow import social_private_once as once

def notification(platform,empty=True):
    pkg=n.native.SPECS[platform].package;t=E.Element('hierarchy');r=node(t,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
    if platform=='xhs':
        node(r,pkg,'android.widget.TextView','[432,149][784,208]',text='收到的评论和@')
        if empty:
            v=node(r,pkg,'androidx.recyclerview.widget.RecyclerView','[0,250][1216,2360]')
            node(v,pkg,'android.widget.TextView','[272,917][944,966]',text='暂无消息，多发笔记可以收获评论～')
    else:
        node(r,pkg,'android.widget.TextView','[289,130][493,200]','text1','互动消息')
        node(r,pkg,'android.widget.TextView','[749,130][1004,200]','text1','新关注我的')
        if empty:
            node(r,pkg,'android.widget.TextView','[353,968][863,1038]','tv_title','你还没有收到互动消息')
            node(r,pkg,'android.widget.TextView','[353,1074][863,1131]','tv_desc','赶快去和朋友互动起来吧')
    return t,r

def inbox(platform):
    pkg=n.native.SPECS[platform].package;t,p,v,row=native_inbox(pkg)
    if platform=='xhs':
        for i,word in enumerate(('赞和收藏','新增关注','评论和@')):
            item=node(p,pkg,'android.view.ViewGroup',f'[{100+i*370},330][{360+i*370},575]',click=True)
            node(item,pkg,'android.widget.TextView',f'[{145+i*370},498][{329+i*370},550]',text=word)
    else:
        btn=node(v,pkg,'android.widget.Button','[0,681][1216,896]',desc='互动消息,没有新通知',click=True)
        node(btn,pkg,'android.widget.TextView','[258,720][458,785]',text='互动消息')
    return t

class NotificationTests(unittest.TestCase):
    def test_both_observed_empty_states_and_mixed_nonempty(self):
        for platform in n.ACTIVITY:
            with self.subTest(platform=platform):
                empty,_=notification(platform)
                self.assertEqual(n.classify(empty,platform,(b'0',n.ACTIVITY[platform]))['count'],0)
                loaded,r=notification(platform,False)
                node(r,n.native.SPECS[platform].package,'android.widget.TextView','[100,800][900,900]',text='fixture notice')
                result=n.classify(loaded,platform,(b'0',n.ACTIVITY[platform]))
                self.assertEqual(result['status'],'needs_review');self.assertIsNone(result['count'])
                with self.assertRaises(TargetUnavailable):n.classify(empty,platform,(b'0',b'unknown'))
                empty,r=notification(platform)
                v=node(r,n.native.SPECS[platform].package,'androidx.recyclerview.widget.RecyclerView','[0,250][1216,2360]')
                node(v,n.native.SPECS[platform].package,'android.widget.TextView','[100,800][900,900]',text='fixture notice')
                self.assertEqual(n.classify(empty,platform,(b'0',n.ACTIVITY[platform]))['status'],'needs_review')
    def test_visible_nonempty_preview_has_no_reply_identity_or_count(self):
        for platform in n.ACTIVITY:
            root,r=notification(platform,False);pkg=n.native.SPECS[platform].package
            box=node(r,pkg,'androidx.recyclerview.widget.RecyclerView','[0,250][1216,2360]')
            row=node(box,pkg,'android.widget.LinearLayout','[0,300][1216,500]')
            node(row,pkg,'android.widget.TextView','[100,350][900,400]',text='synthetic comment notification')
            value=n.classify(root,platform,(b'0',n.ACTIVITY[platform]))
            self.assertEqual(value['visible_preview'],['synthetic comment notification'])
            self.assertIsNone(value['count']);self.assertEqual(value['status'],'needs_review')
            self.assertNotIn('comment_id',value)
            self.assertTrue(value['requires_original_confirmation'])

    def test_entry_requires_exact_system_controls(self):
        for platform in n.ACTIVITY:
            t=inbox(platform);self.assertTrue(n.entry_point(t,platform))
            self.assertRaises(TargetUnavailable,n.entry_point,notification(platform)[0],platform)

    @patch('phoneflow.social_notifications.native.require_ready')
    @patch('phoneflow.social_notifications.once.contacts')
    @patch('phoneflow.social_notifications.native.own_inbox')
    @patch('phoneflow.social_notifications.once.session')
    def test_read_only_scan_returns_original_message_list(self,session,own,contacts,ready):
        for platform in n.ACTIVITY:
            binding={'device_id':'offline','revision':'rev','stable':True};phone=Mock();start=inbox(platform)
            phone.layout.side_effect=[notification(platform)[0],start]
            phone.focused_component.return_value=(b'0',n.ACTIVITY[platform])
            own.return_value=('own',start)
            contacts.return_value=[once.Contact(platform,'offline','rev','own','peer',TARGET,'lab')]
            session.return_value=nullcontext((phone,binding,Mock()))
            report=n.scan(SimpleNamespace(work=Path('.')),platform,'lab')
            self.assertEqual((report['status'],report['returned_to_inbox']),('empty',True))
            self.assertEqual((report['platform'],report['device'],report['account_ref'],report['binding_revision'],report['device_id']),(platform,'lab','own','rev','offline'))
            phone.tap.assert_called_once_with(*n.entry_point(start,platform));phone.key.assert_called_once_with('BACK')
