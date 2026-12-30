"""Bounded collection and re-location for scrollable two-column results."""

import re

from ..device.views import bounds, label, reference, size
from ..device.android import LayoutUnavailable
from ..publishing import TargetUnavailable, unique


BADGES = {"广告": "ad", "赞助": "ad", "直播": "live", "直播中": "live", "正在直播": "live"}
FOLDED = re.compile(r"(?:展开|查看)\s*(?:更多|剩余)?\s*(?:\d+\s*条?)?\s*回复")


def excluded_card(container, counters):
    for node in container.iter("node"):
        for field in ("text", "content-desc"):
            kind = BADGES.get(node.get(field, "").strip())
            if kind:
                if counters is not None:
                    counters[kind + "_badges"] += 1
                return True
    return False


class NoteUnavailable(Exception):
    pass


class AmbiguousNote(NoteUnavailable):
    pass


def sample(rows, threads):
    """Offline fixtures flag initially collapsed discussions by their root reference."""
    opened = set()
    for row in rows:
        root = row.get("collapsed_under")
        if root:
            if root not in opened and len(opened) >= threads:
                continue
            opened.add(root)
        yield {key: value for key, value in row.items() if key != "collapsed_under"}


def identities(platform, author, title, legacy_length):
    normalized = " ".join(title.split())
    legacy = reference(author, re.sub(r"\s+", "", title)[:legacy_length])
    return {"ref": "v2-" + reference(platform, author, normalized), "legacy_ref": legacy}


def addressable(target):
    """One capability contract shared by the console and device interaction."""
    if not isinstance(target,dict) or target.get("platform") not in {"xhs","douyin"}:return False
    if not all(isinstance(target.get(k),str) and target[k].strip() for k in ("ref","title","author_name")):return False
    screens=target.get("search_screens")
    if type(screens) is not int or screens<1:return False
    # Creator-profile discovery has a stronger public account ID, not a keyword.
    field="author_ref" if target.get("platform")=="douyin" and target.get("origin")=="creator" else "keyword"
    return isinstance(target.get(field),str) and bool(target[field].strip())


def exact(card, target):
    return (target["ref"] in (card["ref"], card.get("legacy_ref"))
            and all(card[k] == target.get(k) for k in ("title", "author_name")))


