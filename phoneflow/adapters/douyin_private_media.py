"""Native Douyin media discovery. All physical effects use the bound HID controller."""
import hashlib
from .private_media_common import Ready,samples,review_pack

from ..device import hid_control
from ..device.android import LayoutUnavailable
from ..device.text_input import EditorUnavailable
from ..device.views import size,centre,bounds,label
from ..device.windows_ocr import pixels,region_jpeg
from ..publishing import TargetUnavailable,unique
from . import douyin_ui as ui, hid_navigation as hn, social_identity as native
from .douyin_live import Douyin, PACKAGE
from .douyin_interactions import folded_prefix,norm_title
from .forward import Forward,clickable
from .social_private_native import cls,rid,observed_rows,editor_busy,inbox_parts
from .social_private_view import DOUYIN

PLATFORM="douyin"


def _nodes(tree):
    return native.nodes(tree,PLATFORM)


def _button(tree,words,*,low=0,high=1):
    _,h=size(tree)
    return unique({centre(n) for n in _nodes(tree) if label(n) in words and clickable(n,PACKAGE)
                   and low*h<centre(n)[1]<high*h})


def _sticker_toolbar(tree,editor,words):
    # In recent builds the icon owns the accessible name while an
    # unlabelled button, sometimes separated by a frame, owns the tap.
    w,h=size(tree)
    y=centre(editor)[1]
    parents={c:p for p in tree.iter("node") for c in p.findall("node")}
    points=set()
    for icon in _nodes(tree):
        if label(icon) not in words or abs(centre(icon)[1]-y)>=.035*h:continue
        if clickable(icon,PACKAGE):
            points.add(centre(icon))
            continue
        if cls(icon)!="ImageView" or icon.get("enabled")=="false":continue
        btn=parents.get(icon)
        if btn is not None and cls(btn)=="FrameLayout" and len(btn)==1 and bounds(btn)==bounds(icon):
            if (btn.get("package")!=PACKAGE or label(btn) or btn.get("enabled")=="false"
                    or btn.get("clickable")=="true"):continue
            btn=parents.get(btn)
        if (btn is None or cls(btn)!="Button" or len(btn)!=1 or label(btn)
                or not clickable(btn,PACKAGE)):continue
        l,t,r,b=bounds(btn)
        x,a,u,z=bounds(icon)
        if (bounds(editor)[2]<=l<=x<u<=r<=w and 0<=t<=a<z<=b<=h and
                .05*w<r-l<.19*w and .66<(b-t)/(r-l)<1.5 and
                abs(centre(btn)[1]-y)<.025*h):points.add(centre(icon))
    return unique(points) if points else None


def pack_tabs(tree):
    """Named packs only, separate from saved items, interactive controls and emoji."""
    w,h=size(tree)
    bars=[v for v in _nodes(tree) if cls(v)=="RecyclerView" and rid(v)=="iyc"
          and bounds(v)[1]>.36*h and bounds(v)[2]-bounds(v)[0]>.6*w]
    if not bars:return []
    bar=unique(bars)
    tabs=[n for n in bar.iter("node") if cls(n)=="Button" and rid(n)=="1am" and clickable(n,PACKAGE)]
    marker=[i for i,n in enumerate(tabs) if label(n).removeprefix("已选中，")=="互动表情"]
    if len(marker)!=1:return []
    result=[]
    for tab in tabs[marker[0]+1:]:
        l,t,r,b=bounds(tab)
        name=label(tab).removeprefix("已选中，")
        if (not name or name in ("经典表情","自定义表情","收藏","添加表情","管理") or
                not 0<=l<r<=w or not .09*w<=r-l<=.22*w or
                abs(centre(tab)[1]-centre(bar)[1])>.025*h):continue
        result.append((name,centre(tab),tab.get("selected")=="true"))
    if len({k for k,_,_ in result})!=len(result):raise TargetUnavailable
    return result


