"""Submit an already prepared exact note in the explicitly addressed private chat.

A share picker with only a direct Share button cannot attach a note. This
primitive supports a separately authorized explanatory message before a card.
It never opens an arbitrary recipient, overwrites a draft, or sends on its own.
"""
from ..device.views import bounds,centre,label,size
from ..publishing import TargetUnavailable,unique
from ..runner import Action
from .forward import valid_recipient


def _validate(recipient,text):
    if not valid_recipient(recipient) or not isinstance(text,str) or not text.strip() or len(text)>500 or not text.isprintable():
        raise TargetUnavailable


def send_point(tree,package,*,recipient,text):
    _validate(recipient,text)
    w,h=size(tree)
    unique(n for n in tree.iter("node") if n.get("package")==package and label(n)==recipient
           and n.get("class","").endswith("TextView") and len(bounds(n))==4
           and centre(n)[1]<h*.15 and .1*w<centre(n)[0]<.9*w)
    editor=unique(n for n in tree.iter("node") if n.get("package")==package and n.get("class","").endswith("EditText")
                  and n.get("focused")=="true" and len(bounds(n))==4)
    if editor.get("text")!=text:raise TargetUnavailable
    button=unique(n for n in tree.iter("node") if n.get("package")==package and label(n)=="发送"
                  and n.get("clickable")=="true" and n.get("enabled")=="true" and len(bounds(n))==4
                  and centre(n)[0]>w*.65 and abs(centre(n)[1]-centre(editor)[1])<w*.40)
    return centre(button)


def prepare(phone,package,*,recipient,text):
    _validate(recipient,text)
    phone.require_focus(package)
    from ..device.hid_control import controller
    control=controller(phone)
    if control:control.target(package)
    send_point(phone.layout(),package,recipient=recipient,text=text)
    def dispatch():
        phone.require_focus(package)
        phone.tap(*send_point(phone.layout(),package,recipient=recipient,text=text))
    return dispatch


def registry(phone,platform,package):
    return {platform+".message_note":Action(lambda ctx,**kw:prepare(phone,package,**kw),device=True,publish=True)}
