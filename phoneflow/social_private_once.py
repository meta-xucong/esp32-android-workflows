"""One supervised batch of independent, explicitly registered social replies.

Uses existing local model, per-device foreground and durable publisher. It is
not a standing scheduler and does not start on boot. Enrollment is the only
operation that grants a target scope; the model cannot grant one.
"""
from contextlib import contextmanager,closing,ExitStack
from dataclasses import asdict,dataclass,replace
import json
import sqlite3
import time
from uuid import uuid4,uuid5,NAMESPACE_URL
from .adapters import social_identity as native
from .adapters.forward import valid_recipient
from .adapters.social_private_view import inbox_rows,inbox_scroll_region
from .adapters.social_private_native import observed_rows,editor_busy,focused_placeholder
from . import social_media_reply as media,ownership,live,runtime
from .assistant import model,wechat_reply,records
from .device.queue import Foreground
from .device.commands import StopRequested,BudgetExpired,CommandError,CommandTimeout,DeviceOffline,PhoneCallActive,PhoneCallStateUnknown
from .device.android import LayoutUnavailable
from .publishing import TargetUnavailable,Permit
from .storage import timestamp

MAX_CONTACTS=3
MAX_RUN_SECONDS=360
MAX_INBOX_SWIPES=32
MAX_INBOX_CATCHUP=128
TEST_MARKER='ESP32芯片测试'
UNKNOWN={'submitting','submitted','unknown'}
# Candidate production path: sending still requires an explicit once grant or
# frozen managed scheduler grant, independent semantic eligibility, exact native
# source, durable child state and the existing global one-shot fence.
FOLLOWUP_MANAGED_DISPATCH=True
FOLLOWUP_DIRECT_DISPATCH=True


@contextmanager
def db(work,write=False):
    path=work/'.local';path.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path/'social-private-consent.sqlite3',timeout=3)) as c:
        c.row_factory=sqlite3.Row
        c.execute('''CREATE TABLE IF NOT EXISTS consent(platform TEXT,device TEXT,revision TEXT,account TEXT,contact TEXT,
              name TEXT NOT NULL, alias TEXT NOT NULL, enabled INTEGER NOT NULL, test INTEGER NOT NULL, updated TEXT NOT NULL, epoch TEXT NOT NULL,
              PRIMARY KEY(platform,device,account,contact))''')
        needed={'epoch','held','last_attempt'}
        if not needed<={r[1] for r in c.execute('PRAGMA table_info(consent)')}:
            # Re-check after taking the write lock; two first-time listeners
            # on different devices may start against the same older database.
            c.execute('BEGIN IMMEDIATE')
            columns={r[1] for r in c.execute('PRAGMA table_info(consent)')}
            if 'epoch' not in columns:
                c.execute("ALTER TABLE consent ADD COLUMN epoch TEXT NOT NULL DEFAULT ''")
                c.execute("UPDATE consent SET enabled=0 WHERE epoch=''")
            if 'held' not in columns:c.execute("ALTER TABLE consent ADD COLUMN held INTEGER NOT NULL DEFAULT 0")
            if 'last_attempt' not in columns:c.execute("ALTER TABLE consent ADD COLUMN last_attempt INTEGER NOT NULL DEFAULT 0")
            c.commit()
        with c:
            if write:c.execute('BEGIN IMMEDIATE')
            yield c


@dataclass(frozen=True)
class Contact:
    platform:str
    device:str
    revision:str
    account:str
    contact:str
    name:str
    alias:str
    enabled:bool=True
    test:bool=False
    epoch:str=""
    held:bool=False
    last_attempt:int=0

    @property
    def scope(self):return self.platform,self.device,self.account,self.contact


def contacts(work,platform,binding):
    if platform not in native.SPECS or not isinstance(binding,dict):raise TargetUnavailable
    with db(work) as c:
        rows=c.execute('''SELECT * FROM consent WHERE platform=? AND device=? AND revision=? ORDER BY last_attempt ASC,updated DESC,contact''',
                      (platform,binding.get('device_id'),binding.get('revision'))).fetchall()
    return [Contact(r['platform'],r['device'],r['revision'],r['account'],r['contact'],r['name'],r['alias'],bool(r['enabled']),bool(r['test']),r['epoch'],bool(r['held']),r['last_attempt']) for r in rows]


def save_contact(work,platform,alias,binding,proof,*,authorized,test=False):
    if (authorized is not True or type(test) is not bool or not binding.get('stable') or not binding.get('revision') or
        not binding.get('device_id') or proof.platform!=platform or not valid_recipient(proof.name) or
        proof.account==proof.contact or not native.ACCOUNT_ID.fullmatch(proof.account) or not native.ACCOUNT_ID.fullmatch(proof.contact)):
        raise TargetUnavailable
    item=Contact(platform,binding['device_id'],binding['revision'],proof.account,proof.contact,proof.name,alias,True,test,uuid4().hex)
    # Prevent accidentally enrolling a same-name different account/contact
    # over an existing entry. User must revoke the old mapping deliberately.
    with db(work,True) as c:
        clash=c.execute('''SELECT 1 FROM consent WHERE platform=? AND device=? AND account=? AND name=? AND contact<>? AND enabled=1''',
                        (platform,item.device,item.account,item.name,item.contact)).fetchone()
        if clash:raise TargetUnavailable
        c.execute('''INSERT INTO consent(platform,device,revision,account,contact,name,alias,enabled,test,updated,epoch) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(platform,device,account,contact)
            DO UPDATE SET revision=excluded.revision,name=excluded.name,alias=excluded.alias,enabled=1,test=excluded.test,updated=excluded.updated,epoch=excluded.epoch,held=0''',
            (item.platform,item.device,item.revision,item.account,item.contact,item.name,item.alias,1,int(item.test),timestamp(),item.epoch))
    return item


def revoke(work,platform,binding,account,contact):
    if platform not in native.SPECS or not isinstance(contact,str) or not isinstance(account,str) or not native.ACCOUNT_ID.fullmatch(contact) or not native.ACCOUNT_ID.fullmatch(account):raise TargetUnavailable
    epoch=uuid4().hex
    scope=(platform,binding['device_id'],account,contact)
    with db(work,True) as c:
        changed=c.execute('''UPDATE consent SET enabled=0,epoch=?,updated=? WHERE platform=? AND device=? AND revision=? AND account=? AND contact=?''',
                         (epoch,timestamp(),platform,binding['device_id'],binding['revision'],account,contact)).rowcount
    if changed:
        # Consent is already disabled. Serialize the local pending cleanup
        # against re-enrollment, and only update an unfinished current row.
        # No device action or publisher callback runs under these short locks.
        with db(work,True) as c:
            row=c.execute('SELECT enabled,epoch,revision FROM consent WHERE platform=? AND device=? AND account=? AND contact=?',scope).fetchone()
            if row and not row['enabled'] and row['epoch']==epoch and row['revision']==binding['revision']:
                media.revoke_pending(work,scope)
    return changed


def still_allowed(work,item):
    with db(work) as c:
        row=c.execute('''SELECT revision,name,enabled,test,epoch,held FROM consent WHERE platform=? AND device=? AND account=? AND contact=?''',item.scope).fetchone()
    return bool(row and row['enabled'] and not row['held'] and row['revision']==item.revision and row['name']==item.name and bool(row['test'])==item.test and row['epoch']==item.epoch and item.epoch)


def set_hold(work,platform,binding,account,contact,held):
    # Pause only this existing authorized contact; preserve every receipt.
    if (platform not in native.SPECS or type(held) is not bool or not isinstance(account,str) or not isinstance(contact,str)
            or not native.ACCOUNT_ID.fullmatch(account) or not native.ACCOUNT_ID.fullmatch(contact)):
        raise TargetUnavailable
    scope=(platform,binding['device_id'],account,contact)
    with db(work,True) as c:
        old=c.execute('SELECT held,enabled FROM consent WHERE platform=? AND device=? AND account=? AND contact=? AND revision=?',
                      (*scope,binding['revision'])).fetchone()
        if not old or not old['enabled']:raise TargetUnavailable
        if bool(old['held'])!=held:
            c.execute('UPDATE consent SET held=?,epoch=?,updated=? WHERE platform=? AND device=? AND account=? AND contact=?',
                      (int(held),uuid4().hex,timestamp(),*scope))
    if not held:
        with media.state(work,True) as c:
            c.execute("UPDATE pending SET status='needs_review',updated=? WHERE platform=? AND device=? AND account=? AND conversation=? AND status='media_review'",
                      (timestamp(),*scope))
    return held


def cursor_budget(work,platform,binding,account):
    with db(work) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS inbox_cursor(platform TEXT,device TEXT,revision TEXT,account TEXT,
                  next_budget INTEGER NOT NULL,PRIMARY KEY(platform,device,revision,account))""")
        row=c.execute('SELECT next_budget FROM inbox_cursor WHERE platform=? AND device=? AND revision=? AND account=?',
                      (platform,binding['device_id'],binding['revision'],account)).fetchone()
    return min(MAX_INBOX_CATCHUP,max(MAX_INBOX_SWIPES,row[0])) if row else MAX_INBOX_SWIPES


def save_cursor_budget(work,platform,binding,account,budget):
    if type(budget) is not int or not MAX_INBOX_SWIPES<=budget<=MAX_INBOX_CATCHUP:raise TargetUnavailable
    with db(work,True) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS inbox_cursor(platform TEXT,device TEXT,revision TEXT,account TEXT,
                  next_budget INTEGER NOT NULL,PRIMARY KEY(platform,device,revision,account))""")
        c.execute("""INSERT INTO inbox_cursor VALUES(?,?,?,?,?) ON CONFLICT(platform,device,revision,account)
                 DO UPDATE SET next_budget=excluded.next_budget""",
                  (platform,binding['device_id'],binding['revision'],account,budget))


