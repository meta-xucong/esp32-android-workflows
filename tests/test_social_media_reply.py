import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from xml.etree import ElementTree as E

from phoneflow import social_media_reply as m
from phoneflow.adapters.social_private_view import DOUYIN,XHS
from phoneflow.adapters.social_private_native import observed_rows
from phoneflow.assistant import model
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import n, TARGET, ME

POST={'actor':'customer','kind':'video','title':'A concrete tutorial title','author':'A creator','text':'A concrete tutorial title','point':(300,800)}
TEXT={'actor':'customer','kind':'text','text':'hello','truncated':False}
OP={'actor':'operator','kind':'text','text':'earlier answer','truncated':False}
ED=E.Element('node',{'text':'','focused':'false'})


def evidence(s,frames=3):
    return {'title':s.title,'author':s.author,'identity_verified':True,'kind':'video','observations':['Late subtitle: a concrete technique.'],'frames_verified':frames,'audio':'unavailable'}


class SocialMediaTests(unittest.TestCase):
    def test_followups_are_scoped_and_keep_unknown_results_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            scope=('douyin','device','self','sender')
            m.remember_unread(root,scope,1,identity_verified=True)
            evidence='{"outgoing_text":"sent"}'
            # Distinct conversations keep these states independent. Simulating
            # a new submission by overwriting an unknown receipt is forbidden.
            for status in ('unknown','submitting','submitted','revoked'):
                isolated=scope[:-1]+('sender-'+status,)
                m.remember_unread(root,isolated,1,identity_verified=True)
                if status=='revoked':
                    self.assertEqual(m.revoke_pending(root,isolated),1)
                else:
                    m.mark(root,isolated,status,'turn',evidence)
                self.assertFalse(m.retain_followups(root,isolated,'turn','sent',1))
                with self.assertRaises(m.TargetUnavailable):
                    m.mark(root,isolated,'submitting','turn',evidence)
                self.assertEqual(m.get_pending(root,isolated)['status'],status)
            m.mark(root,scope,'confirmed','turn',evidence)
            self.assertFalse(m.retain_followups(root,scope[:-1]+('other',),'turn','sent',2))
            self.assertFalse(m.retain_followups(root,scope,'other','sent',2))
            self.assertFalse(m.retain_followups(root,scope,'turn','wrong',2))
            self.assertTrue(m.retain_followups(root,scope,'turn','sent',2))
            self.assertFalse(m.retain_followups(root,scope,'turn','sent',1))
            p=m.get_pending(root,scope)
            self.assertEqual((p['status'],p['unread'],p['evidence']),('pending',2,evidence))

    @patch('phoneflow.social_media_reply.observed_rows')
    def test_plain_text_does_not_open_or_call_vision(self,rows):
        rows.return_value=([OP,TEXT],ED);phone=Mock();understand=Mock()
        selected=m.select(object(),'douyin',TARGET)
        value=m.collect(phone,'douyin',selected,understand)
        self.assertEqual(value['observations'],['hello']);phone.tap.assert_not_called();phone.capture.assert_not_called();understand.assert_not_called()
    @patch('phoneflow.social_media_reply.screen.read_screen',return_value=Mock(status='ready'))
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_share_exact_media_and_return_unchanged(self,rows,_):
        rows.return_value=([OP,POST],ED);phone=Mock();phone.capture.return_value=b'png'
        selected=m.select(object(),'douyin',TARGET)
        def understand(req):
            if req.get('verify_only'):return {'title':selected.title,'author':selected.author,'identity_verified':True}
            self.assertEqual(len(req['frames']),3);return evidence(selected)
        value=m.collect(phone,'douyin',selected,understand)
        phone.tap.assert_called_once_with(300,800);phone.key.assert_called_once_with('BACK')
        self.assertEqual(phone.capture.call_count,4);self.assertEqual(value['coverage'],'sampled')
        self.assertEqual(value['audio'],'unavailable');self.assertIn('Late subtitle',value['observations'][0])
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_changed_context_or_ambiguous_duplicate_never_reuses(self,rows):
        rows.return_value=([OP,POST],ED);s=m.select(object(),'xhs',TARGET)
        rows.return_value=([OP,POST,TEXT],ED)
        with self.assertRaises(TargetUnavailable):m.recheck(object(),'xhs',s)
        rows.return_value=([OP,POST,dict(POST)],ED)
        with self.assertRaises(TargetUnavailable):m.select_turn(object(),'xhs',TARGET)
        second={**POST,'title':'Another note','author':'Another creator','point':(400,1100)}
        rows.return_value=([OP,POST,second,TEXT],ED)
        picks=m.select_turn(object(),'xhs',TARGET)
        self.assertEqual([p.title for p in picks],[POST['title'],second['title']])
    @patch('phoneflow.social_media_reply.screen.read_screen',return_value=Mock(status='ready'))
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_recommendation_or_missing_caption_is_not_evidence_and_pending_survives(self,rows,_):
        rows.return_value=([OP,POST],ED);s=m.select(object(),'douyin',TARGET)
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);scope=('douyin','device1','own_account','stable-test-ref')
            m.remember_unread(work,scope,2,identity_verified=True)
            phone=Mock();phone.capture.return_value=b'png'
            with self.assertRaises(TargetUnavailable):
                m.run_pending(work,scope,phone,'douyin',s,lambda _:dict(evidence(s),author='wrong author'),identity_verified=True)
            self.assertEqual(m.get_pending(work,scope)['status'],'needs_review')
            self.assertEqual(m.get_pending(work,scope)['unread'],2)
            phone.key.assert_not_called()
            self.assertIsNone(m.get_pending(work,('xhs',*scope[1:])))
            with self.assertRaises(TargetUnavailable):m.validate_evidence(s,evidence(s,1))
    @patch('phoneflow.social_media_reply.screen.read_screen',return_value=Mock(status='ready'))
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_new_message_after_player_invalidates(self,rows,_):
        rows.side_effect=[([OP,POST],ED),([OP,POST],ED),([OP,POST,TEXT],ED)]
        s=m.select(object(),'douyin',TARGET);phone=Mock();phone.capture.return_value=b'frame'
        with self.assertRaises(TargetUnavailable):
            m.collect(phone,'douyin',s,lambda q: {'title':s.title,'author':s.author,'identity_verified':True} if q.get('verify_only') else evidence(s))
        phone.key.assert_called_once_with('BACK')
    def test_vision_batch_model_contract_verifies_each_frame(self):
        provider=Mock();provider.complete.return_value={'items':[{'number':i,'match':True,'visible_title':'A concrete tutorial','visible_author':'A creator','kind':'video','observation':f'actual frame {i}'} for i in (1,2,3)]}
        vision=m.MediaModel(provider,time.monotonic()+30,encode=lambda _:b'jpg')
        a=vision({'title':POST['title'],'author':POST['author'],'kind_hint':'video','frames':[b'a',b'b',b'c']})
        self.assertEqual(a['frames_verified'],3);self.assertEqual(len(a['observations']),3)
        req=provider.complete.call_args.args[0];self.assertEqual(req['phase'],'social_media');self.assertTrue(req['private'])
        provider.complete.return_value['items'][1]['visible_author']='neighbor'
        with self.assertRaises(TargetUnavailable):vision({'title':POST['title'],'author':POST['author'],'frames':[b'a',b'b',b'c'],'kind_hint':'video'})
        with self.assertRaises(model.ModelInvalid):model.validate({'items':[{'number':1,'match':True,'visible_title':'x','visible_author':'y','kind':'unknown','observation':''}]},'social_media',{1})
    def test_dense_media_splits_batches_and_preserves_all_frames(self):
        provider=Mock()
        def answer(req,deadline):
            self.assertLessEqual(len(__import__('json').dumps(req,ensure_ascii=False).encode()),model.MAX_INPUT)
            return {'items':[{'number':r['number'],'match':True,'visible_title':POST['title'],'visible_author':POST['author'],'kind':'image_post','observation':'visible original'} for r in req['items']]}
        provider.complete.side_effect=answer
        vision=m.MediaModel(provider,time.monotonic()+30,encode=lambda _:b'x'*67000)
        result=vision({'title':POST['title'],'author':POST['author'],'kind_hint':'post','frames':[b'a',b'b',b'c']})
        self.assertEqual(result['frames_verified'],3)
        self.assertEqual(provider.complete.call_count,3)
        self.assertEqual([len(c.args[0]['images']) for c in provider.complete.call_args_list],[1,1,1])

    def test_xhs_real_body_structure_is_not_share_quick_reaction(self):
        pkg=XHS.package;root=E.Element('hierarchy');p=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
        n(p,pkg,'android.widget.TextView','[270,133][530,192]','0_resource_name_obfuscated',TARGET)
        v=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,465][1216,2362]','0_resource_name_obfuscated')
        n(p,pkg,'android.widget.EditText','[195,2525][897,2655]','0_resource_name_obfuscated','\u53d1\u6d88\u606f\u2026')
        for i,is_share in enumerate((True,False)):
            y=500+900*i;r=n(v,pkg,'android.widget.LinearLayout',f'[0,{y}][1216,{y+850}]',click=True)
            f=n(r,pkg,'android.widget.FrameLayout',f'[0,{y}][1216,{y+850}]','0_resource_name_obfuscated')
            g=n(f,pkg,'android.view.ViewGroup',f'[52,{y}][1164,{y+820}]','0_resource_name_obfuscated')
            av=n(g,pkg,'android.widget.RelativeLayout',f'[{52 if is_share else 1047},{y}][{169 if is_share else 1164},{y+123}]')
            n(av,pkg,'android.widget.ImageView',f'[{52 if is_share else 1047},{y}][{169 if is_share else 1164},{y+123}]',click=True)
            b=n(g,pkg,'android.widget.FrameLayout',f'[195,{y}][878,{y+800}]')
            outer=n(b,pkg,'android.widget.LinearLayout',f'[195,{y}][878,{y+800}]')
            if is_share:
                vg=n(outer,pkg,'android.view.ViewGroup',f'[195,{y}][878,{y+660}]')
                card=n(vg,pkg,'android.widget.LinearLayout',f'[195,{y}][878,{y+660}]',click=True)
                img=n(card,pkg,'android.widget.RelativeLayout',f'[195,{y}][878,{y+400}]')
                n(img,pkg,'android.widget.ImageView',f'[195,{y}][878,{y+400}]')
                n(card,pkg,'android.widget.TextView',f'[228,{y+410}][845,{y+500}]',text='actual note')
                by=n(card,pkg,'android.widget.LinearLayout',f'[228,{y+520}][845,{y+600}]')
                n(by,pkg,'android.widget.ImageView',f'[228,{y+520}][287,{y+580}]')
                n(by,pkg,'android.widget.TextView',f'[307,{y+520}][580,{y+580}]',text='creator')
                quick=n(outer,pkg,'android.view.ViewGroup',f'[195,{y+680}][878,{y+800}]')
                n(quick,pkg,'android.widget.TextView',f'[237,{y+690}][355,{y+780}]',text='quick action',click=True)
            else:
                inner=n(outer,pkg,'android.widget.LinearLayout',f'[195,{y}][878,{y+800}]')
                n(inner,pkg,'android.widget.TextView',f'[195,{y}][878,{y+800}]',text='sent reply')
        rows,_=observed_rows(root,TARGET,XHS)
        self.assertEqual([(r['actor'],r['kind']) for r in rows],[('customer','post'),('operator','text')])
        self.assertEqual(rows[0]['title'],'actual note')

