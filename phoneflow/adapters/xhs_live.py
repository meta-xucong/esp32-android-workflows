"""Bounded search and navigation on a single connected device."""

from urllib.parse import quote

from ..device.android import LayoutUnavailable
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
        return {
            "xhs.search": Action(self.search, "items", device=True),
            "xhs.comments": Action(self.comments, device=True),
            "xhs.author": Action(self.author, "authors", device=True),
            "xhs.review": Action(self.review, "notes", device=True),
        }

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

    def open_note(self, ctx, target):
        post = ctx.item
        if not post or post["ref"] != target:
            raise NoteUnavailable
        if not self.position or ctx.attempt > 1:
            self.open_search(post["keyword"])
        # On the way back prefer the closest page. On recovery start at the top.
        direction = 1 if self.position <= post["screen"] else -1
        for _ in range(post["search_screens"]):
            if self.visible is None:
                self.read_list()
            if target in self.visible:
                _, point = self.visible[target]
                self.visible = None
                self.phone.tap(*point)
                self.phone.pause(0.8)
                return ui.detail(self.phone.layout(), post["author_name"])
            if not 1 <= self.position + direction <= post["search_screens"]:
                break
            self.scroll(direction)
        raise NoteUnavailable

    def back(self):
        self.phone.key("BACK")
        self.phone.pause(0.55)

    def read_profile(self, point):
        if point is None:
            return None
        self.phone.tap(*point)
        self.phone.pause(0.75)
        try:
            account = ui.public_id(self.phone.layout())
        except LayoutUnavailable:
            account = None
        self.back()
        return account

    def read_comments(self, post, panel, total, video, screens):
        if total == 0 or not screens:
            return []
        if not panel:
            raise LayoutUnavailable
        self.phone.tap(*panel)
        self.phone.pause(0.75)
        records = {}
        for page in range(screens):
            if page:
                x = int(self.width * 0.62)
                end = 0.51 if video else 0.32
                self.phone.swipe(x, self.height * 0.82, x, self.height * end, 600)
                self.phone.pause(0.6)
            tree = self.phone.layout()
            before = len(records)
            for row in ui.comments(tree, post["ref"]):
                records.setdefault(row["id"], row)
            if len(records) == before or (total and len(records) >= total):
                break
        if video:
            self.back()
        return list(records.values())

    def collect(self, ctx, target, screens, include_author):
        profile, panel, total, video = self.open_note(ctx, target)
        if not profile and not panel:
            raise LayoutUnavailable
        account = self.read_profile(profile) if include_author else None
        rows = self.read_comments(ctx.item, panel, total, video, screens)
        self.back()
        return {**ctx.item, "author_ref": account, "comments_total": total,
                "kind": "video" if video else "note", "comments": rows}

    def review(self, ctx, *, target, screens):
        return {"notes": [self.collect(ctx, target, screens, True)]}

    def comments(self, ctx, *, target, screens):
        return {"rows": self.collect(ctx, target, screens, False)["comments"]}

    def author(self, ctx, *, target):
        note = self.collect(ctx, target, 0, True)
        author = {"name": note["author_name"], "author_ref": note["author_ref"]}
        return {"author": author, "authors": [author]}