def resolve_unknown(work,platform,binding,account,contact,request_id,*,reviewed):
    """A deliberate local operator close, never an assertion that delivery succeeded."""
    if reviewed is not True or not isinstance(request_id,str) or not request_id:raise TargetUnavailable
    items=[c for c in contacts(work,platform,binding) if c.account==account and c.contact==contact]
    if len(items)!=1:raise TargetUnavailable
    item=items[0]
    from . import social_followup_receipts as child
    followup=child.active(work,item.scope)
    if followup is not None and followup['request_id']==request_id:
        if followup['state'] not in child.ACTIVE:raise TargetUnavailable
        # Explicit local closure burns the same canonical global fence even
        # if the child crashed before reserving it. Revocation does not erase
        # an already-existing uncertain receipt; this action submits nothing.
        permit=Permit(request_id,platform+'.media_reply',{},scope=ownership.enroll(work,binding))
        ownership.Fence(work,binding,permit).available(reserve=True)
        child.manual_close(work,followup,reviewed=True)
        return {'status':'manual_closed','followup_receipt':True}
    if not item.enabled:raise TargetUnavailable
    pending=media.get_pending(work,item.scope)
    if not pending or pending['status'] not in UNKNOWN:raise TargetUnavailable
    try:evidence=json.loads(pending['evidence'] or '{}')
    except (ValueError,TypeError):raise TargetUnavailable from None
    if not isinstance(evidence,dict) or evidence.get('request_id')!=request_id or not pending.get('source'):raise TargetUnavailable
    # Crash before reserving the request? Close still spends it permanently,
    # so reconnecting the original source can never automatically submit it.
    permit=Permit(request_id,platform+'.media_reply',{},scope=ownership.enroll(work,binding))
    ownership.Fence(work,binding,permit).available(reserve=True)
    with media.state(work,True) as c:
        changed=c.execute("""UPDATE pending SET status='manual_closed',evidence=?,updated=?
                      WHERE platform=? AND device=? AND account=? AND conversation=?
                      AND status=? AND source=? AND evidence=?""",
                      (json.dumps({**evidence,'resolution':'operator_closed_unknown'},ensure_ascii=False),
                       timestamp(),*item.scope,pending['status'],pending['source'],pending['evidence'])).rowcount
        if changed!=1:raise TargetUnavailable
    return {'status':'manual_closed'}


def mark_attempt(work,item):
    # Rotate the least recently attempted authorized visible contact first.
    with db(work,True) as c:
        return c.execute('''UPDATE consent SET last_attempt=(SELECT COALESCE(MAX(last_attempt),0)+1
            FROM consent WHERE platform=? AND device=? AND account=?)
            WHERE platform=? AND device=? AND account=? AND contact=? AND epoch=? AND held=0 AND enabled=1''',
            (item.platform,item.device,item.account,*item.scope,item.epoch)).rowcount==1


def prepare_background(app,alias,phone,binding,state,package,stop):
    # The original M51 guard yields to a human before any background gesture.
    from .device import screen
    from .device.human_priority import admission
    from .console.access import AccessError
    if state is None:
        from .device.commands import PhoneOwnerObserve
        raise PhoneOwnerObserve()
    if admission(phone,state,package).status=="ready":return
    old=getattr(phone,"owner_package",None)
    try:
        # Only the ordinary Android keyguard is in scope for configured PIN.
        # Disable the app-package check for system wake/unlock, not touch guard.
        if state is not None:phone.owner_package=None
        ready=screen.prepare(phone)
        if ready.status!="ready":
            unlock=getattr(app.access,"device_unlocks",None)
            if (not ready.awake or ready.obstructed or not unlock
                    or not unlock.configured(alias,binding)
                    or not unlock.attempt(alias,binding,phone,stop)):
                if screen.read_screen(phone).status!="ready":
                    raise AccessError("manual","Normal lock is not ready; waiting for recovery")
    finally:
        if state is not None:phone.owner_package=old
    if state is not None:admission(phone,state,package)


@contextmanager
def session(app,alias,stop=None,*,timeout=MAX_RUN_SECONDS,expected_binding=None,background_platform=None):
    opts=app.access.binding(alias);settings,_,_=live.binding(opts['config'],alias)
    # Reuse the exact same physical foreground lock used by ordinary tasks.
    with app.access.target(alias,timeout=timeout,stop=stop) as (phone,binding):
        if not binding.get('stable') or binding!=settings['_binding'] or expected_binding is not None and binding!=expected_binding:raise runtime.DeviceMismatch
        foreground=Foreground(settings['_lock_key']);foreground.acquire(phone.control)
        try:
            from .device.human_priority import observe
            package=native.SPECS[background_platform].package if background_platform else None
            with observe(phone,settings["_lock_key"],package=package,background=bool(package)) as state:
                if package:prepare_background(app,alias,phone,binding,state,package,stop)
                yield phone,binding,foreground
        except (LayoutUnavailable,CommandTimeout) as exc:
            # An app read failure is not evidence of a locked screen. The
            # outer access manager otherwise labels all command errors as lock-state unknown.
            raise TargetUnavailable from exc
        finally:foreground.release()


class YieldingProvider:
    """Model reasoning doesn't monopolize a handset; reacquire before reads."""
    def __init__(self,provider,phone,foreground,check_policy=lambda:None):
        self.provider=provider;self.phone=phone;self.foreground=foreground;self.check_policy=check_policy
    def complete(self,request,deadline):
        self.phone.control.remaining();self.check_policy();self.foreground.release()
        try:answer=self.provider.complete(request,deadline)
        finally:self.foreground.acquire(self.phone.control)
        self.check_policy()
        return answer


def browse_inbox(phone,platform,names,tree,*,stop_name=None,swipe_budget=MAX_INBOX_SWIPES,scan_meta=None):
    """Bounded native-page scan. Coordinates are never cached across pages.

    Capture the currently authorized names only. Visit both directions when
    needed because returning from a conversation can retain or reset scroll.
    No claim of full coverage without seeing every registered contact.
    """
    if type(swipe_budget) is not int or not 1<=swipe_budget<=MAX_INBOX_CATCHUP:raise TargetUnavailable
    spec=native.SPECS[platform]
    discovered={}
    pages=0;swipes=0
    def observe(current):
        nonlocal pages
        rows=inbox_rows(current,names,spec);pages+=1
        for row in rows:
            old=discovered.get(row.name)
            if old is None or row.unread:discovered[row.name]=row
        if stop_name:return any(r.name==stop_name for r in rows)
        return len(discovered)==len(names)
    if observe(tree):return tree,discovered,pages
    initial=inbox_scroll_region(tree,names,spec)
    if initial is None:return tree,discovered,pages
    # Start by moving toward the bottom, then back toward the top. A hard
    # gesture budget, repeated page and native surface loss all stop traversal.
    for direction in (1,-1):
        fingerprints=set()
        while swipes<swipe_budget:
            if not stop_name and phone.control.remaining()<70:
                if scan_meta is not None:scan_meta['time_limited']=True
                return tree,discovered,pages
            region=inbox_scroll_region(tree,names,spec)
            if region is None:break
            (l,t,r,b),fingerprint=region
            if fingerprint in fingerprints:break
            fingerprints.add(fingerprint)
            x=(l+r)//2;upper=t+(b-t)//5;lower=b-(b-t)//5
            native.require_ready(phone,platform);phone.guard_call(force=True)
            phone.swipe(x,lower if direction==1 else upper,x,upper if direction==1 else lower,600)
            swipes+=1;phone.pause(.65);native.require_ready(phone,platform)
            tree=phone.layout()
            if observe(tree):return tree,discovered,pages
    return tree,discovered,pages


def locate_contact(phone,platform,recipient,tree,*,swipe_budget=MAX_INBOX_SWIPES):
    spec=native.SPECS[platform]
    found=inbox_rows(tree,[recipient],spec)
    if found:return tree,found[0]
    tree,_,_=browse_inbox(phone,platform,[recipient],tree,stop_name=recipient,swipe_budget=swipe_budget)
    found=inbox_rows(tree,[recipient],spec)
    return tree,next(iter(found),None)


def open_contact(phone,platform,recipient,tree,*,swipe_budget=MAX_INBOX_SWIPES):
    tree,row=locate_contact(phone,platform,recipient,tree,swipe_budget=swipe_budget)
    if row is None:raise TargetUnavailable
    phone.tap(*row.point);phone.pause(.65);native.require_ready(phone,platform)
    return row


def go_inbox(phone,item,*,confirmed_text=None,confirmed_source=None):
    spec=native.SPECS[item.platform];native.require_ready(phone,item.platform);tree=native.dismiss_private_notice(phone,item.platform,phone.layout())
    try:
        rows,editor=observed_rows(tree,item.name,spec)
    except TargetUnavailable:
        # Already on verified message page: no redundant launch/Back.
        inbox_rows(tree,[item.name],spec);return tree
    # XHS can keep a focused native placeholder (or a focused empty editor)
    # after verified submission. Never mistake that for a new owned draft.
    def exact_sent(rows):
        if confirmed_source is not None:
            return media.receipt_index(media.signature(rows),confirmed_source,confirmed_text) is not None
        return (bool(confirmed_text) and bool(rows) and rows[-1].get('actor')=='operator'
                and rows[-1].get('kind')=='text' and rows[-1].get('text')==confirmed_text)
    def own_confirmed_hint(rows,editor):
        return exact_sent(rows) and focused_placeholder(editor,spec)
    if own_confirmed_hint(rows,editor):
        visible=phone.keyboard_visible()
        if visible is None:raise TargetUnavailable
        if visible:
            phone.guard_call(force=True);phone.key('BACK');phone.pause(.65);native.require_ready(phone,item.platform)
            rows,editor=observed_rows(phone.layout(),item.name,spec)
            if (not exact_sent(rows) or phone.keyboard_visible() is not False or
                editor_busy(editor,spec) and not own_confirmed_hint(rows,editor)):raise TargetUnavailable
    elif editor_busy(editor,spec):raise TargetUnavailable
    phone.key('BACK');phone.pause(.65);native.require_ready(phone,item.platform);tree=native.dismiss_private_notice(phone,item.platform,phone.layout());inbox_rows(tree,[item.name],spec);return tree


def bind(app,platform,alias,name,*,authorized,test=False,stop=None,expected_binding=None):
    if authorized is not True or platform not in native.SPECS or not valid_recipient(name):raise TargetUnavailable
    with session(app,alias,stop,expected_binding=expected_binding) as (phone,binding,lease):
        account,tree=native.own_inbox(phone,platform,name)
        row=open_contact(phone,platform,name,tree)
        proof,tree=native.contact_from_chat(phone,platform,name,account)
        # Enrollment by explicit user request. Record the original unread
        # before returning; it may have cleared when the profile was read.
        ownership.enroll(app.work,binding)
        item=save_contact(app.work,platform,alias,binding,proof,authorized=True,test=test)
        if row.unread:media.remember_unread(app.work,item.scope,row.unread,identity_verified=True)
        go_inbox(phone,item)
        return item


def pending_source(selected):return json.dumps(selected.snapshot,ensure_ascii=False,separators=(',',':'))


def collect_pending(work,item,phone,selected,understand):
    if not still_allowed(work,item):raise TargetUnavailable
    src=pending_source(selected[0]);media.mark(work,item.scope,'reading',src)
    try:evidence=media.collect_turn(phone,item.platform,selected,understand)
    except BaseException:
        # Revocation owns its cleanup. A superseded/held worker cannot mark a
        # newly re-enrolled contact's current turn as revoked.
        if still_allowed(work,item):media.mark(work,item.scope,'needs_review',src)
        raise
    if not still_allowed(work,item):raise TargetUnavailable
    stored={**evidence[0],'all_selected_content':evidence}
    media.mark(work,item.scope,'understood',src,json.dumps(stored,ensure_ascii=False))
    return stored


