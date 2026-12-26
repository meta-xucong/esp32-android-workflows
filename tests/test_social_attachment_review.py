"""In-memory crop-only direct image draft over synthetic, native chat rows."""
import json,tempfile,unittest,sys
from xml.etree.ElementTree import Element
from pathlib import Path
from types import SimpleNamespace
from contextlib import nullcontext,ExitStack
from unittest.mock import Mock,patch
from phoneflow import social_attachment_review as review,social_media_reply as media,social_private_once as once,live
from phoneflow.adapters import social_identity as native
from phoneflow.assistant import model,records
from phoneflow.publishing import TargetUnavailable
from test_social_scenario_stress import Handset,BIND
from test_social_private_native import TARGET

class ImageDraftTests(unittest.TestCase):
    def test_both_platforms_crop_one_verified_image_and_never_send(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d);ph=Handset(platform);ph.reset_round('image-review','text');ph.awake=True;ph.locked=False
                ph.rows[-1]={'actor':'customer','kind':'direct','text':'图片消息'}
                proof=native.ContactProof(platform,ph.account,ph.contact,TARGET,(b'0',b'chat'))
                item=once.save_contact(root,platform,'lab',BIND,proof,authorized=True,test=True)
                ph.page='chat'
                rows,_=review.observed_rows(ph.layout(),TARGET,native.SPECS[platform])
                source=media.signature(rows);rect,_=review.select_image(ph.layout(),platform,TARGET,source)
                media.remember_unread(root,item.scope,1,identity_verified=True)
                media.mark(root,item.scope,'media_review',json.dumps(source),json.dumps({'reason':'unverified_content','types':['image']}))
                ph.page='inbox'
                app=SimpleNamespace(work=root,access=Mock());app.access.binding.return_value={'config':'fake'}
                records.preferences(root,'save-profile',{'name':'offline persona','revision':0,'style':'short','use_by_default':True})
                cfg=model.Settings('local://harness','fixture',provider='harness',allow_private=True)
                provider=Mock();provider.complete.return_value={'items':[{'number':1,'text':'这图挺有意思'}]}
                stack.enter_context(patch.object(once,'session',return_value=nullcontext((ph,BIND,Mock()))))
                stack.enter_context(patch.object(live,'binding',return_value=({'device':{},'_binding':BIND},'fake',None)))
                stack.enter_context(patch.object(model,'load_settings',return_value=cfg))
                stack.enter_context(patch.object(model,'create_provider',return_value=provider))
                crop=stack.enter_context(patch.object(review,'crop_visible',return_value=b'\xff\xd8fixture JPEG'))
                result=review.draft_image(app,platform,'lab',item.account,item.contact)
                self.assertEqual(result['status'],'drafted');self.assertTrue(result['text'].endswith(once.TEST_MARKER))
                crop.assert_called_once();self.assertEqual(crop.call_args.args[-1],rect)
                req=provider.complete.call_args.args[0];self.assertTrue(req['private']);self.assertTrue(req['social_attachment_preview'])
                self.assertTrue(req['image'].startswith('data:image/jpeg;base64,'))
                self.assertEqual(ph.sent,[]);self.assertEqual(ph.page,'inbox')
                self.assertEqual(media.get_pending(root,item.scope)['status'],'media_review')
                # If another message arrives after capture, do not return a stale draft.
                ph.rows.append({'actor':'customer','kind':'text','text':'new message'})
                with self.assertRaises(TargetUnavailable):review.draft_image(app,platform,'lab',item.account,item.contact)
                self.assertEqual(provider.complete.call_count,1);self.assertEqual(ph.sent,[])
                ph.rows.pop();ph.page='inbox'
                def changed(*args):
                    records.preferences(root,'save-profile',{'name':'offline persona','revision':1,'style':'different','use_by_default':True})
                    return {'items':[{'number':1,'text':'stale draft'}]}
                provider.complete.side_effect=changed
                with self.assertRaises(TargetUnavailable):review.draft_image(app,platform,'lab',item.account,item.contact)
                self.assertEqual(ph.sent,[])

    def test_plain_text_ambiguous_multiple_image_or_voice_cannot_be_cropped(self):
        for platform in ('douyin','xhs'):
            ph=Handset(platform);ph.reset_round('fixture','text');ph.page='chat';ph.locked=False;ph.awake=True
            for rows in ([{'actor':'customer','kind':'text','text':'图片消息'}],
                         [{'actor':'customer','kind':'direct','text':'图片消息'},{'actor':'customer','kind':'direct','text':'图片消息'}],
                         [{'actor':'customer','kind':'direct','text':'语音消息，3秒'}]):
                ph.rows=rows
                selected,_=review.observed_rows(ph.layout(),TARGET,native.SPECS[platform])
                with self.assertRaises(TargetUnavailable):review.select_image(ph.layout(),platform,TARGET,media.signature(selected))