class DispatchTests(unittest.TestCase):
    @patch('phoneflow.ownership.Fence')
    @patch('phoneflow.social_media_reply.prepare_reply')
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_durable_single_submit_and_repeated_scan_protection(self,rows,prepare,Fence):
        import json
        from phoneflow.publishing import Permit
        from uuid import uuid4
        with tempfile.TemporaryDirectory() as d:
            work=Path(d);scope=('douyin','device','our-id','contact-id');binding={'stable':True,'device_id':'device'}
            rows.return_value=([OP,POST],ED);s=m.select(object(),'douyin',TARGET)
            m.remember_unread(work,scope,1,identity_verified=True)
            src=json.dumps(s.snapshot,ensure_ascii=False,separators=(',',':'))
            m.mark(work,scope,'understood',src,json.dumps(evidence(s)))
            permit=Permit(str(uuid4()),'douyin.media_reply',{'recipient':TARGET,'conversation_ref':'contact-id','account':'our-id','source':src,'text':'one reply'})
            phone=Mock();rows.return_value=([OP,POST,{'actor':'operator','kind':'text','text':'one reply'}],ED)
            self.assertEqual(m.dispatch_reply(work,scope,phone,binding,s,permit,verify_identity=lambda tree:('our-id','contact-id')),'confirmed')
            prepare.return_value.assert_called_once_with()
            with self.assertRaises(TargetUnavailable):m.dispatch_reply(work,scope,phone,binding,s,permit,verify_identity=lambda tree:('our-id','contact-id'))
            m.mark(work,scope,'unknown',src)
            m.remember_unread(work,scope,2,identity_verified=True)
            self.assertEqual(m.get_pending(work,scope)['status'],'unknown')
            with self.assertRaises(TargetUnavailable):m.run_pending(work,scope,phone,'douyin',s,Mock(),identity_verified=True)