def source_request_id(scope,source):
    return str(uuid5(NAMESPACE_URL,'phoneflow/social-private/'+json.dumps([*scope,source],ensure_ascii=False,separators=(',',':'))))

def request_id(item,selected):
    # All retries of one exact customer turn use the same global fence.
    return source_request_id(item.scope,pending_source(selected))


from .assistant import reply_context,reply_engine,knowledge

def reply_text(answer,item):
    v=answer.get('text') if isinstance(answer,dict) else None
    if not isinstance(v,str) or not v.strip() or not v.isprintable() or len(v)>450:raise TargetUnavailable
    if answer.get("reply_kind")!="grounded":v=records.format_casual_reply(v)
    if not v:raise TargetUnavailable
    if item.test and not v.endswith(TEST_MARKER):v+=' '+TEST_MARKER
    return v


def reconcile(work,item,phone,tree,pending,*,swipe_budget=MAX_INBOX_SWIPES):
    """Read-only resolution of an interrupted submit. Never sends or clears a draft."""
    evidence=json.loads(pending['evidence'] or '{}')
    reply=evidence.get('outgoing_text')
    if not isinstance(reply,str) or not reply or not pending.get('source'):return 'needs_review'
    spec=native.SPECS[item.platform];row=open_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    _,chat=native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact)
    rows,ed=observed_rows(chat,item.name,spec);visible=media.signature(rows)
    previous=tuple(tuple(r) for r in json.loads(pending['source']))
    index=media.receipt_index(visible,previous,reply)
    confirmed=index is not None
    if confirmed:
        followups=max(len(visible)-index-1,row.unread or 1) if index<len(visible)-1 else 0
        media.finish_receipt(work,item.scope,pending['source'],pending['evidence'],followups)
    go_inbox(phone,item,**({'confirmed_text':reply,'confirmed_source':previous} if confirmed else {}))
    return 'confirmed' if confirmed else 'needs_review'


def prepared_reply(pending):
    if not pending or pending['status'] not in {'understood','needs_review'} or not pending.get('source'):return None
    evidence=json.loads(pending.get('evidence') or '{}')
    if evidence.get('outgoing_text') or evidence.get('request_id'):return None
    text=evidence.get('prepared_text')
    return text if isinstance(text,str) and text.strip() and text.isprintable() and len(text)<=500 else None


def owned_drafts(work,items,snapshot=None):
    if snapshot is None:snapshot=media.pending_snapshot(work,[item.scope for item in items])
    by_name={}
    counts={}
    for item in items:
        counts[item.name]=counts.get(item.name,0)+1
        draft=prepared_reply(snapshot.get(item.scope))
        if draft:by_name[item.name]=draft
    return {name:text for name,text in by_name.items() if counts[name]==1}


def receipt_hints(work,items,snapshot=None,*,binding=None):
    """Allow navigation only from a chat with an exact durable send receipt.
    An unknown send still needs independent account/contact reconciliation.
    """
    if snapshot is None:snapshot=media.pending_snapshot(work,[item.scope for item in items])
    by_name={};counts={}
    from . import social_followup_receipts as child
    children=child.active_snapshot(work,[item.scope for item in items]) if binding is not None else {}
    for item in items:
        counts[item.name]=counts.get(item.name,0)+1
        followup=children.get(item.scope)
        if (followup and followup['state'] in child.UNCERTAIN and followup['consent_epoch']==item.epoch
                and followup['binding_revision']==item.revision and ownership.spent(work,binding,followup['request_id'])):
            try:by_name[item.name]=(followup['reply_text'],child.canonical(followup['source']));continue
            except TargetUnavailable:pass
        pending=snapshot.get(item.scope)
        if not pending or pending['status'] not in UNKNOWN|{'confirmed','pending','needs_review'}:continue
        try:
            evidence=json.loads(pending['evidence'] or '{}');source=json.loads(pending['source'] or '[]')
            text=evidence.get('outgoing_text')
            if isinstance(text,str) and text and evidence.get('request_id') and source and len(source[-1])==6:
                by_name[item.name]=(text,tuple(tuple(row) for row in source))
        except (TypeError,ValueError,AttributeError):continue
    return {name:hint for name,hint in by_name.items() if counts[name]==1}


def submit_selected(work,item,phone,binding,proof,selected,text,src,progress,*,resume_draft=False,check_policy=lambda:None,prepared_context=None,knowledge_refs=None):
    from . import social_followup_receipts as child
    if child.active(work,item.scope) is not None:raise TargetUnavailable
    args={'recipient':item.name,'conversation_ref':item.contact,'account':item.account,'source':src,'text':text}
    grant=Permit(request_id(item,selected),item.platform+'.media_reply',args,scope=ownership.enroll(work,binding))
    progress('提交一次回复')
    def identity(tree):
        check_policy()
        if not still_allowed(work,item) or knowledge_refs and not knowledge.references_valid(work,knowledge_refs,audience='private'):return None
        return proof.resolver(phone,tree)
    outcome=media.dispatch_reply(work,item.scope,phone,binding,selected,grant,verify_identity=identity,**({'resume_draft':True} if resume_draft else {}),**({'prepared_context':prepared_context} if prepared_context is not None else {}),**({'knowledge_refs':knowledge_refs} if knowledge_refs else {}))
    go_inbox(phone,item,**({'confirmed_text':text,'confirmed_source':selected.snapshot} if outcome=='confirmed' else {}))
    return {'name':item.name,'status':outcome}


def missing_facts_now_ready(work,preview,scope):
    keys=preview.get("unconfirmed_facts") if isinstance(preview,dict) else None
    if not keys or not scope:return False
    try:
        for key in keys:
            found=knowledge.operation(work,"lookup",{"scope":scope,"question":key,"audience":"private"})
            if found["status"]!="confirmed" or any(f.get("excerpt") for f in found.get("facts",[])):return False
        return True
    except (ValueError,LookupError):return False


def dispatch_agent_preview(work,item,phone,binding,proof,selected,source,preview,context,occurrence,progress,check_policy,*,resume_draft=False):
    """The model proposes; only the active frozen host plan may reserve a send."""
    from .assistant import mobile_agent
    if occurrence is None or not isinstance(preview,dict) or preview.get("auto_eligible") is not True:return None
    run=occurrence.run;sch=occurrence.scheduler
    auth=mobile_agent.authorization(run,item)
    if auth is None or context.get("auto")!=auth or preview.get("policy")!=context:return None
    occurrence.check();check_policy()
    from . import social_followup_receipts as child
    if not still_allowed(work,item) or child.active(work,item.scope) is not None:raise TargetUnavailable
    text=preview["text"];refs=preview["refs"];rev=request_id(item,selected)
    pending=media.get_pending(work,item.scope)
    if not pending or pending["source"]!=source or json.loads(pending["evidence"] or "{}").get("agent_preview")!=preview:
        raise TargetUnavailable
    retry_state=sch.retry_state(run,auth["target"],rev)
    if retry_state=="unknown" and sch.recover_mobile_pre_submit(run,auth["target"],rev,text,preview["reply_kind"],refs):
        retry_state="ready"
    if retry_state!="ready":return None
    grant=sch.reserve_send(run,auth["target"],rev,text,reply_kind=preview["reply_kind"],refs=refs,auto_eligible=True,retry=True)
    if grant is None:return None
    try:
        occurrence.check();check_policy()
        media.promote_agent_preview(work,item.scope,pending,source)
        result=submit_selected(work,item,phone,binding,proof,selected,text,source,progress,
            resume_draft=resume_draft,check_policy=check_policy,prepared_context=context,knowledge_refs=refs)
        sch.record_send(grant,"submitted" if result["status"] in {"submitted","confirmed"} else "unknown")
        return result
    except BaseException:
        # A native one-time fence was consumed before any possible click.
        # Only an unspent fence and a still-unsent native ledger permit retry.
        state="unknown"
        try:
            current=media.get_pending(work,item.scope) or {}
            evidence=json.loads(current.get("evidence") or "{}")
            same=evidence.get("request_id")==rev
            if same and current.get("status") in {"confirmed","submitted","pending"}:
                state="submitted"
            elif (current.get("status") not in {"submitting","unknown","submitted","confirmed","revoked"}
                    and mobile_agent.fence_available(work,binding,rev)):
                state="not_submitted"
        except Exception:
            # Missing/corrupt evidence must not manufacture a retry.
            state="unknown"
        finally:sch.record_send(grant,state)
        raise


def review_metadata(pending):
    try:data=json.loads(pending.get('evidence') or '{}')
    except (ValueError,TypeError):return {}
    return data if isinstance(data,dict) else {}


def review_followup_waiting(pending):
    return review_metadata(pending).get('followup_pending') is True


def appended_review_text(previous,visible):
    """A uniquely anchored appended suffix of complete customer text only."""
    try:prior=tuple(tuple(r) for r in json.loads(previous))
    except (ValueError,TypeError):return ()
    if not prior or any(len(r)!=6 for r in prior) or not visible:return ()
    # Earlier history may be clipped, but a unique visible suffix of the
    # saved checkpoint must remain at the start of the newly observed rows.
    matches=[n for n in range(1,min(len(prior),len(visible))+1) if prior[-n:]==visible[:n]]
    if len(matches)!=1:return ()
    fresh=visible[matches[0]:]
    if not fresh or len(fresh)>20 or any(r[0]!='customer' or r[1]!='text' or not isinstance(r[2],str)
            or not r[2].strip() or r[5] for r in fresh):return ()
    return fresh


