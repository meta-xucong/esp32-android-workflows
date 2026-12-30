"""XHS native inbox media. Only the host can commit a reviewed selection."""
import hashlib
import re
from contextlib import nullcontext

from ..device import hid_control
from ..device.android import LayoutUnavailable
from ..device.views import size,bounds,centre,label
from ..publishing import TargetUnavailable,unique
from . import hid_navigation as hn,social_identity as native,xhs_ui as ui
from .social_private_native import cls,editor_busy,focused_placeholder,observed_rows,inbox_parts
from .social_private_view import XHS
from .xhs_live import Xiaohongshu,PACKAGE
from .forward import Forward,clickable,option,xhs_recent,recipient_row,picker,parents,ancestor
from .private_media_common import Ready,samples,review_pack


def nodes(tree):
    return native.nodes(tree,"xhs")


def is_inbox(tree):
    h=size(tree)[1]
    return bool(any(label(n)=="消息" and centre(n)[1]<.18*h for n in nodes(tree)) and inbox_parts(tree,XHS))


def home(tree):
    h=size(tree)[1]
    ns=nodes(tree)
    return (any(label(n)=="发现" and centre(n)[1]<.16*h for n in ns)
            and any(label(n)=="首页" and centre(n)[1]>.84*h for n in ns)
            and not any(cls(n)=="EditText" for n in ns))


def button(tree,words,lo=0.,hi=1.):
    h=size(tree)[1]
    return unique({centre(n) for n in nodes(tree) if label(n) in words
                   and lo*h<centre(n)[1]<hi*h and clickable(n,PACKAGE)})


def toolbar(tree,editor,*,closing=False):
    w,h=size(tree)
    right=bounds(editor)[2]
    row=[n for n in nodes(tree) if clickable(n,PACKAGE)
         and abs(centre(n)[1]-centre(editor)[1])<.029*h and right<=centre(n)[0]<.995*w
         and .04*w<=bounds(n)[2]-bounds(n)[0]<=.18*w]
    names={"键盘","切换键盘","收起表情","打开键盘"} if closing else {"表情","表情包","打开表情","表情面板","发送表情"}
    explicit={centre(n) for n in row if label(n) in names}
    if explicit:return unique(explicit)
    icons=sorted({centre(n) for n in row if cls(n) in ("ImageView","ImageButton","Button")
                  and (not label(n) or label(n) in ("更多","加号","更多功能"))})
    if (len(icons)==2 and .68*w<icons[0][0]<.88*w and icons[1][0]>.86*w
            and .07*w<icons[1][0]-icons[0][0]<.19*w):return icons[0]
    raise TargetUnavailable


def sticker_cells(tree,editor):
    """Require a sticker-size grid under the composer. Never use a keyboard row."""
    w,h=size(tree)
    low=bounds(editor)[3]
    grids=[]
    for grid in nodes(tree):
        if cls(grid) not in ("RecyclerView","GridView","ViewPager"):continue
        l,t,r,b=bounds(grid)
        if t<low-5 or t<.32*h or r-l<.75*w or b-t<.09*h:continue
        cells=set()
        for n in grid.iter("node"):
            if not clickable(n,PACKAGE):continue
            x,y,u,v=bounds(n)
            if not (l<=x<u<=r and t<=y<v<=min(b,h) and .145*w<u-x<.32*w
                    and .68<(v-y)/(u-x)<1.42):continue
            controls=list(n.iter("node"))
            if any(cls(c) in ("TextView","EditText") and label(c) or label(c) in
                   ("搜索","表情商店","添加","添加表情","管理","收藏","删除","发送","更多","相册","拍摄")
                   for c in controls):continue
            if not any(cls(c)=="ImageView" and c.get("package")==PACKAGE for c in controls):continue
            cells.add((x,y,u,v))
        ordered=sorted(cells,key=lambda z:(z[1],z[0]))
        if len(ordered)>=2 and len({l for l,t,r,b in ordered})>=2:
            if any(max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])
                   for i,a in enumerate(ordered) for b in ordered[i+1:]):continue
            grids.append(tuple(ordered[:3]))
    return list(unique(set(grids)))


