"""Candidate exact direct-reply preparation for independently verified adapters.

Not registered. A real adapter must supply a proven platform-native stable
conversation identity. The caller must use the existing durable publish
permit/dispatch mechanism before invoking the returned submit function.
"""
from ..device.text_input import prepare_text,write_in_editor
from ..device.views import bounds
from ..publishing import TargetUnavailable,unique
from .private_note import send_point
from .social_private_view import conversation,nodes,DOUYIN,XHS

SPECS={'douyin':DOUYIN,'xhs':XHS}


def _view(phone,spec,recipient,expected_ref,verify_identity,expected_messages,*,after_write=False):
    phone.require_focus(spec.package)
    tree=phone.layout()
    # A nickname/title alone is insufficient. The future native adapter must
    # resolve a stable reference on this exact live screen, not echo input.
    if verify_identity(tree)!=expected_ref:raise TargetUnavailable
    current=conversation(tree,recipient,spec)
    if (current['unclassified_rows'] or current['messages']!=expected_messages or
            any(m.get('truncated') for m in current['messages'])):raise TargetUnavailable
    field=unique(n for n in nodes(tree,spec) if n.get('class','').endswith('EditText')
                 and n.get('focused')=='true' and n.get('enabled')!='false'
                 and len(bounds(n))==4)
    if not after_write and field.get('text','').strip():raise TargetUnavailable
    return tree,field


def prepare(phone,platform,*,recipient,conversation_ref,expected_messages,text,verify_identity):
    """Prepare only one empty, already focused editor. No navigation or submit.

    Missing context, unreadable rows, pre-existing draft, changed conversation,
    wrong target or changed customer messages all stop before the send tap.
    """
    if (platform not in SPECS or not isinstance(conversation_ref,str) or not conversation_ref
            or not isinstance(expected_messages,list) or not expected_messages or not isinstance(expected_messages[-1],dict)
            or expected_messages[-1].get('actor')!='customer' or not callable(verify_identity)
            or not isinstance(text,str) or not text.strip() or len(text)>500 or not text.isprintable()):
        raise TargetUnavailable
    spec=SPECS[platform]
    _,field=_view(phone,spec,recipient,conversation_ref,verify_identity,expected_messages)
    write_in_editor(phone,prepare_text(phone,spec.package,text,focused=True),field)
    phone.pause(.42)
    # Read once after typing; identity, latest turn, text and unique send control
    # must all come from the same verified native tree. No tap until the durable
    # publishing caller later invokes the returned operation.
    tree,field=_view(phone,spec,recipient,conversation_ref,verify_identity,expected_messages,after_write=True)
    if field.get('text')!=text:raise TargetUnavailable
    send_point(tree,spec.package,recipient=recipient,text=text)
    def dispatch():
        current,editor=_view(phone,spec,recipient,conversation_ref,verify_identity,expected_messages,after_write=True)
        if editor.get('text')!=text:raise TargetUnavailable
        phone.tap(*send_point(current,spec.package,recipient=recipient,text=text))
    return dispatch
