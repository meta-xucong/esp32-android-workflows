import unittest
from unittest.mock import Mock,patch
from xml.etree import ElementTree as E
from phoneflow.adapters import social_private_reply as reply
from phoneflow.publishing import TargetUnavailable


def tree(package,text='',recipient='指定测试联系人',message='新询问',verified='stable-id'):
    root=E.Element('hierarchy',{'identity-fixture':verified});base=E.SubElement(root,'node',{'bounds':'[0,0][1000,2000]'})
    def node(parent,cls,area,**kwargs):return E.SubElement(parent,'node',{'package':package,'class':'android.widget.'+cls,'bounds':area,**kwargs})
    node(base,'TextView','[300,100][700,180]',text=recipient)
    view=node(base,'RecyclerView','[0,220][1000,1200]');row=node(view,'LinearLayout','[0,250][1000,460]');node(row,'TextView','[80,300][600,420]',**{'content-desc':'对方发送：'+message})
    node(base,'EditText','[90,1200][800,1350]',text=text,focused='true',enabled='true')
    node(base,'ImageView','[850,1200][970,1350]',**{'content-desc':'发送','clickable':'true','enabled':'true' if text else 'false'})
    return root

class PrivateReplyCandidateTests(unittest.TestCase):
    def args(self):return {'recipient':'指定测试联系人','conversation_ref':'stable-id','expected_messages':[{'actor':'customer','text':'新询问','truncated':False}], 'text':'测试回复','verify_identity':lambda tree:tree.get('identity-fixture')}
    def test_exact_bound_empty_editor_never_sends_during_preparation(self):
        for plat,spec in reply.SPECS.items():
            with self.subTest(plat=plat):
                phone=Mock();phone.layout.side_effect=[tree(spec.package),tree(spec.package,'测试回复'),tree(spec.package,'测试回复')]
                write=Mock()
                with patch.object(reply,'prepare_text',return_value=write):op=reply.prepare(phone,plat,**self.args())
                write.assert_called_once();phone.tap.assert_not_called();op();phone.tap.assert_called_once_with(910,1275)
    def test_stale_or_manual_draft_no_write(self):
        spec=reply.SPECS['douyin']
        for root in (tree(spec.package,'人工草稿'),tree(spec.package,message='后来新消息'),tree(spec.package,verified='other'),tree(spec.package,recipient='同名另一人')):
            phone=Mock();phone.layout.return_value=root
            with patch.object(reply,'prepare_text') as write:
                with self.assertRaises(TargetUnavailable):reply.prepare(phone,'douyin',**self.args())
                write.assert_not_called();phone.tap.assert_not_called()
    def test_new_message_during_type_rejects_send(self):
        spec=reply.SPECS['xhs'];phone=Mock();phone.layout.side_effect=[tree(spec.package),tree(spec.package,'测试回复',message='又发了一条')]
        with patch.object(reply,'prepare_text',return_value=Mock()):
            with self.assertRaises(TargetUnavailable):reply.prepare(phone,'xhs',**self.args())
        phone.tap.assert_not_called()


    def test_new_message_or_wrong_identity_after_prepare_prevents_dispatch(self):
        for plat,spec in reply.SPECS.items():
            for changed in (tree(spec.package,'测试回复',message='新消息'),tree(spec.package,'测试回复',verified='different')):
                phone=Mock();phone.layout.side_effect=[tree(spec.package),tree(spec.package,'测试回复'),changed]
                with patch.object(reply,'prepare_text',return_value=Mock()):submit=reply.prepare(phone,plat,**self.args())
                with self.assertRaises(TargetUnavailable):submit()
                phone.tap.assert_not_called()
