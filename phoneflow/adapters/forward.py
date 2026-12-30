"""Single recipient native in-platform forwarding. No contact export or bulk send."""
from ..device.views import bounds, centre, label, size
from ..device.text_input import prepare_text
from ..publishing import TargetUnavailable, unique
from ..device.android import LayoutUnavailable
from ..runner import Action


def valid_recipient(name):
    return isinstance(name, str) and name.strip()==name and 0<len(name)<=80 and name.isprintable()


def parents(tree):
    return {c:n for n in tree.iter("node") for c in n.findall("node")}


def clickable(node, package):
    return (node.get("package")==package and node.get("clickable")=="true"
            and node.get("enabled")!="false" and len(bounds(node))==4)


def ancestor(node, links, package):
    while node is not None and node.get("package")==package:
        if clickable(node,package):
            return node
        node=links.get(node)
    raise TargetUnavailable


def option(tree, package, word):
    links=parents(tree)
    matches=[n for n in tree.iter("node")
             if n.get("package")==package and label(n)==word and len(bounds(n))==4]
    points=set()
    for n in matches:
        try:
            candidate=ancestor(n,links,package)
        except TargetUnavailable:
            # XHS may expose an unclickable semantic Button wrapper around
            # the real clickable ViewGroup and its duplicate text label.
            descendants=set(n.iter("node"))-{n}
            nested=[m for m in matches if m in descendants]
            if not nested:raise
            continue
        points.add(centre(candidate))
    return unique(points)


def search_field(tree,package):
    return unique(n for n in tree.iter("node") if n.get("package")==package
                  and n.get("class","").endswith("EditText") and len(bounds(n))==4
                  and n.get("enabled")!="false")


def picker(tree,package,platform):
    field=search_field(tree,package)
    # A generic search box is not enough: private-share controls distinguish it.
    words={label(n) for n in tree.iter("node") if n.get("package")==package and len(bounds(n))==4}
    if platform=="douyin":
        if "分享" not in words:
            raise LayoutUnavailable
    elif "取消" not in words:
        raise LayoutUnavailable
    return field


def recipient_row(tree,package,platform,name):
    """Find the unique exact visible result, not the first fuzzy search result."""
    width,height=size(tree)
    classes={"douyin":"ViewGroup","xhs":"RelativeLayout"}
    candidates=[]
    for n in tree.iter("node"):
        if not clickable(n,package) or not n.get("class","").endswith(classes[platform]):
            continue
        left,top,right,bottom=bounds(n)
        if not (left<=width*.1 and right>=width*.9 and 0<top<bottom<=height
                and .035*height<=bottom-top<=.18*height):
            continue
        if any(label(c)==name and c.get("class","").endswith("TextView")
               for c in n.iter("node") if c.get("package")==package and len(bounds(c))==4):
            candidates.append(n)
    return unique(candidates)


def xhs_recent(tree,package,name):
    # Observed native share panel: a compact recent-recipient Button wraps
    # a clickable ViewGroup. Only accept a unique named chip, not a search
    # match, another platform share target, or the generic private picker.
    links=parents(tree)
    w,h=size(tree)
    option(tree,package,"\u79c1\u4fe1\u597d\u53cb")
    wrappers=[n for n in tree.iter("node") if n.get("package")==package
              and n.get("class","").endswith("Button") and label(n)==name
              and len(bounds(n))==4]
    if not wrappers:return None
    wrapper=unique(wrappers)
    l,t,r,b=bounds(wrapper)
    parent=links.get(wrapper)
    if not (parent is not None and parent.get("class","").endswith("RecyclerView")
            and .06*w<r-l<.35*w and h*.40<t<b<=h):
        raise TargetUnavailable
    match=unique(n for n in wrapper.iter("node") if n.get("package")==package
                 and n.get("class","").endswith("TextView") and label(n)==name)
    candidate=ancestor(match,links,package)
    if candidate not in set(wrapper.iter("node")):raise TargetUnavailable
    return centre(candidate)


