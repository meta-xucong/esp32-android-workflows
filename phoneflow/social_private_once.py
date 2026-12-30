"""One supervised batch of independent, explicitly registered social replies.

Uses existing local model, per-device foreground and durable publisher. It is
not a standing scheduler and does not start on boot. Enrollment is the only
operation that grants a target scope; the model cannot grant one.
"""
from contextlib import contextmanager,closing,ExitStack
from dataclasses import asdict,dataclass,replace
from pathlib import Path
import json
import re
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
    if type(item) is not Contact:
        from .assistant.xhs_incoming import Incoming
        if isinstance(item,Incoming):return item.current()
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
        from .device.hid_control import controller
        from .assistant.hid_setup import maintenance_screen
        ctl=controller(phone)
        ready=maintenance_screen(phone,alias,ctl.link,wake=True) if ctl else screen.prepare(phone)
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


def park_idle_inbox(phone,platform):
    """An explicit handoff to another authorized app, never a chat exit."""
    from .adapters.social_private_native import inbox_parts
    from .adapters.hid_navigation import park_inbox
    native.require_ready(phone,platform)
    tree=phone.layout()
    try:
        if inbox_parts(tree,native.SPECS[platform]) is None:return False
    except (TargetUnavailable,LayoutUnavailable):return False
    if (getattr(phone,"_hid_modal_hint",False) or phone.keyboard_visible() is not False
            or any(n.get("class","").endswith("EditText") for n in tree.iter("node"))):
        return False
    if getattr(phone,"cast_only",False) is True:park_inbox(phone,platform,idle_private=True)
    else:park_inbox(phone,platform)
    return True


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
                if package and getattr(app,"share_device",None) and app.share_device():
                    park_idle_inbox(phone,background_platform)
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
            from .adapters.hid_navigation import scroll_list
            scroll_list(phone,(x,lower if direction==1 else upper,x,upper if direction==1 else lower,600),
                        direction,at=(x,(upper+lower)//2))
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


def go_inbox(phone,item,*,confirmed_text=None,confirmed_source=None,confirmed_media=None,followup=None,on_receipt=None):
    spec=native.SPECS[item.platform];native.require_ready(phone,item.platform);tree=native.dismiss_private_notice(phone,item.platform,phone.layout())
    try:
        rows,editor=observed_rows(tree,item.name,spec)
    except TargetUnavailable:
        # Already on verified message page: no redundant launch/Back.
        inbox_rows(tree,[item.name],spec);return tree
    # XHS can keep a focused native placeholder (or a focused empty editor)
    # after verified submission. Never mistake that for a new owned draft.
    def exact_sent(rows):
        if confirmed_media is not None:
            return _reply_index(_visible_start(media.signature(rows)),confirmed_source,confirmed_media) is not None
        if confirmed_source is not None:
            return media.receipt_index(media.signature(rows),confirmed_source,confirmed_text,partial_head=item.platform=="xhs") is not None
        return (bool(confirmed_text) and bool(rows) and rows[-1].get('actor')=='operator'
                and rows[-1].get('kind')=='text' and rows[-1].get('text')==confirmed_text)
    def own_confirmed_hint(rows,editor):
        return exact_sent(rows) and focused_placeholder(editor,spec)
    if (on_receipt is not None and getattr(phone,"cast_only",False) is True
            and editor_busy(editor,spec) and not own_confirmed_hint(rows,editor)
            and (editor.get("text")==confirmed_text or focused_placeholder(editor,spec))):
        # A pending navigation was blocked by a stale copy of the very
        # draft we just submitted. Refresh the window, never the send.
        phone.guard_call(force=True)
        phone.renew_window(spec.package)
        tree=phone.layout()
        rows,editor=observed_rows(tree,item.name,spec)
    if own_confirmed_hint(rows,editor):
        visible=phone.keyboard_visible()
        if visible is None:raise TargetUnavailable
        if visible:
            phone.guard_call(force=True);phone.key('BACK');phone.pause(.65);native.require_ready(phone,item.platform)
            tree=phone.layout()
            rows,editor=observed_rows(tree,item.name,spec)
            if (not exact_sent(rows) or phone.keyboard_visible() is not False or
                editor_busy(editor,spec) and not own_confirmed_hint(rows,editor)):raise TargetUnavailable
    elif editor_busy(editor,spec):raise TargetUnavailable
    # A reply can arrive in the open chat after the submit snapshot and
    # never acquire a list badge. Reuse this read, anchored to our bubble.
    if (followup is not None or on_receipt is not None) and confirmed_source is not None:
        index=media.receipt_index(media.signature(rows),confirmed_source,confirmed_text,partial_head=item.platform=="xhs")
        if index is not None:
            count=len(rows)-index-1
            if on_receipt is not None:on_receipt(tree,count)
            elif count and followup(count):return tree
    native.leave_chat(phone,item.platform,tree);phone.pause(.65);native.require_ready(phone,item.platform);tree=native.dismiss_private_notice(phone,item.platform,phone.layout());inbox_rows(tree,[item.name],spec);return tree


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
        if platform=="douyin":
            try:
                seen,editor=observed_rows(tree,name,native.SPECS[platform])
                if not editor_busy(editor,native.SPECS[platform]):
                    remember_thread(app.work,item,media.signature(seen))
            except (TargetUnavailable,LayoutUnavailable):pass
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


def reconcile(work,item,phone,tree,pending,*,swipe_budget=MAX_INBOX_SWIPES,continuity=False,thread_only=False):
    """Read-only resolution of an interrupted submit. Never sends or clears a draft."""
    evidence=json.loads(pending['evidence'] or '{}')
    reply=evidence.get('outgoing_text')
    if not pending.get('source'):return 'needs_review'
    video=evidence.get('outgoing_kind')=='video_attachment'
    sticker=evidence.get('outgoing_kind')=='sticker'
    if sticker:
        if (item.platform!='douyin' or reply or evidence.get('request_id')!=source_request_id(item.scope,pending['source'])
                or not (evidence.get('media_plan') or {}).get('selected',{}).get('preview')):return 'needs_review'
    elif video:
        if (item.platform!='douyin' or reply or not evidence.get('work_ref') or not evidence.get('title')
                or not evidence.get('author') or evidence.get('request_id')!=source_request_id(item.scope,pending['source'])):
            return 'needs_review'
    elif not isinstance(reply,str) or not reply:return 'needs_review'
    spec=native.SPECS[item.platform];row=open_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    recent=recent_proof(phone,item,pending,phone.layout()) if continuity and pending['status']=='submitted' else None
    if thread_only and not recent:
        go_inbox(phone,item)
        return "needs_review"
    _,chat=recent or native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact)
    rows,ed=observed_rows(chat,item.name,spec);visible=media.signature(rows)
    if recent:visible=_visible_start(visible)
    previous=tuple(tuple(r) for r in json.loads(pending['source']))
    if sticker:
        from .assistant.private_media import sticker_receipt
        index=sticker_receipt(visible,previous)
    elif video:
        index=media.video_reply_index(visible,previous,evidence['author'],evidence['title'])
        # A delayed title may keep a known conversation anchored, but cannot
        # resolve an uncertain submission without positive work identity.
        if index is not None and not visible[index][3]:index=None
    else:
        index=media.receipt_index(visible,previous,reply)
    confirmed=index is not None
    if confirmed:
        followups=max(len(visible)-index-1,row.unread or 1) if index<len(visible)-1 else 0
        media.finish_receipt(work,item.scope,pending['source'],pending['evidence'],followups)
    go_inbox(phone,item,**({'confirmed_text':reply,'confirmed_source':previous} if confirmed and not (video or sticker) else {}))
    return 'confirmed' if confirmed else 'needs_review'


def prepared_reply(pending):
    if not pending or pending['status'] not in {'understood','needs_review'} or not pending.get('source'):return None
    evidence=json.loads(pending.get('evidence') or '{}')
    if evidence.get('outgoing_text') or evidence.get('request_id') or 'media_plan' in evidence:return None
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
    def keep_followup(count):
        media.retain_followups(work,item.scope,src,text,count)
        return False  # Continue the batch and pick this pending turn up on the next pass.
    def late_receipt(tree,count):
        nonlocal outcome
        if identity(tree)!=(item.account,item.contact):raise TargetUnavailable
        current=media.get_pending(work,item.scope) or {}
        saved=json.loads(current.get("evidence") or "{}")
        if (current.get("status")!="submitted" or current.get("source")!=src
                or saved.get("request_id")!=grant.request_id or saved.get("outgoing_text")!=text):
            raise TargetUnavailable
        media.finish_receipt(work,item.scope,src,current["evidence"],count)
        outcome="confirmed"
    if outcome=="submitted" and (item.platform=="xhs" or
            item.platform=="douyin" and getattr(phone,"cast_only",False) is True):
        # Reuse the ordinary return-to-inbox read when the bubble arrived
        # after dispatch. No receipt polling or second send action.
        go_inbox(phone,item,confirmed_text=text,confirmed_source=selected.snapshot,on_receipt=late_receipt)
    else:
        go_inbox(phone,item,**({'confirmed_text':text,'confirmed_source':selected.snapshot,'followup':keep_followup} if outcome=='confirmed' else {}))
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


def resume_written_draft(occurrence,scope,rows,editor,pending,policy_context,*,registered=None):
    """Only continue a locally prepared, provably unsubmitted text in place."""
    from .assistant import mobile_agent
    from .assistant.scheduler import database
    run=occurrence.run
    platform=scope[0]
    if platform=="douyin":
        if (registered is None or registered.scope!=scope or not bound_history(registered,pending)
                or not (mobile_agent.authorization(run,registered) or {}).get("media")
                or editor.get("showing-hint-text")!="false"):return None
        consent=registered.epoch
    elif platform=="xhs" and registered is None:consent=run["plan"]
    else:return None
    draft=prepared_reply(pending)
    if not draft or editor.get("text")!=draft or pending["status"]!="understood":return None
    original=tuple(tuple(r) for r in json.loads(pending["source"]))
    media.snapshot_offset(media.signature(rows),original,own_draft=True,partial_head=platform=="xhs")
    work=occurrence.scheduler.work
    revision=source_request_id(scope,pending["source"])
    target=mobile_agent.target_key(platform,scope[2],scope[3])
    saved=json.loads(pending["evidence"])
    preview=saved.get("agent_preview") or {}
    context=saved.get("prepared_context") or {}
    old=(context.get("auto") or {}).get("epoch")
    current=mobile_agent.authorization_for_target(run,target)
    expected=json.loads(json.dumps(dict(epoch=consent,policy=policy_context,auto=current)))
    if (type(old) is not int or old>run["epoch"] or preview.get("policy")!=context
            or context!={**expected,"auto":{**current,"epoch":old}}
            or preview.get("text")!=draft or preview.get("auto_eligible") is not True
            or not mobile_agent.fence_available(work,run["spec"]["bound"]["binding"],revision)):
        return None
    with database(work) as db:
        grant=db.execute("SELECT status,attempts FROM send_grants WHERE plan=? AND target=? AND context_revision=?",
                         (run["plan"],target,revision)).fetchone()
    if not grant or grant["status"]!="not_submitted" or grant["attempts"]>=3:return None
    if platform=="douyin" and (not still_allowed(work,registered)
            or saved.get("knowledge_refs",[])!=preview.get("refs")
            or not knowledge.references_valid(work,preview["refs"],audience="private",
                scope=(policy_context or {}).get("binding_ai",{}).get("knowledge_scope"))):return None
    if old!=run["epoch"]:
        # A pause changes the lease epoch. The account, plan, target,
        # source, model, persona and approved policy must all be identical.
        occurrence.check()
        saved["prepared_context"]=preview["policy"]=expected
        with media.state(work,True) as db:
            changed=db.execute("""UPDATE pending SET evidence=? WHERE platform=? AND device=? AND account=?
                AND conversation=? AND status='understood' AND source=? AND evidence=?""",
                (json.dumps(saved,ensure_ascii=False),*scope,pending["source"],pending["evidence"]))
            if changed.rowcount!=1:raise TargetUnavailable
    return draft


def recover_empty_editor(work,phone,binding,item,pending,auth,tree,check_policy):
    """Reopen a proven empty chat after an interrupted cast write, never a user draft."""
    from .assistant import mobile_agent, scheduler
    if (item.platform!="douyin" or getattr(phone,"cast_only",False) is not True
            or not bound_history(item,pending) or pending["status"]!="understood"
            or not prepared_reply(pending)):return None
    spec=native.SPECS[item.platform]
    rows,editor=observed_rows(tree,item.name,spec)
    if not media.cast_empty_hint(phone,item.platform,editor):return None
    visible=media.signature(rows)
    if phone.keyboard_visible() is not False:return None
    if visible!=tuple(map(tuple,json.loads(pending["source"]))):
        # A stale editor and a clipped last bubble can coexist. Never
        # reopen or retype on a changed turn. Let the normal proof and
        # exact snapshot checks evaluate a fresh tree in this session.
        check_policy()
        phone.guard_call(force=True)
        phone.renew_window(spec.package)
        return phone.layout()
    if thread_overlap(visible,visible)!=0:return None
    data=json.loads(pending["evidence"])
    preview=data.get("agent_preview") or {}
    context=data.get("prepared_context") or {}
    prior=context.get("auto") or {}
    if (not auth.get("media") or prior.get("plan")!=auth.get("plan") or prior.get("target")!=auth.get("target")
            or auth.get("target")!=mobile_agent.target_key(item.platform,item.account,item.contact)
            or preview.get("policy")!=context or preview.get("auto_eligible") is not True
            or preview.get("text")!=data["prepared_text"]):return None
    revision=source_request_id(item.scope,pending["source"])
    with scheduler.database(work) as db:
        unsent=db.execute("SELECT 1 FROM send_grants WHERE plan=? AND target=? AND context_revision=? "
                          "AND status='not_submitted' AND attempts IN (1,2)",
                          (auth["plan"],auth["target"],revision)).fetchone()
    if not unsent or not mobile_agent.fence_available(work,binding,revision):return None
    check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    native.require_ready(phone,item.platform)
    native.leave_chat(phone,item.platform,tree);phone.pause(.65)
    native.require_ready(phone,item.platform)
    inbox=phone.layout()
    if native.chat_view(inbox,item.name,spec) is not None:raise TargetUnavailable
    check_policy()
    open_contact(phone,item.platform,item.name,inbox,swipe_budget=0)
    return phone.layout()


def dispatch_agent_preview(work,item,phone,binding,proof,selected,source,preview,context,occurrence,progress,check_policy,*,resume_draft=False,written_revision=None):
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
    if written_revision==rev and resume_draft and item.platform=="douyin":
        run=dict(run,_written_cast_editor=(auth["target"],rev))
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


def _review_suffix(previous,visible):
    try:prior=tuple(tuple(r) for r in json.loads(previous))
    except (ValueError,TypeError):return ()
    if not prior or any(len(r)!=6 for r in prior) or not visible:return ()
    # A clipped prefix is fine only if the overlap has one possible length.
    matches=[n for n in range(1,min(len(prior),len(visible))+1) if prior[-n:]==visible[:n]]
    if len(matches)!=1:return ()
    return visible[matches[0]:]


def appended_review_files(previous,visible):
    """A separate observation of new customer files only, never a text grant."""
    fresh=_review_suffix(previous,visible)
    if not fresh or len(fresh)>20:return ()
    anchor=visible[-len(fresh)-1]
    if (anchor[0] not in ('operator','customer') or anchor[1]=='unreadable' or anchor[5]
            or any(r[:2]!=('customer','file') or not isinstance(r[2],str) or not r[2].strip()
                   or r[5] is not False for r in fresh)):return ()
    return fresh


def appended_review_text(previous,visible):
    """A uniquely anchored appended suffix of complete customer text only."""
    fresh=_review_suffix(previous,visible)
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
        text_only=True,context=[{'actor':'customer','kind':'unreadable','text':'Prior attachment and prior send outcome are unverified; do not make claims about them.'},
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


def reconcile_review_agent(work,item,phone,binding,tree,record,occurrence,check_policy,progress,swipe_budget,provider,profile,policy_context,agent_provider,*,opened=False):
    """Actual readback of a spent previous grant; no new render/type/click."""
    from . import social_followup_dispatch as publisher
    from . import social_followup_receipts as child
    matched=review_agent_receipt(work,item,binding,occurrence,active=record)
    direct=review_direct_receipt(work,item,binding,record)
    note=child.queued_note(work,record['request_id'])
    if opened:
        if (occurrence is None or item.platform!="xhs" or occurrence.run.get("_arrival") is not item
                or not item.current() or not matched):raise TargetUnavailable
        note=child.open_note(work,record)
    else:
        tree,row=locate_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
        if row is None:return {'name':item.name,'status':'needs_review','followup_receipt_state':record['state']}
        if row.unread or note and note['pending']==1:note=child.open_note(work,record)
        elif matched is None and not direct:return {'name':item.name,'status':'needs_review','followup_receipt_state':record['state']}
    if occurrence is not None:occurrence.check()
    check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    progress('只读核对上次独立文字的出站结果')
    if opened:
        proof=native.ContactProof(item.platform,item.account,item.contact,item.name,phone.focused_component(native.SPECS[item.platform].package))
        chat=tree
        if proof.resolver(phone,chat)!=(item.account,item.contact):raise TargetUnavailable
    else:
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
    _leave_child(work,phone,item,receipt)
    return {'name':item.name,'status':'confirmed','media_review_pending':True}


def _leave_child(work,phone,item,record):
    """Keep follow-ups visible at exit even after an earlier positive receipt."""
    def keep(count):
        if item.platform=="xhs" and record["state"]=="confirmed":
            pending=media.get_pending(work,item.scope)
            details=review_metadata(pending)
            if (pending["status"]=="media_review" and not details.get("followup_pending")
                    and (details.get("followup_agent_preview") or {}).get("request_id")==record["request_id"]):
                details["followup_pending"]=True
                media.review_followup(work,item.scope,pending,details)
        return False
    go_inbox(phone,item,confirmed_text=record["reply_text"],confirmed_source=child_source(record),
             **({"followup":keep} if item.platform=="xhs" else {}))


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
        # A focused but empty hint may only be dismissed if the exact
        # outgoing child has now appeared. Reconcile the durable child later.
        if result['state']=='confirmed' or (item.platform=="xhs" and result['state']=='submitted'):
            _leave_child(work,phone,item,result)
        else:go_inbox(phone,item)
        return {'name':item.name,'status':result['state'],'media_review_pending':True}
    except BaseException:
        # No retry on any prepared/unknown child or unverified native editor.
        # Even an unspent native fence alone does not prove its editor state.
        sch.record_send(grant_id,'unknown');raise


def draft_review_followup(work,item,phone,binding,tree,row,pending,provider,profile,progress,check_policy,policy_context,swipe_budget,
                          *,agent_draft=False,agent_provider=None,agent_occurrence=None,send=False,open_view=None):
    """Read a fresh authorized text after a held attachment; draft by default.

    The original media review and dispatch state never change. A durable
    read marker precedes opening the native row, whose badge can disappear.
    Only the exact fresh appended text (not the unread attachment filename,
    thumbnail or asserted audio) is passed to the configured reply engine.
    """
    result={'name':item.name,'status':'media_review'}
    details=review_metadata(pending)
    if open_view is not None:
        if (item.platform!="xhs" or not agent_occurrence or agent_occurrence.run.get("_arrival") is not item
                or not item.current()):raise TargetUnavailable
    if not details or not (open_view is not None or row.unread or details.get('followup_pending') is True):return result
    check_policy()
    if not still_allowed(work,item):raise TargetUnavailable
    if details.get('followup_pending') is not True:
        details['followup_pending']=True
        pending=media.review_followup(work,item.scope,pending,details)
    progress('核对附件后的新文字')
    spec=native.SPECS[item.platform]
    if open_view is not None:
        chat=open_view
        proof=native.ContactProof(item.platform,item.account,item.contact,item.name,phone.focused_component(spec.package))
        if proof.resolver(phone,chat)!=(item.account,item.contact):raise TargetUnavailable
    else:
        open_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
        proof,chat=native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact)
    rows,editor=observed_rows(chat,item.name,spec)
    if editor_busy(editor,spec):return {**result,'retained_editor':True}
    visible=media.signature(rows)
    prior=details.get('file_checkpoint') or details.get('followup_source') or pending['source']
    fresh=appended_review_text(prior,visible)
    if not fresh:
        # Only advance the independent read boundary when this observation
        # contains files alone. Do not split a mixed arrival or a lost anchor.
        if appended_review_files(prior,visible):
            check_policy()
            if not still_allowed(work,item):raise TargetUnavailable
            details['file_checkpoint']=json.dumps(visible,ensure_ascii=False,separators=(',',':'))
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
            platform=item.platform,text_only=True,context=[{'actor':'customer','kind':'unreadable','text':'Earlier attachment remains unverified; do not infer its content.'},*context],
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
    if open_view is not None:
        chat=phone.layout()
        if proof.resolver(phone,chat)!=(item.account,item.contact):raise TargetUnavailable
    else:
        _,chat=native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact)
    latest,editor=observed_rows(chat,item.name,spec)
    if editor_busy(editor,spec) or media.signature(latest)!=visible:raise TargetUnavailable
    details['followup_pending']=False
    details.pop('file_checkpoint',None)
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