def sticker_search_button(tree,editor):
    w,h=size(tree)
    ns=nodes(tree)
    tabs=[n for n in ns if cls(n)=="ActionBar$Tab" and bounds(n)[1]>=bounds(editor)[3]]
    if len(tabs)<3 or not any(cls(n)=="ViewPager" and bounds(n)[1]>=bounds(tabs[0])[3] for n in ns):
        raise TargetUnavailable
    return unique(centre(n) for n in ns if cls(n)=="ImageView" and clickable(n,PACKAGE)
                  and centre(n)[0]<.15*w and abs(centre(n)[1]-centre(tabs[0])[1])<.022*h)


def pack_tabs(tree,editor):
    """Only installed, named packs in the chat. Exclude emoji, favourites and tools."""
    w,h=size(tree)
    tabs=sorted((n for n in nodes(tree) if cls(n)=="ActionBar$Tab"
                 and clickable(n,PACKAGE) and bounds(n)[1]>=bounds(editor)[3]),key=lambda n:centre(n)[0])
    if len(tabs)<4:return []
    def title(n):
        names={label(v) for v in n.iter("node") if v.get("package")==PACKAGE and label(v)}
        return names.pop() if len(names)==1 else ""
    marker=[i for i,n in enumerate(tabs) if title(n)=="live_emoji_tab"]
    if len(marker)!=1 or not any(title(n)=="emoji_tab" for n in tabs[:marker[0]]):return []
    packs=[]
    for n in tabs[marker[0]+1:]:
        name=title(n)
        l,t,r,b=bounds(n)
        if (not name or name.endswith("_tab") or len(name)>36 or
                not .09*w<=r-l<=.22*w or not 0<=l<r<=w or b>h or
                abs(centre(n)[1]-centre(tabs[0])[1])>.018*h or
                not any(cls(c)=="ImageView" for c in n.iter("node"))):continue
        packs.append((name,centre(n),n.get("selected")=="true"))
    if len({p[0] for p in packs})!=len(packs):raise TargetUnavailable
    return packs


def pack_cells(tree,editor,pack):
    """Bind the selected tab, the grid heading and each full image/caption pair."""
    if [n for n,pt,active in pack_tabs(tree,editor) if active]!=[pack]:raise TargetUnavailable
    w,h=size(tree)
    grid=unique(v for v in nodes(tree) if cls(v)=="RecyclerView" and
                bounds(v)[1]>=bounds(editor)[3] and bounds(v)[2]-bounds(v)[0]>.8*w)
    l,t,r,b=bounds(grid)
    title=unique(c for c in grid.iter("node") if c.get("package")==PACKAGE and cls(c)=="TextView"
                 and not clickable(c,PACKAGE) and label(c)==pack and len(bounds(c))==4
                 and t<=centre(c)[1]<t+.09*h and centre(c)[0]<.5*w)
    cells=[]
    for v in grid.iter("node"):
        if cls(v)!="LinearLayout" or not clickable(v,PACKAGE) or label(v):continue
        x,y,u,z=bounds(v)
        if not (l<=x<u<=r and bounds(title)[3]<y<z<=min(b,h) and .14*w<=u-x<=.30*w):continue
        parts=list(v.findall("node"))
        if ([cls(c) for c in parts]!=["ImageView","TextView"] or
                any(c.get("package")!=PACKAGE or clickable(c,PACKAGE) or len(c)!=0 or
                    len(bounds(c))!=4 or c.get("enabled")=="false" for c in parts)):continue
        image,caption=parts
        a,d,e,f=bounds(image)
        i,j,k,m=bounds(caption)
        if (label(image) or not label(caption) or not x<=a<e<=u or not x<=i<k<=u
                or not y<=d<f<=j<m<=z or not .12*w<=e-a<=.28*w or not .85<(f-d)/(e-a)<1.15):continue
        cells.append((bounds(v),label(caption)))
    if (len({v[0][0] for v in cells})<2 or
            any(max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])
                for i,(a,_) in enumerate(cells) for b,_ in cells[i+1:])):raise TargetUnavailable
    return sorted(cells,key=lambda v:(v[0][1],v[0][0]))


