"""Multiple contacts on one simulated handset, actual reply and durable queue."""
import copy
import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack,nullcontext,closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from phoneflow import live,ownership,social_private_once as once,social_media_reply as media
from phoneflow.adapters import social_identity as native
from phoneflow.adapters.social_private_view import inbox_rows
from phoneflow.assistant import model,records
from phoneflow.console.access import Access
from phoneflow.device.commands import Control
from phoneflow.publishing import TargetUnavailable
from test_social_private_native import TARGET,native_inbox
from test_social_scenario_stress import Handset,BIND

class MultiHandset:
    def __init__(self,platform,count=5):
        self.platform=platform;self.children=[];self.control=Control(run_timeout=360)
        for i in range(count):
            h=Handset(platform);h.name=f"测试联系人{i+1}";h.contact=f"peer{i+1}"
            h.reset_round(f'{platform}-{i}-first','text');h.locked=False;h.awake=True;h.control=self.control
            self.children.append(h)
        self.active=self.children[0];self.hold_on_model=None;self.hidden=set()
    def __getattr__(self,name):return getattr(self.active,name)
    @property
    def sends(self):return sum(len(h.sent) for h in self.children)
    def layout(self,**kw):
        if self.active.page!='inbox':return self.active.layout(**kw)
        root,p,view,row=native_inbox(self.active.pkg)
        original=copy.deepcopy(row);view.remove(row)
        for i,h in enumerate(self.children):
            if h.name in self.hidden:continue
            copyrow=copy.deepcopy(original)
            for node in copyrow.iter('node'):
                for key in ('text','content-desc'):
                    if TARGET in node.get(key,''):node.set(key,node.get(key).replace(TARGET,h.name))
                b=node.get('bounds','')
                xy=re.findall(r'\d+',b)
                if len(xy)==4:
                    x1,y1,x2,y2=map(int,xy);offset=i*240
                    node.set('bounds',f'[{x1},{y1+offset}][{x2},{y2+offset}]')
            copyrow.set('content-desc',h.name+(f',未读{h.unread}条消息,测试' if h.unread and self.platform=='douyin' else f',{h.unread}条未读消息' if h.unread else ',已读'))
            view.append(copyrow)
        return self.active._nav(root)
    def tap(self,x,y):
        if self.active.page=='inbox' and y<2500:
            actual=inbox_rows(self.layout(),[c.name for c in self.children],native.SPECS[self.platform])
            row=next(r for r in actual if r.point==(x,y))
            self.active=next(h for h in self.children if h.name==row.name)
            self.active.page='chat';self.active.unread=0;self.active.focused=False;return
        self.active.tap(x,y)
    def complete(self,request,deadline):
        answer=self.active.complete(request,deadline)
        if self.hold_on_model and request['phase']=='draft':
            callback=self.hold_on_model;self.hold_on_model=None;callback()
        return answer