def pack_cells(tree,pack):
    if [k for k,pt,on in pack_tabs(tree) if on]!=[pack]:raise TargetUnavailable
    w,h=size(tree)
    bar=unique(v for v in _nodes(tree) if cls(v)=="RecyclerView" and rid(v)=="iyc")
    grid=unique(v for v in _nodes(tree) if cls(v)=="RecyclerView" and rid(v)=="rjg"
                and bounds(v)[1]>=bounds(bar)[3] and bounds(v)[2]-bounds(v)[0]>.7*w)
    l,t,r,b=bounds(grid)
    cells=[]
    for cell in grid.findall("node"):
        if cls(cell)!="LinearLayout" or not clickable(cell,PACKAGE) or len(cell)!=2:continue
        frame,text=cell
        if cls(frame)!="FrameLayout" or len(frame)!=1 or cls(text)!="TextView" or rid(text)!="vu2":continue
        image=frame[0]
        if (cls(image)!="ImageView" or rid(image)!="h_k" or not label(text) or len(text) or len(image)
                or bounds(image)!=bounds(frame) or label(image) or label(frame)
                or label(cell) not in (label(text)+", 按钮",label(text)+"，按钮")
                or any(c.get("package")!=PACKAGE or c.get("enabled")=="false" or
                       len(bounds(c))!=4 or clickable(c,PACKAGE) for c in (text,image,frame))):continue
        x,y,u,z=bounds(cell)
        a,d,e,f=bounds(image)
        i,j,k,m=bounds(text)
        if (0<=l<=x==a<e==u<=r<=w and t<=y==d<f<=j<m<=z<=min(b,h) and x<=i<k<=u
                and .12*w<e-a<.30*w and .85<(f-d)/(e-a)<1.15):
            cells.append((bounds(cell),label(text)))
    if (len({v[0][0] for v in cells})<2 or
            any(max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])
                for i,(a,_) in enumerate(cells) for b,_ in cells[i+1:])):raise TargetUnavailable
    return sorted(cells,key=lambda v:(v[0][1],v[0][0]))


def _search_back(tree):
    w,h=size(tree)
    n=unique(n for n in _nodes(tree) if label(n)=="返回" and clickable(n,PACKAGE)
             and centre(n)[0]<.18*w and centre(n)[1]<.16*h)
    x,y=centre(n)
    l,t,r,b=bounds(n)
    return x+(r-l)//7,y+(b-t)//7


def _empty_inbox_search(tree,activity):
    """The inbox and public search icons can occupy the same screen region."""
    if not activity.endswith((".ImSearchActivity",".ImSearchActivityV2")):return None
    w,h=size(tree)
    ns=_nodes(tree)
    field=unique(n for n in ns if cls(n)=="EditText" and rid(n)=="et_search_kw")
    if (field.get("text") and field.get("showing-hint-text")!="true") or field.get("password")=="true":
        raise TargetUnavailable
    l,t,r,b=bounds(field)
    if not (0<=l<r<=w and 0<=t<b<=h*.2):raise TargetUnavailable
    return unique({centre(n) for n in ns if label(n)=="取消" and clickable(n,PACKAGE)
                   and centre(n)[0]>=r and t<centre(n)[1]<b})


def sticker_cells(tree,query):
    """Only complete native results belonging to this precise sticker search."""
    nodes=_nodes(tree)
    unique(n for n in nodes if rid(n)=="xkp" and label(n).strip()==query)
    grid=unique(n for n in nodes if rid(n)=="s_k" and cls(n)=="RecyclerView")
    l,t,r,b=bounds(grid)
    w,h=size(tree)
    cells=[]
    for n in grid.findall("node"):
        if cls(n)!="LinearLayout" or not clickable(n,PACKAGE):continue
        x,y,u,v=bounds(n)
        if (max(0,l)<=x<u<=min(w,r) and max(0,t)<=y<v<=min(h,b)
                and .09*w<u-x<.36*w and .7<(v-y)/(u-x)<1.35
                and any(label(c)=="图片表情" and rid(c)=="h_k" and c.get("package")==PACKAGE
                        for c in n.findall("node"))):
            cells.append((x,y,u,v))
    if not cells or len(set(cells))!=len(cells):raise TargetUnavailable
    return sorted(cells,key=lambda box:(box[1],box[0]))[:3]


def resume_sticker_sheet(phone,item,tree,query,guard):
    """Exit a stranded search only. The usual inbox path identifies the account and turn."""
    ns=_nodes(tree)
    fields=[n for n in ns if rid(n)=="xkp" and cls(n)=="EditText"]
    if not fields:return tree
    if (not query or label(unique(fields)).strip()!=query or not any(
            rid(n)=="s_k" and cls(n)=="RecyclerView" for n in ns)):
        raise TargetUnavailable
    guard()
    return Library(phone,item,None,None,guard).dismiss_sticker(tree)