class SearchList:
    """Subclasses provide open_search(keyword) and cards(view)."""

    @staticmethod
    def same_public_card(card,post):
        return card["ref"]==post["ref"] and exact(card,post)

    def __init__(self, phone, settings):
        self.phone = phone
        self.settings = settings
        self.visible = None
        self.position = 0

    package = None

    def result_sort(self,tree):
        """Only adapters with a known reversible sort control opt in."""
        return None

    def alternate_card(self,tree,post):
        """An alternate safe spot in the same exact card, never another result."""
        matches=[(card,point) for card,point in self.cards(tree) if card["ref"]==post["ref"]]
        if len(matches)!=1 or not exact(matches[0][0],post):return None
        return self.cover_point(tree,post,matches[0][1],alternate=True)

    def cover_point(self,tree,post,point,*,alternate=False):
        """Allow physical mouse travel error around a card's non-interactive cover."""
        width,height=size(tree)
        from ..device.hid_clearance import margin
        from ..device.hid_control import controller
        physical=controller(self.phone)
        ex,ey=margin(physical.link.get("pointer",{}) if physical else {},width,height)
        x,y=point
        points=set()
        for tile in tree.iter("node"):
            if (tile.get("package")!=self.package or tile.get("clickable")!="true"
                    or tile.get("enabled")=="false" or tile.get("visible-to-user")=="false"
                    or len(bounds(tile))!=4 or excluded_card(tile,None)):continue
            l,t,r,b=bounds(tile)
            if not (l<=x<=r and t<y<=b and .35*width<r-l<.60*width):continue
            titles=[bounds(n) for n in tile.iter("node") if label(n)==post["title"] and len(bounds(n))==4]
            if len(titles)!=1 or not titles[0][1]<=y<=titles[0][3]:continue
            start,end=max(t,int(height*.16)),min(titles[0][1],int(height*.90))
            if end-start<height*.12:continue
            cx=(l+r)//2
            cy=start+int((end-start)*(.39 if alternate else .55))
            dx,dy=max(round(width*.075),ex),max(round(height*.04),ey)
            if not (l+dx<cx<r-dx and start+dy<cy<end-dy):continue
            def cover(n):
                # Some result grids expose the entire media surface as its
                # own view. Its descendants still take part in exclusion.
                a,top,c,bottom=bounds(n)
                return (n.get("package")==self.package and not label(n)
                        and n.get("class","").split(".")[-1] in ("View","ImageView","TextureView")
                        and n.get("enabled")!="false" and n.get("visible-to-user")!="false"
                        and abs(a-l)<=.03*(r-l) and abs(c-r)<=.03*(r-l)
                        and abs(top-t)<=.04*(b-t) and bottom<=titles[0][1]
                        and bottom-top>=.75*(titles[0][1]-t))
            children=[bounds(n) for n in tile.iter("node") if n is not tile and len(bounds(n))==4
                      and not cover(n)
                      and (n.get("clickable")=="true" or n.get("class","").endswith("Button")
                           or re.match(r"^(?:已|未|取消)?(?:点赞|收藏|喜欢|关注|转发|购买|分享)",label(n)))]
            if not any(a-dx<=cx<=c+dx and top-dy<=cy<=bottom+dy for a,top,c,bottom in children):
                points.add((cx,cy))
        return next(iter(points)) if len(points)==1 else None

    def require_view(self, tree):
        # Existing business read: inspect the hierarchy already received.
        # An interruption can return a different app's UI without raising ADB.
        roots = [n.get("package") for n in tree.findall("node") if n.get("package")]
        if self.package and roots and self.package not in roots:
            self.visible,self.position=None,0
            raise LayoutUnavailable
        from ..device.hid_control import controller, DialogInterrupted
        from ..device.human_priority import APPS
        hid=controller(self.phone)
        if (hid and hid.recover_screen
                and self.package in (APPS["xhs"],APPS["douyin"])
                and hid.interrupted_view(tree,self.package)):
            name="xhs" if self.package==APPS["xhs"] else "douyin"
            error=DialogInterrupted(tree)
            if not hid.recover_screen(name+".read_list",error):
                raise error
            tree=self.phone.layout()
            root=tree.find("node")
            if (root is None or root.get("package")!=self.package
                    or hid.interrupted_view(tree,self.package)):
                raise LayoutUnavailable
        if self.package and hasattr(self, "check_view"):
            self.check_view(tree)
        return tree

    def read_list(self):
        self.visible = None
        tree = self.require_view(self.phone.layout())
        from ..device.hid_control import controller, DialogInterrupted
        hid=controller(self.phone)
        if (hid and not hid.recover_screen and
                (getattr(self.phone,"_hid_modal_hint",False) is True or hid.interrupted_view(tree,self.package))):
            raise DialogInterrupted(tree)
        tree = self.require_view(self.address_tree(tree))
        self.parse_visible(tree)
        return tree

    def parse_visible(self,tree):
        """Extract the same filtered candidate set from an existing public observation."""
        self.width, self.height = size(tree)
        metrics = self.phone.control.metrics
        self.visible, self.ambiguous, self.legacy = {}, set(), {}
        from ..device.hid_control import controller
        physical=controller(self.phone) is not None
        for card, point in self.cards(tree, counters=metrics):
            key = card["ref"]
            if old := card.get("legacy_ref"):
                self.legacy.setdefault(old, []).append(key)
            if key in self.visible:
                self.ambiguous.add(key)
            self.visible[key] = card, self.cover_point(tree,card,point) if physical else point
        for key in self.ambiguous:
            self.visible.pop(key)
        if physical:
            self.visible={key:entry for key,entry in self.visible.items() if entry[1] is not None}
        if self.ambiguous:
            metrics["ambiguous_cards"] += len(self.ambiguous)

    def read_panel(self):
        tree = self.require_view(self.phone.layout())
        metrics = self.phone.control.metrics
        metrics["comment_screens"] += 1
        for node in tree.iter("node"):
            if FOLDED.fullmatch(label(node)):
                metrics["folded_labels"] += 1
        return tree

    def scroll(self, direction):
        start, end = (0.82, 0.36) if direction > 0 else (0.36, 0.82)
        x = int(self.width * 0.66)
        self.visible = None
        from .hid_navigation import scroll_list
        scroll_list(self.phone,(x,self.height*start,x,self.height*end,540),direction)
        self.position += direction
        self.phone.pause(0.65)

    def rank(self, posts, sort):
        if sort == "likes":
            posts.sort(key=lambda p: p["likes"], reverse=True)
        return posts

    def search(self, ctx, *, keyword, screens, limit, sort="likes", **filters):
        self.open_search(keyword)
        found, conflicts = {}, set()
        for index in range(screens):
            if index:
                self.scroll(1)
            self.read_list()
            conflicts.update(self.ambiguous)
            for ref, (post, _) in self.visible.items():
                found[ref] = {**post, "screen": self.position, "keyword": keyword,
                              "search_screens": screens}
        posts = [p for key, p in found.items() if key not in conflicts]
        posts = self.rank(posts, sort, **filters)
        selected = [dict(p, rank=i) for i, p in enumerate(posts[:limit], 1)]
        # Visit nearby notes together, while preserving the actual popularity rank.
        return {"items": selected, "visits": sorted(selected, key=lambda p: -p["screen"])}

    def select(self, ctx, target, *, lookup=None):
        post = ctx.item
        if not post or post["ref"] != target:
            raise NoteUnavailable
        if lookup or not self.position or ctx.attempt > 1:
            self.open_search(lookup or post["keyword"])
        # On the way back prefer the closest page. On recovery start at the top.
        direction = 1 if self.position <= post["screen"] else -1
        screens = post["search_screens"]
        if ctx.attempt > 1:
            screens = post.get("recovery_screens", screens)
        for _ in range(screens):
            if self.visible is None:
                self.read_list()
            keys = self.legacy.get(target, [])
            if target in self.ambiguous or len(keys) > 1:
                self.phone.control.metrics["ambiguous_targets"] += 1
                raise AmbiguousNote
            key = keys[0] if keys else target
            if key in self.visible and (
                    exact(self.visible[key][0], post) if keys or lookup or all(post.get(k) for k in ("title","author_name"))
                    else key == target):
                _, point = self.visible[key]
                self.phone.control.metrics["retry_hits" if ctx.attempt > 1 else "first_hits"] += 1
                self.visible = None
                self.phone.tap(*point)
                self.phone.pause(0.8)
                return
            if not 1 <= self.position + direction <= screens:
                break
            self.scroll(direction)
        raise NoteUnavailable

    def address_tree(self,tree):
        return tree

    def address_post(self, target, *, recovery_keyword=None):
        """Find a specific author and title again, never use previously saved coordinates."""
        keyword = target["keyword"]
        for lookup in dict.fromkeys((keyword, recovery_keyword or keyword)):
            self.open_search(lookup)
            budget = target["search_screens"] if lookup == keyword else max(3, target["search_screens"])
            for screen in range(min(10, budget)):
                if screen:
                    self.scroll(1)
                tree = self.require_view(self.address_tree(self.require_view(self.phone.layout())))
                self.width, self.height = size(tree)
                candidates = [(post, point) for post, point in self.cards(tree)
                              if target["ref"] in (post["ref"], post.get("legacy_ref"))]
                if len(candidates) > 1:
                    raise TargetUnavailable
                points = [point for post, point in candidates if exact(post, target)]
                if points:
                    point=unique(points)
                    from ..device.hid_control import controller
                    if controller(self.phone):
                        point=self.cover_point(tree,target,point)
                        if not point:raise TargetUnavailable
                    self.phone.tap(*point)
                    self.phone.pause(.85)
                    return
        raise TargetUnavailable

    def back(self):
        from ..device.hid_control import HidUnavailable,controller
        try:self.phone.key("BACK")
        except HidUnavailable as exc:
            if not controller(self.phone) or str(exc)!="consumer_unavailable":raise
            from ..assistant.visual_interruptions import leave_without_consumer
            leave_without_consumer(self.phone,self.package)
        self.phone.pause(0.55)