def _visible_start(rows):
    # Douyin leaves one partial row above the first fully visible bubble.
    return rows[1:] if rows and (rows[0][:2]==("unknown","unreadable") or rows[0][-1]) else rows


def remember_thread(work,item,rows):
    """At explicit enrollment retain a distinctive two-way anchor, never raw chat."""
    from .device.hid_progress import digest
    rows=tuple(rows)
    if item.platform!="douyin" or not item.epoch:return
    for size in range(min(len(rows),6),1,-1):
        tail=rows[-size:]
        if (any(r[0] not in ("operator","customer") or r[-1] for r in tail)
            or not all(any(r[0]==actor and r[1]=="text" and len(r[2].strip())>=4 for r in tail)
                       for actor in ("customer","operator"))
            or any(rows[i:i+size]==tail for i in range(len(rows)-size))):continue
        with db(work,True) as c:
            c.execute("CREATE TABLE IF NOT EXISTS enrolled_threads(epoch TEXT PRIMARY KEY, size INTEGER, marker TEXT)")
            c.execute("DELETE FROM enrolled_threads WHERE epoch NOT IN (SELECT epoch FROM consent WHERE enabled=1)")
            c.execute("INSERT OR REPLACE INTO enrolled_threads VALUES(?,?,?)",
                      (item.epoch,size,digest([item.scope,item.epoch,item.revision,tail])))
        break