def _samples(phone,tree,rects):
    return samples(phone,PACKAGE,tree,rects,pixels,region_jpeg)


def _frame_matches(post,target):
    title=post.get("title")
    expected=norm_title(target["title"])
    prefix=folded_prefix(title)
    return post.get("author_name")==target["author_name"] and bool(
        norm_title(title)==expected or prefix and expected.startswith(prefix))


class Library:
    def __init__(self,phone,item,proof,selected,guard):
        self.phone=phone
        self.item=item
        self.proof=proof
        self.selected=selected
        self.guard=guard
        self.hid=hid_control.controller(phone)
        if not self.hid or item.platform!=PLATFORM or self.hid.package!=PACKAGE:raise TargetUnavailable
        self.app=Douyin(phone,{})

    def read(self):
        # On animated sheets the read-only snapshot helper can time out.
        # Repeat the failed observation once, never its preceding action.
        try:return self.phone.layout()
        except LayoutUnavailable:
            self.guard()
            self.phone.pause(.45)
            return self.phone.layout()

    def check_chat(self,tree,*,clipped=False):
        from ..social_media_reply import signature,snapshot_offset
        if self.proof.resolver(self.phone,tree)!=(self.item.account,self.item.contact):raise TargetUnavailable
        rows,ed=observed_rows(tree,self.item.name,DOUYIN)
        if editor_busy(ed,DOUYIN):raise TargetUnavailable
        snapshot_offset(signature(rows),self.selected.snapshot,own_draft=clipped)

    def tap(self,pt,wait=.75):
        self.guard()
        self.phone.tap(*pt)
        self.phone.pause(wait)
        self.phone.require_focus(PACKAGE)
        return self.read()

    def search(self,chat,query):
        from ..social_private_once import go_inbox
        self.guard()
        self.check_chat(chat)
        tree=go_inbox(self.phone,self.item)
        self.phone._social_private=False
        for attempt in range(2):
            self.guard()
            self.phone.tap(*native.nav(tree,PLATFORM,"首页"))
            self.phone.pause(.75 if not attempt else 1.25)
            write,buttons=hn.search_writer(self.phone,PLATFORM,query)
            hn.open_target(self.phone,PLATFORM,"search")
            self.phone.pause(.85)
            try:
                write()
                break
            except (EditorUnavailable,LayoutUnavailable):
                if attempt:raise
                page=self.read()
                cancel=_empty_inbox_search(page,self.activity())
                if cancel is None:raise
                tree=self.tap(cancel)
                if not inbox_parts(tree,DOUYIN):raise TargetUnavailable
        if buttons:self.phone.tap(*buttons[0])
        else:self.phone.key("ENTER")
        self.phone.pause(1.8)
        self.app._video_tab_pending=True
        return self.app.address_tree(self.read())

    def page(self,tree):
        self.guard()
        if not list(self.app.cards(tree)):raise TargetUnavailable
        self.hid.run((hn.next_page(self.phone,PLATFORM),))
        self.phone.pause(.95)
        return self.read()

    def candidates(self,tree,query,page):
        rows=[]
        for card,pt in self.app.cards(tree):
            if (card.get("kind")!="video" or not card.get("author_name") or not card.get("title")
                    or not card.get("ref") or not self.app.cover_point(tree,card,pt)):
                continue
            rows.append({**card,"keyword":query,"search_screens":page})
        return [c for c in rows if sum(other["ref"]==c["ref"] for other in rows)==1][:10]

    def detail(self,target):
        # Re-address by the work identity after releasing the foreground for AI.
        tree=self.read()
        card,pt=unique((c,p) for c,p in self.app.cards(tree) if c["ref"]==target["ref"]
                       and c["title"]==target["title"] and c["author_name"]==target["author_name"])
        where=self.app.cover_point(tree,card,pt)
        if not where:raise TargetUnavailable
        return self.tap(where,1)

    def frames(self,target,tree):
        result=[]
        for i in range(3):
            if i:
                self.phone.pause(.8)
                tree=self.read()
            post,_=ui.feed(tree)
            if not _frame_matches(post,target):raise TargetUnavailable
            w,h=size(tree)
            result.extend(_samples(self.phone,tree,[(0,int(.08*h),w,int(.91*h))]))
        return result

    def activity(self):
        name=self.phone.focused_component(PACKAGE)[1]
        return name.decode("ascii","replace") if isinstance(name,bytes) else name

    def back_to_inbox(self):
        """Leave only recognized sheets and search pages. Never tap a recipient here."""
        self.guard()
        p=self.phone
        p._social_private=True
        tree=self.read()
        for _ in range(9):
            ns=_nodes(tree)
            activity=self.activity()
            cancel=_empty_inbox_search(tree,activity)
            if cancel is not None:
                pt=cancel
            elif any(rid(n)=="xky" for n in ns) and any(label(n) in {"分享","捎句话"} for n in ns):
                field=unique(n for n in ns if rid(n)=="xky")
                if bounds(field)[1]<size(tree)[1]*.12:raise TargetUnavailable
                pt=(size(tree)[0]//2,bounds(field)[1]//2)
            elif any(label(n)=="分享给" for n in ns):
                pt=_button(tree,{"取消"},low=.65)
            elif activity.endswith(("DetailActivity","SearchResultActivity","SearchActivity")):
                pt=_search_back(tree)
            elif activity.endswith("SplashActivity") and not any(cls(n)=="EditText" for n in ns):
                if inbox_parts(tree,DOUYIN):return tree
                tree=self.tap(native.nav(tree,PLATFORM,"消息"))
                if not inbox_parts(tree,DOUYIN):raise TargetUnavailable
                return tree
            else:raise TargetUnavailable
            tree=self.tap(pt)
        raise TargetUnavailable

    def reopen(self):
        from ..social_private_once import open_contact
        inbox=self.back_to_inbox()
        open_contact(self.phone,PLATFORM,self.item.name,inbox,swipe_budget=0)
        tree=self.read()
        self.check_chat(tree)
        return tree

    def video(self,chat,query,choose,excluded):
        tree=self.search(chat,query)
        for page in range(1,4):
            visible=[c for c in self.candidates(tree,query,page) if c["ref"] not in excluded]
            if visible:
                index=choose("videos",visible)
                if index is not None:
                    target=visible[index]
                    detail=self.detail(target)
                    frames=self.frames(target,detail)
                    if choose("frames",[target],frames)==0:
                        def prepare():
                            # Re-read the original turn after public browsing. A later
                            # message or a manual reply invalidates the old selection.
                            original=self.reopen()
                            results=self.search(original,query)
                            for i in range(1,4):
                                if any(c["ref"]==target["ref"] for c in self.candidates(results,query,i)):
                                    current=self.detail(target)
                                    return Forward(self.app,PLATFORM,PACKAGE).prepare_current_video(target,self.item.name,current)
                                if i<3:results=self.page(results)
                            raise TargetUnavailable
                        return Ready(dict(kind="video",work_ref=target["ref"],title=target["title"],
                                          author=target["author_name"]),prepare)
                    excluded.add(target["ref"])
                    tree=self.read()
                    if not _frame_matches(ui.feed(tree)[0],target):raise TargetUnavailable
                    tree=self.tap(_search_back(tree))
            if page<3 and list(self.app.cards(tree)):tree=self.page(tree)
            else:break
        return None

    def sticker_results(self,panel,query):
        tree=self.tap(_button(panel,{"搜索","搜索表情","搜索表情包","表情搜索"},low=.32))
        field=unique(n for n in _nodes(tree) if rid(n)=="xkp" and cls(n)=="EditText")
        if field.get("focused")!="true":
            tree=self.tap(centre(field),.45)
            field=unique(n for n in _nodes(tree) if rid(n)=="xkp" and cls(n)=="EditText")
        if field.get("text")!=query:
            if field.get("text") and field.get("showing-hint-text")!="true" and label(field) not in ("搜索","搜索表情","搜索表情包"):
                raise TargetUnavailable
            self.hid.prepare_text(query,PACKAGE)(verified_field=field)
        self.phone.pause(1.25)
        if self.phone.keyboard_visible():
            self.phone.key("ESCAPE")
            self.phone.pause(.6)
        tree=self.read()
        cells=sticker_cells(tree,query)
        return cells,_samples(self.phone,tree,cells)

    def sticker_panel(self,chat):
        for attempt in range(2):
            self.check_chat(chat,clipped=True)
            _,editor=observed_rows(chat,self.item.name,DOUYIN)
            if (getattr(self.phone,"cast_only",False) is True and pack_tabs(chat)
                    or any(label(n)=="表情搜索" and clickable(n,PACKAGE) for n in _nodes(chat))):
                return chat
            point=_sticker_toolbar(chat,editor,{"表情","表情包","打开表情面板"})
            if point:return self.tap(point)
            # The editor can appear before its toolbar during chat entry.
            if not attempt:
                self.guard()
                self.phone.pause(.5)
                chat=self.read()
        raise TargetUnavailable

    def chat_pack(self,panel,packs,query,choose):
        pack,pt,active=next((p for p in packs if p[2]),packs[0])
        if not active:panel=self.tap(pt)
        self.check_chat(panel,clipped=True)
        cells=pack_cells(panel,pack)
        def reidentify():
            tree=self.read()
            self.check_chat(tree,clipped=True)
            if self.phone.focused_component(PACKAGE)!=self.proof.component:raise TargetUnavailable
            return pack_cells(tree,pack)
        return review_pack(self.phone,cells,query,choose,
                           lambda rects:_samples(self.phone,panel,rects),reidentify)

    def sticker(self,chat,query,choose,excluded):
        panel=self.sticker_panel(chat)
        if getattr(self.phone,"cast_only",False) is True:
            packs=pack_tabs(panel)
            if packs:return self.chat_pack(panel,packs,query,choose)
        cells,previews=self.sticker_results(panel,query)
        n=choose("stickers",[{} for _ in cells],previews)
        if n is None:return None
        # The modal hides the entire chat tree. Collapse it to bind the
        # decision to the latest turn BEFORE consuming a submission grant.
        panel=self.restore_sticker_chat()
        cells,current=self.sticker_results(panel,query)
        if n>=len(current) or current[n]!=previews[n]:
            n=choose("stickers",[{} for _ in cells],current)
            if n is None:return None
        rect=cells[n]
        digest=hashlib.sha256(current[n]).hexdigest()
        def prepare():
            tree=self.read()
            if (sticker_cells(tree,query)!=cells or self.phone.keyboard_visible() is not False
                    or self.phone.focused_component(PACKAGE)!=self.proof.component):
                raise TargetUnavailable
            def commit():
                l,t,r,b=rect
                self.phone.tap((l+r)//2,(t+b)//2)
            return commit
        return Ready(dict(kind="sticker",preview=digest),prepare)

    def resolve(self,chat,plan,choose,excluded):
        return (self.video if plan["kind"]=="video" else self.sticker)(chat,plan["query"],choose,excluded)

    def dismiss_sticker(self,tree):
        ns=_nodes(tree)
        if not any(rid(n)=="xkp" for n in ns):return tree
        if self.phone.keyboard_visible():
            self.phone.key("ESCAPE");self.phone.pause(.6)
            tree=self.read();ns=_nodes(tree)
            if not any(rid(n)=="xkp" for n in ns):return tree
        w,h=size(tree)
        handles=[n for n in ns if rid(n)=="km+" and cls(n)=="View" and
                 .07*h<centre(n)[1]<.74*h and .4*w<centre(n)[0]<.6*w]
        if len(handles)==1:
            return self.tap((w//2,int(centre(handles[0])[1]*.58)))
        return self.tap(_button(tree,{"取消","关闭","返回"},low=.25))

    def restore_sticker_chat(self):
        tree=self.dismiss_sticker(self.read())
        self.check_chat(tree,clipped=True)
        return tree

    def leave_sticker(self):
        tree=self.dismiss_sticker(self.read())
        rows,ed=observed_rows(tree,self.item.name,DOUYIN)
        if not rows or editor_busy(ed,DOUYIN):raise TargetUnavailable
        if self.proof.resolver(self.phone,tree)!=(self.item.account,self.item.contact):raise TargetUnavailable
        native.leave_chat(self.phone,PLATFORM,tree)
        self.phone.pause(.75)