class MultiContactTests(unittest.TestCase):
    def test_native_attachment_labels_are_not_plain_chat_text(self):
        from phoneflow.adapters.social_private_native import observed_rows
        for platform in ('douyin','xhs'):
            h=Handset(platform);h.page='chat';h.locked=False;h.awake=True
            for label,expected in (('图片消息','image'),('语音消息，3秒','voice'),('文件消息：示例.pdf','file'),('视频附件','video_attachment'),('引用消息','quote')):
                h.rows[-1]={'actor':'customer','kind':'text','text':label}
                self.assertEqual(observed_rows(h.layout(),h.name,native.SPECS[platform])[0][-1]['kind'],'text')
                h.rows[-1]={'actor':'customer','kind':'direct','text':label}
                self.assertEqual(observed_rows(h.layout(),h.name,native.SPECS[platform])[0][-1]['kind'],expected)

    def test_fair_queue_hold_resume_attachments_and_human_reply(self):
        with tempfile.TemporaryDirectory() as d,ExitStack() as stack:
            root=Path(d);authority=root/'authority.sqlite3'
            stack.enter_context(patch.object(ownership,'authority_path',return_value=authority))
            stack.enter_context(patch.object(live,'binding',return_value=({'_binding':BIND,'_lock_key':'synthetic','device':{}},'fake',None)))
            records.preferences(root,'save-profile',{'name':'offline persona','revision':0,'style':'short casual','use_by_default':True})
            cfg=model.Settings('local://harness','synthetic',provider='harness',allow_private=True)
            stack.enter_context(patch.object(model,'load_settings',return_value=cfg))
            access=Access({'lab':(root/'fake.toml',None)});app=SimpleNamespace(work=root,access=access)
            for platform in ('douyin','xhs'):
                phone=MultiHandset(platform);items=[]
                for h in phone.children:
                    proof=native.ContactProof(platform,h.account,h.contact,h.name,(b'0',b'chat'))
                    items.append(once.save_contact(root,platform,'lab',BIND,proof,authorized=True,test=True))
                with ExitStack() as scenario:
                    scenario.enter_context(patch.object(once,'session',side_effect=lambda *a,**kw:nullcontext((phone,BIND,Mock()))))
                    scenario.enter_context(patch.object(model,'create_provider',return_value=phone))
                    scenario.enter_context(patch('phoneflow.device.text_input.prepare_text',side_effect=lambda ph,pkg,text,**kw:lambda:phone.write(text)))
                    # Hold one contact independently while five arrive together.
                    hold=items[-1];once.set_hold(root,platform,BIND,hold.account,hold.contact,True)
                    self.assertFalse(once.still_allowed(root,hold))
                    first=once.run(app,platform,'lab',send=True,limit=2)
                    self.assertEqual(len(first['results']),2);self.assertEqual(first['remaining_count'],2);self.assertTrue(all(r['status']=='confirmed' for r in first['results']))
                    self.assertEqual(phone.sends,2)
                    served={r['name'] for r in first['results']}
                    # Make the first two busy again. Oldest unattempted contacts
                    # must still get a turn on the next invocation.
                    for h in phone.children:
                        if h.name in served:
                            h.reset_round(h.contact+'-second','text');h.locked=False;h.awake=True;h.control=phone.control
                    second=once.run(app,platform,'lab',send=True,limit=2)
                    self.assertEqual(len(second['results']),2);self.assertEqual(second['remaining_count'],2)
                    self.assertFalse(served & {r['name'] for r in second['results']})
                    self.assertEqual(phone.sends,4);self.assertFalse(phone.children[-1].sent)
                    once.set_hold(root,platform,BIND,hold.account,hold.contact,False)
                    third=once.run(app,platform,'lab',send=True,limit=3)
                    self.assertEqual(len(third['results']),3);self.assertEqual(phone.sends,7)
                    self.assertEqual(len(phone.children[-1].sent),1)
                    self.assertEqual(once.run(app,platform,'lab',send=True)['status'],'no_unread')

                    # With one fresh incoming message, hold during model think.
                    h=phone.children[0];item=next(c for c in once.contacts(root,platform,BIND) if c.contact==h.contact)
                    h.reset_round(h.contact+'-held','text');h.locked=False;h.awake=True;h.control=phone.control
                    phone.hold_on_model=lambda:once.set_hold(root,platform,BIND,item.account,item.contact,True)
                    marked=once.run(app,platform,'lab',send=True)
                    self.assertEqual(marked['status'],'partial');self.assertEqual(phone.sends,7)
                    self.assertTrue(next(c for c in once.contacts(root,platform,BIND) if c.contact==h.contact).held)
                    # Human replies while suspended; resuming recognizes the
                    # exact last source instead of sending a stale AI answer.
                    h.rows.append({'actor':'operator','kind':'text','text':'human reply'})
                    once.set_hold(root,platform,BIND,item.account,item.contact,False)
                    reply=once.run(app,platform,'lab',send=True)
                    self.assertEqual(reply['results'][0]['status'],'manual_handled')
                    self.assertEqual(phone.sends,7)

                    # Three explicit direct attachment types. Preserve the pending
                    # turn and skip automatic AI reply; another contact still runs.
                    for j,(label,kind) in enumerate((('图片消息','image'),('语音消息，3秒','voice'),('文件消息：示例.pdf','file'))):
                        h=phone.children[j];h.reset_round(h.contact+'-attachment-'+str(j),'text')
                        h.locked=False;h.awake=True;h.control=phone.control
                        h.rows[-1]={'actor':'customer','kind':'direct','text':label}
                    spare=phone.children[4];spare.reset_round('spare-after-attachment','text');spare.locked=False;spare.awake=True;spare.control=phone.control
                    first=once.run(app,platform,'lab',send=True)
                    second=once.run(app,platform,'lab',send=True)
                    self.assertEqual(phone.sends,8)
                    kinds=set()
                    for h in phone.children[:3]:
                        c=next(c for c in once.contacts(root,platform,BIND) if c.contact==h.contact)
                        pending=media.get_pending(root,c.scope)
                        self.assertEqual(pending['status'],'media_review')
                        kinds.update(json.loads(pending['evidence'])['types'])
                    self.assertEqual(kinds,{'image','voice','file'})
                    self.assertEqual(once.run(app,platform,'lab',send=True)['status'],'partial')
                    self.assertEqual(phone.sends,8)
                    # Operator handles one attachment then explicitly resumes.
                    h=phone.children[0];item=next(c for c in once.contacts(root,platform,BIND) if c.contact==h.contact)
                    h.rows.append({'actor':'operator','kind':'text','text':'已人工处理图片'})
                    once.set_hold(root,platform,BIND,item.account,item.contact,False)
                    result=once.run(app,platform,'lab',send=True)
                    self.assertEqual(result['results'][0]['status'],'manual_handled')
                    self.assertEqual(phone.sends,8)
                    # The contact temporarily leaves the visible list; an
                    # existing pending receipt must not be mistaken for no unread.
                    spare=phone.children[4];spare.reset_round('hidden-contact','text');spare.locked=False;spare.awake=True;spare.control=phone.control
                    item=next(c for c in once.contacts(root,platform,BIND) if c.contact==spare.contact)
                    media.remember_unread(root,item.scope,1,identity_verified=True)
                    phone.hidden.add(spare.name)
                    hidden=once.run(app,platform,'lab',send=True)
                    self.assertEqual(hidden['status'],'partial');self.assertEqual(hidden['remaining_unseen'],1)
                    self.assertEqual(phone.sends,8)
                    phone.hidden.clear()
                    self.assertEqual(once.run(app,platform,'lab',send=True)['results'][0]['status'],'confirmed')
                    self.assertEqual(phone.sends,9)
                    print(platform,'5 contacts, fair 2/2/3 batches, hold mid-model, human reply, 3 attachment types, hidden pending recovered, no cross-contact submission')
            with closing(sqlite3.connect(authority)) as db:self.assertEqual(db.execute('SELECT count(*) FROM used').fetchone()[0],18)

if __name__=='__main__':unittest.main()