def enrolled_thread(work,item,rows):
    """The original chat must still be visible and followed only by incoming messages."""
    from .device.hid_progress import digest
    if item.platform!="douyin" or not item.epoch:return False
    with db(Path(work)) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='enrolled_threads'").fetchone():return False
        saved=c.execute("SELECT size,marker FROM enrolled_threads WHERE epoch=?",(item.epoch,)).fetchone()
    if not saved:return False
    size,marker=saved
    indices=[i for i in range(size,len(rows)+1)
             if digest([item.scope,item.epoch,item.revision,rows[i-size:i]])==marker]
    return (len(indices)==1 and all(r[0]=="customer" for r in rows[indices[0]:])
            and rows[-1][0]=="customer")


def bound_history(item,pending):
    """Only evidence created under this specific contact's consent can identify a thread."""
    from .assistant.mobile_agent import target_key
    if item.platform!="douyin" or not pending or not pending.get("source"):return False
    try:
        ev=json.loads(pending.get("evidence") or "{}")
        preview=ev.get("media_plan") or ev.get("agent_preview") or {}
        policy=preview.get("policy") or ev.get("prepared_context") or {}
        auth=policy.get("auto") or {}
        return bool(item.epoch and policy.get("epoch")==item.epoch and auth.get("media") is True
                    and auth.get("target")==target_key(item.platform,item.account,item.contact)
                    and (not ev.get("request_id") or ev["request_id"]==source_request_id(item.scope,pending["source"])))
    except (AttributeError,TypeError,ValueError):return False


