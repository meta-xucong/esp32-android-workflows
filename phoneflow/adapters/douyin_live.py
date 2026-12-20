"""Bounded Douyin browsing, search and public text sampling on Android."""

import time
from urllib.parse import quote

from ..device.android import LayoutUnavailable
from ..device.commands import CommandError, CommandTimeout, DeviceOffline
from ..runner import Action
from ..device.views import centre, label
from ..publishing import TargetUnavailable, unique
from .composer import Composer, reply_target, title_matches
from . import douyin_ui as ui
from .cards import NoteUnavailable, SearchList

PACKAGE = "com.ss.android.ugc.aweme"


class Douyin(SearchList):
    cards = staticmethod(ui.cards)

    def registry(self):
        return {
            **Composer(self, "douyin", PACKAGE, None).registry(),
            "douyin.browse": Action(self.browse, "items", device=True, retry_safe=False),
            "douyin.search": Action(self.search, "items", device=True),
            "douyin.comments": Action(self.comments, device=True),
            "douyin.review": Action(self.review, "notes", device=True),
            "douyin.author": Action(self.author, "authors", device=True),
        }

    def comment_panel(self, target):
        self.pause_video()
        detail, panel = ui.feed(self.phone.layout())
        if (not panel or detail["author_name"] != target["author_name"]
                or not title_matches(target["title"], detail["title"])):
            raise TargetUnavailable
        self.phone.tap(*panel)
        self.phone.pause(.8)
        return self.phone.layout()

    def reply_rows(self, target):
        return ui.comment_targets(self.comment_panel(target), target["ref"])

    def comment_entry(self, target, reply):
        if reply is not None:
            return reply_target(self.reply_rows(target), reply)
        tree = self.comment_panel(target)
        point = unique(centre(n) for n in tree.iter("node") if n.get("package") == PACKAGE
                       and n.get("class", "").endswith("EditText") and not label(n).startswith("回复")
                       and n.get("clickable") == "true" and n.get("focused") == "false"
                       and centre(n)[1] > self.height * .8)
        return point, None

    def open_search(self, keyword):
        self.visible = None
        self.position = 1
        url = "snssdk1128://search/result?keyword=" + quote(keyword, safe="") + "&type=video"
        self.phone.start("-a", "android.intent.action.VIEW", "-d", url, "-p", PACKAGE)
        self.phone.pause(self.settings.get("search_wait_s", 1.8))

    def pause_video(self):
        # Continuously updating playback prevents Android from returning a UI tree.
        self.phone.tap(*self.settings.get("pause_point", [450, 760]))
        self.phone.pause(0.45)

    def read_feed(self, end):
        # Touching a live preview can enter the stream. Send a media key rather
        # than tapping whatever the recommendation feed happens to contain.
        self.phone.key("MEDIA_PAUSE")
        self.phone.pause(0.45)
        try:
            return ui.feed(self.phone.layout(timeout=5))
        except (LayoutUnavailable, CommandTimeout):
            if time.monotonic() >= end or not self.settings.get("ocr_on_error", True):
                raise
            try:
                post = ui.caption(self.phone.recover_text(PACKAGE, (0, 0.62, 0.82, 0.31)))
            except DeviceOffline:
                raise
            except (OSError, ValueError, RuntimeError, CommandError):
                post = None
            if not post:
                raise LayoutUnavailable
            return post, None

    def open_feed(self):
        self.visible, self.position = None, 0
        self.phone.start("-a", "android.intent.action.VIEW", "-d", "snssdk1128://feed", "-p", PACKAGE)
        self.phone.pause(self.settings.get("launch_wait_s", 1.8))

    def browse(self, ctx, *, count, match="", dwell_ms=1000, seconds=0, comment_screens=0):
        limit = min(count, self.settings.get("browse_limit", 20))
        if limit <= 0:
            return {"items": [], "visited": 0, "unread": 0}
        self.open_feed()
        swipe = self.settings.get("swipe", [500, 1450, 500, 480])
        end = time.monotonic() + seconds if seconds > 0 else float("inf")
        visited, matches, unread = 0, {}, 0
        for index in range(limit):
            if time.monotonic() >= end:
                break
            if index:
                self.phone.swipe(*swipe, duration_ms=300)
            visited += 1
            self.phone.pause(max(0, min(dwell_ms / 1000, end - time.monotonic())))
            if not match:
                continue
            try:
                post, panel = self.read_feed(end)
            except (LayoutUnavailable, CommandTimeout):
                unread += 1
                continue
            if not post["title"]:
                unread += 1
            elif match.casefold() in post["title"].casefold():
                # A feed can reorder between steps. Collect requested comments on this visit.
                if comment_screens:
                    try:
                        post["comments"] = self.read_comments(post, panel, comment_screens)
                    except (LayoutUnavailable, CommandTimeout):
                        post.update(comments=[], gap="comment_panel_unavailable")
                        unread += 1
                        if panel and index + 1 < limit and time.monotonic() < end:
                            self.open_feed()
                matches[post["ref"]] = post
        return {"items": list(matches.values()), "visited": visited, "unread": unread}

    def read_comments(self, post, panel, screens):
        if not screens or post.get("comments_total") == 0:
            return []
        if not panel:
            raise LayoutUnavailable
        self.phone.tap(*panel)
        self.phone.pause(0.8)
        records = {}
        for page in range(screens):
            if page:
                x = int(self.width * 0.54)
                self.phone.swipe(x, self.height * 0.82, x, self.height * 0.50, 600)
                self.phone.pause(0.65)
            tree = self.read_panel()
            self.width, self.height = ui.size(tree)
            before = len(records)
            for row in ui.comments(tree, post["ref"]):
                if row["id"] in records:
                    self.phone.control.metrics["comment_overlap"] += 1
                    continue
                records[row["id"]] = {**row, "author_name": post.get("author_name"),
                                      "post_title": post.get("title")}
            if page == 0 and not records and post.get("comments_total"):
                continue
            if before == len(records) or (post.get("comments_total")
                                           and len(records) >= post["comments_total"]):
                break
        self.back()
        return list(records.values())

    def collect(self, ctx, target, screens, include_author):
        if ctx.item and ctx.item["ref"] == target and "comments" in ctx.item:
            return ctx.item
        if not ctx.item or "keyword" not in ctx.item:
            raise NoteUnavailable
        self.select(ctx, target)
        self.pause_video()
        tree = self.phone.layout()
        detail, panel = ui.feed(tree)
        post = {**ctx.item, "comments_total": detail["comments_total"]}
        if detail["author_name"]:
            post["author_name"] = detail["author_name"]
        if include_author:
            profile = ui.profile_link(tree)
            if profile:
                self.phone.tap(*profile)
                self.phone.pause(0.9)
                try:
                    post["author_ref"] = ui.public_id(self.phone.layout())
                except (LayoutUnavailable, CommandTimeout):
                    post["author_ref"] = None
                self.back()
        post["comments"] = self.read_comments(post, panel, screens)
        self.back()
        return post

    def review(self, ctx, *, target, screens):
        return {"notes": [self.collect(ctx, target, screens, True)]}

    def comments(self, ctx, *, target, screens):
        return {"rows": self.collect(ctx, target, screens, False)["comments"]}

    def author(self, ctx, *, target):
        post = self.collect(ctx, target, 0, True)
        author = {"name": post["author_name"], "author_ref": post.get("author_ref")}
        return {"author": author, "authors": [author]}