def review_direct_receipt(work,item,binding,record):
    if not FOLLOWUP_DIRECT_DISPATCH or record is None:return False
    from hashlib import sha256
    data=review_metadata(media.get_pending(work,item.scope) or {}).get('followup_direct_preview')
    if not isinstance(data,dict) or not isinstance(data.get('policy'),dict):return False
    return (data.get('request_id')==record['request_id'] and data.get('text')==record['reply_text'] and
            all(record[k]==v for k,v in zip(('platform','device','account','conversation'),item.scope)) and
            record['consent_epoch']==item.epoch and record['binding_revision']==item.revision and
            record['policy_digest']==sha256(json.dumps(data['policy'],ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()).hexdigest() and
            ownership.spent(work,binding,record['request_id']))


def review_agent_receipt(work,item,binding,occurrence,*,active=None):
    """Locate prior managed child/grant by its exact stored policy/source only."""
    if not FOLLOWUP_MANAGED_DISPATCH or occurrence is None:return None
    from . import social_followup_receipts as child
    from .assistant import mobile_agent
    from .assistant.scheduler import database
    from hashlib import sha256
    pending=media.get_pending(work,item.scope)
    preview=review_metadata(pending or {}).get('followup_agent_preview')
    if not isinstance(preview,dict):return None
    request=preview.get('request_id');auth=(preview.get('policy') or {}).get('auto')
    if not isinstance(request,str) or not isinstance(auth,dict) or auth.get('plan')!=occurrence.run['plan'] or auth.get('target')!=mobile_agent.target_key(item.platform,item.account,item.contact):return None
    record=active if active is not None else child.get(work,request)
    if (not record or record['request_id']!=request or any(record[k]!=v for k,v in zip(child.FIELDS,item.scope)) or
            record['consent_epoch']!=item.epoch or record['binding_revision']!=item.revision or record['reply_text']!=preview.get('text') or
            record['policy_digest']!=sha256(json.dumps(preview['policy'],ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()).hexdigest()
            or not ownership.spent(work,binding,request)):return None
    with database(work) as db:
        g=db.execute('SELECT id,status FROM send_grants WHERE plan=? AND target=? AND context_revision=?',(auth['plan'],auth['target'],request)).fetchone()
    if not g or g['status'] not in {'reserved','unknown','submitted'}:return None
    return record,auth,g


def draft_after_uncertain_child(work,item,phone,record,note,chat,provider,profile,progress,check_policy,policy_context,*,agent_provider=None,agent_occurrence=None):
    """Read-only later text despite a sticky uncertain child; never its send slot."""
    from . import social_followup_receipts as child
    from .assistant import agent_reply
    check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    spec=native.SPECS[item.platform];rows,editor=observed_rows(chat,item.name,spec)
    result={'name':item.name,'status':'needs_review','followup_receipt_state':record['state']}
    if editor_busy(editor,spec):return {**result,'retained_editor':True}
    visible=media.signature(rows);fresh=appended_review_text(note.get('source') or record['source'],visible)
    if not fresh:
        child.finish_note(work,record,note);go_inbox(phone,item);return result
    source=json.dumps(visible,ensure_ascii=False,separators=(',',':'))
    key=source_request_id(item.scope,source)
    if agent_provider is not None:
        provider=agent_provider(key)
        if provider is None:go_inbox(phone,item);return result
    scope=(policy_context or {}).get('binding_ai',{}).get('knowledge_scope')
    progress('上轮送达未确认 · 仅拟稿新的独立文字')
    answer,refs,calls=agent_reply.draft(work,task_id=key,epoch=int(item.epoch[:12],16),platform=item.platform,
        context=[{'actor':'customer','kind':'unreadable','text':'Prior attachment and prior send outcome are unverified; do not make claims about them.'},
                 *({'actor':'customer','kind':'text','text':r[2]} for r in fresh)],profile=profile,inspect=None,provider=provider,
        active=lambda:not phone.control.stop.is_set() and still_allowed(work,item),deadline=time.monotonic()+min(65,phone.control.remaining()-5),scope=scope,
        **({'owner_goal':agent_occurrence.run['spec']['goal']} if agent_occurrence is not None and agent_occurrence.run['spec'].get('goal') else {}))
    check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    _,latest=native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact)
    observed,editor=observed_rows(latest,item.name,spec)
    if editor_busy(editor,spec) or media.signature(observed)!=visible:raise TargetUnavailable
    text=reply_text(answer,item) if 'text' in answer and not answer.get('unconfirmed_facts') else None
    child.finish_note(work,record,note,source=source,draft=text)
    if text is not None:result.update(status='drafted',text=text,knowledge_refs=refs,media_review_pending=True)
    if agent_occurrence is not None:result.update(model_calls=calls,total_model_calls=calls,vision_calls=0,recovery_calls=0,agent=True)
    go_inbox(phone,item);return result


def reconcile_review_agent(work,item,phone,binding,tree,record,occurrence,check_policy,progress,swipe_budget,provider,profile,policy_context,agent_provider):
    """Actual readback of a spent previous grant; no new render/type/click."""
    from . import social_followup_dispatch as publisher
    from . import social_followup_receipts as child
    matched=review_agent_receipt(work,item,binding,occurrence,active=record)
    direct=review_direct_receipt(work,item,binding,record)
    note=child.queued_note(work,record['request_id'])
    tree,row=locate_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    if row is None:return {'name':item.name,'status':'needs_review','followup_receipt_state':record['state']}
    if row.unread or note and note['pending']==1:note=child.open_note(work,record)
    elif matched is None and not direct:return {'name':item.name,'status':'needs_review','followup_receipt_state':record['state']}
    if occurrence is not None:occurrence.check()
    check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    progress('只读核对上次独立文字的出站结果')
    open_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    proof,chat=native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact)
    if matched is None and not direct:
        return draft_after_uncertain_child(work,item,phone,record,note,chat,provider,profile,progress,check_policy,policy_context,agent_provider=agent_provider,agent_occurrence=occurrence)
    grant=Permit(record['request_id'],item.platform+'.media_reply',{'recipient':item.name,'conversation_ref':item.contact,'account':item.account,'source':record['source'],'text':record['reply_text']},scope=ownership.enroll(work,binding))
    def read_access():
        if occurrence is not None:occurrence.check()
        check_policy();return still_allowed(work,item)
    try:receipt=publisher.reconcile(work,item.scope,phone,binding,grant,record,verify_identity=lambda tree:proof.resolver(phone,tree),check_read_access=read_access)
    except TargetUnavailable:
        if note is not None and note['pending']==1:
            return draft_after_uncertain_child(work,item,phone,record,note,chat,provider,profile,progress,check_policy,policy_context,agent_provider=agent_provider,agent_occurrence=occurrence)
        go_inbox(phone,item);return {'name':item.name,'status':'needs_review','followup_receipt_state':record['state']}
    if matched is not None:promote_review_grant(work,matched[1],receipt)
    go_inbox(phone,item,confirmed_text=record['reply_text'],confirmed_source=child_source(record))
    return {'name':item.name,'status':'confirmed','media_review_pending':True}


def child_source(record):
    from . import social_followup_receipts as child
    return child.canonical(record['source'])


def promote_review_grant(work,auth,record):
    if record['state']!='confirmed':return
    from .assistant.scheduler import database
    with database(work,True) as db:
        db.execute("UPDATE send_grants SET status='submitted' WHERE plan=? AND target=? AND context_revision=? AND status IN ('reserved','unknown')",
            (auth['plan'],auth['target'],record['request_id']))