def thread_overlap(visible,previous):
    """Locate one surviving two-sided suffix. This never establishes a send receipt."""
    if not previous or previous[-1][0]!="customer":return None
    visible=_visible_start(visible)
    previous=_visible_start(previous)
    candidates=[]
    for end in range(2,len(visible)+1):
        overlap=previous[-end:]
        if (visible[end-len(overlap):end]!=overlap or len(overlap)<2
                or any(row[0]!="customer" for row in visible[end:])
                or any(row[0] not in ("customer","operator") or row[-1] for row in overlap)):
            continue
        distinctive=any(r[0]=="operator" and
            ((r[1]=="video_attachment" and r[3] and r[4]) or
             (r[1]=="text" and r[2].strip() and (len(overlap)>=3 or len(r[2].strip())>=8)))
            for r in overlap)
        if distinctive:candidates.append(len(visible)-end)
    return candidates[0] if len(candidates)==1 else None


def renewed_receipt(work,item,pending,auth,tree):
    """After re-enrollment, use a confirmed reply only to identify the chat.

    The caller already verified the login, current consent, the exact native
    chat and recent_proof. No draft, decision or grant crosses revisions.
    """
    from .assistant import mobile_agent,scheduler
    if (item.platform!="douyin" or not pending or pending.get("status") not in ("pending","confirmed")
            or not item.epoch or not item.revision or not auth or not auth.get("media")
            or auth.get("decider")!="codex_session"):
        return False
    try:
        target=mobile_agent.target_key(item.platform,item.account,item.contact)
        ev=json.loads(pending["evidence"])
        previous=ev["prepared_context"]
        prior=previous["auto"]
        key=ev["request_id"]
        if (ev.get("resolution") or ev.get("outgoing_kind") not in (None,"text")
                or not previous["epoch"] or previous["epoch"]==item.epoch
                or auth["target"]!=target or prior["target"]!=target or prior["plan"]==auth["plan"]
                or not prior.get("media") or prior.get("decider")!="codex_session"
                or key!=source_request_id(item.scope,pending["source"])
                or ev["agent_preview"]["policy"]!=previous or ev["agent_preview"]["text"]!=ev["outgoing_text"]):
            return False
        rows,editor=observed_rows(tree,item.name,native.SPECS[item.platform])
        if editor_busy(editor,native.SPECS[item.platform]):return False
        current=_visible_start(media.signature(rows))
        anchor=tuple(tuple(x) for x in json.loads(pending["source"]))
        index=media.receipt_index(current,anchor,ev["outgoing_text"])
        if index is None or index<2 or index+1>=len(current):return False
        with scheduler.database(Path(work)) as c:
            grant=c.execute("""SELECT p.spec FROM send_grants g JOIN plans p ON p.id=g.plan
                     JOIN occurrences o ON o.id=g.occurrence AND o.plan=g.plan
                     WHERE g.plan=? AND o.epoch=? AND g.target=? AND g.context_revision=?
                       AND g.status='submitted' AND g.attempts=1""",
                     (prior["plan"],prior["epoch"],target,key)).fetchall()
        if len(grant)!=1:return False
        old=json.loads(grant[0]["spec"])
        device=old["bound"]["binding"]
        return (old["kind"]=="mobile_agent" and old["platforms"]==["douyin"]
                and old["device"]==item.alias and old["identity"]==device["device_id"]==item.device
                and device.get("stable") is True and bool(device.get("revision"))
                and device["revision"]!=item.revision and target in old["auto"]["media_targets"]
                and [item.account,item.contact,item.name,previous["epoch"],item.test]
                in old["bound"]["contacts"]["douyin"])
    except (TypeError,ValueError,KeyError,IndexError,AttributeError,TargetUnavailable,sqlite3.Error):
        return False


def _reply_index(snapshot,previous,evidence):
    if evidence.get("outgoing_kind")=="sticker":
        from .assistant.private_media import sticker_receipt
        return sticker_receipt(snapshot,previous)
    if evidence.get("outgoing_kind")=="video_attachment" and evidence.get("work_ref"):
        i=media.video_reply_index(snapshot,previous,evidence.get("author"),evidence.get("title"))
        return i if i is not None and snapshot[i][3] else None
    return media.receipt_index(snapshot,previous,evidence.get("outgoing_text"))


def recent_proof(phone,item,pending,tree,*,returning=False):
    """Reuse a verified thread only with previous inbound and outbound evidence."""
    if (not pending or pending['status'] not in {'pending','needs_review','confirmed','submitted','manual_closed','understood'}
            or not pending.get("source") or not pending.get("evidence")):return None
    try:
        ev=json.loads(pending["evidence"])
        anchor=tuple(tuple(row) for row in json.loads(pending["source"]))
        if not anchor or any(len(row)!=6 for row in anchor):return None
        rows,ed=observed_rows(tree,item.name,native.SPECS[item.platform])
        owned=prepared_reply(pending)
        empty_return=(returning and pending["status"] in ("submitted","confirmed")
                      and ev.get("request_id") and (ev.get("outgoing_text") or
                          ev.get("outgoing_kind") in ("sticker","video_attachment"))
                      and focused_placeholder(ed,native.SPECS[item.platform]))
        if not empty_return and editor_busy(ed,native.SPECS[item.platform]) and (not owned or ed.get("text")!=owned):return None
        snap=media.signature(rows)
        if (pending['status'] not in UNKNOWN and bound_history(item,pending)
                and (ev.get("resolution")=="operator_closed_unknown" or not ev.get("request_id"))):
            if thread_overlap(snap,anchor) is None:return None
            proof=native.ContactProof(item.platform,item.account,item.contact,item.name,
                                      phone.focused_component(native.SPECS[item.platform].package))
            if proof.resolver(phone,tree)==(item.account,item.contact):return proof,tree
            return None
        if not ev.get("request_id") or ev.get("resolution")=="operator_closed_unknown":return None
        snap=_visible_start(snap)
        if ev.get("outgoing_kind")!="video_attachment" and ev["request_id"]!=source_request_id(item.scope,pending["source"]):return None
        i=_reply_index(snap,anchor,ev)
        if i is None or i<1 or (i==1 and ev.get("outgoing_kind")!="video_attachment"):return None
        proof=native.ContactProof(item.platform,item.account,item.contact,item.name,
                                  phone.focused_component(native.SPECS[item.platform].package))
        if proof.resolver(phone,tree)==(item.account,item.contact):return proof,tree
    except (ValueError,TypeError,AttributeError,KeyError,IndexError,TargetUnavailable):pass
    return None


