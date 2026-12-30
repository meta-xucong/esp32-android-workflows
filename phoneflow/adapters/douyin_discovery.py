"""Bounded feed sampling and public creator discovery, independent of publish actions."""

import time
import re

from ..device.android import LayoutUnavailable
from ..device.commands import BudgetExpired, CommandTimeout
from ..device.views import bounds, centre, label, size
from ..publishing import TargetUnavailable
from ..runner import Action
from . import douyin_ui as ui, hid_navigation
from .cards import identities
from .douyin_strategy import Interests, budgets, creator_result


class Discovery:
    def __init__(self, app):
        self.app, self.phone = app, app.phone

    def registry(self):
        return {
            "douyin.interests": Action(self.interests, "items", device=True, retry_safe=False),
            "douyin.creator": Action(self.creator, "items", device=True),
        }

    def interests(self, ctx, *, count, seconds, include, exclude, hit_ms, miss_ms,
                  collect_limit, comment_screens, threads, comment_limit=0):
        app, phone = self.app, self.phone
        plan = Interests(include, exclude, hit_ms, miss_ms, collect_limit, comment_screens, threads)
        limit = budgets(count, seconds, app.settings.get("browse_limit", 20))
        swipe = app.settings.get("swipe", [500, 1450, 500, 480])
        control = phone.control
        original = control.deadline
        # Restrict layout reads and panel expansion as well as the dwell, without extending the run.
        end = min(original - .1, time.monotonic() + seconds if seconds else original)
        control.deadline = end
        try:
            app.open_feed()
            for index in range(limit):
                control.remaining()
                if index:
                    hid_navigation.advance(phone,swipe)
                try:
                    post, panel = app.read_feed(end)
                except (LayoutUnavailable, CommandTimeout):
                    post, panel = None, None
                dwell, item = plan.visit(post)
                if item is not None:
                    # This feed is single-pass. Keep just the newest batch when
                    # the local viewing time runs out inside a comments panel.
                    latest = None

                    def remember(rows):
                        nonlocal latest
                        latest = rows

                    try:
                        if comment_limit:
                            item["comment_limit"] = comment_limit
                        rows = app.read_comments(item, panel, comment_screens, threads, on_progress=remember)
                        plan.collect(item, rows, threads)
                        if item.get("comment_stop")=="error" and index+1<limit:
                            app.open_feed()
                    except BudgetExpired:
                        if latest:
                            item["comment_stop"] = "time"
                            plan.collect(item, latest, threads)
                        raise
                    except (LayoutUnavailable, CommandTimeout):
                        plan.unread += 1
                        if panel and index + 1 < limit:
                            app.open_feed()
                phone.pause(dwell / 1000)
        except BudgetExpired:
            if time.monotonic() < end:
                raise
        finally:
            control.deadline = original
        return plan.result()

    def profile(self, creator, account, screens):
        """An exact name opens one public profile. An account mismatch ends this branch."""
        app = self.app
        if not creator.strip() or not 1 <= screens <= 60:
            raise ValueError
        # An authoritative account ID is more selective than a public nickname.
        # Do not choose among duplicate nicknames just because one appears first.
        lookup=account if account and re.fullmatch(r"[A-Za-z0-9_.-]+",account) else creator
        app.open_search(lookup)
        page = app.require_view(self.phone.layout())
        users = [centre(n) for n in page.iter("node") if ui.rid(n) == "text1" and label(n) == "用户"
                 and len(bounds(n)) == 4 and centre(n)[1] < size(page)[1] * .2]
        if len(users) != 1:
            return None, "creator_not_found"
        self.phone.tap(*users[0])
        self.phone.pause(app.settings.get("search_wait_s", 1.8))
        for index in range(min(screens, 6)):
            if index:
                app.scroll(1)
            page = app.require_view(self.phone.layout())
            app.width, app.height = size(page)
            points = self.names(page, creator)
            if len(points)>1 and account:
                # If the result row also exposes an exact public account label,
                # bind it to the corresponding nickname before entering it.
                points=self.account_points(page,points,account)
                if not points:return None,"ambiguous_creator"
            if len(points) > 1:
                return None, "ambiguous_creator"
            if not points:
                continue
            self.phone.tap(*points[0])
            self.phone.pause(1)
            tree = app.require_view(self.phone.layout())
            public = ui.public_id(tree)
            if not public or (account and account != public):
                app.back()
                return None, "account_mismatch" if public else "account_unavailable"
            return tree, public
        return None, "creator_not_found"

    @staticmethod
    def account_points(page,points,account):
        matches=[]
        for panel in page.iter("node"):
            if not panel.get("class", "").endswith("RecyclerView"):continue
            for row in panel.findall("node"):
                rect=bounds(row)
                if len(rect)!=4:continue
                labels={match[1] for n in row.iter("node") if (match:=re.search(r"抖音号\s*[:：]\s*([A-Za-z0-9_.-]+)",label(n)))}
                if labels!={account}:continue
                matches.extend(pt for pt in points if rect[0]<=pt[0]<rect[2] and rect[1]<=pt[1]<rect[3])
        return list(dict.fromkeys(matches))

    def names(self, page, creator):
        from .douyin_live import PACKAGE
        width, height = size(page)
        cells = [bounds(row) for panel in page.iter("node")
                 if panel.get("class", "").endswith("RecyclerView") for row in panel.findall("node")
                 if len(bounds(row)) == 4 and bounds(row)[3] - bounds(row)[1] > height * .065]

        def name_region(point):
            x, y = point
            return .23 * width < x < .73 * width and any(
                top < y < top + (bottom - top) * .48 for _, top, _, bottom in cells)

        visible = [(label(node), centre(node)) for node in page.iter("node")
                   if len(bounds(node)) == 4 and label(node) and not len(node) and name_region(centre(node))]
        # Some versions draw every name on a canvas. Restrict the fallback to the empty name column.
        if cells and not visible and self.app.settings.get("ocr_on_error", True):
            try:
                from ..device.windows_ocr import locations
            except ImportError:
                return []
            png = self.phone.capture(PACKAGE)
            visible = locations(png, (.227, .155, .507, .79), min(4, self.phone.control.remaining()),
                                "en-US" if creator.isascii() else "zh-Hans-CN")
        return [point for name, point in visible if name == creator and name_region(point)]

    def works(self, tree, creator, public, screens, limit, sort, target=None):
        """Read detail titles only for candidates. No screen coordinates survive this action."""
        app = self.app
        posts = {}
        for index in range(screens):
            if index:
                app.scroll(1)
                tree = self.phone.layout()
            app.width, app.height = size(tree)
            tiles = list(ui.tiles(tree))
            if sort == "likes":
                tiles.sort(key=lambda t: t["likes"] if t["likes"] is not None else -1, reverse=True)
            for tile in tiles:
                if len(posts) >= limit:
                    if sort == "visible":
                        break
                    floor = sorted((p["likes"] if p["likes"] is not None else -1
                                    for p in posts.values()), reverse=True)[limit - 1]
                    if tile["likes"] is None or tile["likes"] <= floor:
                        break
                self.phone.tap(*tile["point"])
                self.phone.pause(.85)
                try:
                    if target:
                        hid_navigation.media_pause(self.phone,hid_navigation.APPS["douyin"])
                        self.phone.pause(.45)
                        detail = self.phone.layout(timeout=5)
                        post, _ = ui.feed(detail)
                    else:
                        post, _ = app.read_feed(self.phone.control.deadline)
                except (LayoutUnavailable, CommandTimeout):
                    app.back()
                    continue
                if post.get("title") and post["author_name"] == creator:
                    post.update(**identities("douyin", creator, post["title"], 40), origin="creator",
                                author_ref=public, screen=index + 1, search_screens=screens,
                                pinned=tile["pinned"], ranked_by=sort, rank_value=tile["likes"] if sort == "likes"
                                else len(posts) + 1)
                    if tile["likes"] is not None:
                        post["likes"] = tile["likes"]
                    if target and post["ref"] == target["ref"] and post["title"] == target["title"]:
                        return detail
                    posts.setdefault(post["ref"], post)
                app.back()
            if not tiles or (len(posts) >= limit and sort == "visible"):
                break
        if target:
            raise TargetUnavailable
        return list(posts.values())

    def creator(self, ctx, *, creator, account, screens, limit, sort):
        if sort not in ("likes", "visible") or not 1 <= limit <= 100:
            raise ValueError
        tree, public = self.profile(creator, account, screens)
        if tree is None:
            return creator_result(creator, None, [], limit, sort, public)
        posts = self.works(tree, creator, public, screens, limit, sort)
        self.app.back()
        return creator_result(creator, public, posts, limit, sort)

    def locate(self, target):
        if not target.get("author_ref"):
            raise TargetUnavailable
        screens = min(target["search_screens"], 6)
        tree, public = self.profile(target["author_name"], target["author_ref"], screens)
        if tree is None:
            raise TargetUnavailable
        return self.works(tree, target["author_name"], public, screens, 100, "visible", target)