def dispatch_review_direct(work,item,phone,binding,proof,selected,pending,preview,check_policy,progress):
    """Explicit one-shot send, never implicit auto permission from a draft."""
    if not FOLLOWUP_DIRECT_DISPATCH or preview.get('auto_eligible') is not True:return None
    from . import social_followup_receipts as child,social_followup_dispatch as publisher
    from hashlib import sha256
    source=pending_source(selected);revision=source_request_id(item.scope,source);refs=preview['refs'];text=preview['text']
    check_policy()
    if not still_allowed(work,item) or preview.get('request_id')!=revision:raise TargetUnavailable
    if child.get(work,revision) is not None:return None
    policy_digest=sha256(json.dumps(preview['policy'],ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()).hexdigest()
    record=child.prepare_record(work,item.scope,parent_source=pending['source'],source=source,reply_text=text,
        consent_epoch=item.epoch,binding_revision=item.revision,policy_digest=policy_digest)
    grant=Permit(revision,item.platform+'.media_reply',{'recipient':item.name,'conversation_ref':item.contact,'account':item.account,'source':source,'text':text},scope=ownership.enroll(work,binding))
    def authority():
        check_policy();current=media.get_pending(work,item.scope)
        if (not still_allowed(work,item) or not current or current['status']!='media_review' or current['source']!=pending['source'] or
                review_metadata(current).get('followup_direct_preview')!=preview or refs and not knowledge.references_valid(work,refs,scope=preview['policy']['policy']['binding_ai'].get('knowledge_scope'),audience='private')):
            raise TargetUnavailable
        return item.epoch,item.revision,policy_digest
    progress('提交本次明确授权的新文字回复')
    result=publisher.dispatch(work,item.scope,phone,binding,selected,grant,record,verify_identity=lambda tree:proof.resolver(phone,tree),check_authority=authority)
    go_inbox(phone,item,**({'confirmed_text':text,'confirmed_source':selected.snapshot} if result['state']=='confirmed' else {}))
    return {'name':item.name,'status':result['state'],'media_review_pending':True}


def dispatch_review_agent(work,item,phone,binding,proof,selected,pending,preview,occurrence,check_policy,progress):
    """Candidate adapter through the existing scheduler grant and child publisher.

    Disabled in the production entry until its independent full audit is green.
    No ordinary M72 draft or model-only decision is a grant.
    """
    if not FOLLOWUP_MANAGED_DISPATCH or occurrence is None or preview.get('auto_eligible') is not True:return None
    from .assistant import mobile_agent
    from .assistant.scheduler import database
    from . import social_followup_receipts as child,social_followup_dispatch as publisher
    from hashlib import sha256
    run=occurrence.run;sch=occurrence.scheduler;auth=mobile_agent.authorization(run,item)
    if auth is None or preview.get('policy',{}).get('auto')!=auth:return None
    source=pending_source(selected);revision=source_request_id(item.scope,source);refs=preview['refs'];text=preview['text']
    occurrence.check();check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    if sch.retry_state(run,auth['target'],revision)!='ready':return None
    grant_id=sch.reserve_send(run,auth['target'],revision,text,reply_kind=preview['reply_kind'],refs=refs,auto_eligible=True)
    if grant_id is None:return None
    policy_digest=sha256(json.dumps(preview['policy'],ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()).hexdigest()
    try:
        record=child.prepare_record(work,item.scope,parent_source=pending['source'],source=source,reply_text=text,
            consent_epoch=item.epoch,binding_revision=item.revision,policy_digest=policy_digest)
        grant=Permit(revision,item.platform+'.media_reply',{'recipient':item.name,'conversation_ref':item.contact,'account':item.account,'source':source,'text':text},scope=ownership.enroll(work,binding))
        def authority():
            occurrence.check();check_policy()
            current=media.get_pending(work,item.scope)
            if (not still_allowed(work,item) or mobile_agent.authorization(run,item)!=auth or not current or current['status']!='media_review'
                    or current['source']!=pending['source'] or review_metadata(current).get('followup_agent_preview')!=preview
                    or refs and not knowledge.references_valid(work,refs,scope=(preview['policy']['policy']['binding_ai']).get('knowledge_scope'),audience='private')):
                raise TargetUnavailable
            with database(work) as db:
                g=db.execute('SELECT plan,target,context_revision,status FROM send_grants WHERE id=?',(grant_id,)).fetchone()
                if not g or (g['plan'],g['target'],g['context_revision'],g['status'])!=(run['plan'],auth['target'],revision,'reserved'):raise TargetUnavailable
            return item.epoch,item.revision,policy_digest
        progress('提交已授权独立文字回复')
        result=publisher.dispatch(work,item.scope,phone,binding,selected,grant,record,verify_identity=lambda tree:proof.resolver(phone,tree),check_authority=authority)
        sch.record_send(grant_id,'submitted' if result['state'] in {'confirmed','submitted'} else 'unknown')
        go_inbox(phone,item,**({'confirmed_text':text,'confirmed_source':selected.snapshot} if result['state']=='confirmed' else {}))
        return {'name':item.name,'status':result['state'],'media_review_pending':True}
    except BaseException:
        # No retry on any prepared/unknown child or unverified native editor.
        # Even an unspent native fence alone does not prove its editor state.
        sch.record_send(grant_id,'unknown');raise


def draft_review_followup(work,item,phone,binding,tree,row,pending,provider,profile,progress,check_policy,policy_context,swipe_budget,
                          *,agent_draft=False,agent_provider=None,agent_occurrence=None,send=False):
    """Read a fresh authorized text after a held attachment; draft by default.

    The original media review and dispatch state never change. A durable
    read marker precedes opening the native row, whose badge can disappear.
    Only the exact fresh appended text (not the unread attachment filename,
    thumbnail or asserted audio) is passed to the configured reply engine.
    """
    result={'name':item.name,'status':'media_review'}
    details=review_metadata(pending)
    if not details or not (row.unread or details.get('followup_pending') is True):return result
    check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    if details.get('followup_pending') is not True:
        details['followup_pending']=True
        pending=media.review_followup(work,item.scope,pending,details)
    progress('核对附件后的新文字')
    open_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    proof,chat=native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact)
    spec=native.SPECS[item.platform];rows,editor=observed_rows(chat,item.name,spec)
    if editor_busy(editor,spec):return {**result,'retained_editor':True}
    visible=media.signature(rows)
    prior=details.get('followup_source') or pending['source']
    fresh=appended_review_text(prior,visible)
    if not fresh:
        # Do not consume a genuinely new ambiguous attachment; keep the
        # original review. A cleared badge alone cannot create a text draft.
        details['followup_pending']=False
        media.review_followup(work,item.scope,pending,details)
        go_inbox(phone,item)
        return result
    source=json.dumps(visible,ensure_ascii=False,separators=(',',':'))
    scope=(policy_context or {}).get('binding_ai',{}).get('knowledge_scope')
    context=[{'actor':'customer','kind':'text','text':r[2]} for r in fresh]
    calls=0;auto_auth=None;direct_auto=FOLLOWUP_DIRECT_DISPATCH and send is True and not agent_draft
    if agent_draft or direct_auto:
        if FOLLOWUP_MANAGED_DISPATCH and agent_occurrence is not None:
            from .assistant import mobile_agent
            auto_auth=mobile_agent.authorization(agent_occurrence.run,item)
        from .assistant import agent_reply
        if agent_provider is not None:
            provider=agent_provider(source_request_id(item.scope,source))
            if provider is None:
                go_inbox(phone,item);return result
        answer,refs,calls=agent_reply.draft(work,task_id=source_request_id(item.scope,source),epoch=int(item.epoch[:12],16),
            platform=item.platform,context=[{'actor':'customer','kind':'unreadable','text':'Earlier attachment remains unverified; do not infer its content.'},*context],
            profile=profile,inspect=None,provider=provider,active=lambda: not phone.control.stop.is_set() and still_allowed(work,item),
            deadline=time.monotonic()+min(65,phone.control.remaining()-5),scope=scope,
            **({'automatic_policy':auto_auth['policy'] if auto_auth is not None else 'Only this explicit authorized one-shot reply to independent newest text; never claim unavailable attachment content or unsupported facts.','independent_latest':True} if auto_auth is not None or direct_auto else {}),
            **({'owner_goal':agent_occurrence.run['spec']['goal']} if agent_occurrence is not None and agent_occurrence.run['spec'].get('goal') else {}))
    else:
        current={'messages':[{'speaker':'customer','type':'unreadable'},*({'speaker':'customer','type':'text','text':r[2]} for r in fresh)],
            'history_gap':True,'coverage':'visible_only','unread_boundary':'unknown'}
        req,_=reply_engine.build_request(current,profile,platform=item.platform)
        req['reply_rules'].append('Earlier attachment is still unread and held for human review. Draft only for newly visible independent text; clarify or skip if it depends on that attachment. Never claim to have read it.')
        answer,refs=reply_engine.decide(work,req,provider,time.monotonic()+min(65,phone.control.remaining()-5),scope,
            lambda:bool(scope),lambda _:None,lambda:not phone.control.stop.is_set(),audience='private')
    check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    # Re-identify the same native conversation after model reasoning and
    # reject any new text, composer, identity, policy or held-review race.
    native.require_ready(phone,item.platform)
    _,chat=native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact)
    latest,editor=observed_rows(chat,item.name,spec)
    if editor_busy(editor,spec) or media.signature(latest)!=visible:raise TargetUnavailable
    details['followup_pending']=False
    details['followup_source']=source;details['followup_anchor']=prior
    details.pop('followup_draft',None);details.pop('followup_agent_preview',None);details.pop('followup_direct_preview',None)
    if 'text' in answer and not answer.get('unconfirmed_facts'):
        text=reply_text(answer,item)
        details['followup_draft']=text
        result.update(status='drafted',text=text,knowledge_refs=refs,media_review_pending=True)
        if auto_auth is not None:
            details['followup_agent_preview']={'request_id':source_request_id(item.scope,source),'text':text,'refs':refs,'policy':json.loads(json.dumps({'epoch':item.epoch,'policy':policy_context,'auto':auto_auth},ensure_ascii=False)),
                'auto_eligible':answer.get('auto_eligible') is True,'reply_kind':answer.get('reply_kind')}
        if direct_auto:
            details['followup_direct_preview']={'request_id':source_request_id(item.scope,source),'text':text,'refs':refs,'policy':json.loads(json.dumps({'epoch':item.epoch,'policy':policy_context,'direct':True},ensure_ascii=False)),
                'auto_eligible':answer.get('auto_eligible') is True and answer.get('reply_kind') in {'general','grounded'},'reply_kind':answer.get('reply_kind')}
    if agent_draft:result.update(model_calls=calls,total_model_calls=calls,vision_calls=0,recovery_calls=0,agent=True)
    pending=media.review_followup(work,item.scope,pending,details)
    if auto_auth is not None and details.get('followup_agent_preview'):
        selected=media.Selected(item.name,visible,len(visible)-1,'text',fresh[-1][2])
        dispatched=dispatch_review_agent(work,item,phone,binding,proof,selected,pending,details['followup_agent_preview'],agent_occurrence,check_policy,progress)
        if dispatched is not None:return {**dispatched,'model_calls':calls,'total_model_calls':calls,'vision_calls':0,'recovery_calls':0,'agent':True}
    if direct_auto and details.get('followup_direct_preview'):
        selected=media.Selected(item.name,visible,len(visible)-1,'text',fresh[-1][2])
        dispatched=dispatch_review_direct(work,item,phone,binding,proof,selected,pending,details['followup_direct_preview'],check_policy,progress)
        if dispatched is not None:return dispatched
    go_inbox(phone,item)
    return result


