"""Single-target Douyin actions. Only a durable, scoped request can run the returned operation."""
from functools import partial
import re

from ..device.text_input import prepare_text, write_in_editor
from ..device.views import bounds, centre, size, label
from ..publishing import TargetUnavailable, unique, comment_address, comment_addressable
from ..runner import Action
from . import douyin_ui as ui
from .composer import open_editor, reply_target
from .douyin_discovery import Discovery


def address(work_dir, run_id, post_ref, comment_id=None):
    """Resolve a local reference, never a rank, nickname, row number or saved screen point."""
    from .. import archive
    data = archive.snapshot(work_dir, run_id)["data"]
    post = unique(p for p in data["items"] if p["platform"] == "douyin" and p["ref"] == post_ref)
    fields = ("platform", "ref", "author_name", "author_ref", "title", "detail_title",
              "keyword", "search_screens", "origin")
    target = {k: post[k] for k in fields if k in post}
    check_target(target)
    args = {"target": target}
    if comment_id is not None:
        row = unique(r for r in data["rows"] if r["platform"] == "douyin"
                     and r["post_ref"] == post_ref and r.get("id") == comment_id)
        if not comment_addressable(row, target):
            raise TargetUnavailable
        args["comment_ref"] = comment_address(row)
    return args


def check_target(target):
    from .cards import addressable
    if not addressable(target) or target.get("platform")!="douyin":raise TargetUnavailable


def norm_title(value):
    return re.sub(r"\s+","",value or "")


def folded_prefix(value):
    # A literal 展开 suffix with an ellipsis is the only recognized collapsed form.
    match=re.fullmatch(r"(.+?)(?:\.{3}|…+)展开",norm_title(value))
    return match[1] if match and len(match[1])>=12 else None


def expanded_title_matches(value,expected):
    # Douyin's expanded description adds a separate publish-date suffix.
    # Remove only a delimited date, never an arbitrary tail or short prefix.
    value=re.sub(r"\s{2,}(?:(?:\d{4}年)?\d{1,2}月\d{1,2}日|\d{4}-\d{2}-\d{2})\s*$","",value or "")
    return norm_title(value)==norm_title(expected)


def _caption_node(tree,package,title):
    return unique(n for n in tree.iter("node") if n.get("package")==package and ui.rid(n)=="desc"
                  and n.get("clickable")=="true" and n.get("enabled")!="false" and len(bounds(n))==4
                  and label(n)==title)