def final_point(row,package):
    # The observed Douyin private share sheet has one labeled share button per row.
    links=parents(row)
    node=unique({ancestor(n,links,package) for n in row.iter("node")
                 if n.get("package")==package and label(n)=="分享" and len(bounds(n))==4})
    if node is row:
        raise TargetUnavailable
    return centre(node)


def private_video_point(tree,package,recipient):
    """A reply can use only an unambiguous recent contact, never a fuzzy search."""
    field=picker(tree,package,"douyin")
    if field.get("text") not in ("","搜索") or field.get("focused")=="true":
        raise TargetUnavailable
    row=recipient_row(tree,package,"douyin",recipient)
    name=unique(n for n in tree.iter("node") if n.get("package")==package
                and label(n)==recipient and len(bounds(n))==4)
    if name not in row.iter("node") or name.get("resource-id","").split("/")[-1]!="title":
        raise TargetUnavailable
    return final_point(row,package)


def xhs_inline_fields(tree,package,name,note=None):
    w,h=size(tree)
    nodes=[n for n in tree.iter("node") if n.get("package")==package and len(bounds(n))==4]
    heading=unique(n for n in nodes if label(n)=="\u5206\u4eab\u81f3" and centre(n)[1]>h*.45)
    field=unique(n for n in nodes if n.get("class","").endswith("EditText") and centre(n)[1]>h*.55
                 and (label(n)=="\u8ddf\u670b\u53cb\u8bf4\u70b9\u4ec0\u4e48\u5427\u2026" if note is None else n.get("text")==note))
    button=unique(n for n in nodes if label(n)=="\u53d1\u9001" and clickable(n,package)
                  and centre(n)[1]>h*.85 and bounds(n)[2]-bounds(n)[0]>w*.7)
    chips=[n for n in nodes if n.get("class","").endswith("Button")
           and bounds(n)[1]>bounds(heading)[1] and bounds(n)[3]<bounds(field)[1]
           and .06*w<bounds(n)[2]-bounds(n)[0]<.35*w]
    # Only the recipient and Invite Friend may be present. This state arises
    # after one exact recent chip was tapped; more chips require verification.
    if sorted(label(n) for n in chips)!=sorted([name,"\u9080\u8bf7\u597d\u53cb"]):raise TargetUnavailable
    return centre(field),centre(button)


def xhs_inline_confirm(tree,package,name):
    return xhs_inline_fields(tree,package,name)[1]


def xhs_confirm(tree,package,name):
    # Accept a named confirmation dialog, not a generic '发送' found on another screen.
    # If this build instead uses a multi-select sheet, retain unknown until a real
    # single-recipient confirmation can be positively identified.
    try:return xhs_inline_confirm(tree,package,name)
    except TargetUnavailable:pass
    width,height=size(tree)
    names=[n for n in tree.iter("node") if n.get("package")==package and label(n)==name and len(bounds(n))==4]
    send=[n for n in tree.iter("node") if n.get("package")==package and label(n) in {"发送","发送(1)","发送（1）"}
          and len(bounds(n))==4 and n.get("enabled")!="false"]
    n=unique(names); button=unique(send)
    links=parents(tree)
    for parent in iter_ancestors(button,links):
        if parent is n or n not in set(parent.iter("node")) or len(bounds(parent))!=4:
            continue
        l,t,r,b=bounds(parent)
        labels={label(c) for c in parent.iter("node") if c.get("package")==package and label(c)}
        headings={"发送给","发送给：","分享给","确认分享"}
        if ((r-l)<width*.97 and (b-t)<height*.55 and label(button)=="发送"
                and labels & headings):
            # A named modal must prove one recipient, not merely contain the
            # expected name among several selected contacts. Unknown labels
            # are deliberately not interpreted as a second safe destination.
            if labels-({"发送","取消",name}|headings):raise TargetUnavailable
            return centre(ancestor(button,links,package))
    raise TargetUnavailable


def iter_ancestors(node,links):
    while node in links:
        node=links[node]
        yield node