def sticker_sheet(tree,query=None):
    ns=nodes(tree)
    w,h=size(tree)
    heading=unique(n for n in ns if cls(n)=="TextView" and label(n)=="表情搜索"
                   and .15*h<centre(n)[1]<.55*h)
    close=unique(centre(n) for n in ns if cls(n)=="ImageView" and clickable(n,PACKAGE)
                 and centre(n)[0]>.86*w and abs(centre(n)[1]-centre(heading)[1])<.022*h)
    field=unique(n for n in ns if cls(n)=="EditText")
    if not (bounds(heading)[3]<centre(field)[1]<centre(heading)[1]+.13*h):raise TargetUnavailable
    if query is None:
        if (label(field)!="搜索表情" or field.get("showing-hint-text")!="true"):raise TargetUnavailable
    elif field.get("text")!=query or field.get("showing-hint-text")=="true":raise TargetUnavailable
    return field,close


def _card_kind(tree,point):
    containers=[n for n in nodes(tree) if clickable(n,PACKAGE)
        and .36*size(tree)[0]<bounds(n)[2]-bounds(n)[0]<.59*size(tree)[0]
        and bounds(n)[0]<=point[0]<=bounds(n)[2] and bounds(n)[1]<=point[1]<=bounds(n)[3]]
    if not containers:return ""
    tile=max(containers,key=lambda n:bounds(n)[3]-bounds(n)[1])
    if any(re.fullmatch(r"(?:\d+:)?\d{1,2}:\d\d",label(n)) or
           n.get("content-desc","") in {"视频","播放视频","视频笔记"} for n in tile.iter("node")):
        return "video"
    return ""


def folded_video(tree,target):
    """A caption fragment permits opening the full caption only."""
    if target["kind"]!="video":return None
    ns=nodes(tree)
    fields=[n for n in ns if n.get("resource-id","").endswith("/noteContentText")
            and clickable(n,PACKAGE) and re.search(r"(?:\.{3}|…)\s*展开$",label(n))]
    if not fields:return None
    field=unique(fields)
    author=unique(n for n in ns if n.get("resource-id","").endswith("/matrixNickNameView"))
    prefix=re.sub(r"\s+","",re.sub(r"(?:\.{3}|…)\s*展开$","",label(field)))
    if (label(author)!=target["author_name"] or len(prefix)<5
            or not re.sub(r"\s+","",target["title"]).startswith(prefix)):raise TargetUnavailable
    return field