def one(app,phone,binding,foreground,item,tree,provider,profile,*,send,progress,check_policy=lambda:None,policy_context=None,swipe_budget=MAX_INBOX_SWIPES,agent_draft=False,agent_provider=None,agent_occurrence=None,open_view=None):
    if agent_draft and send:raise TargetUnavailable
    work=app.work;spec=native.SPECS[item.platform];pending=media.get_pending(work,item.scope)
    check_policy()
    if not still_allowed(work,item):return {'name':item.name,'status':'revoked'}
    from . import social_followup_receipts as child
    unresolved=child.active(work,item.scope)
    if unresolved is not None:
        if unresolved['state'] in child.UNCERTAIN and (FOLLOWUP_DIRECT_DISPATCH or FOLLOWUP_MANAGED_DISPATCH):
            return reconcile_review_agent(work,item,phone,binding,tree,unresolved,agent_occurrence,check_policy,progress,swipe_budget,provider,profile,policy_context,agent_provider,opened=open_view is not None)
        return {'name':item.name,'status':'needs_review','followup_receipt_state':unresolved['state']}
    incoming=(item.platform=="xhs" and agent_occurrence is not None
              and agent_occurrence.run.get("_arrival") is item)
    if incoming and open_view is None:raise TargetUnavailable
    if incoming and pending and pending["status"]=="media_review":
        if not agent_draft:raise TargetUnavailable
        return draft_review_followup(work,item,phone,binding,tree,None,pending,provider,profile,progress,
            check_policy,policy_context,swipe_budget,agent_draft=True,agent_provider=agent_provider,
            agent_occurrence=agent_occurrence,open_view=open_view)
    if open_view is not None:
        if (not agent_draft or not agent_occurrence or not pending or not (incoming or bound_history(item,pending))
                or pending["status"] not in {"pending","needs_review","understood"}):raise TargetUnavailable
        row=None
    else:
        tree,row=locate_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
        if row is None:return {'name':item.name,'status':'not_visible'}
    if pending and pending['status'] in UNKNOWN:
        continuity=False
        if agent_draft and agent_occurrence is not None and item.platform=='douyin':
            from .assistant import mobile_agent
            continuity=bool((mobile_agent.authorization(agent_occurrence.run,item) or {}).get("media"))
        if continuity and pending["status"]=="submitted" and not row.unread:
            return {'name':item.name,'status':'no_unread'}
        progress('核对上次提交')
        thread_only=continuity and (bound_history(item,pending) or
                    (agent_occurrence.run["spec"].get("auto") or {}).get("decider")=="codex_session")
        status=reconcile(work,item,phone,tree,pending,swipe_budget=swipe_budget,continuity=continuity,thread_only=thread_only)
        if status=="confirmed" and agent_occurrence is not None:
            from .assistant import mobile_agent
            mobile_agent.reconcile_grant(agent_occurrence.scheduler,item)
        return {'name':item.name,'status':status}
    if pending and pending['status']=='media_review':
        return draft_review_followup(work,item,phone,binding,tree,row,pending,provider,profile,progress,check_policy,policy_context,swipe_budget,
            agent_draft=agent_draft,agent_provider=agent_provider,agent_occurrence=agent_occurrence,send=send)
    if row is not None and not row.unread and not (pending and pending['status'] in {'pending','reading','needs_review','understood'}):
        return {'name':item.name,'status':'no_unread'}
    # Persist unread before opening the native row; badge disappearance is not completion.
    if row is not None and row.unread and (not pending or pending['status'] in {'confirmed','manual_handled','manual_closed','revoked'}):
        media.remember_unread(work,item.scope,row.unread,identity_verified=True)
    progress('读取私信')
    if open_view is None:open_contact(phone,item.platform,item.name,tree,swipe_budget=swipe_budget)
    prepared=prepared_reply(pending)
    prepared_context={'epoch':item.epoch,'policy':policy_context} if policy_context is not None else None
    auto_auth=None
    if agent_draft and agent_occurrence is not None:
        from .assistant import mobile_agent
        auto_auth=mobile_agent.authorization(agent_occurrence.run,item)
        if auto_auth is not None:prepared_context={**prepared_context,"auto":auto_auth}
    automatic_media=bool(auto_auth and auto_auth.get('media') and item.platform=='douyin')
    can_search=automatic_media or bool(incoming and auto_auth and auto_auth.get("media"))
    if prepared_context is not None:prepared_context=json.loads(json.dumps(prepared_context,ensure_ascii=False))
    stored_refs=json.loads(pending.get('evidence') or '{}').get('knowledge_refs',[]) if prepared else []
    stale_policy=bool(prepared and ((prepared_context is not None and
                      json.loads(pending.get('evidence') or '{}').get('prepared_context')!=prepared_context)
                      or (stored_refs and not knowledge.references_valid(work,stored_refs,audience='private',
                              scope=(policy_context or {}).get('binding_ai',{}).get('knowledge_scope')))))
    thread_only=automatic_media and (auto_auth.get("decider")=="codex_session" or bound_history(item,pending))
    if open_view is not None and not (incoming or thread_only):raise TargetUnavailable
    current_view=(open_view if open_view is not None else phone.layout()) if automatic_media else None
    if automatic_media and prepared and open_view is not None:
        recovered=recover_empty_editor(work,phone,binding,item,pending,auto_auth,current_view,check_policy)
        if recovered is not None:
            current_view=recovered
            progress("输入框信息异常，已重新读取原会话")
    continuity=recent_proof(phone,item,pending,current_view) if automatic_media else None
    if incoming:
        if not auto_auth:raise TargetUnavailable
        proof=native.ContactProof(item.platform,item.account,item.contact,item.name,phone.focused_component(spec.package))
        if proof.resolver(phone,open_view)!=(item.account,item.contact):raise TargetUnavailable
        continuity=(proof,open_view)
    if (thread_only and continuity and open_view is None and not bound_history(item,pending)
            and renewed_receipt(work,item,pending,auto_auth,current_view)):
        progress("新登记与原会话回执一致，仅处理后续新来信")
    elif thread_only and (not continuity or not bound_history(item,pending)):
        continuity=None
        if (not pending or not pending.get("source")) and (Path(work)/".local"/"social-private-consent.sqlite3").exists():
            messages,field=observed_rows(current_view,item.name,spec)
            if not editor_busy(field,spec) and enrolled_thread(work,item,media.signature(messages)):
                verified=native.ContactProof(item.platform,item.account,item.contact,item.name,phone.focused_component(spec.package))
                if verified.resolver(phone,current_view)==(item.account,item.contact):continuity=verified,current_view
        if not continuity:
            progress("当前会话证据不足，保留待办，不打开个人资料")
            return {"name":item.name,"status":"needs_review"}
    proof,chat=continuity or native.contact_from_chat(phone,item.platform,item.name,item.account,expected=item.contact,**({'own_draft':prepared} if prepared else {}))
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
            if (receipt.get('outgoing_kind')=='video_attachment' and receipt.get('request_id')
                    and receipt.get('work_ref') and anchor and item.platform=='douyin'):
                rows,editor=observed_rows(chat,item.name,spec)
                visible=media.signature(rows)
                index=media.video_reply_index(visible,tuple(tuple(r) for r in anchor),
                                              receipt.get('author'),receipt.get('title'))
                if index is not None and index==len(visible)-1 and not editor_busy(editor,spec):
                    media.mark(work,item.scope,'confirmed',previous['source'],previous['evidence'])
                    go_inbox(phone,item)
                    return {'name':item.name,'status':'already_replied'}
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
    image_turn=None
    if not editor_busy(editor,spec) and visible:
        # No physical draft exists. Discard an obsolete local preview before
        # choosing media, so a refreshed turn still supplies its actual image.
        if prepared and (stale_policy or visible!=tuple(map(tuple,json.loads(pending["source"])))):
            check_policy()
            if not still_allowed(work,item):raise TargetUnavailable
            media.mark(work,item.scope,"pending",json.dumps(visible,ensure_ascii=False,separators=(",",":")))
            prepared=None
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
        if incoming:start=max(start,len(rows)-item.count)
        if automatic_media and bound_history(item,pending):
            saved=json.loads(pending["evidence"])
            if saved.get("resolution")=="operator_closed_unknown":
                newer=thread_overlap(visible,tuple(tuple(r) for r in json.loads(pending["source"])))
                if newer is not None:
                    if not newer:
                        media.mark(work,item.scope,"manual_closed",pending["source"],pending["evidence"])
                        go_inbox(phone,item)
                        return {"name":item.name,"status":"manual_closed"}
                    start=max(start,len(rows)-newer)
        turn=rows[start:]
        unsupported=sorted({r.get('kind','unreadable') for r in turn if r.get('actor')!='operator'
                            and (r.get('kind') not in media.MEDIA|{'text'} or r.get('truncated'))})
        if ((automatic_media or incoming) and unsupported and set(unsupported)=={'image'} and not prepared
                and all(r.get('actor')=='customer' and not r.get('truncated') and
                        (r.get('kind')=='text' or r.get('kind')=='image' and r.get('preview_rect')) for r in turn)
                and sum(r['kind']=='image' for r in turn)<=3):
            image_turn=turn
        elif unsupported and not prepared:
            media.mark(work,item.scope,'media_review',json.dumps(visible,ensure_ascii=False,separators=(',',':')),
                       json.dumps({'reason':'unverified_content','types':unsupported,'reader':2},ensure_ascii=False))
            go_inbox(phone,item)
            return {'name':item.name,'status':'media_review','types':unsupported}
    resume_draft=False
    if prepared:
        rows,editor=observed_rows(chat,item.name,spec)
        resume_draft=editor_busy(editor,spec)
        if resume_draft and editor.get('text')!=prepared:raise TargetUnavailable
    # A verified draft can be the answer to a direct photo or sticker.
    # select_turn only accepts posts and text. Reuse the original selection
    # for this exact stored turn, never for a replacement image or new input.
    prepared_image=False
    if prepared and (incoming or automatic_media) and rows and rows[-1].get("actor")=="customer":
        original=tuple(map(tuple,json.loads(pending["source"])))
        start=next((i+1 for i in range(len(original)-1,-1,-1) if original[i][0]=="operator"),0)
        if incoming:start=max(start,len(original)-item.count)
        if any(row[:2]==("customer","image") for row in original[start:]):
            media.snapshot_offset(visible,original,own_draft=resume_draft,partial_head=incoming)
            prepared_image=True
    if image_turn or prepared_image or (incoming and rows[-1].get("kind")=="text" and (resume_draft or all(r.get("kind")=="text" for r in turn))):
        selected=[media.Selected(item.name,visible,len(rows)-1,rows[-1]['kind'],rows[-1]['text'])]
    else:
        selected=media.select_turn(chat,item.platform,item.name,**({'own_draft':prepared} if resume_draft else {}))
    if prepared and resume_draft:
        # Restore the immutable original snapshot when only earlier rows
        # were clipped by our own expanded multiline draft.
        try:original=tuple(tuple(row) for row in json.loads(pending['source']))
        except (ValueError,TypeError) as exc:raise TargetUnavailable from exc
        if not original or any(len(row)!=6 for row in original):raise TargetUnavailable
        offset=media.snapshot_offset(selected[0].snapshot,original,own_draft=True,partial_head=incoming)
        selected=[replace(x,snapshot=original,index=x.index+offset) for x in selected]
    src=pending_source(selected[0])
    if incoming and source_request_id(item.scope,src)!=item.revision_key:raise TargetUnavailable
    written_revision=None
    if (automatic_media and resume_draft and pending["source"]==src and open_view is not None
            and getattr(phone,"cast_only",False) is True):
        check_policy()
        if resume_written_draft(agent_occurrence,item.scope,rows,editor,pending,policy_context,registered=item)!=prepared:
            raise TargetUnavailable
        pending=media.get_pending(work,item.scope)
        if (prepared_reply(pending)!=prepared or pending["source"]!=src or
                json.loads(pending["evidence"]).get("prepared_context")!=prepared_context):raise TargetUnavailable
        written_revision=source_request_id(item.scope,src)
        stale_policy=False
        progress("已找到原会话中未提交的相同草稿，不重复输入")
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
                progress,check_policy,resume_draft=resume_draft,written_revision=written_revision)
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
        held=content.get('media_plan') if isinstance(content,dict) else None
        reuse_media=(isinstance(held,dict) and prepared_context is not None and held.get('policy')==prepared_context
                and isinstance(held.get('proposal'),dict))
        if not can_search and reuse_media:
            # A rescan of this unchanged source cannot turn a queued media
            # choice into an unrelated, automatically sent text response.
            go_inbox(phone,item)
            return {'name':item.name,'status':'needs_review','media_plan':held['proposal'],
                    'model_calls':0,'total_model_calls':0,'agent':True,'reused':True,
                    'reason':'已选择回复形式，待按原会话授权挑选具体内容。'}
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
        visible=selected[0].snapshot
        memory=getattr(getattr(agent_occurrence,"scheduler",None),"thread_context",None)
        if memory and auto_auth and auto_auth.get("decider")=="codex_session":
            visible=memory.observe(agent_occurrence.run,item,visible)
        context=[{'actor':r[0],'kind':r[1],'text':r[2],'title':r[3],'author':r[4],'truncated':r[5]} for r in visible if r[0]!='unknown']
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
        if image_turn:
            from .assistant.private_media import Preview
            provider=Preview(provider,phone,chat,image_turn,platform=item.platform)
        def decide_text_or_media(unavailable=False):
            return agent_reply.draft(work,task_id=request_id(item,selected[0]),epoch=epoch,platform=item.platform,
                context=context,profile=profile,inspect=inspect if any(x.kind in media.MEDIA for x in selected) else None,
                provider=provider,active=active,deadline=time.monotonic()+min(230,phone.control.remaining()-5),
                scope=(policy_context or {}).get('binding_ai',{}).get('knowledge_scope'),
                automatic_policy=auto_auth['policy'] if auto_auth is not None else None,media_unavailable=unavailable,
                **({"owner_goal":agent_occurrence.run["spec"]["goal"]} if agent_occurrence is not None and agent_occurrence.run["spec"].get("goal") else {}),
                **({"text_only":True} if incoming and not can_search else {}))
        if reuse_media:answer,refs,calls={'media_plan':held['proposal']},[],0
        else:
            progress('AI 判断回复形式')
            answer,refs,calls=decide_text_or_media()
        check_policy()
        if not still_allowed(work,item):raise TargetUnavailable
        native.require_ready(phone,item.platform);latest=phone.layout()
        try:media.recheck(latest,item.platform,selected[0])
        except TargetUnavailable:
            if incoming and proof.resolver(phone,latest)==(item.account,item.contact):
                from .assistant.xhs_incoming import retain_changed_turn
                retain_changed_turn(work,phone,item,selected[0].snapshot,latest)
            raise
        if 'media_plan' in answer:
            # A proposal is never a text draft, a recipient or an auto-send grant.
            current=media.get_pending(work,item.scope)
            if not current or current['status'] not in {'pending','reading','understood','needs_review'}:raise TargetUnavailable
            evidence=json.loads(current['evidence'] or '{}') if current['source']==src else {}
            evidence.pop('agent_preview',None)
            evidence.pop('prepared_text',None)
            plan={'proposal':answer['media_plan'],'policy':context_key}
            evidence['media_plan']=plan
            media.save_agent_preview(work,item.scope,current,src,evidence)
            if not can_search:
                go_inbox(phone,item)
                return {'name':item.name,'status':'needs_review','media_plan':answer['media_plan'],
                        'reason':'已选择回复形式，待按原会话授权挑选具体内容。','model_calls':calls,
                        'vision_calls':vision_calls,'recovery_calls':recovery_calls,
                        'total_model_calls':calls+vision_calls+recovery_calls,'agent':True}
            from .assistant.private_media import execute
            status,restored=execute(work,item,phone,binding,proof,selected[0],provider,agent_occurrence,
                                    plan,check_policy,progress,latest,context)
            if status:
                return {'name':item.name,'status':status,'form':plan['proposal']['kind'],'agent':True}
            # Only an exhausted candidate search can fall back to text. A tap
            # exception or uncertain result cannot reach this branch.
            media.recheck(restored,item.platform,selected[0])
            answer,refs,more=decide_text_or_media(True)
            calls+=more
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
        current_evidence.pop('media_plan',None)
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


