"""M73 local independent follow-up receipt storage; no input or send authority.

This is a storage layer only, deliberately not called by production dispatch.
Authorization, native source verification, global one-shot Fence reservation,
publication, and safe resume must be integrated separately before any live use.
"""
from contextlib import contextmanager
import json
import sqlite3
from . import social_media_reply as media
from .publishing import TargetUnavailable
from .storage import timestamp

ACTIVE={'prepared','submitting','submitted','unknown'}
UNCERTAIN={'submitting','submitted','unknown'}
TERMINAL={'confirmed','manual_closed','cancelled'}
FIELDS=('platform','device','account','conversation')


@contextmanager
def store(work,write=False):
    # Same physical database and write transaction as the old attachment review;
    # do not create a parallel device/publish authority DB.
    with media.state(work,write) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS media_followup_receipts(
            request_id TEXT PRIMARY KEY,platform TEXT NOT NULL,device TEXT NOT NULL,account TEXT NOT NULL,conversation TEXT NOT NULL,
            parent_source TEXT NOT NULL,anchor_source TEXT NOT NULL,source TEXT NOT NULL,reply_text TEXT NOT NULL,consent_epoch TEXT NOT NULL,binding_revision TEXT NOT NULL,
            policy_digest TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('prepared','submitting','submitted','unknown','confirmed','manual_closed','cancelled')),
            seq INTEGER NOT NULL CHECK(seq>0),receipt_source TEXT,updated TEXT NOT NULL)''')
        if 'anchor_source' not in {r[1] for r in db.execute('PRAGMA table_info(media_followup_receipts)')}:
            if not write:raise TargetUnavailable
            db.execute('ALTER TABLE media_followup_receipts ADD COLUMN anchor_source TEXT')
            db.execute('UPDATE media_followup_receipts SET anchor_source=parent_source WHERE anchor_source IS NULL')
        db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS media_followup_one_active ON media_followup_receipts(platform,device,account,conversation)
            WHERE state IN ('prepared','submitting','submitted','unknown')''')
        yield db


def one(db,request_id):
    row=db.execute('SELECT * FROM media_followup_receipts WHERE request_id=?',(request_id,)).fetchone()
    return dict(row) if row else None


def get(work,request_id):
    with store(work) as db:return one(db,request_id)


def record_snapshot(work,scopes,*,active_only=True):
    """Read latest actual local receipt per scope; no creation of new child table."""
    from pathlib import Path
    wanted={media.scope_key(scope) for scope in scopes}
    if not wanted or not (Path(work)/'.local'/'social-media-pending.sqlite3').is_file():return {}
    with media.state(work) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_followup_receipts'").fetchone():return {}
        db.execute('BEGIN')
        out={}
        for prefix in sorted({scope[:3] for scope in wanted}):
            where=" AND state IN ('prepared','submitting','submitted','unknown')" if active_only else ""
            for row in db.execute("SELECT * FROM media_followup_receipts WHERE platform=? AND device=? AND account=?"+where+" ORDER BY rowid DESC",prefix):
                scope=(*prefix,row['conversation'])
                if scope in wanted and scope not in out:out[scope]=dict(row)
        return out


def active_snapshot(work,scopes):return record_snapshot(work,scopes)


def active(work,scope):
    key=media.scope_key(scope)
    return active_snapshot(work,[key]).get(key)


def canonical(source):
    """Canonical existing native snapshot syntax, not a native identity proof."""
    if not isinstance(source,str) or not source or len(source)>150000:raise TargetUnavailable
    try:v=json.loads(source)
    except (TypeError,ValueError):raise TargetUnavailable from None
    if (not isinstance(v,list) or not 1<=len(v)<=100 or any(not isinstance(row,list) or len(row)!=6 or
            any(not isinstance(x,str) for x in row[:5]) or type(row[5]) is not bool for row in v)
            or json.dumps(v,ensure_ascii=False,separators=(',',':'))!=source):raise TargetUnavailable
    return tuple(tuple(row) for row in v)


def clean_text(value,limit):
    if not isinstance(value,str) or not 0<len(value)<=limit or not value.strip() or not value.isprintable():raise TargetUnavailable
    return value


def current_parent(db,scope):
    return db.execute('SELECT * FROM pending WHERE platform=? AND device=? AND account=? AND conversation=?',scope).fetchone()