def one(app,phone,binding,foreground,item,tree,provider,profile,*,send,progress,check_policy=lambda:None,policy_context=None,swipe_budget=MAX_INBOX_SWIPES,agent_draft=False,agent_provider=None,agent_occurrence=None):
    if agent_draft and send:raise TargetUnavailable
    work=app.work;spec=native.SPECS[item.platform];pending=media.get_pending(work,item.scope)
    check_policy()
    if not still_allowed(work,item):return {'name':item.name,'status':'revoked'}
    from . import social_followup_receipts as child
    unresolved=child.active(work,item.scope)
    if unresolved is not None:
        if unresolved['state'] in child.UNCERTAIN and (FOLLOWUP_DIRECT_DISPATCH or FOLLOWUP_MANAGED_DISPATCH):
            return reconcile_review_agent(work,item,phone,binding,tree,unresolved,agent_occurrence,check_policy,progress,swipe_budget,provider,profile,policy_context,agent_provider)
        return {'name':item.name,'status':'needs_review','followup_receipt_state':unresolved['state']}
    tree,row=locate_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    if row is None:return {'name':item.name,'status':'not_visible'}
    if pending and pending['status'] in UNKNOWN:
        progress('核对上次提交')
        status=reconcile(work,item,phone,tree,pending,swipe_budget=swipe_budget)
        if status=="confirmed" and agent_occurrence is not None:
            from .assistant import mobile_agent
            mobile_agent.reconcile_grant(agent_occurrence.scheduler,item)
        return {'name':item.name,'status':status}
    if pending and pending['status']=='media_review':
        return draft_review_followup(work,item,phone,binding,tree,row,pending,provider,profile,progress,check_policy,policy_context,swipe_budget,
            agent_draft=agent_draft,agent_provider=agent_provider,agent_occurrence=agent_occurrence,send=send)
    if not row.unread and not (pending and pending['status'] in {'pending','reading','needs_review','understood'}):
        return {'name':item.name,'status':'no_unread'}
    # Persist unread before opening the native row; badge disappearance is not completion.
    if row.unread and (not pending or pending['status'] in {'confirmed','manual_handled','manual_closed','revoked'}):
        media.remember_unread(work,item.scope,row.unread,identity_verified=True)
    progress('读取私信')
    open_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    prepared=prepared_reply(pending)
    prepared_context={'epoch':item.epoch,'policy':policy_context} if policy_context is not None else None
    auto_auth=None
    if agent_draft and agent_occurrence is not None:
        from .assistant import mobile_agent
        auto_auth=mobile_agent.authorization(agent_occurrence.run,item)
        if auto_auth is not None:prepared_context={**prepared_context,"auto":auto_auth}
    if prepared_context is not None:prepared_context=json.loads(json.dumps(prepared_context,ensure_ascii=False))
    stored_refs=json.loads(pending.get('evidence') or '{}').get('knowledge_refs',[]) if prepared else []
    stale_policy=bool(prepared and ((prepared_context is not None and
                      json.loads(pending.get('evidence') or '{}').get('prepared_context')!=prepared_context)
                      or (stored_refs and not knowledge.references_valid(work,stored_refs,audience='private',
                              scope=(policy_context or {}).get('binding_ai',{}).get('knowledge_scope')))))
    proof,chat=native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact,**({'own_draft':prepared} if prepared else {}))
    # A platform may briefly retain the unread badge after a confirmed reply.
    # Keep the earlier receipt across the badge-clear navigation. Only the
    # exact final operator bubble, anchored to the original customer turn,
    # can restore it; any genuinely new incoming turn proceeds normally.
    previous=media.get_pending(work,item.scope)
    if previous and previous['status'] in {'pending','needs_review'} and previous.get('source') and previous.get('evidence'):
        try:
            receipt=json.loads(previous['evidence']);anchor=json.loads(previous['source'])
            sent=receipt.get('outgoing_text')
            if receipt.get('resolution')=='operator_closed_unknown' and anchor:
                rows,editor=observed_rows(chat,item.name,spec)
                visible=media.signature(rows);closed=tuple(tuple(r) for r in anchor)
                if visible and len(visible)<=len(closed) and visible==closed[-len(visible):] and not editor_busy(editor,spec):
                    media.mark(work,item.scope,'manual_closed',previous['source'],previous['evidence'])
                    go_inbox(phone,item)
                    return {'name':item.name,'status':'manual_closed'}
            if sent and receipt.get('request_id') and anchor:
                rows,editor=observed_rows(chat,item.name,spec)
                visible=media.signature(rows)
                previous_snapshot=tuple(tuple(r) for r in anchor)
                if (visible and media.receipt_index(visible,previous_snapshot,sent)==len(visible)-1
                    and not editor_busy(editor,spec)):
                    media.mark(work,item.scope,'confirmed',previous['source'],previous['evidence'])
                    go_inbox(phone,item,confirmed_text=sent,confirmed_source=previous_snapshot)
                    if agent_occurrence is not None:
                        from .assistant import mobile_agent
                        mobile_agent.reconcile_grant(agent_occurrence.scheduler,item)
                    return {'name':item.name,'status':'already_replied'}
        except (ValueError,TypeError,AttributeError):pass
    # Direct attachments aren't shared-posts: without verified content no
    # reply may be invented from OCR or a label. Persist a human-review item
    # before leaving so clearing the platform badge cannot lose it.
    rows,editor=observed_rows(chat,item.name,spec)
    visible=media.signature(rows)
    if not editor_busy(editor,spec) and visible:
        if previous and previous.get('source') and previous.get('evidence') and previous['status'] in {'needs_review','understood','reading','pending'}:
            try:
                evidence=json.loads(previous['evidence']);source=json.loads(previous['source'])
                # Human answered the exact previously held source. No AI
                # submission or receipt is invented.
                if (not evidence.get('request_id') and not evidence.get('outgoing_text') and len(visible)>=2 and source
                        and source[-1][0]=='customer' and visible[-2]==tuple(source[-1])
                        and visible[-1][0]=='operator' and visible[-1][1]=='text'):
                    media.mark(work,item.scope,'manual_handled',previous['source'],previous['evidence'])
                    go_inbox(phone,item)
                    return {'name':item.name,'status':'manual_handled'}
            except (ValueError,TypeError,AttributeError):pass
        start=next((i+1 for i in range(len(rows)-1,-1,-1) if rows[i].get('actor')=='operator'),0)
        turn=rows[start:]
        unsupported=sorted({r.get('kind','unreadable') for r in turn if r.get('actor')!='operator'
                            and (r.get('kind') not in media.MEDIA|{'text'} or r.get('truncated'))})
        if unsupported and not prepared:
            media.mark(work,item.scope,'media_review',json.dumps(visible,ensure_ascii=False,separators=(',',':')),
                       json.dumps({'reason':'unverified_content','types':unsupported},ensure_ascii=False))
            go_inbox(phone,item)
            return {'name':item.name,'status':'media_review','types':unsupported}
    resume_draft=False
    if prepared:
        rows,editor=observed_rows(chat,item.name,spec)
        resume_draft=editor_busy(editor,spec)
        if resume_draft and editor.get('text')!=prepared:raise TargetUnavailable
    selected=media.select_turn(chat,item.platform,item.name,**({'own_draft':prepared} if resume_draft else {}))
    if prepared and resume_draft:
        # Restore the immutable original snapshot when only earlier rows
        # were clipped by our own expanded multiline draft.
        try:original=tuple(tuple(row) for row in json.loads(pending['source']))
        except (ValueError,TypeError) as exc:raise TargetUnavailable from exc
        if not original or any(len(row)!=6 for row in original):raise TargetUnavailable
        offset=media.snapshot_offset(selected[0].snapshot,original,own_draft=True)
        selected=[replace(x,snapshot=original,index=x.index+offset) for x in selected]
    src=pending_source(selected[0])
    if prepared and (pending['source']!=src or stale_policy):
        if resume_draft or not still_allowed(work,item):raise TargetUnavailable
        # There is no actual unsent text on the phone. The old AI draft is
        # stale; replace only the local pending record, not a human composer.
        media.mark(work,item.scope,'pending',src)
        prepared=None
    if prepared:
        if not still_allowed(work,item):raise TargetUnavailable
        media.recheck(chat,item.platform,selected[0],**({'own_draft':prepared} if resume_draft else {}))
        if agent_draft and auto_auth is not None:
            preview=json.loads(pending["evidence"] or "{}").get("agent_preview")
            result=dispatch_agent_preview(work,item,phone,binding,proof,selected[0],src,preview,prepared_context,agent_occurrence,
                progress,check_policy,resume_draft=resume_draft)
            if result is not None:return result
            if resume_draft:return {'name':item.name,'status':'needs_review','text':prepared,'retained_editor':True}
            go_inbox(phone,item)
            return {'name':item.name,'status':'drafted','text':prepared}
        if not send:
            # A locally persisted draft does not require keeping an empty
            # native chat open. Real composer text must never be discarded.
            if resume_draft:return {'name':item.name,'status':'needs_review','text':prepared,'retained_editor':True}
            go_inbox(phone,item)
            return {'name':item.name,'status':'drafted','text':prepared}
        media.mark(work,item.scope,'understood',src,pending['evidence'])
        return submit_selected(work,item,phone,binding,proof,selected[0],prepared,src,progress,resume_draft=resume_draft,check_policy=check_policy,prepared_context=prepared_context,knowledge_refs=stored_refs)
    old=media.get_pending(work,item.scope)
    if pending and pending['status']=='confirmed' and pending['source']==src:
        media.mark(work,item.scope,'confirmed',src,pending['evidence']);go_inbox(phone,item)
        if agent_occurrence is not None:
            from .assistant import mobile_agent
            mobile_agent.reconcile_grant(agent_occurrence.scheduler,item)
        return {'name':item.name,'status':'already_replied'}
    if not old:raise TargetUnavailable
    previous=old and old.get('source')==src and old.get('evidence') and old['status'] in {'understood','needs_review'}
    content=json.loads(old['evidence']) if previous else None
    if agent_draft:
        # Model chooses whether to inspect media. Only a frozen host plan
        # with a valid persisted preview can enter the native publisher.
        from .assistant import agent_reply
        vision_calls=0
        recovery_calls=0
        class MeteredVision:
            def complete(self,request,deadline):
                nonlocal vision_calls
                vision_calls+=1
                return provider.complete(request,deadline)
        class MeteredRecovery:
            def complete(self,request,deadline):
                nonlocal recovery_calls
                recovery_calls+=1
                return provider.complete(request,deadline)
        def inspect():
            check_policy()
            if not still_allowed(work,item):raise TargetUnavailable
            if media.cached_content_valid(content,selected):
                return {'cards':content['all_selected_content']}
            vision=media.MediaModel(MeteredVision(),time.monotonic()+min(180,phone.control.remaining()-12))
            progress('AI 请求理解原帖')
            try:found=collect_pending(work,item,phone,selected,vision)
            except (TargetUnavailable,LayoutUnavailable,model.ModelInvalid):
                # The read failed, not the whole user goal. When exact chat
                # restoration is possible, return missing evidence to AI so
                # it can decide how to clarify. Never navigate blindly.
                check_policy()
                if not still_allowed(work,item):raise
                try:
                    native.require_ready(phone,item.platform)
                    media.recheck(phone.layout(),item.platform,selected[0])
                except (TargetUnavailable,LayoutUnavailable):
                    from .assistant.screen_recovery import ScreenRecovery
                    recover=ScreenRecovery(phone,work,provider=MeteredRecovery(),agent=True,
                        private_dialog=agent_occurrence is not None,guard=check_policy)
                    if not recover(item.platform+'.media_inspect',TargetUnavailable()):raise
                    native.require_ready(phone,item.platform)
                    media.recheck(phone.layout(),item.platform,selected[0])
                return None
            return {'cards':found['all_selected_content']}
        def active():
            # YieldingProvider already checks policy around every model call;
            # the bound media adapter and final draft check it before action.
            return not phone.control.stop.is_set() and still_allowed(work,item)
        context=[{'actor':r[0],'kind':r[1],'text':r[2],'title':r[3],'author':r[4],'truncated':r[5]} for r in selected[0].snapshot if r[0]!='unknown']
        if agent_provider is not None:
            provider=agent_provider(request_id(item,selected[0]))
            if provider is None:
                go_inbox(phone,item)
                return {'name':item.name,'status':'needs_review'}
        preview=content.get('agent_preview') if isinstance(content,dict) else None
        context_key=json.loads(json.dumps(prepared_context,ensure_ascii=False))
        # The full consent epoch is included in the persisted policy; the
        # protocol's numeric epoch is a stable projection for JS consumers.
        epoch=int(item.epoch[:12],16) if len(item.epoch)==32 else 0
        if (isinstance(preview,dict) and preview.get('policy')==context_key and context_key is not None
                and isinstance(preview.get('text'),str) and isinstance(preview.get('refs'),list)
                and not missing_facts_now_ready(work,preview,(policy_context or {}).get('binding_ai',{}).get('knowledge_scope'))
                and knowledge.references_valid(work,preview['refs'],scope=(policy_context or {}).get('binding_ai',{}).get('knowledge_scope'),audience='private')):
            check_policy()
            native.require_ready(phone,item.platform);media.recheck(phone.layout(),item.platform,selected[0])
            result=dispatch_agent_preview(work,item,phone,binding,proof,selected[0],src,preview,context_key,agent_occurrence,progress,check_policy)
            if result is not None:return {**result,"model_calls":0,"total_model_calls":0,"reused":True}
            go_inbox(phone,item)
            return {'name':item.name,'status':'drafted','text':preview['text'],'knowledge_refs':preview['refs'],'model_calls':0,'vision_calls':0,'recovery_calls':0,'total_model_calls':0,'agent':True,'reused':True}
        answer,refs,calls=agent_reply.draft(work,task_id=request_id(item,selected[0]),epoch=epoch,platform=item.platform,
            context=context,profile=profile,inspect=inspect if any(x.kind in media.MEDIA for x in selected) else None,
            provider=provider,active=active,deadline=time.monotonic()+min(230,phone.control.remaining()-5),
            scope=(policy_context or {}).get('binding_ai',{}).get('knowledge_scope'),
            automatic_policy=auto_auth['policy'] if auto_auth is not None else None,
            **({"owner_goal":agent_occurrence.run["spec"]["goal"]} if agent_occurrence is not None and agent_occurrence.run["spec"].get("goal") else {}))
        check_policy()
        if not still_allowed(work,item):raise TargetUnavailable
        native.require_ready(phone,item.platform);media.recheck(phone.layout(),item.platform,selected[0])
        if 'text' not in answer:
            go_inbox(phone,item)
            return {'name':item.name,'status':'needs_review','reason':answer.get('question'),'model_calls':calls,'vision_calls':vision_calls,'recovery_calls':recovery_calls,'total_model_calls':calls+vision_calls+recovery_calls}
        text=reply_text(answer,item)
        # Preview is deliberately not the legacy prepared_text dispatch slot.
        # Reuse the original pending ledger, with an exact source/state CAS.
        current=media.get_pending(work,item.scope)
        if not current or current['status'] not in {'pending','reading','understood','needs_review'}:raise TargetUnavailable
        current_evidence=json.loads(current['evidence'] or '{}') if current['source']==src else {}
        preview={'text':text,'refs':refs,'policy':context_key}
        if auto_auth is not None:preview.update(auto_eligible=answer.get('auto_eligible') is True,reply_kind=answer.get('reply_kind'))
        if answer.get('unconfirmed_facts'):preview['unconfirmed_facts']=answer['unconfirmed_facts']
        current_evidence['agent_preview']=preview
        if not still_allowed(work,item):raise TargetUnavailable
        media.save_agent_preview(work,item.scope,current,src,current_evidence)
        result=dispatch_agent_preview(work,item,phone,binding,proof,selected[0],src,preview,context_key,agent_occurrence,progress,check_policy)
        if result is not None:return {**result,'model_calls':calls,'vision_calls':vision_calls,'recovery_calls':recovery_calls,'total_model_calls':calls+vision_calls+recovery_calls}
        go_inbox(phone,item)
        return {'name':item.name,'status':'drafted','text':text,'knowledge_refs':refs,'model_calls':calls,'vision_calls':vision_calls,'recovery_calls':recovery_calls,'total_model_calls':calls+vision_calls+recovery_calls,'agent':True}
    if media.cached_content_valid(content,selected):
        media.mark(work,item.scope,'understood',src,old['evidence']);progress('复用原帖理解结果')
    else:
        vision=media.MediaModel(provider,time.monotonic()+min(260,phone.control.remaining()-12))
        progress('理解收到的内容')
        content=collect_pending(work,item,phone,selected,vision)
    req=media.reply_request(item.platform,selected[0],content,profile)
    req['items'][0]['all_selected_content']=content['all_selected_content']
    progress('生成自然回复')
    scope=(policy_context or {}).get('binding_ai',{}).get('knowledge_scope')
    req=reply_engine.prepare(req,profile)
    answer,refs=reply_engine.decide(work,req,provider,time.monotonic()+min(65,phone.control.remaining()-5),scope,
        lambda:bool(scope),lambda _:None,lambda:not phone.control.stop.is_set(),audience="private")
    if 'text' not in answer:
        media.mark(work,item.scope,'needs_review',src,json.dumps(content,ensure_ascii=False))
        go_inbox(phone,item)
        return {'name':item.name,'status':'needs_review','reason':answer.get('question') or answer.get('skip') or answer.get('fact') or '待核对'}
    if answer.get("unconfirmed_facts"):
        media.mark(work,item.scope,'needs_review',src,json.dumps(content,ensure_ascii=False))
        go_inbox(phone,item)
        return {'name':item.name,'status':'needs_review','reason':'待核实业务资料'}
    text=reply_text(answer,item)
    if not still_allowed(work,item):raise TargetUnavailable
    if not send:
        native.require_ready(phone,item.platform);media.recheck(phone.layout(),item.platform,selected[0]);go_inbox(phone,item)
        return {'name':item.name,'status':'drafted','text':text,'knowledge_refs':refs}
    # Recheck actual current account AFTER the model's unlocked reasoning;
    # then open and verify the original contact once, not a fuzzy result.
    progress('复核账号与原会话')
    account,tree=native.own_inbox(phone,item.platform,item.name)
    if account!=item.account or not still_allowed(work,item):raise TargetUnavailable
    open_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    proof,chat=native.contact_from_chat(phone,item.platform,item.name,account,expected=item.contact)
    media.recheck(chat,item.platform,selected[0])
    return submit_selected(work,item,phone,binding,proof,selected[0],text,src,progress,check_policy=check_policy,prepared_context=prepared_context,knowledge_refs=refs)


