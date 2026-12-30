"""Bounded Douyin browsing, search and public text sampling on Android."""

import time
from urllib.parse import quote

from ..quality import update_comment_scope
from ..comment_sampling import empty_panel, scan, validate
from ..device.android import LayoutUnavailable
from ..device.commands import BudgetExpired, CommandError, CommandTimeout, DeviceOffline
from ..runner import Action
from ..device.views import bounds, centre, label
from ..publishing import TargetUnavailable, unique
from .composer import Composer, reply_target, title_matches
from . import douyin_ui as ui, hid_navigation
from .douyin_discovery import Discovery
from .douyin_interactions import Interactions,verify_detail
from .cards import NoteUnavailable, SearchList

PACKAGE = "com.ss.android.ugc.aweme"


class Douyin(SearchList):
    cards = staticmethod(ui.cards)
    package = PACKAGE

    def registry(self):
        return {
            **Discovery(self).registry(),
            **Interactions(self, PACKAGE).registry(),
            **Composer(self, "douyin", PACKAGE, None).registry(),
            "douyin.browse": Action(self.browse, "items", device=True, retry_safe=False),
            "douyin.search": Action(self.search, "items", device=True),
            "douyin.comments": Action(self.comments, device=True),
            "douyin.review": Action(self.review, "notes", device=True),
            "douyin.author": Action(self.author, "authors", device=True),
        }

    def comment_panel(self, target):
        self.pause_video()
        tree,panel=verify_detail(self.phone,PACKAGE,target,self.phone.layout())
        if not panel:raise TargetUnavailable
        self.phone.tap(*hid_navigation.safe_point(self.phone,tree,PACKAGE,panel))
        self.phone.pause(.8)
        return self.phone.layout()

    def reply_rows(self, target):
        return next(self.reply_pages(target, 1))

    def reply_pages(self, target, screens):
        tree = self.comment_panel(target)
        for page in range(screens):
            if page:
                self.scroll_panel()
                tree = self.phone.layout()
            self.width, self.height = ui.size(tree)
            yield ui.comment_targets(tree, target["ref"])

    def comment_entry(self, target, reply):
        if reply is not None:
            return reply_target(self.reply_rows(target), reply)
        return self.empty_comment(self.comment_panel(target))

    def empty_comment(self, tree):
        point = unique(centre(n) for n in tree.iter("node") if n.get("package") == PACKAGE
                       and n.get("class", "").endswith("EditText") and not label(n).startswith("回复")
                       and n.get("clickable") == "true" and n.get("focused") == "false"
                       and centre(n)[1] > self.height * .8)
        return point, None

    def open_search(self, keyword):
        self.visible = None
        self.position = 1
        self._video_tab_pending = False
        if hid_navigation.controller(self.phone) is not None:
            self._video_tab_pending = True
            return hid_navigation.search(self.phone, "douyin", keyword, self.settings.get("search_wait_s", 1.8))
        url = "snssdk1128://search/result?keyword=" + quote(keyword, safe="") + "&type=video"
        self.phone.start("-a", "android.intent.action.VIEW", "-d", url, "-p", PACKAGE)
        self.phone.pause(self.settings.get("search_wait_s", 1.8))

    def address_tree(self,tree):
        # The physical Search button opens 综合. Select the 视频 tab before
        # parsing the original two-column video results, once per new query.
        if not getattr(self,"_video_tab_pending",False):
            return tree
        self._video_tab_pending=False
        _,height=ui.size(tree)
        tabs=[n for n in tree.iter("node") if n.get("package")==PACKAGE
              and n.get("resource-id")=="android:id/text1" and n.get("enabled")=="true"
              and n.get("visible-to-user")!="false" and len(bounds(n))==4
              and 0<centre(n)[1]<height*.20]
        if not {"综合","视频"}<={label(n) for n in tabs}:
            return tree
        tab=unique(n for n in tabs if label(n)=="视频")
        if tab.get("selected")=="true":
            return tree
        self.phone.tap(*centre(tab))
        self.phone.pause(self.settings.get("search_wait_s",1.8))
        return self.phone.layout()

    def pause_video(self):
        # Continuously updating playback prevents Android from returning a UI tree.
        if hid_navigation.controller(self.phone):
            if hid_navigation.media_pause(self.phone,PACKAGE):self.phone.pause(.45)
            return
        self.phone.tap(*self.settings.get("pause_point", [450, 760]))
        self.phone.pause(0.45)

    def read_feed(self, end):
        # Touching a live preview can enter the stream. Send a media key rather
        # than tapping whatever the recommendation feed happens to contain.
        try:
            hid_navigation.browsing_step(self.phone,"douyin.read_feed",lambda:self.phone.key("MEDIA_PAUSE"))
            self.phone.pause(0.45)
        except hid_navigation.HidUnavailable as exc:
            # A cached composite device may have no consumer report channel.
            # Read the moving feed instead of touching a possible live preview.
            if str(exc)!="consumer_unavailable":raise
            self.phone._social_snapshot_package=PACKAGE
            self.phone._social_snapshot_fast=True
        try:
            return ui.feed(self.require_view(self.phone.layout(timeout=5)))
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
        if hid_navigation.controller(self.phone) is not None:
            return hid_navigation.feed(self.phone, "douyin", self.settings.get("launch_wait_s", 1.8))
        self.phone.start("-a", "android.intent.action.VIEW", "-d", "snssdk1128://feed", "-p", PACKAGE)
        self.phone.pause(self.settings.get("launch_wait_s", 1.8))

    def browse(self, ctx, *, count, match="", dwell_ms=1000, seconds=0, comment_screens=0):
        limit = min(count, self.settings.get("browse_limit", 20))
        if limit <= 0:
            return {"items": [], "visited": 0, "unread": 0}
        control=self.phone.control
        original=control.deadline
        local_end=time.monotonic()+seconds if seconds>0 else float("inf")
        end=min(original,local_end)
        visited,matches,unread=0,{},0
        control.deadline=end
        try:
            self.open_feed()
            swipe = self.settings.get("swipe", [500, 1450, 500, 480])
            for index in range(limit):
                if time.monotonic() >= end:
                    break
                if index:
                    hid_navigation.advance(self.phone,swipe)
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
                    # Preserve the verified match even when the local deadline
                    # expires during optional comment reading.
                    matches[post["ref"]] = post
                    if comment_screens:
                        try:
                            post["comments"] = self.read_comments(post, panel, comment_screens)
                        except BudgetExpired:
                            post.update(comments=[],gap="comment_time_budget")
                            unread+=1
                            raise
                        except (LayoutUnavailable, CommandTimeout):
                            post.update(comments=[], gap="comment_panel_unavailable")
                            unread += 1
                            if panel and index + 1 < limit and time.monotonic() < end:
                                self.open_feed()
                    matches[post["ref"]] = post
        except BudgetExpired:
            if local_end>=original or time.monotonic()<local_end:raise
        finally:
            control.deadline=original
        return {"items": list(matches.values()), "visited": visited, "unread": unread}

    def scroll_panel(self):
        control=hid_navigation.controller(self.phone)
        if control and control.link.get("pointer"):
            control.scroll_content()
            return self.phone.pause(.65)
        x = int(self.width * .54)
        self.phone.swipe(x, self.height * .82, x, self.height * .50, 600)
        self.phone.pause(.65)

    def public_panel(self,post,tree):
        """Only read a proven detail. A truncated caption never grants a write."""
        from .douyin_interactions import folded_prefix,norm_title
        detail,panel=ui.feed(tree)
        prefix=folded_prefix(detail["title"])
        if (detail["author_name"]!=post["author_name"] or not panel or
                not (title_matches(post["title"],detail["title"]) or
                     prefix and norm_title(post["title"]).startswith(prefix))):
            raise LayoutUnavailable
        return hid_navigation.safe_point(self.phone,tree,PACKAGE,panel),detail["comments_total"]

    def public_rows(self,post,tree):
        entries,_=ui.discussion(tree,post["ref"],post.get("legacy_ref"))
        return [row for row,_,_ in entries]

    def read_comments(self, post, panel, screens, threads=None, *, context=None, on_progress=None):
        if threads is not None and not 0 <= threads <= 12:
            raise ValueError
        if not screens or post.get("comments_total") == 0:
            return empty_panel(post, context)
        if not panel:
            raise LayoutUnavailable
        self.phone.tap(*panel)
        self.phone.pause(0.8)
        if post.get("comment_limit"):
            def parse(tree, page):
                self.width, self.height = ui.size(tree)
                entries, folds = ui.discussion(tree, post["ref"], post.get("legacy_ref"), allow_compose_folds=True)
                rows = (dict(row, screen=page + 1, author_name=post.get("author_name"),
                             post_title=post.get("title")) for row, _, _ in entries)
                return rows, folds

            rows = scan(self, post, scroll=self.scroll_panel, parse=parse, context=context,
                        pause=.65, on_progress=on_progress)
            if post.get("comment_stop")=="error":
                self.visible,self.position=None,0
            else:self.back()
            return rows
        records, expanded, linked = {}, set(), set()
        for page in range(screens):
            if page:
                self.scroll_panel()
            tree = self.read_panel()
            self.width, self.height = ui.size(tree)
            before = len(records)
            while True:
                if threads is None:
                    rows = ui.comments(tree, post["ref"], post.get("legacy_ref"))
                    folds = []
                else:
                    entries, folds = ui.discussion(tree, post["ref"], post.get("legacy_ref"), allow_compose_folds=True)
                    rows = (r for r, _, _ in entries)
                for row in rows:
                    update_comment_scope(post, row.get("read_scope"))
                    key = (row.get("commenter_name"), row["text"])
                    if row.get("depth") and row["thread_ref"]:
                        linked.add(key)
                    elif row.get("depth") and key in linked:
                        continue
                    if row["id"] in records:
                        self.phone.control.metrics["comment_overlap"] += 1
                        continue
                    if threads is not None:
                        row["screen"] = page + 1
                    records[row["id"]] = {**row, "author_name": post.get("author_name"),
                                          "post_title": post.get("title")}
                fold = next((pair for pair in folds if pair[0] not in expanded), None)
                if not fold or len(expanded) >= threads:
                    break
                expanded.add(fold[0])
                self.phone.tap(*fold[1])
                self.phone.control.metrics["thread_expansions"] += 1
                self.phone.pause(.65)
                tree = self.read_panel()
            if page == 0 and not records and post.get("comments_total"):
                continue
            if before == len(records) or (post.get("comments_total")
                                           and len(records) >= post["comments_total"]):
                break
        self.back()
        return list(records.values())

    def collect(self, ctx, target, screens, include_author, threads=None, comment_limit=0):
        if ctx.item and ctx.item["ref"] == target and "comments" in ctx.item:
            return ctx.item
        if not ctx.item or "keyword" not in ctx.item:
            raise NoteUnavailable
        self.select(ctx, target)
        self.pause_video()
        tree = self.phone.layout()
        detail, panel = ui.feed(self.require_view(tree))
        expected_author = ctx.item.get("author_name")
        if expected_author and detail.get("author_name") and expected_author != detail["author_name"]:
            raise LayoutUnavailable
        expected_title = ctx.item.get("title")
        if expected_title and detail.get("title"):
            # A detail may expand a card caption, but a different visible caption
            # must never contribute counters or comments to this saved item.
            from .douyin_interactions import folded_prefix, norm_title
            prefix = folded_prefix(detail["title"])
            if not (title_matches(expected_title, detail["title"]) or
                    prefix and norm_title(expected_title).startswith(prefix)):
                raise LayoutUnavailable
        post = {**ctx.item, "comments_total": detail["comments_total"]}
        if threads is not None:
            post.update(detail_title=detail["title"], ranked_by="likes", rank_value=ctx.item.get("likes"))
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
        if comment_limit:
            post["comment_limit"] = comment_limit
        panel=hid_navigation.safe_point(self.phone,tree,PACKAGE,panel) if screens else panel
        post["comments"] = self.read_comments(post, panel, screens, threads, context=ctx)
        if post.get("comment_stop")!="error":self.back()
        return post

    def review(self, ctx, *, target, screens, threads=None, comment_limit=0):
        limit = validate(comment_limit or (ctx.item or {}).get("comment_limit", 0))
        if threads is None:
            threads = (ctx.item or {}).get("thread_limit")
        post = self.collect(ctx, target, screens, True, threads, limit)
        if threads is not None:
            post["thread_limit"] = threads
        return {"notes": [post]}

    def comments(self, ctx, *, target, screens):
        return {"rows": self.collect(ctx, target, screens, False)["comments"]}

    def author(self, ctx, *, target):
        post = self.collect(ctx, target, 0, True)
        author = {"name": post["author_name"], "author_ref": post.get("author_ref")}
        return {"author": author, "authors": [author]}
