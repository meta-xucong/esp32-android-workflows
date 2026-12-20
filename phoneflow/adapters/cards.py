"""Bounded collection and re-location for scrollable two-column results."""

import re

from ..device.views import label, size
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


class SearchList:
    """Subclasses provide open_search(keyword) and cards(view)."""

    def __init__(self, phone, settings):
        self.phone = phone
        self.settings = settings
        self.visible = None
        self.position = 0

    def read_list(self):
        tree = self.phone.layout()
        self.width, self.height = size(tree)
        self.visible = {card["ref"]: (card, point)
                        for card, point in self.cards(tree, counters=self.phone.control.metrics)}

    def read_panel(self):
        tree = self.phone.layout()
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

    def search(self, ctx, *, keyword, screens, limit, sort="likes"):
        self.open_search(keyword)
        found = {}
        for index in range(screens):
            if index:
                self.scroll(1)
            self.read_list()
            for ref, (post, _) in self.visible.items():
                found[ref] = {**post, "screen": self.position, "keyword": keyword,
                              "search_screens": screens}
        posts = list(found.values())
        if sort == "likes":
            posts.sort(key=lambda p: p["likes"], reverse=True)
        selected = [dict(p, rank=i) for i, p in enumerate(posts[:limit], 1)]
        # Visit nearby notes together, while preserving the actual popularity rank.
        return {"items": selected, "visits": sorted(selected, key=lambda p: -p["screen"])}

    def select(self, ctx, target):
        post = ctx.item
        if not post or post["ref"] != target:
            raise NoteUnavailable
        if not self.position or ctx.attempt > 1:
            self.open_search(post["keyword"])
        # On the way back prefer the closest page. On recovery start at the top.
        direction = 1 if self.position <= post["screen"] else -1
        screens = post["search_screens"]
        if ctx.attempt > 1:
            screens = post.get("recovery_screens", screens)
        for _ in range(screens):
            if self.visible is None:
                self.read_list()
            if target in self.visible:
                _, point = self.visible[target]
                self.visible = None
                self.phone.tap(*point)
                self.phone.pause(0.8)
                return
            if not 1 <= self.position + direction <= screens:
                break
            self.scroll(direction)
        raise NoteUnavailable

    def address_post(self, target):
        """Find a specific author and title again, never use previously saved coordinates."""
        for attempt in range(2):
            self.open_search(target["keyword"])
            for screen in range(min(6, target["search_screens"])):
                if screen:
                    self.scroll(1)
                tree = self.phone.layout()
                self.width, self.height = size(tree)
                points = [point for post, point in self.cards(tree)
                          if all(post[k] == target[k] for k in ("ref", "author_name", "title"))]
                if points:
                    self.phone.tap(*unique(points))
                    self.phone.pause(.85)
                    return
        raise TargetUnavailable

    def back(self):
        self.phone.key("BACK")
        self.phone.pause(0.55)
