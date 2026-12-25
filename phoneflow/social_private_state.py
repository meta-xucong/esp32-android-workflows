"""Private conversation state for separately verified Douyin/XHS adapters.

This is reusable local groundwork, not a live action. A proven stable
conversation reference and explicit scope are required before persisting any
private content. Diagnostic probe outputs alone do not satisfy that contract.
No sender or scheduler is registered here.
"""
import json
import sqlite3
from contextlib import closing,contextmanager
from uuid import uuid4
from .storage import timestamp
from .assistant import records,wechat_reply

PLATFORMS={'douyin':'抖音','xhs':'小红书'}


def _identity(platform,device,account,conversation):
    if platform not in PLATFORMS or any(not isinstance(v,str) or not v.strip() or len(v)>160 for v in (device,account,conversation)):
        raise ValueError('请选择已验证的平台、设备、账号和会话引用。')
    return platform,device,account,conversation


@contextmanager
def db(work,write=False):
    folder=work/'.local';folder.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(folder/'social-private.sqlite3',timeout=3)) as c:
        c.row_factory=sqlite3.Row
        c.execute('''CREATE TABLE IF NOT EXISTS scope(platform TEXT NOT NULL,device TEXT NOT NULL,account TEXT NOT NULL,conversation TEXT NOT NULL,
                  PRIMARY KEY(platform,device,account,conversation))''')
        c.execute('''CREATE TABLE IF NOT EXISTS contexts(platform TEXT NOT NULL,device TEXT NOT NULL,account TEXT NOT NULL,conversation TEXT NOT NULL,
                  revision TEXT NOT NULL,body TEXT NOT NULL,draft TEXT NOT NULL DEFAULT '',draft_revision TEXT,updated TEXT NOT NULL,
                  PRIMARY KEY(platform,device,account,conversation))''')
        with c:
            if write:c.execute('BEGIN IMMEDIATE')
            yield c


def allow(work,platform,device,account,conversation):
    key=_identity(platform,device,account,conversation)
    with db(work,True) as c:c.execute('INSERT OR IGNORE INTO scope VALUES(?,?,?,?)',key)


def revoke(work,platform,device,account,conversation):
    key=_identity(platform,device,account,conversation)
    with db(work,True) as c:
        c.execute('DELETE FROM scope WHERE platform=? AND device=? AND account=? AND conversation=?',key)
        row=c.execute('SELECT body FROM contexts WHERE platform=? AND device=? AND account=? AND conversation=?',key).fetchone()
        if row:
            body=json.loads(row['body']);body.update(status='needs_review',refresh_required=True)
            c.execute('UPDATE contexts SET revision=?,body=?,updated=? WHERE platform=? AND device=? AND account=? AND conversation=?',
                      (uuid4().hex,records.pack(body),timestamp(),*key))


def _scoped(c,key):
    if not c.execute('SELECT 1 FROM scope WHERE platform=? AND device=? AND account=? AND conversation=?',key).fetchone():
        raise LookupError('会话未被操作者指定。')


def _read(c,key):
    row=c.execute('SELECT revision,body,draft,draft_revision,updated FROM contexts WHERE platform=? AND device=? AND account=? AND conversation=?',key).fetchone()
    if not row:return None
    data=json.loads(row['body']);data.update(revision=row['revision'],draft=row['draft'],updated=row['updated'],
        draft_stale=bool(row['draft'] and row['draft_revision']!=row['revision']))
    return data


def get(work,platform,device,account,conversation):
    key=_identity(platform,device,account,conversation)
    with db(work) as c:_scoped(c,key);return _read(c,key)


