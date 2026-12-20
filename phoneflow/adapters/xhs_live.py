"""Bounded search and navigation on a single connected device."""

from urllib.parse import quote

from ..runner import Action
from . import xhs_ui as ui


class NoteUnavailable(Exception):
    pass


class Xiaohongshu:
    def __init__(self, phone, settings):
        self.phone = phone
        self.settings = settings
        self.visible = None
        self.position = 0

    def registry(self):
        return {"xhs.search": Action(self.search, "items", device=True)}

    def open_search(self, keyword):
        self.visible = None
        self.position = 1
        url = "xhsdiscover://search/result?keyword=" + quote(keyword, safe="")
        self.phone.start("-a", "android.intent.action.VIEW", "-d", url, "-p", "com.xingin.xhs")
        self.phone.pause(self.settings.get("search_wait_s", 1.6))

    def read_list(self):
        tree = self.phone.layout()
        self.width, self.height = ui.size(tree)
        self.visible = {card["ref"]: (card, point) for card, point in ui.cards(tree)}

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