def _recover_topic(phone,package,nodes,post):
    """One local correction if the caption opened its hashtag instead of the sheet."""
    topics=re.findall(r"#[^\s#]+",post["title"])
    unique(n for n in nodes if ui.rid(n)=="et_search_kw" and label(n) in topics)
    back=unique(n for n in nodes if ui.rid(n)=="b40" and label(n)=="返回"
                and n.get("clickable")=="true" and n.get("enabled")!="false" and len(bounds(n))==4)
    phone.tap(*centre(back));phone.pause(.8);phone.require_focus(package)
    restored=phone.layout()
    current,_=ui.feed(restored)
    if (current["author_name"]!=post["author_name"] or current["title"]!=post["title"]
            or len(re.split(r"[#@]",post["title"])[0].strip())<4):
        raise TargetUnavailable
    # Only the plain beginning, never the previously hit linked tag.
    l,t,r,b=bounds(_caption_node(restored,package,current["title"]))
    phone.tap(l+min((r-l)//8,round(size(restored)[0]*.05)),t+min((b-t)//3,round(size(restored)[0]*.03)))
    phone.pause(.5);phone.require_focus(package)
    return phone.layout()


def verify_detail(phone,package,target,tree):
    """Verify the exact caption, expanding a proven collapsed caption only if needed."""
    expected=target.get("detail_title") or target["title"]
    post,panel=ui.feed(tree)
    if not post["title"] or post["author_name"]!=target["author_name"]:raise TargetUnavailable
    if norm_title(post["title"])==norm_title(expected):return tree,panel
    prefix=folded_prefix(post["title"])
    if not prefix or not norm_title(expected).startswith(prefix):raise TargetUnavailable
    node=_caption_node(tree,package,post["title"])
    from ..device.hid_control import controller
    left,top,right,bottom=bounds(node)
    # The middle of a multi-line caption can be a live hashtag. Aim at
    # the trailing 展开 on the last line when controlling a physical pointer.
    offset=min((right-left)//6,(bottom-top)//2,round(size(tree)[0]*.047)) if controller(phone) else 0
    expand=(right-offset,bottom-min(offset,(bottom-top)//3)) if offset else centre(node)
    phone.tap(*expand);phone.pause(.45)
    phone.require_focus(package)
    expanded=phone.layout()
    nodes=[n for n in expanded.iter("node") if n.get("package")==package and label(n)]
    if offset and any(ui.rid(n)=="et_search_kw" and label(n).startswith("#") for n in nodes):
        expanded=_recover_topic(phone,package,nodes,post)
        nodes=[n for n in expanded.iter("node") if n.get("package")==package and label(n)]
    # Observed details overlay has author/description and recommended content.
    # It has no reaction buttons. Confirm the overlay before any Back.
    panels={"g6i":"g5k","g5a":"g4d"}
    authors=[n for n in nodes if ui.rid(n) in panels and label(n)==target["author_name"]]
    author=unique(authors)
    descriptions=[n for n in nodes if ui.rid(n)==panels[ui.rid(author)] and n.get("clickable")=="true"]
    if len(descriptions)!=1 or not any(label(n)=="相关推荐" for n in nodes):
        raise TargetUnavailable
    exact=expanded_title_matches(label(descriptions[0]),expected)
    from .hid_navigation import media_pause
    if controller(phone) and ui.rid(author)=="g5a":
        # The expanded caption lives on a sheet. Escape on a physical keyboard
        # may only change keyboard focus. Dismiss on the blank scrim above it.
        w,h=size(expanded)
        sheet=unique(n for n in expanded.iter('node') if n.get("package")==package and ui.rid(n)=="glp"
                     and len(bounds(n))==4 and .22*h<bounds(n)[1]<.80*h
                     and author in n.iter('node') and descriptions[0] in n.iter('node'))
        phone.tap(w//2,round(bounds(sheet)[1]*.67))
        phone.pause(.65);phone.require_focus(package)
    else:
        phone.key("BACK");phone.pause(.4);phone.require_focus(package);media_pause(phone,package);phone.pause(.35)
    restored=phone.layout()
    current,panel=ui.feed(restored)
    if not exact or current["author_name"]!=target["author_name"] or not (
            norm_title(current["title"])==norm_title(expected) or folded_prefix(current["title"])==prefix):
        raise TargetUnavailable
    return restored,panel


def reaction(tree, package, kind):
    """Positive transitions only. Never toggle an active, ambiguous or unknown control."""
    width, height = size(tree)
    inactive = {"like": ("未点赞，喜欢", "未点赞,喜欢"),
                "favorite": ("未选中，收藏", "未选中,收藏", "未收藏，收藏")}[kind]
    candidates = []
    for node in tree.iter("node"):
        desc = node.get("content-desc", "")
        if (node.get("package") != package or node.get("clickable") != "true"
                or node.get("enabled") == "false" or len(bounds(node)) != 4):
            continue
        x, y = centre(node)
        if not (.74 * width < x < width and .12 * height < y < .93 * height):
            continue
        if ("喜欢" if kind == "like" else "收藏") in desc:
            candidates.append((node, desc, (x, y)))
    node, desc, point = unique(candidates)
    if (not desc.startswith(inactive) or not desc.endswith("按钮")
            or node.get("selected") == "true" or node.get("checked") == "true"):
        raise TargetUnavailable
    return point


class Interactions:
    def __init__(self, app, package):
        self.app, self.package, self.phone = app, package, app.phone

    def registry(self):
        return {
            "douyin.prepare_comment": Action(self.comment, device=True, publish=True, draft=True),
            "douyin.prepare_reply": Action(self.reply, device=True, publish=True, draft=True),
            **{"douyin." + kind: Action(partial(self.react, kind=kind), device=True, publish=True)
               for kind in ("like", "favorite")},
        }

    def detail(self, target):
        check_target(target)
        if target.get("origin") == "creator":
            tree = Discovery(self.app).locate(target)
        else:
            self.app.address_post(target)
            self.app.pause_video()
            tree = self.phone.layout()
        return verify_detail(self.phone,self.package,target,tree)

    def react(self, ctx, *, kind, target):
        tree, _ = self.detail(target)
        reaction(tree, self.package, kind)
        def dispatch():
            self.phone.require_focus(self.package)
            current,_=verify_detail(self.phone,self.package,target,self.phone.layout())
            self.phone.tap(*reaction(current,self.package,kind))
        return dispatch

    def comment(self, ctx, *, target, text):
        return self.prepare(target, text, None)

    def reply(self, ctx, *, target, text, comment_ref):
        check_target(target)
        if not comment_addressable(comment_ref, target):
            raise TargetUnavailable
        return self.prepare(target, text, comment_ref)

    def prepare(self, target, text, reply):
        write = prepare_text(self.phone, self.package, text)
        detail, panel = self.detail(target)
        if not panel:
            raise TargetUnavailable
        from ..device.hid_clearance import safe_point
        self.phone.tap(*safe_point(self.phone,detail,self.package,panel))
        self.phone.pause(.8)
        tree = self.phone.layout()
        self.app.width, self.app.height = size(tree)
        if reply is None:
            point, name = self.app.empty_comment(tree)
        else:
            point, name = self.find_reply(tree, target["ref"], reply)
        field = open_editor(self.phone, self.package, None, point, reply=reply is not None, name=name)
        # The runner reserves the request before typing. There is no submit path here.
        return lambda: write_in_editor(self.phone, write, field)

    def find_reply(self, tree, ref, reply):
        expanded = False
        for page in range(min(6, reply.get("screen", 1))):
            if page:
                self.app.scroll_panel()
                tree = self.app.read_panel()
            entries, folds = ui.discussion(tree, ref)
            root = reply.get("thread_ref")
            if not any(r["id"] == reply["id"] for r, _, _ in entries) and reply.get("depth") and not expanded:
                points = [p for key, p in folds if key == root]
                if points:
                    expanded = True
                    self.phone.tap(*unique(points))
                    self.phone.pause(.65)
                    entries, _ = ui.discussion(self.app.read_panel(), ref)
            if any(r["id"] == reply["id"] for r, _, _ in entries):
                point, name = reply_target(entries, reply)
                if reply.get("commenter_name", name) != name:
                    raise TargetUnavailable
                return point, name
        raise TargetUnavailable
