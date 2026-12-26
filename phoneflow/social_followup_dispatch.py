"""Independent follow-up publisher contract; not wired to live normal/managed plans.

Uses the existing publisher's exact native selection/identity and global Fence.
Callers must independently obtain current owner/consent/policy and exact one-shot
Permit. No unverified cached M72 draft may be promoted into a grant. This layer
is exercised only against synthetic handset/transport fixtures at present.
"""
import json
from . import social_followup_receipts as child,social_media_reply as media,ownership
from .device.commands import CommandError
from .device.android import LayoutUnavailable
from .publishing import Permit,TargetUnavailable


def dispatch(work,scope,phone,binding,selected,grant,expected,*,verify_identity,check_authority):
    """One explicit pre-authorized fresh independent text. No retry entry.

    check_authority must revalidate consent/identity/policy, current plan/one-shot
    authority and model/owner independent text eligibility. It is deliberately
    left to the not-yet-integrated live policy layer; test fixtures supply it.
    """
    platform,device,account,ref=media.scope_key(scope)
    if (not binding.get('stable') or binding.get('device_id')!=device or not isinstance(grant,Permit)
            or not callable(verify_identity) or not callable(check_authority) or not isinstance(selected,media.Selected) or not isinstance(expected,dict)
            or not selected.snapshot or selected.kind!='text' or selected.index!=len(selected.snapshot)-1 or selected.snapshot[-1]!=("customer","text",selected.text,"","",False)):
        raise TargetUnavailable
    source=json.dumps(selected.snapshot,ensure_ascii=False,separators=(',',':'))
    args={'recipient':selected.recipient,'conversation_ref':ref,'account':account,'source':source,'text':expected.get('reply_text')}
    if (not grant.allows(platform+'.media_reply',args) or expected.get('request_id')!=grant.request_id
            or expected.get('source')!=source or expected.get('state')!='prepared' or any(expected.get(k)!=v for k,v in zip(child.FIELDS,scope))
            or child.active(work,scope)!=expected):raise TargetUnavailable
    fresh=child.canonical(source)
    from .social_private_once import appended_review_text
    if not appended_review_text(expected['anchor_source'],fresh):raise TargetUnavailable
    def authority():
        if check_authority()!= (expected['consent_epoch'],expected['binding_revision'],expected['policy_digest']):raise TargetUnavailable
        if binding.get('revision')!=expected['binding_revision']:raise TargetUnavailable
    def identity(tree):
        authority()
        actual=child.active(work,scope)
        if (not actual or actual['state'] not in {'prepared','submitting','submitted'} or
                any(actual.get(k)!=expected.get(k) for k in (*child.FIELDS,'request_id','parent_source','anchor_source','source','reply_text','consent_epoch','binding_revision','policy_digest'))):return None
        if actual['state']=='prepared':
            with child.store(work) as db:
                if not child.parent_matches(db,actual):return None
        return ref if verify_identity(tree)==(account,ref) else None
    authority()
    parent=media.get_pending(work,scope)
    if not parent or parent['status']!='media_review' or parent['source']!=expected['parent_source']:raise TargetUnavailable
    fence=ownership.Fence(work,binding,grant)
    if not fence.available():raise TargetUnavailable
    # Durable prepared exists BEFORE the native draft; existing prepare_reply
    # checks original source and empty owned composer, then uses safe text input.
    native_dispatch=media.prepare_reply(phone,platform,selected,args['text'],verify_identity=identity,conversation_ref=ref,
        evidence={'kind':'text','observations':[selected.text],'coverage':'visible_text'})
    authority()
    row=child.record_submitting(work,expected,consent_epoch=expected['consent_epoch'],binding_revision=expected['binding_revision'],policy_digest=expected['policy_digest'])
    if not fence.available(reserve=True):
        child.record_outcome(work,row,'unknown');raise TargetUnavailable
    try:native_dispatch()
    except Exception:
        child.record_outcome(work,row,'unknown');raise
    row=child.record_outcome(work,row,'submitted')
    try:
        phone.pause(.7);phone.require_focus(media.SPECS[platform].package);tree=phone.layout()
        if identity(tree)!=ref:raise TargetUnavailable
        rows,_=media.observed_rows(tree,selected.recipient,media.SPECS[platform]);visible=media.signature(rows)
        if media.receipt_index(visible,selected.snapshot,args['text']) is None:return row
        return child.record_visible_receipt(work,row,json.dumps(visible,ensure_ascii=False,separators=(',',':')),checkpoint_parent=True)
    except (TargetUnavailable,CommandError,LayoutUnavailable):return row


def reconcile(work,scope,phone,binding,grant,expected,*,verify_identity,check_read_access):
    """Independent native readback for an existing spent source; never reserve/replay.

    The caller must already have normally opened the exact authorized native
    conversation and verified account/contact. This entry is not wired to live
    scheduling yet. A missing/unspent/wrong fence is not an outgoing receipt.
    """
    platform,device,account,ref=media.scope_key(scope)
    if (not isinstance(expected,dict) or expected.get('state') not in child.UNCERTAIN or
            child.active(work,scope)!=expected or not isinstance(grant,Permit) or grant.request_id!=expected['request_id'] or
            not binding.get('stable') or binding.get('device_id')!=device or not callable(check_read_access) or not callable(verify_identity)):
        raise TargetUnavailable
    args=grant.args
    if (not isinstance(args,dict) or not grant.allows(platform+'.media_reply',{'recipient':args.get('recipient'),'conversation_ref':ref,'account':account,'source':expected['source'],'text':expected['reply_text']})
            or not isinstance(args.get('recipient'),str) or check_read_access() is not True):raise TargetUnavailable
    if ownership.Fence(work,binding,grant).available():raise TargetUnavailable
    phone.require_focus(media.SPECS[platform].package);tree=phone.layout()
    if verify_identity(tree)!=(account,ref) or check_read_access() is not True:raise TargetUnavailable
    rows,editor=media.observed_rows(tree,args['recipient'],media.SPECS[platform]);visible=media.signature(rows)
    # Do not clear, type into, or leave an uncertain editor. The visible
    # original outgoing match is necessary to promote any receipt.
    if media.receipt_index(visible,child.canonical(expected['source']),expected['reply_text']) is None:raise TargetUnavailable
    return child.record_visible_receipt(work,expected,json.dumps(visible,ensure_ascii=False,separators=(',',':')),checkpoint_parent=True)
