"""Native identity and supervised batch contracts (no real mobile actions)."""
import tempfile
import time
import unittest
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import Mock, patch
from xml.etree import ElementTree as E
from phoneflow.adapters import social_identity as native
from phoneflow.adapters.social_private_view import DOUYIN,XHS,InboxRow
from phoneflow import social_private_once as once, social_media_reply as media
from phoneflow.publishing import TargetUnavailable
from phoneflow.device.commands import PhoneCallActive
from test_social_private_native import n, TARGET

BIND={'stable':True,'device_id':'device1','revision':'rev1'}
ROWS=[{'actor':'operator','kind':'text','text':'prior'},{'actor':'customer','kind':'text','text':'new question'}]
SELECTED=media.Selected(TARGET,media.signature(ROWS),1,'text','new question')


def profile(platform,name=TARGET,account='native123',own=False):
    pkg=native.SPECS[platform].package;root=E.Element('hierarchy');p=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
    n(p,pkg,'android.widget.TextView','[100,100][750,180]',text=name)
    n(p,pkg,'android.widget.TextView','[100,210][750,290]',text=native.ID_LABEL[platform]+'：'+account)
    if own:n(p,pkg,'android.widget.Button','[100,310][600,390]',text='编辑资料',click=True)
    return root,p


class ConfirmedInboxTests(unittest.TestCase):
    @patch('phoneflow.adapters.social_identity.require_ready')
    @patch('phoneflow.adapters.social_identity.profile_entry',return_value=(300,150))
    @patch('phoneflow.adapters.social_identity.chat_view')
    def test_hid_profile_cover_recovery_is_bound_to_native_id(self,view,point,ready):
        pkg=DOUYIN.package
        chat=E.Element('hierarchy');editor=E.Element('node',text='',focused='false')
        view.side_effect=lambda tree,*_:(chat,editor,1216,2688) if tree is chat else None
        account,root=profile('douyin')
        n(root,pkg,'android.widget.FrameLayout','[48,117][144,213]',desc='返回',click=True)
        preview=E.Element('hierarchy')
        frame=n(preview,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
        n(frame,pkg,'android.widget.ImageView','[60,129][132,201]','cancel_btn',desc='关闭',click=True)
        for match in (True,False):
            phone=Mock()
            phone.focused_component.side_effect=[(pkg,b'example.ProfileCoverPreviewActivity'),(pkg,b'chat')]
            second=account if match else profile('douyin',account='different')[0]
            phone.layout.side_effect=[chat,account,preview,second,chat]
            if match:
                proof,_=native.contact_from_chat(phone,'douyin',TARGET,'owner')
                self.assertEqual(proof.contact,'native123')
                self.assertEqual(phone.tap.call_count,4)
            else:
                with self.assertRaises(TargetUnavailable):native.contact_from_chat(phone,'douyin',TARGET,'owner')
                self.assertEqual(phone.tap.call_count,3)
            phone.key.assert_not_called()

    @patch('phoneflow.social_private_once.inbox_rows')
    @patch('phoneflow.social_private_once.observed_rows')
    @patch('phoneflow.adapters.social_identity.require_ready')
    def test_late_followups_stay_with_the_confirmed_reply(self,ready,observed,inbox):
        item=once.Contact('douyin','device1','rev1','own','peer',TARGET,'lab')
        phone=Mock();phone.hid=None;phone.layout.return_value=E.Element('hierarchy')
        field=E.Element('node',{'text':'','focused':'false'})
        src=[dict(actor='customer',kind='text',text='hello')]
        outgoing=dict(actor='operator',kind='text',text='sent')
        observed.return_value=(src+[outgoing]+src*2,field)
        callback=Mock(return_value=True)
        args=dict(confirmed_text='sent',confirmed_source=once.media.signature(src),followup=callback)
        once.go_inbox(phone,item,**args)
        callback.assert_called_once_with(2);phone.key.assert_not_called()
        callback.reset_mock();outgoing['text']='another message'
        once.go_inbox(phone,item,**args)
        callback.assert_not_called();phone.key.assert_called_once_with('BACK')

    @patch('phoneflow.social_private_once.inbox_rows')
    @patch('phoneflow.social_private_once.observed_rows')
    @patch('phoneflow.adapters.social_identity.require_ready')
    def test_native_focused_hint_after_confirmed_reply_can_return(self,ready,observed,inbox):
        item=once.Contact('xhs','device1','rev1','own','peer',TARGET,'lab')
        phone=Mock();phone.layout.return_value=E.Element("hierarchy");phone.keyboard_visible.return_value=False
        field=E.Element('node',{'text':'发消息…','focused':'true'})
        observed.return_value=([{'actor':'operator','kind':'text','text':'sent'}],field)
        with self.assertRaises(TargetUnavailable):once.go_inbox(phone,item)
        with self.assertRaises(TargetUnavailable):once.go_inbox(phone,item,confirmed_text='different')
        phone.key.assert_not_called()
        once.go_inbox(phone,item,confirmed_text='sent')
        phone.key.assert_called_once_with('BACK')
        phone.reset_mock();field.set('text','human draft')
        with self.assertRaises(TargetUnavailable):once.go_inbox(phone,item,confirmed_text='sent')
        phone.key.assert_not_called()


    @patch('phoneflow.social_private_once.inbox_rows')
    @patch('phoneflow.social_private_once.observed_rows')
    @patch('phoneflow.adapters.social_identity.require_ready')
    def test_confirmed_empty_focused_editor_closes_keyboard_then_inbox(self,ready,observed,inbox):
        item=once.Contact('xhs','device1','rev1','own','peer',TARGET,'lab')
        phone=Mock();phone.layout.return_value=E.Element("hierarchy")
        phone.keyboard_visible.side_effect=[True,False]
        field=E.Element('node',{'text':'','focused':'true'})
        observed.return_value=([{'actor':'operator','kind':'text','text':'sent'}],field)
        once.go_inbox(phone,item,confirmed_text='sent')
        self.assertEqual(phone.key.call_count,2)

    @patch('phoneflow.adapters.social_identity.require_ready')
    def test_private_notification_only_declines_exact_known_activity(self,ready):
        from phoneflow.assistant.screen_recovery import NOTICE_PRIVATE
        root=E.Element("hierarchy");wrap=n(root,XHS.package,"android.widget.FrameLayout","[0,0][1000,2000]")
        for i,word in enumerate(sorted(NOTICE_PRIVATE)):
            n(wrap,XHS.package,"android.widget.TextView",f"[100,{100+i*100}][500,{180+i*100}]",text=word,click=(word=="取消"))
        phone=Mock();phone.layout.return_value=E.Element("hierarchy")
        phone.focused_component.return_value=(b'0',b'OtherActivity')
        with self.assertRaises(TargetUnavailable):native.dismiss_private_notice(phone,'xhs',root)
        phone.tap.assert_not_called()
        phone.focused_component.return_value=(b'0',b'com.xingin.authorization.NotificationAuthorizationTranslucentActivity')
        self.assertIs(native.dismiss_private_notice(phone,'xhs',root),phone.layout.return_value)
        phone.tap.assert_called_once()
        self.assertEqual(phone.key.call_count,0)


    @patch('phoneflow.adapters.social_identity.require_ready')
    def test_idle_public_douyin_detail_only_leaves_exact_unfocused_hint(self,ready):
        pkg=native.SPECS['douyin'].package
        tree=E.Element('hierarchy');root=n(tree,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
        editor=n(root,pkg,'android.widget.EditText','[91,2571][766,2649]',text='期待你的评论')
        back=n(root,pkg,'android.widget.ImageView','[20,107][176,263]',desc='返回',click=True)
        phone=Mock();phone.keyboard_visible.return_value=False
        phone.focused_component.return_value=(b'0',b'com.ss.android.ugc.aweme.detail.ui.DetailActivity')
        self.assertIs(native.leave_idle_douyin_detail(phone,'douyin',tree),phone.layout.return_value)
        phone.tap.assert_called_once_with(98,185)
        for changed in ('draft','focus','keyboard','activity','ambiguous'):
            phone.reset_mock();editor.set('text','期待你的评论');editor.set('focused','false')
            phone.keyboard_visible.return_value=False
            phone.focused_component.return_value=(b'0',b'com.ss.android.ugc.aweme.detail.ui.DetailActivity')
            if changed=='draft':editor.set('text','人工评论')
            if changed=='focus':editor.set('focused','true')
            if changed=='keyboard':phone.keyboard_visible.return_value=True
            if changed=='activity':phone.focused_component.return_value=(b'0',b'ChatActivity')
            if changed=='ambiguous':n(root,pkg,'android.widget.ImageView','[20,107][176,263]',desc='返回',click=True)
            self.assertIs(native.leave_idle_douyin_detail(phone,'douyin',tree),tree)
            phone.tap.assert_not_called()


class NativeIdentityTests(unittest.TestCase):
    def test_exact_profile_id_and_own_profile_distinction(self):
        for platform in native.SPECS:
            r,p=profile(platform);self.assertEqual(native.account_id(r,platform,name=TARGET),'native123')
            with self.assertRaises(TargetUnavailable):native.account_id(r,platform,name='same-ish')
            with self.assertRaises(TargetUnavailable):native.account_id(r,platform,own=True)
            n(p,native.SPECS[platform].package,'android.widget.TextView','[100,330][750,410]',text=native.ID_LABEL[platform]+'：different')
            with self.assertRaises(TargetUnavailable):native.account_id(r,platform,name=TARGET)
            r,p=profile(platform,own=True);self.assertEqual(native.account_id(r,platform,own=True),'native123')
            with self.assertRaises(TargetUnavailable):native.account_id(r,platform,name=TARGET)
    def test_id_inside_bio_or_below_header_not_identity(self):
        r,p=profile('xhs');p.remove(list(p)[1]);n(p,XHS.package,'android.widget.TextView','[200,220][1000,400]',text='欢迎关注 小红书号：wrong');n(p,XHS.package,'android.widget.TextView','[200,1600][1100,1900]',text='小红书号：other')
        with self.assertRaises(TargetUnavailable):native.account_id(r,'xhs',name=TARGET)
    def test_original_title_control_not_menu(self):
        r=E.Element('hierarchy');p=n(r,DOUYIN.package,'android.widget.FrameLayout','[0,0][1216,2688]')
        g=n(p,DOUYIN.package,'android.view.ViewGroup','[180,100][750,230]',click=True)
        n(g,DOUYIN.package,'android.widget.TextView','[332,125][596,178]','vwp',TARGET)
        n(p,DOUYIN.package,'androidx.recyclerview.widget.RecyclerView','[0,239][1216,2360]','v6i')
        n(p,DOUYIN.package,'android.widget.EditText','[155,2527][799,2658]','msg_et')
        self.assertEqual(native.profile_entry(r,'douyin',TARGET),(464,151))
        n(g,DOUYIN.package,'android.widget.Button','[600,125][700,210]',text='视频电话',click=True)
        with self.assertRaises(TargetUnavailable):native.profile_entry(r,'douyin',TARGET)
    @patch('phoneflow.adapters.social_identity.chat_view')
    @patch('phoneflow.adapters.social_identity.require_ready')
    def test_reopened_owned_multiline_draft_closes_only_known_keyboard(self,ready,chat):
        r=E.Element('hierarchy');p=n(r,XHS.package,'android.widget.FrameLayout','[0,0][1216,2688]')
        n(p,XHS.package,'android.widget.TextView','[270,133][530,192]',text=TARGET)
        field=n(p,XHS.package,'android.widget.EditText','[195,1379][898,1688]',text='owned long draft',focused=True)
        phone=Mock();phone.keyboard_visible.side_effect=[True,False];phone.layout.return_value=r
        chat.return_value=(Mock(),field,1216,2688)
        self.assertIs(native.close_owned_keyboard(phone,'xhs',r,{TARGET:'owned long draft'}),r)
        phone.key.assert_called_once_with('BACK')
        phone.reset_mock()
        self.assertIs(native.close_owned_keyboard(phone,'xhs',r,{TARGET:'different draft'}),r)
        phone.key.assert_not_called()

    @patch('phoneflow.adapters.social_identity.require_ready')
    @patch('phoneflow.adapters.social_identity.profile_entry',return_value=(300,150))
    @patch('phoneflow.adapters.social_identity.chat_view',return_value=(Mock(),E.Element('node',{'text':''}),1000,2000))
    def test_profile_proof_from_real_label_not_expected_input(self,view,point,ready):
        phone=Mock();phone.focused_component.return_value=(b'0',b'ChatActivity')
        wrong,_=profile('douyin',account='wrongid');correct,_=profile('douyin',account='native123');phone.layout.side_effect=[Mock(),wrong,Mock()]
        with self.assertRaises(TargetUnavailable):native.contact_from_chat(phone,'douyin',TARGET,'own',expected='native123')
        phone.key.assert_called_once_with('BACK')
        phone.layout.side_effect=[Mock(),correct,Mock()];proof,_=native.contact_from_chat(phone,'douyin',TARGET,'own',expected='native123')
        self.assertEqual((proof.account,proof.contact),('own','native123'))


class ScopeAndOnceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.work=Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.proof=native.ContactProof('douyin','own','contact',TARGET,(b'0',b'Chat'))
    def admit(self,proof=None,platform='douyin',binding=BIND,test=True):
        return once.save_contact(self.work,platform,'lab',binding,proof or self.proof,authorized=True,test=test)
    def test_explicit_scope_revision_platform_and_revoke(self):
        with self.assertRaises(TargetUnavailable):once.save_contact(self.work,'douyin','lab',BIND,self.proof,authorized=False)
        a=self.admit();self.assertTrue(once.still_allowed(self.work,a))
        b=self.admit(native.ContactProof('douyin','other','contact',TARGET,()),test=False)
        c=self.admit(native.ContactProof('xhs','own','contact',TARGET,()),platform='xhs')
        self.assertEqual(len(once.contacts(self.work,'douyin',BIND)),2)
        self.assertFalse(once.contacts(self.work,'douyin',{**BIND,'revision':'changed'}))
        with self.assertRaises(TargetUnavailable):self.admit(native.ContactProof('douyin','own','different',TARGET,()))
        media.remember_unread(self.work,a.scope,2,identity_verified=True)
        self.assertEqual(once.revoke(self.work,'douyin',BIND,'own','contact'),1)
        self.assertEqual(media.get_pending(self.work,a.scope)['status'],'revoked')
        self.assertTrue(once.still_allowed(self.work,self.admit()))
        self.assertEqual(media.get_pending(self.work,a.scope)['status'],'revoked')
        self.assertEqual(once.revoke(self.work,'douyin',BIND,'own','contact'),1)
        self.assertFalse(once.still_allowed(self.work,a));self.assertTrue(once.still_allowed(self.work,b));self.assertTrue(once.still_allowed(self.work,c))
    def test_existing_consent_database_migrates_without_enabling_revoked(self):
        import sqlite3
        from contextlib import closing
        path=self.work/'.local';path.mkdir()
        with closing(sqlite3.connect(path/'social-private-consent.sqlite3')) as c,c:
            c.execute("CREATE TABLE consent(platform TEXT,device TEXT,revision TEXT,account TEXT,contact TEXT,name TEXT,alias TEXT,enabled INTEGER,test INTEGER,updated TEXT,epoch TEXT,PRIMARY KEY(platform,device,account,contact))")
            c.execute("INSERT INTO consent VALUES(?,?,?,?,?,?,?,?,?,?,?)",('douyin','device1','rev1','own','contact',TARGET,'lab',0,1,'now','epoch'))
        item=once.contacts(self.work,'douyin',BIND)[0]
        self.assertFalse(item.enabled);self.assertFalse(item.held);self.assertEqual(item.last_attempt,0)
        with self.assertRaises(TargetUnavailable):once.set_hold(self.work,'douyin',BIND,'own','contact',False)

    def test_social_persona_has_shared_short_casual_style_and_formats_output(self):
        from phoneflow.assistant import records
        from phoneflow.assistant.wechat_reply import build_request
        profile={'name':'persona','style':'casual','default':True}
        for platform in ('douyin','xhs'):
            req=media.reply_request(platform,SELECTED,{'kind':'text','observations':['new question']},profile)
            self.assertEqual(req['settings']['name'],'persona')
            self.assertEqual(req['settings']['shared_reply_style'],records.SHARED_REPLY_STYLE)
            self.assertEqual(req['settings']['shared_reply_style'],build_request({},profile)[0]['settings']['shared_reply_style'])
            self.assertIn('能吐槽就吐槽',req['settings']['shared_reply_style'])
        item=self.admit()
        self.assertEqual(once.reply_text({'text':'哈哈！这表情，谁看了不想吐槽。'},item),'哈哈 这表情 谁看了不想吐槽 '+once.TEST_MARKER)
        self.assertEqual(records.format_casual_reply('3.14，GPT-4。'),'3.14 GPT-4')
        self.assertEqual(records.format_casual_reply('“不会吧”～ ？！'),'不会吧')
        with self.assertRaises(TargetUnavailable):once.reply_text({'text':'！？'},item)

    def test_marker_only_for_test_scope(self):
        a=self.admit();self.assertEqual(once.reply_text({'text':'hello'},a),'hello '+once.TEST_MARKER)
        self.assertEqual(once.reply_text({'text':'hello '+once.TEST_MARKER},a),'hello '+once.TEST_MARKER)
        b=self.admit(test=False);self.assertEqual(once.reply_text({'text':'hello'},b),'hello')
    @patch('phoneflow.social_private_once.submit_selected')
    @patch('phoneflow.social_private_once.media.recheck')
    @patch('phoneflow.social_private_once.media.select_turn',return_value=[SELECTED])
    @patch('phoneflow.social_private_once.observed_rows')
    @patch('phoneflow.social_private_once.native.contact_from_chat')
    @patch('phoneflow.social_private_once.open_contact')
    @patch('phoneflow.social_private_once.inbox_rows',return_value=[InboxRow(TARGET,None,(500,800))])
    def test_prepared_draft_recovers_source_without_calling_model_or_retyping(self,inbox,open_contact,contact,rows,select,recheck,submit):
        import json
        item=self.admit();app=Mock(work=self.work);phone=Mock();provider=Mock()
        media.remember_unread(self.work,item.scope,1,identity_verified=True)
        src=once.pending_source(SELECTED)
        prepared='reply '+once.TEST_MARKER
        evidence={'prepared_text':prepared,'all_selected_content':[{'kind':'text'}]}
        media.mark(self.work,item.scope,'needs_review',src,json.dumps(evidence))
        contact.return_value=(self.proof,Mock())
        rows.return_value=(ROWS,E.Element('node',{'text':prepared,'focused':'false'}))
        submit.return_value={'name':item.name,'status':'confirmed'}
        self.assertEqual(once.owned_drafts(self.work,[item]),{item.name:prepared})
        result=once.one(app,phone,BIND,Mock(),item,Mock(),provider,{},send=True,progress=Mock())
        self.assertEqual(result['status'],'confirmed')
        self.assertTrue(submit.call_args.kwargs['resume_draft']);provider.complete.assert_not_called()
        media.mark(self.work,item.scope,'needs_review','different',json.dumps(evidence))
        submit.reset_mock()
        with self.assertRaises(TargetUnavailable):once.one(app,phone,BIND,Mock(),item,Mock(),provider,{},send=True,progress=Mock())
        submit.assert_not_called()

    @patch('phoneflow.social_private_once.go_inbox')
    @patch('phoneflow.social_private_once.media.recheck')
    @patch('phoneflow.social_private_once.native.require_ready')
    @patch('phoneflow.social_private_once.media.collect_turn',return_value=[{'kind':'text','observations':['new question'],'coverage':'visible_text'}])
    @patch('phoneflow.social_private_once.media.select_turn',return_value=[SELECTED])
    @patch('phoneflow.social_private_once.native.contact_from_chat')
    @patch('phoneflow.social_private_once.open_contact')
    @patch('phoneflow.social_private_once.inbox_rows',return_value=[InboxRow(TARGET,1,(500,800))])
    @patch('phoneflow.social_private_once.media.dispatch_reply')
    @patch('phoneflow.social_private_once.observed_rows',return_value=(ROWS,E.Element('node',{'text':'','focused':'false'})))
    def test_unread_persisted_before_open_and_draft_never_sends(self,rows,send,inbox,open_contact,contact,select,collect,ready,recheck,back):
        item=self.admit();app=Mock(work=self.work);phone=Mock();phone.control.remaining.return_value=200;phone.control.stop.is_set.return_value=False
        def open_checked(*args,**kwargs):
            self.assertEqual(media.get_pending(self.work,item.scope)['unread'],1)
        open_contact.side_effect=open_checked;contact.return_value=(self.proof,Mock())
        provider=Mock();provider.complete.return_value={'items':[{'number':1,'text':'reply'}]}
        result=once.one(app,phone,BIND,Mock(),item,Mock(),provider,{},send=False,progress=Mock())
        self.assertEqual(result['status'],'drafted');self.assertEqual(result['text'],'reply '+once.TEST_MARKER);send.assert_not_called()
        self.assertEqual(media.get_pending(self.work,item.scope)['status'],'understood')
    @patch('phoneflow.social_private_once.ownership.enroll',return_value='scope')
    @patch('phoneflow.social_private_once.go_inbox')
    @patch('phoneflow.social_private_once.media.recheck')
    @patch('phoneflow.social_private_once.native.own_inbox')
    @patch('phoneflow.social_private_once.media.collect_turn',return_value=[{'kind':'text','observations':['new question'],'coverage':'visible_text'}])
    @patch('phoneflow.social_private_once.media.select_turn',return_value=[SELECTED])
    @patch('phoneflow.social_private_once.native.contact_from_chat')
    @patch('phoneflow.social_private_once.open_contact')
    @patch('phoneflow.social_private_once.inbox_rows',return_value=[InboxRow(TARGET,1,(500,800))])
    @patch('phoneflow.social_private_once.media.dispatch_reply',return_value='confirmed')
    @patch('phoneflow.social_private_once.observed_rows',return_value=(ROWS,E.Element('node',{'text':'','focused':'false'})))
    def test_account_reverified_after_model_then_one_permit(self,rows,dispatch,inbox,open_contact,contact,select,collect,own,recheck,back,enroll):
        item=self.admit();app=Mock(work=self.work);phone=Mock();phone.control.remaining.return_value=200;phone.control.stop.is_set.return_value=False
        contact.return_value=(self.proof,Mock());provider=Mock();provider.complete.return_value={'items':[{'number':1,'text':'reply'}]}
        own.return_value=('other-account',Mock())
        with self.assertRaises(TargetUnavailable):once.one(app,phone,BIND,Mock(),item,Mock(),provider,{},send=True,progress=Mock())
        dispatch.assert_not_called()
        own.return_value=('own',Mock());result=once.one(app,phone,BIND,Mock(),item,Mock(),provider,{},send=True,progress=Mock())
        self.assertEqual(result['status'],'confirmed');grant=dispatch.call_args.args[5];self.assertEqual(grant.request_id,once.request_id(item,SELECTED));self.assertEqual(grant.args['text'],'reply '+once.TEST_MARKER)
        self.assertEqual(collect.call_count,1,'exact evidence should be reused')
    @patch("phoneflow.social_private_once.Foreground")
    @patch("phoneflow.social_private_once.live.binding")
    def test_layout_timeout_releases_foreground_without_lock_error(self, binding, foreground):
        from phoneflow.device.commands import CommandTimeout
        binding.return_value=({"_binding":BIND,"_lock_key":"test"},None,None)
        app=Mock();phone=Mock();app.access.binding.return_value={"config":"fixture"}
        app.access.target.return_value=nullcontext((phone,BIND))
        with self.assertRaises(TargetUnavailable):
            with once.session(app,"lab"):
                raise CommandTimeout
        foreground.return_value.acquire.assert_called_once_with(phone.control)
        foreground.return_value.release.assert_called_once()

    def test_yield_device_while_model_thinks_and_wait_call(self):
        phone=Mock();lease=Mock();provider=Mock();provider.complete.side_effect=lambda *a: self.assertEqual(lease.release.call_count,1) or {'ok':1}
        self.assertEqual(once.YieldingProvider(provider,phone,lease).complete({},time.monotonic()+10),{'ok':1});lease.acquire.assert_called_once_with(phone.control)
        phone.guard_call.side_effect=[PhoneCallActive(),None];once.wait_call(phone,lease,Mock());self.assertEqual(phone.pause.call_count,1)


if __name__=='__main__':unittest.main()