def wait_call(phone,foreground,progress):
    """Yield the handset while a call is active, within current task budget."""
    progress('通话中 · 等待结束');foreground.release()
    try:
        while True:
            phone.control.remaining()
            try:phone.guard_call(force=True);break
            except PhoneCallActive:phone.pause(1)
    finally:foreground.acquire(phone.control)


def run(app,platform,alias,*,send,stop=None,progress=lambda _:None,limit=MAX_CONTACTS,expected_binding=None,agent_draft=False,occurrence=None,scope_guard=None):
    if platform not in native.SPECS or type(send) is not bool or type(limit) is not int or not 1<=limit<=MAX_CONTACTS:raise TargetUnavailable
    if type(agent_draft) is not bool or agent_draft and send:raise TargetUnavailable
    if occurrence is not None:
        from .assistant.wechat_watch import Stop
        spec=occurrence.run["spec"]
        if (not agent_draft or send or not callable(scope_guard) or expected_binding is None
                or spec.get("kind")!="mobile_agent" or alias!=spec.get("device")
                or spec.get("bound",{}).get("binding")!=expected_binding or platform not in occurrence.platforms):
            raise TargetUnavailable
        occurrence.check()
        scope_guard()
        stop=Stop(occurrence.active,occurrence.deadline)
        limit=min(limit,occurrence.remaining_items)
        if not limit:return {'results':[],'status':'partial','remaining_count':0}
    results=[]
    session_opts={'timeout':max(1,int(occurrence.deadline-time.monotonic())),'background_platform':platform} if occurrence is not None else {}
    with session(app,alias,stop,expected_binding=expected_binding,**session_opts) as (phone,binding,foreground), ExitStack() as scopes:
        allowed=[c for c in contacts(app.work,platform,binding) if c.enabled and not c.held]
        if not allowed:return {'results':[],'status':'no_contacts'}
        cfg=model.load_settings(app.work)
        model.require_social_private(cfg)
        opts=app.access.binding(alias);settings,_,_=live.binding(opts['config'],alias)
        ai_snapshot=reply_context.resolve(app.work,settings)
        profile=ai_snapshot['profile']
        policy_context={'model':asdict(cfg),'profile':profile,'binding_ai':ai_snapshot}
        def check_policy():
            if occurrence is not None:
                occurrence.check();scope_guard()
            try:
                current,_,_=live.binding(app.access.binding(alias)['config'],alias)
                if (model.load_settings(app.work)!=cfg or current.get('_binding')!=binding or
                    not reply_context.matches(app.work,current,ai_snapshot)):
                    raise TargetUnavailable
            except (LookupError,ValueError) as exc:raise TargetUnavailable from exc
        scan_provider=occurrence.for_scan(platform) if occurrence is not None else None
        if scan_provider is not None:scopes.callback(scan_provider.close)
        provider=YieldingProvider(scan_provider or model.create_provider(app.work,cfg,active=lambda:not phone.control.stop.is_set()),phone,foreground,check_policy)
        issued=[]
        def event_provider(key):
            from .assistant.agent_cycle import Event
            scoped=occurrence.for_event(Event(key,platform))
            if scoped is None:return None
            issued.append(scoped)
            return YieldingProvider(scoped,phone,foreground,check_policy)
        def candidate_options():
            if not agent_draft:return {}
            return {"agent_draft":True,**({"agent_provider":event_provider,"agent_occurrence":occurrence} if occurrence is not None else {})}
        from .assistant.screen_recovery import ScreenRecovery
        recover=(ScreenRecovery(phone,app.work,provider=provider,agent=True,private_dialog=occurrence is not None,
                                guard=check_policy) if agent_draft else ScreenRecovery(phone,app.work,foreground=foreground))
        def enter_inbox(items):
            snapshot=media.pending_snapshot(app.work,[item.scope for item in items])
            drafts=owned_drafts(app.work,items,snapshot);receipts=receipt_hints(app.work,items,snapshot,binding=binding)
            names=list(dict.fromkeys(c.name for c in items))
            def open_verified():
                return native.own_inbox(phone,platform,names,**({'owned_drafts':drafts} if drafts else {}),
                                        **({'sent_receipts':receipts} if receipts else {}))
            try:return open_verified()
            except (TargetUnavailable,LayoutUnavailable) as error:
                # Only pre-send navigation is recoverable. Model/known rules
                # may dismiss a proven popup; every account and conversation
                # is re-identified afterward, never a publication replay.
                progress('恢复消息入口')
                if not recover(platform+'.private_inbox',error):raise
                return open_verified()
        if occurrence is not None:check_policy()
        try:account,tree=enter_inbox(allowed)
        except PhoneCallActive:
            wait_call(phone,foreground,progress)
            account,tree=enter_inbox(allowed)
        allowed=[c for c in allowed if c.account==account]
        if not allowed:return {'results':[],'status':'account_changed'}
        # Process visible unread/pending first, avoid starvation from old contacts.
        names=list(dict.fromkeys(c.name for c in allowed))
        scan_budget=cursor_budget(app.work,platform,binding,account)
        progress('接续查看更深的联系人' if scan_budget>MAX_INBOX_SWIPES else '查看已授权联系人')
        scan_meta={}
        try:tree,visible,pages=browse_inbox(phone,platform,names,tree,swipe_budget=scan_budget,scan_meta=scan_meta)
        except PhoneCallActive:
            wait_call(phone,foreground,progress)
            verified,tree=enter_inbox(allowed)
            if verified!=account:raise TargetUnavailable
            tree,visible,pages=browse_inbox(phone,platform,names,tree,swipe_budget=scan_budget,scan_meta=scan_meta)
        unseen_count=len(set(names)-set(visible))
        # Any authorized name outside verified coverage makes the outcome
        # incomplete, even without a recorded pending turn. Do not invent an
        # unread badge or a pending record for an unobserved contact.
        # No cached coordinate, row position or nickname is treated as identity.
        # Re-walk a larger bounded range next round when this one used its limit.
        exhausted=bool(unseen_count and pages>=scan_budget+1)
        next_budget=min(MAX_INBOX_CATCHUP,scan_budget+MAX_INBOX_SWIPES) if exhausted else scan_budget
        save_cursor_budget(app.work,platform,binding,account,next_budget)
        coverage={'scanned_pages':pages,'unseen_contacts':unseen_count,
                  'coverage':'all_registered' if not unseen_count else 'bounded_visible',
                  'continuation':exhausted and next_budget>scan_budget,
                  'scan_limit_reached':bool(unseen_count and (scan_meta.get('time_limited') or exhausted and next_budget==scan_budget))}
        ordered=[];reviews=[];unseen=[]
        snapshot=media.pending_snapshot(app.work,[item.scope for item in allowed])
        from . import social_followup_receipts as child
        child_snapshot=child.active_snapshot(app.work,[item.scope for item in allowed])
        for item in allowed:
            unresolved=child_snapshot.get(item.scope)
            if unresolved is not None:
                note=child.queued_note(app.work,unresolved['request_id']) if unresolved['state'] in child.UNCERTAIN and (FOLLOWUP_DIRECT_DISPATCH or FOLLOWUP_MANAGED_DISPATCH) else None
                if unresolved['state'] in child.UNCERTAIN and item.name in visible and (FOLLOWUP_DIRECT_DISPATCH or FOLLOWUP_MANAGED_DISPATCH) and (visible[item.name].unread or note and note['pending']==1 or review_agent_receipt(app.work,item,binding,occurrence,active=unresolved) is not None or review_direct_receipt(app.work,item,binding,unresolved)):
                    ordered.append(item)
                else:reviews.append({'name':item.name,'status':'needs_review','followup_receipt_state':unresolved['state']})
                continue
            recovered=review_agent_receipt(app.work,item,binding,occurrence)
            if recovered is not None and recovered[0]['state']=='confirmed':promote_review_grant(app.work,recovered[1],recovered[0])
            pending=snapshot.get(item.scope)
            if pending and pending['status']=='media_review':
                if item.name in visible and (visible[item.name].unread or review_followup_waiting(pending)):
                    ordered.append(item)
                else:reviews.append({'name':item.name,'status':'media_review'})
                continue
            waiting=bool(pending and pending['status'] not in {'confirmed','manual_handled','manual_closed','revoked'})
            if item.name in visible and (visible[item.name].unread or waiting):ordered.append(item)
            elif waiting:unseen.append({'name':item.name,'status':'not_visible'})
        goal_park=occurrence is not None and "goal" in occurrence.run["spec"]
        needs_park=occurrence is not None and (len(occurrence.platforms)>1 or goal_park)
        def park_for_other_platform():
            if not needs_park:return True
            check_policy()
            if goal_park:
                from .device.goal_parking import home_target,send_home_once
                home=home_target(phone)
                if home is None:return False
                check_policy()
            def confirm_empty():
                check_policy()
                from .adapters.social_private_native import inbox_parts
                native.require_ready(phone,platform)
                tree=phone.layout()
                try:
                    if inbox_parts(tree,native.SPECS[platform]) is None:return False
                except (TargetUnavailable,LayoutUnavailable):return False
                return phone.keyboard_visible() is False and not any(n.get("class","").endswith("EditText") for n in tree.iter("node"))
            # No generic Back, no editing or blind Home from a private chat.
            if goal_park:return send_home_once(phone,home,native.SPECS[platform].package,confirm_empty=confirm_empty)
            if not confirm_empty():return False
            phone.key("HOME")
            return True
        if not ordered:
            parked=park_for_other_platform()
            return {'results':(reviews+unseen)[:limit],'status':'partial' if reviews or unseen or unseen_count else 'no_unread',
                    'remaining_review':len(reviews),'remaining_unseen':len(unseen),'remaining_count':0,**({'parked':parked} if needs_park else {}),**coverage}
        for item in ordered[:limit]:
            if occurrence is not None:check_policy()
            if not mark_attempt(app.work,item):continue
            try:
                try:
                    tree=phone.layout()
                    result=one(app,phone,binding,foreground,item,tree,provider,profile,send=send,progress=progress,check_policy=check_policy,policy_context=policy_context,swipe_budget=scan_budget,**candidate_options())
                except PhoneCallActive:
                    wait_call(phone,foreground,progress)
                    previous=media.get_pending(app.work,item.scope)
                    if previous and previous['status'] in UNKNOWN|{'confirmed'}:
                        results.append({'name':item.name,'status':'needs_review' if previous['status']!='confirmed' else 'confirmed'})
                        break
                    # Interrupted reads may be restarted once, never a publication.
                    account,tree=enter_inbox([item])
                    if account!=item.account:raise TargetUnavailable
                    result=one(app,phone,binding,foreground,item,tree,provider,profile,send=send,progress=progress,check_policy=check_policy,policy_context=policy_context,swipe_budget=scan_budget,**candidate_options())
                results.append(result)
                if result.get('retained_editor') is True:break
            except (StopRequested,BudgetExpired,DeviceOffline,PhoneCallActive,PhoneCallStateUnknown):raise
            except (TargetUnavailable,LayoutUnavailable,CommandError,model.ModelUnavailable,model.ModelInvalid,model.ModelTimeout,model.ModelCancelled) as exc:
                if occurrence is not None:
                    if isinstance(exc,model.ModelCancelled):
                        from .assistant.scheduler import Cancelled
                        raise Cancelled() from exc
                    occurrence.check();scope_guard()
                pending=media.get_pending(app.work,item.scope)
                terminal={'confirmed','manual_handled','manual_closed','revoked'}
                if pending and pending['status'] not in UNKNOWN|terminal|{'media_review'} and still_allowed(app.work,item):
                    try:media.mark(app.work,item.scope,'needs_review',pending['source'],pending['evidence'])
                    except TargetUnavailable:
                        # The operator/receipt may have changed the pending row
                        # since the read. Preserve the current durable state.
                        pending=media.get_pending(app.work,item.scope)
                outcome=pending['status'] if pending and pending['status'] in {'confirmed','submitted','manual_handled','manual_closed','revoked'} else 'needs_review'
                results.append({'name':item.name,'status':outcome})
                # Recovery only when there is a positively verified empty chat;
                # otherwise stop the batch rather than touching an unknown page.
                try:tree=go_inbox(phone,item)
                except Exception:break
            finally:
                for scoped in issued:scoped.close()
                issued.clear()
        parked=park_for_other_platform()
    remaining=max(0,len(ordered)-len(results))+sum(r['status']=='not_visible' for r in results)
    # A message received during a confirmed send remains pending even if
    # opening the chat cleared the native badge. Reflect that work in status.
    done={r['name'] for r in results if r['status']=='confirmed'}
    for item in ordered:
        if item.name not in done:continue
        current=media.get_pending(app.work,item.scope) or {}
        if current.get('status')=='pending' or current.get('status')=='media_review' and review_followup_waiting(current):remaining+=1
    return {'results':results,'status':'partial' if remaining or reviews or unseen or unseen_count or any(r.get('media_review_pending') is True or r['status'] in {'needs_review','media_review','submitted','not_visible'} for r in results) else 'completed',
            'remaining_count':remaining,'remaining_review':len(reviews)+sum(r.get('media_review_pending') is True or r['status'] in {'needs_review','media_review','submitted'} for r in results),'remaining_unseen':len(unseen),**({'parked':parked} if needs_park else {}),**coverage}


