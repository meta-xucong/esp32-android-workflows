"""Stateful offline integration: no ADB, real accounts, API or real publication.

Only handset transport, image encoder and model provider are synthetic. Exercise
Access, native XML parsers and account lookup, one/run, real model request
validation, compose/recheck, SQLite pending and independent Fence.
"""
import base64
import json
import sqlite3
import tempfile
import unittest
from contextlib import nullcontext, ExitStack, closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree as E

from phoneflow import live, ownership, social_private_once as once, social_media_reply as media
from phoneflow.adapters import social_identity as native
from phoneflow.adapters.social_private_native import observed_rows
from phoneflow.assistant import model, records
from phoneflow.console.access import Access, AccessError
from phoneflow.device import screen
from phoneflow.device.commands import CommandTimeout, Control, PhoneCallActive, PhoneOwnerActive
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import n, native_inbox, TARGET, ME
from test_social_private_once import profile

BIND={'stable':True,'device_id':'offline-device','revision':'offline-rev'}
LOCK='  mWakefulness={}\n  showing={}\n  occluded=false\n'


class Handset:
    def __init__(self,platform):
        self.platform=platform; self.spec=native.SPECS[platform]; self.pkg=self.spec.package
        self.name=TARGET; self.account=platform+'-own'; self.contact=platform+'-peer'; self.control=Control(run_timeout=360)
        self.page='inbox'; self.awake=True; self.locked=False; self.pin_view=False
        self.keyboard=False; self.focused=False; self.draft=''; self.unread=0
        self.rows=[]; self.sent=[]; self.opens=0; self.captures=0; self.wakes=0; self.pin_entries=0
        self.sleep_during_layout=False; self.notice_due=False; self.notices=0
        self.fail_write=False; self.fail_send=False; self.delay_ready=0; self.bad_media=False; self.change_during_model=False
        self.auto_confirm=True; self.confirm_pending=False; self.confirm_presses=0; self.call_once=False; self.call_events=0; self.popup_count=0; self.ai_recoveries=0
        self.reset_round('initial','text')

    def reset_round(self,ident,kind):
        self.control=Control(run_timeout=360)
        self.page='inbox'; self.keyboard=False; self.focused=False; self.draft=''
        self.unread=1; self.current_id=ident; self.kind=kind; self.media_title='Original tutorial '+ident
        self.author='Creator '+ident
        old=self.sent[-1] if self.sent else 'initial operator message'
        self.rows=[{'actor':'operator','kind':'text','text':old},
                   {'actor':'customer','kind':'text' if kind=='text' else 'media',
                    'text':'Question '+ident if kind=='text' else self.media_title}]
        self.locked=True; self.awake=False; self.pin_view=False
        self.notice_due=self.platform=='xhs' and kind!='text'
        self.fail_write=False; self.fail_send=False; self.bad_media=False; self.change_during_model=False; self.delay_ready=0
        self.focused=False; self.confirm_pending=False; self.auto_confirm=True; self.call_once=False

    def guard_call(self,**kwargs):
        if self.call_once and self.page=="chat" and not self.locked:
            self.call_once=False;self.call_events+=1;raise PhoneCallActive
    def pause(self,_):self.control.remaining()
    def require_focus(self,package):
        assert package==self.pkg and not self.locked
    def focused_component(self,package):
        self.require_focus(package)
        return b'0',(b'com.xingin.authorization.NotificationAuthorizationTranslucentActivity' if self.page=='notice' else self.page.encode())
    def keyboard_visible(self):return self.keyboard
    def _send(self,args,*,stdin=None,timeout=None):
        cmd=args[-1]
        if cmd==screen.STATE:
            if self.delay_ready and self.confirm_pending:
                self.delay_ready-=1
                if self.delay_ready==0:self.locked=False;self.confirm_pending=False
            return LOCK.format('Awake' if self.awake else 'Dozing','true' if self.locked else 'false').encode()
        if cmd==screen.FOCUS:
            assert self.awake and self.locked and self.pin_view
            return b''
        if cmd==screen.KEYS:
            assert self.awake and self.locked and self.pin_view and stdin
            self.pin_entries+=1
            if self.auto_confirm:
                if self.delay_ready:self.confirm_pending=True
                else:self.locked=False
            else:self.confirm_pending=True
            return b''
        if 'KEYCODE_ENTER' in cmd:
            assert self.locked and self.confirm_pending
            self.confirm_presses+=1;self.locked=False;self.confirm_pending=False;return b''
        raise AssertionError('unexpected transport operation')
    def shell(self,*args):
        assert args==('wm','dismiss-keyguard')
        assert self.awake and self.locked;self.pin_view=True
    def key(self,key):
        if key=='WAKEUP':
            self.wakes+=1;self.awake=True;return
        assert key=='BACK' and not self.locked
        if self.page in ('post','contact'):self.page='chat'
        elif self.page=='chat':
            if self.keyboard:self.keyboard=False
            elif self.notice_due and self.sent and self.rows[-1]['actor']=='operator':
                self.page='notice';self.notice_due=False
            else:self.page='inbox';self.focused=False
        else:raise AssertionError('unexpected back '+self.page)
    def capture(self,package):
        assert package==self.pkg
        if self.page in ('upgrade','unknown_prompt'):return b'popup fixture'
        assert self.page=='post'
        self.captures+=1
        return json.dumps({'title':self.media_title,'author':self.author,'kind':self.kind,'frame':self.captures}).encode()
    def _nav(self,root):
        p=root.find('node')
        n(p,self.pkg,'android.widget.TextView','[800,2530][920,2660]',text='消息',click=True)
        n(p,self.pkg,'android.widget.TextView','[1000,2530][1150,2660]',text='我',click=True)
        return root
    def _chat(self):
        pkg=self.pkg; xhs=self.platform=='xhs'; root=E.Element('hierarchy');p=n(root,pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
        head=n(p,pkg,'android.view.ViewGroup','[220,105][650,200]',click=True)
        n(head,pkg,'android.widget.TextView','[270,125][530,185]','0_resource_name_obfuscated' if xhs else 'vwp',text=self.name)
        v=n(p,pkg,'androidx.recyclerview.widget.RecyclerView','[0,465][1216,2362]' if xhs else '[0,239][1216,2360]','0_resource_name_obfuscated' if xhs else 'v6i')
        hint='发消息…' if xhs else ('\u2006发消息' if self.focused else '\u2006发消息或按住说话...')
        n(p,pkg,'android.widget.EditText','[195,2525][897,2655]','0_resource_name_obfuscated' if xhs else 'msg_et',self.draft or hint,focused=self.focused)
        if self.draft:n(p,pkg,'android.widget.Button','[1000,2525][1170,2655]',text='发送',click=True)
        for i,r in enumerate(self.rows):
            y=500+i*525
            if not xhs:
                row=n(v,pkg,'android.widget.FrameLayout',f'[0,{y}][1216,{y+500}]')
                ax=39 if r['actor']=='customer' else 1069
                n(row,pkg,'android.widget.Button',f'[{ax},{y}][{ax+108},{y+108}]','dt_',desc=(self.name if r['actor']=='customer' else ME)+'的头像')
                if r['kind']=='text':
                    b=n(row,pkg,'android.widget.LinearLayout',f'[173,{y}][1043,{y+200}]','content_layout')
                    n(b,pkg,'android.widget.TextView',f'[212,{y+20}][1004,{y+150}]',text=r['text'])
                elif r['kind']=='direct':
                    n(row,pkg,'android.widget.ImageView',f'[195,{y+10}][875,{y+420}]',desc=r['text'],click=True)
                else:
                    n(row,pkg,'android.widget.FrameLayout',f'[195,{y+10}][875,{y+420}]','sof',text=self.media_title+'视频',click=True)
                    n(row,pkg,'android.widget.TextView',f'[210,{y+425}][800,{y+480}]','fqg',text=self.author)
                continue
            row=n(v,pkg,'android.widget.LinearLayout',f'[0,{y}][1216,{y+500}]',click=True)
            f=n(row,pkg,'android.widget.FrameLayout',f'[0,{y}][1216,{y+500}]')
            g=n(f,pkg,'android.view.ViewGroup',f'[52,{y}][1164,{y+500}]')
            ax=52 if r['actor']=='customer' else 1047
            av=n(g,pkg,'android.widget.RelativeLayout',f'[{ax},{y}][{ax+117},{y+123}]')
            n(av,pkg,'android.widget.ImageView',f'[{ax},{y}][{ax+117},{y+123}]',click=True)
            b=n(g,pkg,'android.widget.FrameLayout',f'[195,{y}][878,{y+490}]')
            outer=n(b,pkg,'android.widget.LinearLayout',f'[195,{y}][878,{y+490}]')
            if r['kind']=='text':
                inner=n(outer,pkg,'android.widget.LinearLayout',f'[195,{y}][878,{y+490}]')
                n(inner,pkg,'android.widget.TextView',f'[195,{y}][878,{y+490}]',text=r['text'])
            elif r['kind']=='direct':
                n(outer,pkg,'android.widget.ImageView',f'[195,{y}][878,{y+490}]',desc=r['text'],click=True)
            else:
                vg=n(outer,pkg,'android.view.ViewGroup',f'[195,{y}][878,{y+490}]')
                card=n(vg,pkg,'android.widget.LinearLayout',f'[195,{y}][878,{y+490}]',click=True)
                img=n(card,pkg,'android.widget.RelativeLayout',f'[195,{y}][878,{y+250}]')
                n(img,pkg,'android.widget.ImageView',f'[195,{y}][878,{y+250}]')
                n(card,pkg,'android.widget.TextView',f'[228,{y+260}][845,{y+340}]',text=self.media_title)
                by=n(card,pkg,'android.widget.LinearLayout',f'[228,{y+350}][845,{y+420}]')
                n(by,pkg,'android.widget.ImageView',f'[228,{y+350}][280,{y+420}]')
                n(by,pkg,'android.widget.TextView',f'[307,{y+350}][580,{y+420}]',text=self.author)
        if xhs and len(self.rows)>3:
            # Keep the scripted visible rows in the list. Formerly the fourth
            # image extended into the editor and later ones below the screen.
            from phoneflow.device.views import bounds
            def screen_y(y):
                return 500+round((y-500)*1850/(525*len(self.rows)))
            for item in v.iter("node"):
                if item is v:continue
                left,top,right,bottom=bounds(item)
                item.set("bounds",f"[{left},{screen_y(top)}][{right},{screen_y(bottom)}]")
        return root
    def layout(self,**kwargs):
        if self.locked:
            root=E.Element('hierarchy')
            if self.pin_view:
                n(root,'com.android.systemui','android.widget.EditText','[200,300][900,400]','pinEntry','masked' if self.confirm_pending and not self.auto_confirm else '',focused=True)
                if self.sleep_during_layout:self.sleep_during_layout=False;self.awake=False;self.pin_view=False
            else:n(root,'com.android.systemui','android.view.View','[0,0][1216,2688]','keyguard_root_view')
            return root
        if self.page=='inbox':
            root,_,_,row=native_inbox(self.pkg)
            row.set('content-desc',TARGET+(f',未读{self.unread}条消息,测试' if self.unread and self.platform=='douyin' else f',\u0020{self.unread}条未读消息' if self.unread else ',已读'))
            return self._nav(root)
        if self.page=='own':return self._nav(profile(self.platform,ME,self.account,True)[0])
        if self.page=='contact':return profile(self.platform,self.name,self.contact,False)[0]
        if self.page=='chat':return self._chat()
        if self.page=='post':
            root=E.Element('hierarchy');n(root,self.pkg,'android.widget.TextView','[0,0][1216,2688]',text=self.media_title);return root
        if self.page in ('upgrade','unknown_prompt'):
            root=E.Element('hierarchy');wrap=n(root,self.pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
            words=("免流量升级","立即安装","稍后再说") if self.page=='upgrade' else ("版本更新","稍后再说")
            for i,word in enumerate(words):
                n(wrap,self.pkg,'android.widget.TextView',f'[100,{100+i*100}][500,{180+i*100}]',text=word,click=(word=="稍后再说"))
            return root
        if self.page=='notice':
            from phoneflow.assistant.screen_recovery import NOTICE_PRIVATE
            root=E.Element('hierarchy');wrap=n(root,self.pkg,'android.widget.FrameLayout','[0,0][1216,2688]')
            for i,word in enumerate(sorted(NOTICE_PRIVATE)):
                n(wrap,self.pkg,'android.widget.TextView',f'[100,{100+i*100}][500,{180+i*100}]',text=word,click=(word=='取消'))
            return root
        raise AssertionError(self.page)
    def tap(self,x,y):
        assert not self.locked
        if self.page in ('inbox','own') and y>2500:
            self.page='own' if x>950 else 'inbox';return
        if self.page=='inbox':
            assert 650<y<1150;self.page='chat';self.unread=0;self.focused=False;return
        if self.page in ('upgrade','unknown_prompt'):
            assert y==(340 if self.page=='upgrade' else 240)
            self.popup_count+=1;self.page='inbox';return
        if self.page=='notice':
            self.notices+=1;self.page='inbox';self.focused=False;return
        assert self.page=='chat'
        if y<240:self.page='contact';return
        if y>2450:
            if x>950:
                assert self.draft
                self.sent.append(self.draft);self.rows.append({'actor':'operator','kind':'text','text':self.draft})
                self.draft='';self.keyboard=False
                self.focused=self.platform=='xhs'
                if self.fail_send:
                    self.fail_send=False;raise CommandTimeout
            else:self.focused=True;self.keyboard=True
            return
        assert self.kind!='text'
        self.page='post';self.opens+=1
    def write(self,text):
        assert self.page=='chat' and self.focused and self.keyboard and not self.draft
        self.draft=text
        if self.fail_write:self.fail_write=False;raise CommandTimeout
    def complete(self,req,deadline):
        if req['phase']=='screen_recovery':
            self.ai_recoveries+=1
            assert '稍后再说' in req['items'][0]['dismiss_candidates']
            return {'items':[{'number':1,'choice':'dismiss','label':'稍后再说','reason':'synthetic optional upgrade'}]}
        if req['phase']=='social_media':
            items=[]
            for row,image in zip(req['items'],req['images']):
                frame=json.loads(base64.b64decode(image.split(',',1)[1]))
                items.append({'number':row['number'],'match':not self.bad_media,'visible_title':frame['title'],
                              'visible_author':frame['author'],'kind':'video' if frame['kind']=='video' else 'image_post',
                              'observation':'Synthetic frame '+str(frame['frame'])})
            return {'items':items}
        assert req['phase']=='draft' and req['settings']['name']=='offline persona'
        assert req['settings']['shared_reply_style']==records.SHARED_REPLY_STYLE
        item=req['items'][0];assert item['platform']==self.platform
        assert self.current_id in str(item['context'])
        if self.kind!='text':
            assert item['selected_content']['frames_verified']==3
            assert item['selected_content']['audio']=='unavailable'
        if self.change_during_model:
            self.change_during_model=False;self.rows.append({'actor':'customer','kind':'text','text':'Another question '+self.current_id})
        return {'items':[{'number':1,'text':'哈哈，确实有点意思！'+self.current_id}]}


class SocialScenarioStress(unittest.TestCase):
    def test_both_platforms_repeated_stateful_rounds(self):
        with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
            root=Path(d); authority=root/'isolated-authority.sqlite3'
            stack.enter_context(patch.object(ownership,'authority_path',return_value=authority))
            stack.enter_context(patch.object(live,'binding',return_value=({'_binding':BIND,'_lock_key':'synthetic','device':{}},'fake',None)))
            records.preferences(root,'save-profile',{'name':'offline persona','revision':0,'style':'short casual','use_by_default':True})
            cfg=model.Settings('local://harness','synthetic',provider='harness',allow_private=True)
            stack.enter_context(patch.object(model,'load_settings',return_value=cfg))
            stack.enter_context(patch('phoneflow.device.windows_ocr.recovery_jpeg',side_effect=lambda raw,*a,**kw:raw))
            access=Access({'lab':(root/'fake.toml',None)})
            app=SimpleNamespace(work=root,access=access)
            for platform in ('douyin','xhs'):
                phone=Handset(platform)
                with ExitStack() as scenario:
                    scenario.enter_context(patch.object(access,'target',side_effect=lambda *a,**kw:nullcontext((phone,BIND))))
                    scenario.enter_context(patch.object(once,'session',side_effect=lambda *a,**kw:nullcontext((phone,BIND,Mock()))))
                    scenario.enter_context(patch.object(model,'create_provider',return_value=phone))
                    scenario.enter_context(patch('phoneflow.device.text_input.prepare_text',side_effect=lambda ph,pkg,text,**kw:lambda:phone.write(text)))
                    proof=native.ContactProof(platform,phone.account,phone.contact,TARGET,(b'0',b'chat'))
                    item=once.save_contact(root,platform,'lab',BIND,proof,authorized=True,test=True)
                    expected=60
                    for i in range(expected):
                        with self.subTest(platform=platform,round=i):
                            kind=('text','video','image_post')[i%3] if platform=='xhs' else ('text','video')[i%2]
                            phone.reset_round(f'{platform}-{i}',kind)
                            before=phone.pin_entries
                            if i%4==1:phone.auto_confirm=False
                            if i%4==2:phone.delay_ready=2
                            with self.assertRaises(AccessError) as err:access.ready('lab')
                            self.assertEqual(err.exception.status,'locked')
                            if i%4==3:phone.sleep_during_layout=True
                            self.assertTrue(access.unlock({'device':'lab','challenge':err.exception.token,'pin':'0000'})['ready'])
                            self.assertEqual(phone.pin_entries,before+1)
                            if i%4==1:phone.fail_write=True
                            result=once.run(app,platform,'lab',send=True)
                            self.assertEqual(result['results'][0]['status'],'confirmed')
                            self.assertEqual(phone.page,'inbox')
                            self.assertEqual(len(phone.sent),i+1)
                            self.assertTrue(phone.sent[-1].endswith(once.TEST_MARKER))
                            self.assertNotIn('，',phone.sent[-1]);self.assertNotIn('！',phone.sent[-1])
                            self.assertEqual(media.get_pending(root,item.scope)['status'],'confirmed')
                            repeat=once.run(app,platform,'lab',send=True)
                            self.assertEqual(repeat['status'],'no_unread')
                            self.assertEqual(len(phone.sent),i+1)
                    self.assertEqual(phone.pin_entries,expected)
                    self.assertEqual(phone.confirm_presses,expected//4)
                    self.assertEqual(phone.wakes,expected+expected//4)
                    self.assertEqual(phone.opens,expected*2//3 if platform=='xhs' else expected//2)
                    self.assertEqual(phone.captures,4*phone.opens)
                    if platform=='xhs':self.assertEqual(phone.notices,phone.opens)
                    print(f'OFFLINE {platform}: {expected} rounds, {phone.pin_entries} unlocks, {phone.opens} media, {phone.captures} frames, {len(phone.sent)} single sends, {phone.notices} notification recoveries')
                    # A stale badge after a confirmed send must not cause another
                    # model request, lose submission evidence, or resend.
                    phone.unread=1
                    stale=once.run(app,platform,'lab',send=True)
                    self.assertIn(stale['results'][0]['status'],{'already_replied','no_unread','confirmed'})
                    self.assertEqual(media.get_pending(root,item.scope)['status'],'confirmed')
                    self.assertEqual(len(phone.sent),expected)
                    # A process restart between storing the unread badge and
                    # opening the chat must preserve the prior receipt.
                    media.remember_unread(root,item.scope,1,identity_verified=True)
                    phone.unread=0
                    restarted=once.run(app,platform,'lab',send=True)
                    self.assertEqual(restarted['results'][0]['status'],'already_replied')
                    self.assertEqual(media.get_pending(root,item.scope)['status'],'confirmed')
                    self.assertEqual(len(phone.sent),expected)
                    # A send tap can succeed before the transport times out.
                    # Reconciliation must read back the same message only.
                    phone.reset_round(platform+'-ambiguous-send','text')
                    phone.locked=False;phone.awake=True;phone.fail_send=True
                    failed=once.run(app,platform,'lab',send=True)
                    self.assertEqual(failed['status'],'partial')
                    self.assertEqual(media.get_pending(root,item.scope)['status'],'unknown')
                    self.assertEqual(len(phone.sent),expected+1)
                    self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                    self.assertEqual(len(phone.sent),expected+1)
                    self.assertEqual(once.run(app,platform,'lab',send=True)['status'],'no_unread')
                    # Reconciliation also preserves incoming follow-up after an
                    # ambiguous submission rather than requiring another badge.
                    phone.reset_round(platform+'-ambiguous-followup','text')
                    phone.locked=False;phone.awake=True;phone.fail_send=True
                    self.assertEqual(once.run(app,platform,'lab',send=True)['status'],'partial')
                    phone.rows.append({'actor':'customer','kind':'text','text':'Follow-up '+phone.current_id})
                    self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                    self.assertEqual(media.get_pending(root,item.scope)['status'],'pending')
                    # The model response must differ from the prior sent reply.
                    phone.current_id=platform+'-followup'
                    phone.rows[-1]['text']='Follow-up '+phone.current_id
                    self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                    self.assertEqual(len(phone.sent),expected+3)
                    # New customer text during model think invalidates the old draft;
                    # the pending turn must remain recoverable and no stale send.
                    phone.reset_round(platform+'-new-context','text')
                    phone.locked=False;phone.awake=True;phone.change_during_model=True
                    self.assertEqual(once.run(app,platform,'lab',send=True)['status'],'partial')
                    self.assertEqual(len(phone.sent),expected+3)
                    self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                    self.assertEqual(len(phone.sent),expected+4)
                    # A simulated incoming phone call interrupts the chat read;
                    # one bounded recovery resumes the persisted task.
                    phone.reset_round(platform+'-call','text')
                    phone.locked=False;phone.awake=True;phone.call_once=True
                    self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                    self.assertEqual(phone.call_events,1)
                    self.assertEqual(len(phone.sent),expected+5)
                    # Wrong/recommended media stays unsent, with work pending.
                    phone.reset_round(platform+'-wrong-media','video')
                    phone.locked=False;phone.awake=True;phone.bad_media=True
                    self.assertEqual(once.run(app,platform,'lab',send=True)['status'],'partial')
                    self.assertEqual(media.get_pending(root,item.scope)['status'],'needs_review')
                    self.assertEqual(len(phone.sent),expected+5)
                    # The private entry now shares known-popup/AI recovery.
                    # No media or publication replay occurs during recovery.
                    for j,page in enumerate(('upgrade','unknown_prompt')):
                        phone.reset_round(platform+'-popup-'+str(j),'text')
                        phone.locked=False;phone.awake=True;phone.page=page
                        self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                        self.assertEqual(phone.page,'inbox')
                    self.assertEqual(phone.popup_count,2)
                    self.assertEqual(phone.ai_recoveries,1 if platform=='xhs' else 2)
                    self.assertEqual(len(phone.sent),expected+7)
                    # A real human composer is outside the recovery authority.
                    phone.reset_round(platform+'-owner-draft','text')
                    phone.locked=False;phone.awake=True;phone.page='chat';phone.focused=True;phone.keyboard=True;phone.draft='manual draft'
                    with self.assertRaises(PhoneOwnerActive):once.run(app,platform,'lab',send=True)
                    self.assertEqual(phone.draft,'manual draft')
                    self.assertEqual(len(phone.sent),expected+7)
                    print(f'OFFLINE {platform}: stale badge, ambiguous send, follow-up during uncertain submit, new context, phone call, wrong media, known/AI popup and manual draft verified')
            with closing(sqlite3.connect(authority)) as db:self.assertEqual(db.execute('SELECT count(*) FROM used').fetchone()[0],134)


if __name__=='__main__':unittest.main()
