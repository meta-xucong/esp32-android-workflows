"""Bounded search and navigation on a single connected device."""

from urllib.parse import quote

from ..device.android import LayoutUnavailable
from ..runner import Action
from ..device.views import centre, label
from ..publishing import TargetUnavailable, unique
from .composer import Composer, reply_target, title_matches
from .cards import SearchList
from . import xhs_ui as ui

PACKAGE = "com.xingin.xhs"
HINTS = {"说点什么...", "说点什么…", "留下你的想法吧", "友善的人总是带着善意"}


class Xiaohongshu(SearchList):
    cards = staticmethod(ui.cards)

    def registry(self):
        return {
            **Composer(self, "xhs", PACKAGE, HINTS).registry(),
            "xhs.search": Action(self.search, "items", device=True),
            "xhs.comments": Action(self.comments, device=True),
            "xhs.author": Action(self.author, "authors", device=True),
            "xhs.review": Action(self.review, "notes", device=True),
        }

    def comment_entry(self, target, reply):
        tree = self.phone.layout()
        profile, panel, _, video = ui.detail(tree, target["author_name"])
        nodes = [n for n in tree.iter("node") if n.get("package") == PACKAGE and label(n)]
        if not profile or not panel or not any(label(n) == target["author_name"] for n in nodes):
            raise TargetUnavailable
        if not any(title_matches(target["title"], label(n)) for n in nodes
                   if (not video and centre(n)[1] < self.height * .85)
                   or n.get("resource-id", "").endswith("/noteContentText")):
            raise TargetUnavailable
        if reply is not None:
            self.phone.tap(*panel)
            self.phone.pause(.8)
            rows = ui.comment_targets(self.phone.layout(), target["ref"])
            return reply_target(rows, reply)
        return unique(centre(n) for n in nodes if label(n) in HINTS
                      and centre(n)[1] > self.height * .85 and centre(n)[0] < self.width * .5), None

    def open_search(self, keyword):
        self.visible = None
        self.position = 1
        url = "xhsdiscover://search/result?keyword=" + quote(keyword, safe="")
        self.phone.start("-a", "android.intent.action.VIEW", "-d", url, "-p", "com.xingin.xhs")
        self.phone.pause(self.settings.get("search_wait_s", 1.6))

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
            # An image-only first screen can precede readable comments. Spend at
            # most one more of the requested screens without tapping the panel again.
            if page == 0 and not records and total:
                continue
            if len(records) == before or (total and len(records) >= total):
                break
        if video:
            self.back()
        return list(records.values())

    def collect(self, ctx, target, screens, include_author):
        self.select(ctx, target)
        profile, panel, total, video = ui.detail(self.phone.layout(), ctx.item["author_name"])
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