class Forward:
    def __init__(self,app,platform,package):
        self.app,self.phone,self.platform,self.package=app,app.phone,platform,package

    def registry(self):
        return {self.platform+".forward":Action(self.prepare,device=True,publish=True)}

    def prepare_current_video(self,target,recipient,tree):
        """An already reviewed Douyin video. Only the host can commit the returned tap."""
        from ..share_probe import verify,reveal_panel
        from .douyin_interactions import check_target
        check_target(target)
        if (self.platform!="douyin" or target.get("kind")!="video" or not valid_recipient(recipient)
                or target.get("detail_title") not in (None,target["title"])):
            raise TargetUnavailable
        detail=verify(self.app,self.platform,target,tree)
        panel=reveal_panel(self.phone,self.platform,detail)
        self.phone.tap(*option(panel,self.package,"私信"))
        self.phone.pause(.75)
        # Never keep a point across the host's authorization boundary. The
        # sheet can reorder recent contacts while the host reserves a send.
        used=False
        def dispatch():
            nonlocal used
            if used:raise TargetUnavailable
            used=True
            self.phone.require_focus(self.package)
            point=private_video_point(self.phone.layout(),self.package,recipient)
            self.phone.tap(*point)
        return dispatch

    def prepare(self,ctx,*,target,recipient,note=None):
        from ..share_probe import open_panel
        if not valid_recipient(recipient) or not isinstance(target,dict) or target.get("platform")!=self.platform:
            raise TargetUnavailable
        if note is not None and (self.platform!="xhs" or not isinstance(note,str) or not note.strip() or len(note)>500 or not note.isprintable()):
            raise TargetUnavailable
        write=prepare_text(self.phone,self.package,note,focused=True) if note is not None else None
        tree=open_panel(self.app,self.platform,target)
        if self.platform=="xhs":
            recent=xhs_recent(tree,self.package,recipient)
            if recent is not None:
                # Selecting may send immediately; reserve before touching.
                def recent_point():
                    self.phone.require_focus(self.package)
                    point=xhs_recent(self.phone.layout(),self.package,recipient)
                    if point is None:raise TargetUnavailable
                    return point
                return self.xhs_dispatch(recent_point,recipient,note,write)
            if note is not None:raise TargetUnavailable
        self.phone.tap(*option(tree,self.package,"私信" if self.platform=="douyin" else "私信好友"))
        self.phone.pause(.7)
        tree=self.phone.layout()
        field=picker(tree,self.package,self.platform)
        try:
            row=recipient_row(tree,self.package,self.platform,recipient)
        except TargetUnavailable:
            # Search only in the verified native recipient field. Never search
            # an unrestricted social feed or click a fuzzy match.
            if field.get("text") not in ("","搜索"):
                raise TargetUnavailable
            write=prepare_text(self.phone,self.package,recipient)
            self.phone.tap(*centre(field))
            self.phone.pause(.35)
            write()
            self.phone.pause(.85)
            tree=self.phone.layout()
            picker(tree,self.package,self.platform)
            row=recipient_row(tree,self.package,self.platform,recipient)
        def current_row():
            self.phone.require_focus(self.package)
            current=self.phone.layout()
            picker(current,self.package,self.platform)
            return recipient_row(current,self.package,self.platform,recipient)
        if self.platform=="douyin":
            final_point(row,self.package)
            return lambda:self.phone.tap(*final_point(current_row(),self.package))
        # Selection may send immediately, so reserve before tapping. Re-read
        # the current picker and exact name rather than reuse a stale position.
        return self.xhs_dispatch(lambda:centre(current_row()),recipient)

    def xhs_dispatch(self,point,recipient,note=None,write=None):
        def dispatch():
            self.phone.tap(*point())
            self.phone.pause(.65)
            self.phone.require_focus(self.package)
            tree=self.phone.layout()
            if note is None:
                self.phone.tap(*xhs_confirm(tree,self.package,recipient))
                return
            field,_=xhs_inline_fields(tree,self.package,recipient)
            self.phone.tap(*field)
            self.phone.pause(.35)
            write()
            self.phone.pause(.42)
            if self.phone.keyboard_visible() is True:
                self.phone.require_focus(self.package)
                self.phone.key("BACK")
                self.phone.pause(.35)
            self.phone.require_focus(self.package)
            _,send=xhs_inline_fields(self.phone.layout(),self.package,recipient,note)
            self.phone.tap(*send)
        return dispatch