def main():
    import argparse
    from pathlib import Path
    from .console.service import Console
    p=argparse.ArgumentParser(description='Bounded social private-message replies for explicitly bound contacts.')
    p.add_argument('operation',choices=('list','bind','once','revoke','hold','resume','notice','preview'))
    p.add_argument('--platform',choices=tuple(native.SPECS),required=True);p.add_argument('--device',required=True)
    p.add_argument('--work-dir',type=Path,default=Path.cwd());p.add_argument('--config',type=Path,default=Path('config/local.toml'))
    p.add_argument('--name');p.add_argument('--authorize',action='store_true');p.add_argument('--test',action='store_true');p.add_argument('--send',action='store_true')
    p.add_argument('--agent-draft',action='store_true',help='M52 candidate AI-directed read/draft, no sending')
    p.add_argument('--account');p.add_argument('--contact');p.add_argument('--limit',type=int,default=MAX_CONTACTS)
    args=p.parse_args()
    if args.agent_draft and (args.operation!='once' or args.send):p.error('--agent-draft supports once without --send only')
    app=Console(args.work_dir,[args.config]);opts=app.access.binding(args.device);binding=live.binding(opts['config'],args.device)[0]['_binding']
    try:
        if args.operation=='list':out={'contacts':[{'name':c.name,'account':c.account,'contact':c.contact,'enabled':c.enabled,'test':c.test,'held':c.held} for c in contacts(app.work,args.platform,binding)]}
        elif args.operation=='bind':
            if not args.authorize:p.error('bind requires explicit --authorize for the named contact')
            app.access.ready(args.device)
            c=bind(app,args.platform,args.device,args.name,authorized=True,test=args.test,expected_binding=binding);out={'status':'bound','name':c.name,'account':c.account,'contact':c.contact}
        elif args.operation=='revoke':out={'revoked':revoke(app.work,args.platform,binding,args.account,args.contact)}
        elif args.operation in {'hold','resume'}:out={'held':set_hold(app.work,args.platform,binding,args.account,args.contact,args.operation=='hold')}
        elif args.operation in {'notice','preview'}:
            if args.send:p.error('Read-only notification and image preview do not support --send')
            app.access.ready(args.device)
            if args.operation=='notice':
                from . import social_notifications
                out=social_notifications.scan(app,args.platform,args.device,expected_binding=binding)
            else:
                if not args.account or not args.contact:p.error('preview requires exact account and contact')
                from . import social_attachment_review
                out=social_attachment_review.draft_image(app,args.platform,args.device,args.account,args.contact,expected_binding=binding)
        else:
            app.access.ready(args.device)
            out=run(app,args.platform,args.device,send=args.send,limit=args.limit,expected_binding=binding,agent_draft=args.agent_draft)
        print(json.dumps(out,ensure_ascii=False));return 0
    except (TargetUnavailable,LayoutUnavailable,CommandError,model.ModelUnavailable,model.ModelInvalid,model.ModelTimeout,model.ModelCancelled):
        print(json.dumps({'status':'needs_review','reason':'未能核实原账号、联系人、内容或操作结果。未知提交不会自动重发。'},ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())