def _same_plan_reply(work,item,pending,auth):
    """Admit only a receipt from this plan and this registered conversation."""
    from .assistant import scheduler
    if (not auth or not auth.get("media") or not bound_history(item,pending)
            or pending["status"] not in ("submitted","confirmed")):return False
    try:
        ev=json.loads(pending["evidence"])
        kind=ev.get("outgoing_kind")
        if kind in ("sticker","video_attachment"):
            prior=ev["media_plan"]
            selected=prior["selected"]
            if (ev.get("agent_preview") or ev.get("outgoing_text")
                    or selected["kind"]!=prior["proposal"]["kind"]
                    or selected["kind"]!=("sticker" if kind=="sticker" else "video")):return False
            if kind=="sticker" and not re.fullmatch("[0-9a-f]{64}",selected.get("preview","")):return False
            if kind=="video_attachment" and not all(ev.get(k) and ev[k]==selected[k] for k in ("title","author","work_ref")):return False
        else:
            prior=ev["agent_preview"]
            if (kind not in (None,"text") or not ev.get("outgoing_text") or prior["text"]!=ev["outgoing_text"]
                    or prior["policy"]!=ev["prepared_context"]):return False
        saved=prior["policy"]["auto"]
        if (ev.get("resolution") or saved["plan"]!=auth["plan"] or saved["target"]!=auth["target"]
                or ev["request_id"]!=source_request_id(item.scope,pending["source"])):return False
    except (AttributeError,KeyError,ValueError,TypeError):return False
    with scheduler.database(work) as db:
        return db.execute("SELECT 1 FROM send_grants WHERE plan=? AND target=? AND context_revision=? "
                          "AND status='submitted'",(auth["plan"],auth["target"],ev["request_id"])).fetchone() is not None