def caption_panel(tree):
    w,h=size(tree)
    ns=nodes(tree)
    headers=[n for n in ns if re.fullmatch(r"共\s*[\d.,万千]+\s*条评论",label(n))
             and .14*h<centre(n)[1]<.74*h]
    if not headers:return None
    head=unique(headers)
    unique(n for n in ns if cls(n)=="View" and clickable(n,PACKAGE) and
           bounds(n)[0]==0 and bounds(n)[2]==w and bounds(n)[1]<.1*h and bounds(n)[3]>.9*h)
    return (w//2,int(bounds(head)[1]*.42))


def caption_matches(tree,target):
    from .composer import title_matches
    ns=nodes(tree)
    w,h=size(tree)
    for name in ns:
        if cls(name)!="TextView" or label(name)!=target["author_name"]:continue
        l,_,r,b=bounds(name)
        if not any(label(n)=="作者" and abs(centre(n)[1]-centre(name)[1])<.015*h
                   and 0<=bounds(n)[0]-r<.07*w for n in ns):continue
        if any(cls(n)=="TextView" and abs(bounds(n)[0]-l)<.04*w and 0<=bounds(n)[1]-b<.04*h
               and title_matches(target["title"],label(n)) for n in ns):return True
    return False


def approved_detail(tree,target,*,full_caption=False):
    from .composer import title_matches
    who=target["author_name"]
    profile,panel,_,video=ui.detail(tree,who)
    if not profile or not panel or video!=(target["kind"]=="video"):raise TargetUnavailable
    if video and not ui.video_author_matches(tree,who):raise TargetUnavailable
    labels=[label(n) for n in nodes(tree) if label(n)]
    if not any(v==who or v.startswith(("作者："+who+"，","作者："+who+" ")) for v in labels):
        raise TargetUnavailable
    if any(title_matches(target["title"],v) for v in labels):return tree
    if video and full_caption and folded_video(tree,target) is not None:return tree
    # The public results concatenate the headline and body. Only adjacent
    # blocks with the same left edge may form the saved caption.
    if not video:
        w,h=size(tree)
        blocks=[n for n in nodes(tree) if cls(n)=="TextView" and n.get("text")
                and .1*h<bounds(n)[1]<.9*h]
        for head,body in zip(blocks,blocks[1:]):
            l,_,_,b=bounds(head)
            x,y,_,_=bounds(body)
            if (abs(l-x)<.04*w and 0<=y-b<.09*h
                    and title_matches(target["title"],label(head)+label(body))):return tree
    raise TargetUnavailable


def back_point(tree):
    w,h=size(tree)
    ns=nodes(tree)
    labelled={centre(n) for n in ns if clickable(n,PACKAGE)
                   and label(n) in {"返回","返回上一页","关闭"} and centre(n)[0]<.16*w
                   and centre(n)[1]<.16*h}
    if labelled:return unique(labelled)
    links=parents(tree)
    icons=[n for n in ns if label(n)=="返回" and centre(n)[0]<.16*w and centre(n)[1]<.16*h]
    if icons:
        icon=unique(icons)
        wrapper=ancestor(icon,links,PACKAGE)
        l,t,r,b=bounds(wrapper)
        if r<=.18*w and b<.17*h and b-t<=.10*h:return centre(icon)
        raise TargetUnavailable
    share=unique(n for n in ns if n.get("resource-id","").endswith("/moreOperateIV")
                 and centre(n)[0]>.85*w and centre(n)[1]<.15*h)
    return unique(centre(n) for n in ns if cls(n)=="ImageView" and clickable(n,PACKAGE)
                  and not label(n) and centre(n)[0]<.1*w and bounds(n)[2]-bounds(n)[0]<.07*w
                  and abs(centre(n)[1]-centre(share)[1])<.015*h)


def interrupted_view(tree,activity,plan):
    """An interrupted selection can only authorize unwinding its own UI."""
    query=plan["proposal"]["query"]
    kind=plan["proposal"]["kind"]
    if kind=="sticker":
        if not activity.endswith(".ChatActivity"):return None
        try:sticker_sheet(tree,query)
        except TargetUnavailable:return None
        return "sticker"
    ns=nodes(tree)
    if any(cls(n)=="EditText" and n.get("focused")=="true" and label(n)!=query for n in ns):
        return None
    if activity.endswith(".GlobalSearchActivity"):
        if any(label(n)==query and centre(n)[1]<.16*size(tree)[1] for n in ns):
            return "public"
        return None
    if not activity.endswith((".NoteDetailActivity",".DetailFeedActivity")):return None
    selected=plan.get("selected") or {}
    if not selected:return None
    if any(label(n)=="私信好友" for n in ns):
        # No contact selection, including when a send result is uncertain.
        if any(label(n) in ("发送","发送(1)","发送（1）") for n in ns):return None
        return "public" if any(label(n)=="关闭" for n in ns) else None
    target=dict(kind=kind,author_name=selected["author"],title=selected["title"])
    try:
        if folded_video(tree,target) is None and not caption_matches(tree,target):approved_detail(tree,target)
    except TargetUnavailable:return None
    return "public"


class Library:
    def __init__(self,phone,item,proof,selected,guard):
        self.phone,self.item,self.proof,self.selected,self.guard=phone,item,proof,selected,guard
        self.hid=hid_control.controller(phone)
        if not self.hid or item.platform!="xhs" or self.hid.package!=PACKAGE:raise TargetUnavailable
        self.app=Xiaohongshu(phone,{})
        self.panel_open=False

    def read(self):
        self.guard()
        self.phone.require_focus(PACKAGE)
        try:return self.phone.layout()
        except LayoutUnavailable:
            self.phone.pause(.55)
            self.phone._social_snapshot_fast=False
            return self.phone.layout()

    def tap(self,pt,wait=.8):
        self.guard()
        self.phone.tap(*pt)
        self.phone.pause(wait)
        return self.read()

    def chat(self,tree,*,clipped=False):
        from ..social_media_reply import signature,snapshot_offset
        if self.proof.resolver(self.phone,tree)!=(self.item.account,self.item.contact):raise TargetUnavailable
        rows,editor=observed_rows(tree,self.item.name,XHS)
        if editor_busy(editor,XHS) and not (self.panel_open and focused_placeholder(editor,XHS)):
            raise TargetUnavailable
        snapshot_offset(signature(rows),self.selected.snapshot,own_draft=clipped,partial_head=True)
        return editor

    def activity(self):
        activity=self.phone.focused_component(PACKAGE)[1]
        return activity.decode("ascii","replace") if isinstance(activity,bytes) else activity

    def search(self,chat,query,kind):
        self.chat(chat)
        self.guard()
        native.leave_chat(self.phone,"xhs",chat)
        self.phone.pause(.85)
        self.phone._social_private=False
        tree=self.read()
        if not is_inbox(tree):
            self.chat(tree)
            native.leave_chat(self.phone,"xhs",tree)
            self.phone.pause(.85)
            tree=self.read()
            if not is_inbox(tree):raise TargetUnavailable
        self.phone.tap(*native.nav(tree,"xhs","首页"))
        self.phone.pause(.9)
        from ..device.hid_ime import selected_decoder
        with (selected_decoder(self.phone,self.hid.link) if self.hid.link.get("keyboard")=="managed" else nullcontext()):
            write,_=hn.search_writer(self.phone,"xhs",query)
            hn.open_target(self.phone,"xhs","search")
            self.phone.pause(.85)
            write()
            self.guard()
            self.phone.key("ENTER")
            self.phone.pause(1.9)
        tree=self.app.address_tree(self.read())
        if kind=="video":
            tabs={centre(n) for n in nodes(tree) if label(n)=="视频" and .075*size(tree)[1]<centre(n)[1]<.25*size(tree)[1]}
            if len(tabs)==1:tree=self.tap(tabs.pop(),1.6)
        return tree

    def page(self,tree):
        if not list(ui.cards(tree)):raise TargetUnavailable
        self.guard()
        self.hid.run((hn.next_page(self.phone,"xhs"),))
        self.phone.pause(.95)
        return self.read()

    def candidates(self,tree,query,kind):
        rows=[]
        for card,pt in ui.cards(tree):
            hint=_card_kind(tree,pt)
            if hint and hint!=kind:continue
            where=self.app.cover_point(tree,card,pt)
            if where:rows.append(({**card,"keyword":query,"kind":kind},where))
        return [(c,p) for c,p in rows if sum(o["ref"]==c["ref"] for o,_ in rows)==1][:10]

    def detail(self,target):
        tree=self.read()
        point=unique(pt for card,pt in self.candidates(tree,target["keyword"],target["kind"])
                     if all(card[k]==target[k] for k in ("ref","author_name","title")))
        tree=self.app.address_tree(self.tap(point,1.15))
        field=folded_video(tree,target)
        if field is None:return approved_detail(tree,target)
        for attempt in range(2):
            l,t,r,b=bounds(field)
            tree=self.tap((int(r-.09*size(tree)[0]),t+round((b-t)*.27)),1.)
            close=caption_panel(tree)
            if close:
                matches=caption_matches(tree,target)
                tree=self.tap(close)
                if not matches:raise TargetUnavailable
                return approved_detail(tree,target,full_caption=True)
            field=folded_video(tree,target)
            if field is None:return approved_detail(tree,target)
        raise TargetUnavailable

    def evidence(self,target,tree):
        w,h=size(tree)
        rect=(0,int(.095*h),w,int(.89*h))
        video=target["kind"]=="video"
        images=samples(self.phone,PACKAGE,tree,[rect])
        if video:
            for _ in range(2):
                self.phone.pause(1.)
                tree=approved_detail(self.read(),target,full_caption=True)
                images.extend(samples(self.phone,PACKAGE,tree,[rect]))
        texts=[label(n) for n in nodes(tree) if cls(n)=="TextView" and len(label(n))>=6
               and .1*h<centre(n)[1]<.88*h]
        return {**target,"caption":" ".join(texts)[:900]},images

    def back(self,tree):
        activity=self.activity()
        if not any(name in activity for name in ("Search","Detail","Note","Video","Feed","Explore")):
            raise TargetUnavailable
        try:pt=back_point(tree)
        except TargetUnavailable:
            self.guard()
            self.phone.key("BACK")
            self.phone.pause(.85)
            return self.read()
        return self.tap(pt)

    def back_to_inbox(self,tree=None):
        self.phone._social_private=True
        if tree is None:tree=self.read()
        for _ in range(7):
            if is_inbox(tree):return tree
            if caption_panel(tree):
                tree=self.tap(caption_panel(tree))
            elif home(tree):
                tree=self.tap(native.nav(tree,"xhs","消息"))
            elif any(label(n) in ("私信好友","复制链接","分享至") for n in nodes(tree)):
                tree=self.tap(button(tree,{"取消","关闭"},.44))
                self.phone._social_snapshot_fast=True
            elif self.activity().endswith(".ChatActivity"):
                if not self.proof:raise TargetUnavailable
                self.chat(tree)
                native.leave_chat(self.phone,"xhs",tree)
                self.phone.pause(.85)
                tree=self.read()
            else:tree=self.back(tree)
        raise TargetUnavailable

    def reopen(self):
        from ..social_private_once import open_contact
        self.phone._social_private=True
        tree=self.read()
        if not self.activity().endswith(".ChatActivity"):
            inbox=self.back_to_inbox()
            open_contact(self.phone,"xhs",self.item.name,inbox,swipe_budget=0)
            tree=self.read()
        self.chat(tree)
        return tree

    def prepare_share(self,target):
        from ..share_probe import reveal_panel
        chat=self.reopen()
        tree=self.search(chat,target["keyword"],target["kind"])
        for i in range(3):
            found=self.candidates(tree,target["keyword"],target["kind"])
            if any(card["ref"]==target["ref"] for card,_ in found):break
            if i<2:tree=self.page(tree)
        else:raise TargetUnavailable
        detail=self.detail(target)
        self.guard()
        self.phone._social_private=True
        # The XHS share dialog is a separate accessibility window. The fast
        # animated-feed reader only exposes the underlying activity here.
        self.phone._social_snapshot_fast=False
        sheet=reveal_panel(self.phone,"xhs",detail)
        recipient=self.item.name
        recent=xhs_recent(sheet,PACKAGE,recipient)
        if recent is None:
            sheet=self.tap(option(sheet,PACKAGE,"私信好友"))
            picker(sheet,PACKAGE,"xhs")
            recipient_row(sheet,PACKAGE,"xhs",recipient)
        def destination():
            current=self.read()
            if recent is not None:
                point=xhs_recent(current,PACKAGE,recipient)
                if point is None:raise TargetUnavailable
                return point
            picker(current,PACKAGE,"xhs")
            return centre(recipient_row(current,PACKAGE,"xhs",recipient))
        return Forward(self.app,"xhs",PACKAGE).xhs_dispatch(destination,recipient)

    def public(self,chat,plan,choose,excluded):
        kind,query=plan["kind"],plan["query"]
        tree=self.search(chat,query,kind)
        examined=0
        for page in range(3):
            candidates=[c for c,_ in self.candidates(tree,query,kind) if c["ref"] not in excluded]
            while candidates and examined<3:
                index=choose("videos" if kind=="video" else "notes",candidates)
                if index is None:break
                target=candidates[index]
                excluded.add(target["ref"])
                examined+=1
                try:
                    detail=self.detail(target)
                    card,images=self.evidence(target,detail)
                except TargetUnavailable:
                    if not any(k in self.activity() for k in ("Detail","Video","Note","Feed")):raise
                else:
                    if choose("frames" if kind=="video" else "post",[card],images)==0:
                        return Ready(dict(kind=kind,work_ref=target["ref"],title=target["title"],
                                          author=target["author_name"]),lambda:self.prepare_share(target))
                tree=self.back(self.read())
                candidates=[c for c,_ in self.candidates(tree,query,kind) if c["ref"] not in excluded]
            if examined>=3 or page==2 or not list(ui.cards(tree)):break
            tree=self.page(tree)
        return None

    def sticker_panel(self,tree):
        editor=self.chat(tree)
        self.initial_toolbar=(bounds(editor),toolbar(tree,editor))
        tree=self.tap(self.initial_toolbar[1])
        self.panel_open=True
        return tree

    def sticker_entry(self,tree,editor):
        try:return sticker_search_button(tree,editor)
        except TargetUnavailable:
            # A missed toolbar touch can leave the original composer in
            # place. Never retry a result, recipient or submission.
            tree=self.read()
            current=self.chat(tree,clipped=True)
            if (bounds(current)==self.initial_toolbar[0] and bounds(current)[3]>.86*size(tree)[1]
                    and not any(cls(n)=="ActionBar$Tab" for n in nodes(tree))
                    and self.phone.keyboard_visible() is False
                    and toolbar(tree,current)==self.initial_toolbar[1]):
                self.chat(tree)
                tree=self.tap(self.initial_toolbar[1])
                current=self.chat(tree,clipped=True)
            return sticker_search_button(tree,current)

    def sticker_results(self,tree,query):
        from ..device.hid_ime import selected_decoder
        entry=self.sticker_entry(tree,self.chat(tree,clipped=True))
        with (selected_decoder(self.phone,self.hid.link) if self.hid.link.get("keyboard")=="managed" else nullcontext()):
            tree=self.tap(entry,1.)
            if not any(label(n)=="表情搜索" for n in nodes(tree)):
                # A missed search icon never authorizes tapping a result.
                tree=self.tap(sticker_search_button(tree,self.chat(tree,clipped=True)),1.)
            field,_=sticker_sheet(tree)
            self.query=query
            if field.get("focused")!="true":
                tree=self.tap(centre(field))
                field,_=sticker_sheet(tree)
            self.hid.prepare_text(query,PACKAGE)(verified_field=field)
            self.phone.pause(1.5)
        if self.phone.keyboard_visible():
            self.phone.key("ESCAPE")
            self.phone.pause(.7)
        tree=self.read()
        field,_=sticker_sheet(tree,query)
        cells=sticker_cells(tree,field)
        return cells,samples(self.phone,PACKAGE,tree,cells)

    def close_search(self,tree):
        if any(cls(n)=="TextView" and label(n)=="表情搜索" for n in nodes(tree)):
            try:_,point=sticker_sheet(tree,getattr(self,"query",None))
            except TargetUnavailable:_,point=sticker_sheet(tree)
            tree=self.tap(point)
            if any(cls(n)=="TextView" and label(n)=="表情搜索" for n in nodes(tree)):
                _,point=sticker_sheet(tree,getattr(self,"query",None))
                tree=self.tap(point)
        return tree

    def chat_pack(self,panel,packs,query,choose):
        # Some Android builds stop attributing the floating search sheet
        # to the chat. Stay inside the conversation with the same proof.
        pack,pt,active=next((p for p in packs if p[2]),packs[0])
        if not active:panel=self.tap(pt)
        editor=self.chat(panel,clipped=True)
        cells=pack_cells(panel,editor,pack)
        def reidentify():
            tree=self.read()
            current=self.chat(tree,clipped=True)
            if self.phone.focused_component(PACKAGE)!=self.proof.component:raise TargetUnavailable
            return pack_cells(tree,current,pack)
        return review_pack(self.phone,cells,query,choose,
                           lambda rects:samples(self.phone,PACKAGE,panel,rects),reidentify)

    def sticker(self,chat,query,choose):
        if getattr(self.phone,"cast_only",False) is True:
            # A resumed chat can already have its panel open.
            editor=observed_rows(chat,self.item.name,XHS)[1]
            self.panel_open=bool(pack_tabs(chat,editor))
        panel=chat if self.panel_open else self.sticker_panel(chat)
        if getattr(self.phone,"cast_only",False) is True:
            packs=pack_tabs(panel,self.chat(panel,clipped=True))
            if packs:return self.chat_pack(panel,packs,query,choose)
        cells,previews=self.sticker_results(panel,query)
        i=choose("stickers",[{} for _ in cells],previews)
        if i is None:return None
        # The full-screen search hides the original conversation. Close it,
        # recheck the source, and only reuse matching visual evidence.
        panel=self.close_search(self.read())
        cells,current=self.sticker_results(panel,query)
        if i>=len(current) or current[i]!=previews[i]:
            i=choose("stickers",[{} for _ in cells],current)
            if i is None:return None
        digest=hashlib.sha256(current[i]).hexdigest()
        def prepare():
            tree=self.read()
            ed,_=sticker_sheet(tree,query)
            if (sticker_cells(tree,ed)!=cells or self.phone.keyboard_visible() is not False
                    or self.phone.focused_component(PACKAGE)!=self.proof.component):raise TargetUnavailable
            l,t,r,b=cells[i]
            return lambda:self.phone.tap((l+r)//2,(t+b)//2)
        return Ready(dict(kind="sticker",preview=digest),prepare)

    def restore_sticker_chat(self):
        tree=self.close_search(self.read())
        if self.panel_open:
            self.chat(tree,clipped=True)
            native.leave_chat(self.phone,"xhs",tree)
            self.phone.pause(.85)
            self.panel_open=False
            return self.reopen()
        self.chat(tree)
        return tree

    def leave_sticker(self):
        tree=self.close_search(self.read())
        if self.proof.resolver(self.phone,tree)!=(self.item.account,self.item.contact):raise TargetUnavailable
        rows,editor=observed_rows(tree,self.item.name,XHS)
        if editor_busy(editor,XHS) and not focused_placeholder(editor,XHS):raise TargetUnavailable
        native.leave_chat(self.phone,"xhs",tree)
        self.phone.pause(.8)
        return rows

    def resolve(self,chat,plan,choose,excluded):
        if plan["kind"]=="sticker":return self.sticker(chat,plan["query"],choose)
        if plan["kind"] in ("note","video"):return self.public(chat,plan,choose,excluded)
        raise TargetUnavailable