def customer(kind,text):
    return {'actor':'customer','kind':kind,'text':text}


class MultiImageDraftTests(unittest.TestCase):
    def setup_case(self,root,stack,platform,rows,types):
        ph=Handset(platform);ph.reset_round('image-review','text')
        ph.awake=True;ph.locked=False;ph.rows=rows
        proof=native.ContactProof(platform,ph.account,ph.contact,TARGET,(b'0',b'chat'))
        item=once.save_contact(root,platform,'lab',BIND,proof,authorized=True,test=True)
        ph.page='chat'
        observed,_=review.observed_rows(ph.layout(),TARGET,native.SPECS[platform])
        source=media.signature(observed);plan=review.select_images(ph.layout(),platform,TARGET,source)
        media.remember_unread(root,item.scope,1,identity_verified=True)
        media.mark(root,item.scope,'media_review',json.dumps(source),json.dumps({'reason':'unverified_content','types':types}))
        ph.page='inbox'
        app=SimpleNamespace(work=root,access=Mock());app.access.binding.return_value={'config':'fake'}
        records.preferences(root,'save-profile',{'name':'offline persona','revision':0,'style':'short','use_by_default':True})
        cfg=model.Settings('local://harness','fixture',provider='harness',allow_private=True)
        provider=Mock();provider.complete.return_value={'items':[{'number':1,'text':'两张图风格很不同'}]}
        stack.enter_context(patch.object(once,'session',return_value=nullcontext((ph,BIND,Mock()))))
        stack.enter_context(patch.object(live,'binding',return_value=({'device':{},'_binding':BIND},'fake',None)))
        stack.enter_context(patch.object(model,'load_settings',return_value=cfg))
        stack.enter_context(patch.object(model,'create_provider',return_value=provider))
        return app,ph,item,plan,provider

    def test_two_images_and_text_one_ordered_preview_and_draft(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d)
                app,ph,item,plan,provider=self.setup_case(root,stack,platform,[
                    customer('direct','图片消息'),customer('text','对比这两张'),customer('direct','照片')
                ],['image'])
                self.assertEqual([n for n,r in plan.previews],[1,3])
                crop=stack.enter_context(patch.object(review,'crop_many_visible',return_value=b'\xff\xd8sheet'))
                single=stack.enter_context(patch.object(review,'crop_visible'))
                result=review.draft_image(app,platform,'lab',item.account,item.contact)
                self.assertEqual(result['status'],'drafted')
                self.assertEqual(result['image_count'],2);self.assertEqual(result['unresolved_types'],[])
                self.assertEqual(result['coverage'],'visible_thumbnail_only')
                crop.assert_called_once();single.assert_not_called()
                self.assertEqual(crop.call_args.args[-1],[r for _,r in plan.previews])
                provider.complete.assert_called_once()
                req=provider.complete.call_args.args[0]
                self.assertEqual(req['private_scope'],'social')
                self.assertEqual(req['items'][0]['previews'],[{'number':1,'position':1},{'number':3,'position':2}])
                self.assertIn('对比这两张',str(req['items'][0]['context']))
                self.assertEqual(ph.sent,[]);self.assertEqual(ph.page,'inbox')
                self.assertEqual(media.get_pending(root,item.scope)['status'],'media_review')

    def test_mixed_unverified_attachments_are_held_not_inferred(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d)
                app,ph,item,plan,provider=self.setup_case(root,stack,platform,[
                    customer('direct','图片消息'),customer('direct','语音消息，3秒'),
                    customer('direct','文件消息：private-contract.pdf')
                ],['image','voice','file'])
                self.assertEqual(len(plan.previews),1)
                crop=stack.enter_context(patch.object(review,'crop_visible',return_value=b'\xff\xd8image'))
                result=review.draft_image(app,platform,'lab',item.account,item.contact)
                self.assertEqual(result['status'],'drafted')
                self.assertEqual(result['coverage'],'partial_visible_thumbnail_only')
                self.assertEqual(result['unresolved_types'],['voice','file'])
                self.assertIn('语音、文件仍待人工核对',result['reason'])
                req=provider.complete.call_args.args[0]
                self.assertNotIn('private-contract.pdf',str(req));self.assertNotIn('3秒',str(req))
                self.assertTrue(req['items'][0]['unresolved_items'])
                self.assertEqual(media.get_pending(root,item.scope)['status'],'media_review')
                self.assertEqual(ph.sent,[]);self.assertEqual(ph.page,'inbox')
                provider.complete.return_value={'items':[{'number':1,'skip':'需要附件内容'}]}
                result=review.draft_image(app,platform,'lab',item.account,item.contact)
                self.assertEqual(result['status'],'needs_review');self.assertNotIn('text',result)
                self.assertEqual(crop.call_count,2)

    def test_unverified_only_does_not_call_model_capture_or_open_attachment(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d)
                app,ph,item,plan,provider=self.setup_case(root,stack,platform,[
                    customer('direct','语音消息，3秒'),customer('direct','文件消息：private-contract.pdf'),
                    customer('direct','视频附件')
                ],['voice','file','video_attachment'])
                self.assertFalse(plan.previews)
                with patch.object(review,'crop_visible') as single,patch.object(review,'crop_many_visible') as many,patch.object(model,'load_settings') as load:
                    result=review.draft_image(app,platform,'lab',item.account,item.contact)
                self.assertEqual(result['status'],'needs_review')
                self.assertEqual(result['unresolved_types'],['voice','file','video_attachment'])
                self.assertIn('语音、文件、直接视频仍待人工核对',result['reason'])
                self.assertNotIn('text',result)
                load.assert_not_called();single.assert_not_called();many.assert_not_called();provider.complete.assert_not_called()
                self.assertEqual(ph.sent,[]);self.assertEqual(ph.opens,0);self.assertEqual(ph.page,'inbox')
                self.assertEqual(media.get_pending(root,item.scope)['status'],'media_review')

    def test_multisheet_only_contains_selected_pixels_and_gutters(self):
        w,h=5,7
        source=bytes(v for y in range(h) for x in range(w) for v in (y*10+x,11,22,255))
        sw,sh,sheet=review.compose_sheet(w,h,source,[(1,0,4,2),(0,4,2,7)])
        self.assertEqual((sw,sh),(3,17))
        def px(x,y):return tuple(sheet[(y*sw+x)*4:(y*sw+x+1)*4])
        self.assertEqual([px(x,0)[0] for x in range(3)],[1,2,3])
        self.assertEqual([px(x,1)[0] for x in range(3)],[11,12,13])
        self.assertEqual(px(1,5),(232,232,232,255))
        self.assertEqual([px(x,14)[0] for x in range(3)],[40,41,232])
        self.assertEqual([px(x,16)[0] for x in range(3)],[60,61,232])
        with self.assertRaises(ValueError):review.compose_sheet(w,h,source,[(1,0,4,3),(0,2,2,7)])

    def test_native_negative_or_clipped_image_is_not_previewable(self):
        for platform in ('douyin','xhs'):
            ph=Handset(platform);ph.reset_round('fixture','text');ph.page='chat';ph.locked=False;ph.awake=True
            ph.rows=[customer('direct','图片消息')]
            tree=ph.layout()
            image=next(n for n in tree.iter('node') if n.get('content-desc')=='图片消息')
            image.set('bounds','[195,-10][875,920]')
            observed,_=review.observed_rows(tree,TARGET,native.SPECS[platform])
            self.assertNotIn('preview_rect',observed[0])
            plan=review.select_images(tree,platform,TARGET,media.signature(observed))
            self.assertFalse(plan.previews)
            self.assertEqual(plan.unresolved[0][2],'image_not_fully_visible')

    def test_hidden_native_image_or_ancestor_never_cropped(self):
        for platform in ('douyin','xhs'):
            for level in ('image','parent','row'):
                with self.subTest(platform=platform,level=level),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                    root=Path(d)
                    app,ph,item,plan,provider=self.setup_case(root,stack,platform,[customer('direct','图片消息')],['image'])
                    self.assertEqual(len(plan.previews),1)
                    original=ph.layout
                    def hidden(*args,**kwargs):
                        tree=original(*args,**kwargs)
                        if ph.page=='chat':
                            image=next(n for n in tree.iter('node') if n.get('content-desc')=='图片消息')
                            parents={c:n for n in tree.iter() for c in n}
                            row=review.chat_view(tree,TARGET,native.SPECS[platform])[0].findall('node')[0]
                            chosen={'image':image,'parent':parents[image],'row':row}[level]
                            chosen.set('visible-to-user','false')
                        return tree
                    with patch.object(ph,'layout',side_effect=hidden),patch.object(review,'crop_visible') as crop,patch.object(review,'crop_many_visible') as many:
                        result=review.draft_image(app,platform,'lab',item.account,item.contact)
                    self.assertEqual((result['status'],result['image_count'],result['coverage']),('needs_review',0,'unverified_content'))
                    self.assertEqual(result['unresolved_items'],[{'number':1,'kind':'image','reason':'image_not_fully_visible'}])
                    crop.assert_not_called();many.assert_not_called();provider.complete.assert_not_called()
                    self.assertEqual((ph.page,ph.sent),('inbox',[]))
                    self.assertEqual(media.get_pending(root,item.scope)['status'],'media_review')

    def test_crop_many_uses_one_capture_and_validated_rectangles(self):
        # Use a tiny synthetic source image and mock only WinRT decoding/encoding.
        ph=Mock()
        ph.control.remaining.return_value=15
        ph.capture.return_value=b'test PNG'
        data=bytes((2,3,4,255))*(5*7)
        encode=Mock(return_value=b'\xff\xd8sheet')
        decoder=Mock(return_value=(5,7,data))
        fake=SimpleNamespace(pixels=decoder,region_jpeg=encode)
        with patch.dict(sys.modules,{'phoneflow.device.windows_ocr':fake}),patch.object(review,'size',return_value=(5,7)):
            output=review.crop_many_visible(ph,'pkg',Mock(),[(1,0,4,2),(0,4,2,7)])
        self.assertEqual(output,b'\xff\xd8sheet')
        ph.capture.assert_called_once_with('pkg')
        self.assertEqual(encode.call_args.args[:2],(3,17))
        self.assertEqual(encode.call_args.args[3],(0,0,3,17))


    def test_four_preview_limit_and_overlapping_geometry(self):
        rows=[dict(actor='customer',kind='image',text='图片消息',preview_rect=(100,400+i*100,200,480+i*100)) for i in range(5)]
        editor=Element('node',{'text':'','focused':'false'})
        view=(Element('node',{'bounds':'[0,300][1216,2300]'}),editor,1216,2688)
        with patch.object(review,'observed_rows',return_value=(rows,editor)),patch.object(review,'chat_view',return_value=view),patch.object(review,'size',return_value=(1216,2688)):
            plan=review.select_images(Mock(),'douyin',TARGET,media.signature(rows))
            self.assertEqual(len(plan.previews),4)
            self.assertEqual(plan.unresolved,((5,'image','preview_limit'),))
            rows[1]['preview_rect']=(100,450,200,530)
            with self.assertRaises(TargetUnavailable):review.select_images(Mock(),'douyin',TARGET,media.signature(rows))

    def test_external_model_without_private_consent_cannot_open_image_chat(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d)
                app,ph,item,plan,provider=self.setup_case(root,stack,platform,[customer('direct','图片消息')],['image'])
                no_consent=model.Settings('https://fixture.invalid/v1/chat/completions','fixture',provider='openai',allow_private=True,allow_social_private=False)
                with patch.object(model,'load_settings',return_value=no_consent),patch.object(native,'own_inbox') as inbox,patch.object(review,'crop_visible') as crop:
                    with self.assertRaises(model.ModelUnavailable):review.draft_image(app,platform,'lab',item.account,item.contact)
                inbox.assert_not_called();crop.assert_not_called();provider.complete.assert_not_called()


    def supplied(self,n,kind,source,text):
        return {'number':n,'kind':kind,'source':source,'text':text,'confirmed':True}

    def test_operator_confirmed_voice_file_and_video_draft_without_native_read(self):
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d)
                app,ph,item,plan,provider=self.setup_case(root,stack,platform,[
                    customer('direct','语音消息，3秒'),customer('direct','文件消息：secret.pdf'),
                    customer('direct','视频附件')
                ],['voice','file','video_attachment'])
                pending=media.get_pending(root,item.scope)
                ref=review.review_ref(pending['source'],item.scope,pending['updated'])
                self.assertEqual(review.confirmed_choices(pending['source']),[
                    {'number':1,'kind':'voice','source':'manual_transcript'},
                    {'number':2,'kind':'file','source':'manual_file_excerpt'},
                    {'number':3,'kind':'video_attachment','source':'manual_description'}])
                supplied=[self.supplied(1,'voice','manual_transcript','人工转写：明天几点？'),
                          self.supplied(2,'file','manual_file_excerpt','文件节选：上午九点'),
                          self.supplied(3,'video_attachment','manual_description','视频中展示会议室')]
                result=review.draft_confirmed_attachments(app,platform,'lab',item.account,item.contact,supplied,expected_source=ref)
                self.assertEqual(result['status'],'drafted')
                self.assertEqual(result['coverage'],'operator_confirmed_only')
                self.assertEqual(result['operator_confirmed_count'],3);self.assertFalse(result['unresolved_types'])
                self.assertIn('非程序直接读取附件',result['reason'])
                req=provider.complete.call_args.args[0]
                self.assertEqual(req['private_scope'],'social')
                self.assertNotIn('image',req);self.assertNotIn('secret.pdf',str(req))
                self.assertEqual([e['number'] for e in req['items'][0]['operator_confirmed_attachments']],[1,2,3])
                self.assertEqual(ph.sent,[]);self.assertEqual(ph.opens,0);self.assertEqual(ph.page,'inbox')
                self.assertEqual(pending,media.get_pending(root,item.scope))
                # Partial materials keep other attachments explicitly unresolved.
                result=review.draft_confirmed_attachments(app,platform,'lab',item.account,item.contact,supplied[:1],expected_source=ref)
                self.assertEqual(result['coverage'],'partial_operator_confirmed')
                self.assertEqual(result['unresolved_types'],['file','video_attachment'])

    def test_local_machine_audio_draft_both_platforms_never_claims_operator_or_native(self):
        from phoneflow import local_audio_review as audio
        from phoneflow.console import social_private
        from test_m75_local_audio import wav
        from threading import Event
        import time
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as d,ExitStack() as stack:
                root=Path(d)
                app,ph,item,plan,provider=self.setup_case(root,stack,platform,[{'actor':'operator','kind':'text','text':'前一句'},customer('direct','语音消息，3秒')],['voice'])
                stack.enter_context(patch.object(social_private,'binding',return_value=BIND))
                stack.enter_context(patch.object(audio,'runtime_root',return_value=Path('fixture')))
                from phoneflow.device.queue import Foreground
                stack.enter_context(patch.object(audio,'Foreground',side_effect=lambda identity:Foreground(identity,root/'.local'/'fixture-locks')))
                stack.enter_context(patch.object(audio,'recognize',return_value='机器转写 未确认'))
                p=media.get_pending(root,item.scope);ref=review.review_ref(p['source'],item.scope,p['updated'])
                scope={'device':'lab','platform':platform,'account':item.account,'contact':item.contact}
                job=audio.start(app,{**scope,'review_ref':audio.binding_ref(p,item),'number':1,'confirmed':True,'audio':wav()})
                end=time.monotonic()+5
                while time.monotonic()<end:
                    if audio.status(app,{**scope,'id':job['id']})['state']=='completed':break
                    time.sleep(.02)
                r=review.draft_confirmed_attachments(app,platform,'lab',item.account,item.contact,None,expected_source=ref,machine_job=job['id'])
                self.assertEqual(r['status'],'drafted');self.assertEqual(r['operator_confirmed_count'],0);self.assertEqual(r['coverage'],'unverified_local_machine_transcript')
                req=provider.complete.call_args.args[0];self.assertTrue(req['social_attachment_local_audio_review']);self.assertNotIn('operator_confirmed_attachments',req['items'][0]);self.assertEqual(req['items'][0]['local_machine_audio'][0]['coverage'],'unverified_partial_transcript')
                self.assertEqual(ph.sent,[]);self.assertEqual(p,media.get_pending(root,item.scope))
                with self.assertRaises(TargetUnavailable):review.draft_confirmed_attachments(app,platform,'lab',item.account,item.contact,None,expected_source=ref,machine_job='0'*32)
                self.assertEqual(provider.complete.call_count,1)

    def test_manual_evidence_rejects_stale_source_wrong_kind_unconfirmed_and_duplicates(self):
        root=Path('.')
        source=[('operator','text','之前','','',False),('customer','voice','语音','','',False),
                ('customer','file','文件','','',False),('customer','text','其他文字','','',False)]
        self.assertEqual([c['number'] for c in review.confirmed_choices(source)],[1,2])
        a=self.supplied(1,'voice','manual_transcript','确认转写')
        for supplied in ([{**a,'confirmed':False}],[{**a,'kind':'file'}],[{**a,'source':'manual_description'}],
                         [{**a,'number':3}],[a,a],[{**a,'text':'   '}],[{**a,'number':True}]):
            with self.assertRaises(TargetUnavailable):review.confirmed_attachment_evidence(source,supplied)
        self.assertNotEqual(review.review_ref(source,('douyin','d','a','c'),'1'),review.review_ref(source,('douyin','d','a','other'),'1'))
        self.assertNotEqual(review.review_ref(source,('douyin','d','a','c'),'1'),review.review_ref(source+[('customer','text','new','','',False)],('douyin','d','a','c'),'1'))
        self.assertNotEqual(review.review_ref(source,('douyin','d','a','c'),'1'),review.review_ref(source,('douyin','d','a','c'),'2'))
        with tempfile.TemporaryDirectory() as d,ExitStack() as stack:
            root=Path(d)
            app,ph,item,plan,provider=self.setup_case(root,stack,'douyin',[customer('direct','语音消息，3秒')],['voice'])
            pending=media.get_pending(root,item.scope)
            ref=review.review_ref(pending['source'],item.scope,pending['updated'])
            with patch.object(native,'own_inbox') as inbox:
                with self.assertRaises(TargetUnavailable):review.draft_confirmed_attachments(app,'douyin','lab',item.account,item.contact,[a],expected_source='stale')
            inbox.assert_not_called();provider.complete.assert_not_called()
            def changed(*args):
                ph.rows.append(customer('text','新消息'))
                return {'items':[{'number':1,'text':'旧回复'}]}
            provider.complete.side_effect=changed
            with self.assertRaises(TargetUnavailable):review.draft_confirmed_attachments(app,'douyin','lab',item.account,item.contact,[a],expected_source=ref)
            self.assertEqual(ph.sent,[])
