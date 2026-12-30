"""A reviewed native reply and package-scoped in-memory image crops."""
from dataclasses import dataclass

from ..device.views import size
from ..device.windows_ocr import pixels,region_jpeg
from ..publishing import TargetUnavailable


@dataclass
class Ready:
    details:dict
    prepare:object


def samples(phone,package,tree,rects,decode=pixels,encode=region_jpeg):
    image=phone.capture(package)
    try:
        w,h,data=decode(image,min(phone.control.remaining(),5))
        if size(tree)!=(w,h):raise TargetUnavailable
        result=[]
        for rect in rects:
            l,t,r,b=rect
            if not (0<=l<r<=w and 0<=t<b<=h):raise TargetUnavailable
            try:raw=encode(w,h,data,rect,min(phone.control.remaining(),5),cap=90000)
            except ValueError:
                raw=encode(w,h,data,rect,min(phone.control.remaining(),5),cap=90000,compact=True)
            result.append(raw)
        return result
    except (ValueError,OSError,TimeoutError) as exc:raise TargetUnavailable from exc


def review_pack(phone,cells,query,choose,preview,reidentify):
    """A bounded visual choice in the chat. Only the host can commit it."""
    import hashlib
    ordered=sorted(cells,key=lambda v:query not in v[1])[:9]
    # The model yields foreground ownership while thinking. Every crop
    # must come from the same proven panel before that handoff.
    images=preview([box for box,_ in ordered])
    if len(images)!=len(ordered):raise TargetUnavailable
    for start in range(0,len(ordered),3):
        group=ordered[start:start+3]
        previews=images[start:start+3]
        i=choose("stickers",[{"caption":caption} for box,caption in group],previews)
        if i is None:continue
        if type(i) is not int or not 0<=i<len(group):raise TargetUnavailable
        box=group[i][0]
        digest=hashlib.sha256(previews[i]).hexdigest()
        def prepare():
            if reidentify()!=cells or phone.keyboard_visible() is not False:raise TargetUnavailable
            l,t,r,b=box
            return lambda:phone.tap((l+r)//2,(t+b)//2)
        return Ready(dict(kind="sticker",preview=digest),prepare)
    return None