def parent_matches(db,row):
    """Require original review and its exact already-observed local draft; never create authority."""
    scope=tuple(row[k] for k in FIELDS);parent=current_parent(db,scope)
    if not parent or parent['status']!='media_review' or parent['source']!=row['parent_source']:return False
    try:data=json.loads(parent['evidence'])
    except (TypeError,ValueError):return False
    return (isinstance(data,dict) and 'file_checkpoint' not in data and data.get('followup_source')==row['source'] and
            data.get('followup_draft')==row['reply_text'] and data.get('followup_pending') is False and
            (data.get('followup_anchor') or parent['source'])==row['anchor_source'])


def prepare_record(work,scope,*,parent_source,source,reply_text,consent_epoch,binding_revision,policy_digest):
    """Create one immutable local record; duplicate or unresolved scope is rejected.

    This does NOT reserve a Fence, establish authority, verify a phone, or
    allow sending. Integration must supply fresh verified policy/consent,
    current source, and actual publisher's guard independently.
    """
    import re
    from .social_private_once import source_request_id,appended_review_text
    scope=media.scope_key(scope);old=canonical(parent_source);now=canonical(source)
    if old==now:raise TargetUnavailable
    clean_text(reply_text,500);clean_text(binding_revision,200)
    if not isinstance(consent_epoch,str) or not re.fullmatch(r'[0-9a-f]{32}',consent_epoch) or not isinstance(policy_digest,str) or not re.fullmatch(r'[0-9a-f]{64}',policy_digest):raise TargetUnavailable
    ident=source_request_id(scope,source) # same global Fence identity as the existing exact source
    row={**dict(zip(FIELDS,scope)),'request_id':ident,'parent_source':parent_source,'source':source,'reply_text':reply_text,
         'consent_epoch':consent_epoch,'binding_revision':binding_revision,'policy_digest':policy_digest}
    with store(work,True) as db:
        parent=current_parent(db,scope)
        try:data=json.loads(parent['evidence']) if parent else {}
        except (TypeError,ValueError):raise TargetUnavailable from None
        if not isinstance(data,dict):raise TargetUnavailable
        anchor=data.get('followup_anchor') or parent_source;canonical(anchor)
        row['anchor_source']=anchor
        if not appended_review_text(anchor,now) or not parent_matches(db,row):raise TargetUnavailable
        try:
            db.execute('''INSERT INTO media_followup_receipts(request_id,platform,device,account,conversation,parent_source,anchor_source,source,reply_text,consent_epoch,binding_revision,policy_digest,state,seq,receipt_source,updated)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'prepared',1,NULL,?)''',
                (ident,*scope,parent_source,anchor,source,reply_text,consent_epoch,binding_revision,policy_digest,timestamp()))
        except sqlite3.IntegrityError:raise TargetUnavailable from None
        return one(db,ident)


def _checked(db,expected,states):
    """Check the COMPLETE prior record (scope, immutable fields and generation)."""
    if not isinstance(expected,dict) or expected.get('state') not in states:raise TargetUnavailable
    row=one(db,expected.get('request_id'))
    if row is None or row!=expected:raise TargetUnavailable
    return row


def _transition(db,row,new,receipt=None):
    changed=db.execute('UPDATE media_followup_receipts SET state=?,seq=seq+1,receipt_source=?,updated=? WHERE request_id=? AND seq=? AND state=?',
        (new,receipt,timestamp(),row['request_id'],row['seq'],row['state'])).rowcount
    if changed!=1:raise TargetUnavailable
    return one(db,row['request_id'])


def record_submitting(work,expected,*,consent_epoch,binding_revision,policy_digest):
    """Record state only; cannot reserve actual Fence or send a command."""
    with store(work,True) as db:
        row=_checked(db,expected,{'prepared'})
        if (row['consent_epoch'],row['binding_revision'],row['policy_digest'])!=(consent_epoch,binding_revision,policy_digest) or not parent_matches(db,row):raise TargetUnavailable
        return _transition(db,row,'submitting')


def record_outcome(work,expected,outcome):
    if outcome not in {'submitted','unknown'}:raise TargetUnavailable
    with store(work,True) as db:
        row=_checked(db,expected,{'submitting'})
        return _transition(db,row,outcome)


