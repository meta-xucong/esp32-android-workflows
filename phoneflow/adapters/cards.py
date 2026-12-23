"""Bounded collection and re-location for scrollable two-column results."""

import re

from ..device.views import label, reference, size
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

    def __init__(self, phone, settings):
        self.phone = phone
        self.settings = settings
        self.visible = None
        self.position = 0

    package = None

    def require_view(self, tree):
        # Existing business read: inspect the hierarchy already received.
        # An interruption can return a different app's UI without raising ADB.
        roots = [n.get("package") for n in tree.findall("node") if n.get("package")]
        if self.package and roots and self.package not in roots:
            self.visible,self.position=None,0
            raise LayoutUnavailable
        if self.package and hasattr(self, "check_view"):
            self.check_view(tree)
        return tree

    def read_list(self):
        self.visible = None
        tree = self.require_view(self.phone.layout())
        tree = self.require_view(self.address_tree(tree))
        self.width, self.height = size(tree)
        metrics = self.phone.control.metrics
        self.visible, self.ambiguous, self.legacy = {}, set(), {}
        for card, point in self.cards(tree, counters=metrics):
            key = card["ref"]
            if old := card.get("legacy_ref"):
                self.legacy.setdefault(old, []).append(key)
            if key in self.visible:
                self.ambiguous.add(key)
            self.visible[key] = card, point
        for key in self.ambiguous:
            self.visible.pop(key)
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
        self.phone.swipe(x, self.height * start, x, self.height * end, 540)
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
            for screen in range(min(6, budget)):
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
                    self.phone.tap(*unique(points))
                    self.phone.pause(.85)
                    return
        raise TargetUnavailable

    def back(self):
        self.phone.key("BACK")
        self.phone.pause(0.55)