def observe(work,platform,device,account,conversation,*,verified_context):
    """A confirmed adapter caller passes structured evidence, not nickname guesses.

    Verified reference is separate from the label. A fresh context invalidates
    an older draft but retains its text for operator review.
    """
    key=_identity(platform,device,account,conversation)
    if (not isinstance(verified_context,dict) or verified_context.get('conversation_ref')!=conversation
        or verified_context.get('identity_verified') is not True):raise ValueError('当前会话身份未验证。')
    name=records.text(verified_context.get('recipient'),160)
    raw=verified_context.get('messages'); gaps=verified_context.get('unclassified_rows')
    omitted=verified_context.get('earlier_visible_omitted',0)
    if not isinstance(raw,list) or len(raw)>20 or type(gaps) is not int or gaps<0 or type(omitted) is not int or omitted<0:
        raise ValueError('当前可见上下文无效。')
    messages=[]
    for item in raw:
        if not isinstance(item,dict) or item.get('actor') not in {'customer','operator'} or not isinstance(item.get('text'),str) or not item['text'].strip():raise ValueError('未能确认消息发言人或正文。')
        text=item['text']
        messages.append({'speaker':item['actor'],'text':text[:2000],
                         'truncated':bool(item.get('truncated')) or len(text)>2000})
    turn=next((i+1 for i in range(len(messages)-1,-1,-1) if messages[i]['speaker']=='operator'),0)
    readable=bool(messages and messages[-1]['speaker']=='customer' and not gaps and not any(m['truncated'] for m in messages[turn:]))
    body={'platform':platform,'recipient':name,'messages':messages,'coverage':'visible_only','unclassified_lines':gaps,
          'history_gap':True,'earlier_visible_omitted':omitted,'current_turn_start':turn if readable else None,
          'status':'pending' if readable else 'needs_review','editor_busy':bool(verified_context.get('editor_busy'))}
    encoded=records.pack(body)
    with db(work,True) as c:
        _scoped(c,key); old=c.execute('SELECT revision,body FROM contexts WHERE platform=? AND device=? AND account=? AND conversation=?',key).fetchone()
        if old and old['body']==encoded:return _read(c,key)
        c.execute('''INSERT INTO contexts(platform,device,account,conversation,revision,body,updated) VALUES(?,?,?,?,?,?,?)
             ON CONFLICT(platform,device,account,conversation) DO UPDATE SET revision=excluded.revision,body=excluded.body,updated=excluded.updated''',(*key,uuid4().hex,encoded,timestamp()))
        return _read(c,key)


def draft(work,platform,device,account,conversation,*,revision,expected_draft,text):
    key=_identity(platform,device,account,conversation);text=records.text(text,1000)
    with db(work,True) as c:
        _scoped(c,key);old=_read(c,key)
        if not old or old['revision']!=revision or old['draft']!=expected_draft or old['editor_busy'] or old.get('refresh_required'):
            raise records.StaleRevision('会话或人工编辑状态变化，保留原草稿。')
        c.execute('UPDATE contexts SET draft=?,draft_revision=?,updated=? WHERE platform=? AND device=? AND account=? AND conversation=?',(text,revision,timestamp(),*key))
        return _read(c,key)


def decision_request(current,profile):
    """Reuse shared persona/reply semantics, explicitly for the one platform.

    No private identifier, contact name or other conversation is supplied.
    Only a manually reviewed draft is permitted by this layer.
    """
    if not current or current['platform'] not in PLATFORMS or not current['messages'] or current['editor_busy'] or current.get('refresh_required'):
        raise ValueError('请先确认当前会话上下文。')
    request,_=wechat_reply.build_request(current,profile,platform=current['platform'])
    request['goal']='为'+PLATFORMS[current['platform']]+'指定私信对话拟一条待人工核对的下一句回复，不发送。'
    item=request['items'][0]
    item['truncated_text_indices']=sorted(set(item.get('truncated_text_indices',[]))|{i for i,m in enumerate(current['messages']) if m.get('truncated')})
    request['reply_rules'].append('本次仅是该平台当前可见文字，未确认完整历史和非文字内容。不要引用其他平台，不要承诺外发或声明读完。')
    return request