def record_visible_receipt(work,expected,visible_source,*,checkpoint_parent=False):
    """Store an anchored candidate receipt from a supplied visible source.

    Caller must separately prove its current native account/device/contact
    and actual click. This module does not authenticate that physical source.
    """
    visible=canonical(visible_source)
    with store(work,True) as db:
        row=_checked(db,expected,UNCERTAIN)
        previous=canonical(row['source']);idx=media.receipt_index(visible,previous,row['reply_text'])
        if idx is None:raise TargetUnavailable
        # The child's immutable identity counts the actual source. The parent
        # can concurrently be revoked or manually resolved; never revive it.
        if checkpoint_parent is True and parent_matches(db,row):
            scope=tuple(row[k] for k in FIELDS);parent=current_parent(db,scope)
            data=json.loads(parent['evidence']);data['followup_source']=json.dumps(visible[:idx+1],ensure_ascii=False,separators=(',',':'))
            data['followup_pending']=bool(visible[idx+1:]);data.pop('followup_draft',None)
            changed=db.execute("UPDATE pending SET evidence=?,updated=? WHERE platform=? AND device=? AND account=? AND conversation=? AND status='media_review' AND source=? AND evidence=?",
                (json.dumps(data,ensure_ascii=False),timestamp(),*scope,parent['source'],parent['evidence'])).rowcount
            if changed!=1:raise TargetUnavailable
        return _transition(db,row,'confirmed',visible_source)


def manual_close(work,expected,*,reviewed):
    if reviewed is not True:raise TargetUnavailable
    with store(work,True) as db:return _transition(db,_checked(db,expected,ACTIVE),'manual_closed')


def cancel_prepared(work,expected,*,known_unsent):
    """Unspent proof must come from a future verified host; no retry authorization here."""
    if known_unsent is not True:raise TargetUnavailable
    with store(work,True) as db:return _transition(db,_checked(db,expected,{'prepared'}),'cancelled')


# Queued read-only text after an unresolved child. Kept outside the child's
# immutable receipt and original parent review; cannot be a publisher grant.
def _note_table(db):
    db.execute('''CREATE TABLE IF NOT EXISTS media_followup_notes(request_id TEXT PRIMARY KEY,seq INTEGER NOT NULL,pending INTEGER NOT NULL CHECK(pending IN(0,1)),source TEXT,draft TEXT)''')


def queued_note(work,request_id):
    with store(work) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_followup_notes'").fetchone():return None
        row=db.execute('SELECT * FROM media_followup_notes WHERE request_id=?',(request_id,)).fetchone()
        return dict(row) if row else None


def open_note(work,record):
    """Persist read marker before opening the possibly badge-clearing chat."""
    with store(work,True) as db:
        current=_checked(db,record,UNCERTAIN);_note_table(db)
        db.execute('INSERT OR IGNORE INTO media_followup_notes VALUES(?,1,1,NULL,NULL)',(current['request_id'],))
        db.execute('UPDATE media_followup_notes SET seq=seq+1,pending=1 WHERE request_id=? AND pending=0',(current['request_id'],))
        return dict(db.execute('SELECT * FROM media_followup_notes WHERE request_id=?',(current['request_id'],)).fetchone())


def finish_note(work,record,note,*,source=None,draft=None):
    """Save only a local draft after exact current source; no dispatch status."""
    if source is not None:canonical(source)
    if draft is not None:
        clean_text(draft,500)
        if source is None:raise TargetUnavailable
    with store(work,True) as db:
        current=_checked(db,record,UNCERTAIN);_note_table(db)
        existing=db.execute('SELECT * FROM media_followup_notes WHERE request_id=?',(current['request_id'],)).fetchone()
        if not existing or dict(existing)!=note or existing['pending']!=1:raise TargetUnavailable
        if source is not None:
            from .social_private_once import appended_review_text
            if not appended_review_text(note.get('source') or current['source'],canonical(source)):raise TargetUnavailable
        if source is None:
            changed=db.execute('UPDATE media_followup_notes SET seq=seq+1,pending=0 WHERE request_id=? AND seq=?',(current['request_id'],note['seq'])).rowcount
        else:
            changed=db.execute('UPDATE media_followup_notes SET seq=seq+1,pending=0,source=?,draft=? WHERE request_id=? AND seq=?',(source,draft,current['request_id'],note['seq'])).rowcount
        if changed!=1:raise TargetUnavailable
        return dict(db.execute('SELECT * FROM media_followup_notes WHERE request_id=?',(current['request_id'],)).fetchone())