class PrepareMediaReplyTests(unittest.TestCase):
    @patch('phoneflow.device.hid_ime.selected_decoder')
    @patch('phoneflow.device.hid_control.controller')
    @patch('phoneflow.device.text_input.prepare_text')
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_managed_douyin_focus_recovery_never_retypes(self,rows,prepare,controller,decoder):
        pkg=DOUYIN.package
        root=E.Element('hierarchy');base=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
        field=n(base,pkg,'android.widget.EditText','[100,2527][799,2658]','msg_et','')
        field.set('focused','false')
        n(base,pkg,'android.widget.Button','[1020,2527][1170,2658]',text='发送',click=True)
        phone=Mock();phone.layout.return_value=root;phone.keyboard_visible.return_value=False
        controller.return_value.link={'keyboard':'managed'}
        rows.return_value=([OP,TEXT],field);selected=m.select(root,'douyin',TARGET)
        def tap(x,y):
            self.assertTrue(decoder.return_value.__enter__.called)
            if phone.tap.call_count==2:
                field.set('text','\u2006发消息或按住说话...')
                field.set('focused','true');field.set('showing-hint-text','true')
        phone.tap.side_effect=tap
        def write(*,verified_field):
            self.assertIs(verified_field,field)
            field.set('text','reply');field.set('showing-hint-text','false')
        prepare.return_value.side_effect=write
        dispatch=m.prepare_reply(phone,'douyin',selected,'reply',verify_identity=lambda _: 'stable',conversation_ref='stable',evidence={})
        self.assertEqual(phone.tap.call_count,2)
        decoder.return_value.__exit__.assert_called_once()
        dispatch();self.assertEqual(phone.tap.call_count,3);prepare.return_value.assert_called_once()

    def test_known_draft_clipping_requires_complete_customer_turn_and_prior_anchor(self):
        old=m.signature([{'actor':'unknown','kind':'unreadable'},OP,TEXT,POST])
        self.assertEqual(m.snapshot_offset(old[1:],old,own_draft=True),1)
        with self.assertRaises(TargetUnavailable):m.snapshot_offset(old[1:],old)
        with self.assertRaises(TargetUnavailable):m.snapshot_offset(old[2:],old,own_draft=True)
        with self.assertRaises(TargetUnavailable):m.snapshot_offset(old[1:]+m.signature([TEXT]),old,own_draft=True)
        with patch('phoneflow.social_media_reply.observed_rows',return_value=([OP,TEXT,POST],E.Element('node',{'text':'owned reply'}))):
            selected=m.Selected(TARGET,old,3,'video',POST['text'],POST['title'],POST['author'])
            actual,_=m.recheck(object(),'xhs',selected,own_draft='owned reply')
            self.assertEqual(actual,POST)

    @patch('phoneflow.device.text_input.prepare_text')
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_write_timeout_with_exact_readback_recovers_without_retyping(self,rows,write):
        from phoneflow.device.commands import CommandTimeout
        pkg=DOUYIN.package
        root=E.Element('hierarchy');base=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
        field=n(base,pkg,'android.widget.EditText','[100,2527][799,2658]','msg_et','');field.set('focused','true')
        n(base,pkg,'android.widget.Button','[1020,2527][1170,2658]',text='发送',click=True)
        phone=Mock();phone.layout.return_value=root;phone.keyboard_visible.return_value=True
        rows.return_value=([OP,TEXT],ED);selected=m.select(root,'douyin',TARGET)
        blank=E.Element('node',{'text':'','focused':'false','bounds':'[100,2527][799,2658]'})
        def timeout():
            field.set('text','reply')
            raise CommandTimeout
        write.return_value.side_effect=timeout
        rows.side_effect=[([OP,TEXT],blank),([OP,TEXT],field),([OP,TEXT],field)]
        dispatch=m.prepare_reply(phone,'douyin',selected,'reply',verify_identity=lambda _: 'stable',conversation_ref='stable',evidence={})
        self.assertEqual(phone.tap.call_count,1);phone.key.assert_called_once_with('BACK')
        dispatch();self.assertEqual(phone.tap.call_count,2);write.return_value.assert_called_once_with()

    @patch('phoneflow.device.text_input.prepare_text')
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_timeout_with_partial_draft_never_sends_or_retypes(self,rows,write):
        from phoneflow.device.commands import CommandTimeout
        pkg=DOUYIN.package
        root=E.Element('hierarchy');base=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
        field=n(base,pkg,'android.widget.EditText','[100,2527][799,2658]','msg_et','');field.set('focused','true')
        phone=Mock();phone.layout.return_value=root
        rows.return_value=([OP,TEXT],ED);selected=m.select(root,'douyin',TARGET)
        blank=E.Element('node',{'text':'','focused':'false','bounds':'[100,2527][799,2658]'})
        def timeout():
            field.set('text','partial')
            raise CommandTimeout
        write.return_value.side_effect=timeout;rows.return_value=([OP,TEXT],blank)
        with self.assertRaises(TargetUnavailable):
            m.prepare_reply(phone,'douyin',selected,'reply',verify_identity=lambda _: 'stable',conversation_ref='stable',evidence={})
        self.assertEqual(phone.tap.call_count,1);write.return_value.assert_called_once_with();phone.key.assert_not_called()

    @patch('phoneflow.device.text_input.prepare_text')
    @patch('phoneflow.social_media_reply.observed_rows')
    def test_keyboard_is_hidden_then_exact_context_rechecked_before_dispatch(self,rows,write):
        pkg=DOUYIN.package
        root=E.Element('hierarchy');base=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
        empty=n(base,pkg,'android.widget.EditText','[100,2527][799,2658]','msg_et','\u2006\u53d1\u6d88\u606f')
        empty.set('focused','true')
        n(base,pkg,'android.widget.Button','[1020,2527][1170,2658]',text='\u53d1\u9001',click=True)
        phone=Mock();phone.layout.return_value=root;phone.keyboard_visible.return_value=True
        rows.return_value=([OP,POST],ED);s=m.select(root,'douyin',TARGET)
        written=E.Element('node',{'text':'reply','focused':'false','bounds':'[100,2527][799,2658]'})
        blank=E.Element('node',{'text':'','focused':'false','bounds':'[100,2527][799,2658]'})
        rows.side_effect=[([OP,POST],blank),([OP,POST],written),([OP,POST],written)]
        callback=m.prepare_reply(phone,'douyin',s,'reply',verify_identity=lambda _: 'stable',conversation_ref='stable',evidence=evidence(s))
        # One tap focused editor; no send during preparation.
        self.assertEqual(phone.tap.call_count,1);phone.key.assert_called_once_with('BACK')
        callback();self.assertEqual(phone.tap.call_count,2);phone.tap.assert_called_with(1095,2592)
        write.return_value.assert_called_once_with()

if __name__=='__main__':unittest.main()