def _cast_followup(work,phone,item,pending,auth,tree,guard,progress,*,already_open):
    """Resolve a list conflict in the original chat. No image is a message or a receipt."""
    from . import social_followup_receipts as child
    spec=native.SPECS[item.platform]
    def active():
        guard()
        if (not still_allowed(work,item) or child.active(work,item.scope) is not None
                or media.get_pending(work,item.scope)!=pending):raise TargetUnavailable
    active()
    if getattr(phone,"cast_only",False) is not True or not _same_plan_reply(work,item,pending,auth):
        raise TargetUnavailable
    if not already_open:
        # Reuse only the unique native row. No coordinates or count from OCR.
        if len(inbox_rows(tree,[item.name],spec))!=1:raise TargetUnavailable
        progress("核对原会话中的后续来信")
        open_contact(phone,item.platform,item.name,tree,swipe_budget=0)
        tree=phone.layout()
    prior=tuple(tuple(r) for r in json.loads(pending["source"]))
    evidence=json.loads(pending["evidence"])
    text=evidence.get("outgoing_text")
    for attempt in range(2):
        if attempt:
            active()
            phone.renew_window(spec.package)
            tree=phone.layout()
        proof=recent_proof(phone,item,pending,tree,returning=already_open)
        if not proof:continue
        rows,editor=observed_rows(tree,item.name,spec)
        returning_hint=already_open and focused_placeholder(editor,spec)
        if editor_busy(editor,spec) and not returning_hint:raise TargetUnavailable
        visible=_visible_start(media.signature(rows))
        index=_reply_index(visible,prior,evidence)
        if index is None:continue
        following=visible[index+1:]
        if not following and not attempt and not already_open:continue
        if any(r[0]!="customer" or r[-1] for r in following):raise TargetUnavailable
        active()
        if pending["status"]=="submitted":
            media.finish_receipt(work,item.scope,pending["source"],pending["evidence"],len(following))
        elif following and not media.retain_followups(work,item.scope,pending["source"],text,len(following),expected_evidence=pending["evidence"]):
            raise TargetUnavailable
        if not following or returning_hint:
            # New content, if any, is already durable. A focused placeholder
            # permits leaving this verified chat, not writing to its editor.
            go_inbox(phone,item,confirmed_text=text,confirmed_source=prior,
                     **({"confirmed_media":evidence} if not text else {}))
            return None
        progress("已核对上条回复后的新来信，接续原任务")
        return tree
    # Keep the original receipt intact if the app did not reveal the old
    # outgoing bubble. Never identify a person from a profile or a picture.
    raise TargetUnavailable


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
        auto=(occurrence.run["spec"].get("auto") or {}) if occurrence else {}
        incoming="xhs_incoming" in auto
        scoped_media=platform=="douyin" and bool(auto.get("media_targets"))
        if auto.get("decider")=="codex_session" or scoped_media:
            from .assistant.mobile_agent import authorization
            from .device.hid_control import controller
            allowed=[c for c in allowed if authorization(occurrence.run,c)]
            if not controller(phone):raise TargetUnavailable
        if not allowed and not incoming:return {'results':[],'status':'no_contacts'}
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
        if incoming:
            from .assistant import xhs_incoming
            if platform!="xhs" or occurrence.platforms!={"xhs"} or not controller(phone):raise TargetUnavailable
            try:
                return xhs_incoming.handle(app,phone,binding,foreground,occurrence,provider,profile,policy_context,
                                           check_policy,progress,candidate_options)
            finally:
                for scoped in issued:scoped.close()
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
        direct=None
        opened=None
        probing=False
        if occurrence is not None:check_policy()
        if auto.get("decider")=="codex_session" or scoped_media:
            # A visible, quiet registered chat list costs no profile trip or
            # model call. Only the normal native flow can enter or send.
            from .device.android import LayoutUnavailable as NoView
            try:
                native.open_app(phone,platform)
                phone._social_snapshot_fast=True
                pending=media.pending_snapshot(app.work,[c.scope for c in allowed])
                screen_tree=phone.layout()
                if len(allowed)==1 and (pending.get(allowed[0].scope) or {}).get('status') in {"pending","needs_review","submitted","unknown","submitting"}:
                    if scoped_media:
                        from .assistant.private_media import resume_sheet
                        def sheet_guard():
                            check_policy()
                            if not still_allowed(app.work,allowed[0]):raise TargetUnavailable
                        screen_tree=resume_sheet(phone,allowed[0],screen_tree,pending[allowed[0].scope],occurrence.run,sheet_guard)
                    screen_tree=native.recover_pending_profile(phone,allowed[0],screen_tree)
                # This only nominates the one already registered thread. one()
                # still requires the scoped two-sided history before any model
                # call or send. A name alone can never establish identity.
                known=[c for c in allowed if scoped_media and len(occurrence.platforms)==1
                       and (authorization(occurrence.run,c) or {}).get("media")
                       and bound_history(c,pending.get(c.scope))]
                cast_watch=scoped_media and getattr(phone,"cast_only",False) is True
                def quiet(item):
                    row=pending.get(item.scope)
                    if not row or row["status"] in {"confirmed","manual_handled","manual_closed","revoked"}:return True
                    return (row["status"]=="submitted" and scoped_media
                            and (authorization(occurrence.run,item) or {}).get("media"))
                matches=[]
                for c in known:
                    status=pending[c.scope]["status"]
                    if (status not in {"pending","needs_review","understood"} and
                            not (cast_watch and status in {"submitted","confirmed"})):continue
                    if sum(other.name==c.name for other in allowed)!=1:continue
                    try:
                        if native.chat_view(screen_tree,c.name,native.SPECS[platform]):matches.append(c)
                    except TargetUnavailable:pass
                if len(matches)==1:
                    current=matches[0]
                    opened=screen_tree
                if opened is None:
                    names=[c.name for c in allowed]
                    listed=inbox_rows(screen_tree,names,native.SPECS[platform])
                    if {r.name for r in listed}==set(names) and all(quiet(c) for c in allowed):
                        hits={r.name for r in listed if r.unread}
                        candidate=""
                        if cast_watch:
                            if not hits:
                                from .adapters.social_inbox_visual import refresh_idle
                                probing=True
                                watched={c.name:json.loads(pending[c.scope]["evidence"]).get("outgoing_text","")
                                         for c in known if names.count(c.name)==1}
                                frame=refresh_idle(phone,screen_tree,native.SPECS[platform],watched,check_policy,progress)
                                if frame.reason:
                                    screen_tree=frame.tree
                                    listed=inbox_rows(screen_tree,names,native.SPECS[platform])
                                    if {r.name for r in listed}!=set(names):raise TargetUnavailable
                                    hits={r.name for r in listed if r.unread}
                                    if hits:progress("刷新后发现新私信")
                                    elif frame.reason=="unavailable":
                                        return {"results":[],"status":"partial","remaining_count":0}
                                    candidate=frame.candidate
                            signals=hits or {candidate}
                            if len(signals)==1 and (hits or candidate):
                                choices=[c for c in known if c.name in signals and names.count(c.name)==1
                                         and _same_plan_reply(app.work,c,pending[c.scope],authorization(occurrence.run,c))]
                                if len(choices)==1:
                                    current=choices[0]
                                    opened=screen_tree
                        if opened is None and not hits:
                            progress("消息列表暂无新私信")
                            return {"results":[],"status":"no_unread","remaining_count":0}
                if opened is not None:
                    if pending[current.scope]["status"] in {"submitted","confirmed"}:
                        opened=_cast_followup(app.work,phone,current,pending[current.scope],authorization(occurrence.run,current),
                                              opened,check_policy,progress,already_open=bool(matches))
                        if opened is None:return {"results":[],"status":"no_unread","remaining_count":0}
                    progress("从当前会话继续，保留原联系人")
                    if not mark_attempt(app.work,current):raise TargetUnavailable
                    try:
                        result=one(app,phone,binding,foreground,current,opened,provider,profile,send=send,
                                   progress=progress,check_policy=check_policy,policy_context=policy_context,
                                   open_view=opened,**candidate_options())
                        return {"results":[result],"status":"partial" if result["status"]=="needs_review" else "completed",
                                "remaining_count":0,"remaining_review":int(result["status"]=="needs_review")}
                    finally:
                        for scoped in issued:scoped.close()
                        issued.clear()
                if (len(known)==len(allowed)==len(listed) and len({c.account for c in known})==1
                        and len({r.name for r in listed})==len(listed)
                        and {r.name for r in listed}=={c.name for c in known}):
                    direct=allowed[0].account,screen_tree
            except (TargetUnavailable,NoView):
                if opened is not None or probing:raise
        try:account,tree=direct or enter_inbox(allowed)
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
            if pending and pending['status']=='media_review' and auto.get('media_targets'):
                from .assistant.mobile_agent import authorization
                evidence=json.loads(pending.get("evidence") or "{}")
                if ((authorization(occurrence.run,item) or {}).get("media") and
                        evidence.get("reason")=="unverified_content" and not evidence.get("reader")
                        and not evidence.get("request_id") and set(evidence.get("types",[]))<={"unreadable","image"}):
                    # Retry once after the sticker/preview reader upgrade. Never
                    # touch a submitted turn, a newer review or an operator hold.
                    with media.state(app.work,True) as db:
                        changed=db.execute("UPDATE pending SET status='pending',updated=? WHERE platform=? AND device=? "
                            "AND account=? AND conversation=? AND status='media_review' AND source IS ? AND evidence IS ?",
                            (timestamp(),*item.scope,pending["source"],pending["evidence"])).rowcount
                    if changed:pending=media.get_pending(app.work,item.scope)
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
            if not goal_park:return park_idle_inbox(phone,platform)
            from .device.goal_parking import home_target,send_home_once
            home=home_target(phone)
            if home is None:return False
            def confirm_empty():
                check_policy()
                from .adapters.social_private_native import inbox_parts
                native.require_ready(phone,platform)
                tree=phone.layout()
                try:
                    if inbox_parts(tree,native.SPECS[platform]) is None:return False
                except (TargetUnavailable,LayoutUnavailable):return False
                return (not getattr(phone,"_hid_modal_hint",False) and phone.keyboard_visible() is False
                        and not any(n.get("class","").endswith("EditText") for n in tree.iter("node")))
            # No generic Back, no editing or blind Home from a private chat.
            return send_home_once(phone,home,native.SPECS[platform].package,confirm_empty=confirm_empty)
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
                if auto.get("decider")=="codex_session":
                    import traceback
                    progress("待办保留 "+type(exc).__name__+" "+" / ".join(
                        Path(f.filename).stem+"."+f.name+"("+str(f.lineno)+")" for f in traceback.extract_tb(exc.__traceback__)[-4:]))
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
