"""Bounded search and navigation on a single connected device."""

import re
from urllib.parse import quote

from ..comment_sampling import empty_panel, scan, validate
from ..device.android import LayoutUnavailable
from ..device.commands import CommandTimeout
from ..runner import Action
from ..device.views import bounds, centre, label
from ..publishing import TargetUnavailable, unique
from .composer import Composer, reply_target, title_matches
from .cards import NoteUnavailable, SearchList
from . import xhs_ui as ui, xhs_threads
from .xhs_ranking import rank
from .xhs_interactions import Likes

PACKAGE = "com.xingin.xhs"


def folded_public_title(post,words,candidates):
    """Read-only video detail. Never use a clipped caption to authorize writing."""
    def compact(text):return re.sub(r"\s+","",text)
    author=post["author_name"]
    if not author or author not in words:return False
    prefixes={compact(m[1]) for w in words if (m:=re.fullmatch(
        r"(.+?)(?:\.{3,}|…+)\s*(?:展开|展开全文|查看更多)",w.strip(),re.S))}
    if len(prefixes)!=1:return False
    prefix=prefixes.pop()
    if sum(c.isalnum() for c in prefix)<12 or not compact(post["title"]).startswith(prefix):return False
    matches={c.get("ref") for c in candidates if c.get("author_name")==author
             and compact(c.get("title","")).startswith(prefix)}
    return bool(post.get("ref")) and matches=={post["ref"]}


def photo_public_title(post,tree,candidates):
    """Read-only. A card can omit a trailing pictograph from a separate headline."""
    author=post.get("author_name")
    nodes=[n for n in tree.iter("node") if n.get("package")==PACKAGE and
           n.get("visible-to-user")!="false" and label(n) and len(bounds(n))==4]
    if not author or not post.get("ref") or not any(label(n)==author for n in nodes):return False
    for heading,body in zip(nodes,nodes[1:]):
        if not heading.get("text") or not body.get("text"):continue
        x,y,r,b=bounds(heading)
        left,top,right,_=bounds(body)
        if (r<=x or b<=y or abs(x-left)>.05*(r-x) or right-left<.6*(r-x)
                or not 0<=top-b<=2*(b-y)):continue
        title=label(heading).strip()
        head=re.sub(r"[\U0001f300-\U0001faff\ufe0f]+$","",title).strip()
        if head==title or sum(c.isalnum() for c in head)<8:continue
        prefix=re.sub(r"\s+","",label(body))[:24]
        if sum(c.isalnum() for c in prefix)<8:continue
        def same(row):
            caption=row.get("title","")
            return (row.get("author_name")==author and caption.startswith(head+" ") and
                    re.sub(r"\s+","",caption[len(head):]).startswith(prefix))
        if same(post) and {c.get("ref") for c in candidates if same(c)}=={post["ref"]}:return True
    return False


HINTS = {"说点什么...", "说点什么…", "留下你的想法吧", "友善的人总是带着善意"}


class Xiaohongshu(SearchList):
    cards = staticmethod(ui.cards)
    result_sort = staticmethod(ui.result_sort)

    @staticmethod
    def same_public_card(card,post):
        return SearchList.same_public_card(card,post) or ui.repeated_public_card(card,post)

    rank = staticmethod(rank)
    package = PACKAGE
    check_view = staticmethod(ui.check_prompt)
    blocked_detail = None
    missing_ref = None

    def registry(self):
        return {
            **Composer(self, "xhs", PACKAGE, None).registry(),
            **Likes(self).registry(),
            "xhs.search": Action(self.search, "items", device=True),
            "xhs.comments": Action(self.comments, device=True),
            "xhs.author": Action(self.author, "authors", device=True),
            "xhs.review": Action(self.review, "notes", device=True),
        }

    def dismiss_notification_offer(self,tree):
        nodes=[n for n in tree.iter("node") if n.get("package")==PACKAGE and label(n)]
        if not {"允许通知","打开推送通知","及时收到你更多感兴趣的内容","取消","确认"}<={label(n) for n in nodes}:
            return False
        cancel=unique(n for n in nodes if label(n)=="取消" and n.get("clickable")=="true" and len(bounds(n))==4)
        self.phone.tap(*centre(cancel))
        self.phone.pause(.45)
        return True

    def address_post(self,target,*,recovery_keyword=None):
        self._notification_recovered=False
        return super().address_post(target,recovery_keyword=recovery_keyword)

    def address_tree(self,tree):
        if not getattr(self,"_notification_recovered",False) and self.dismiss_notification_offer(tree):
            self._notification_recovered=True
            return self.phone.layout()
        return tree

    def public_panel(self,post,tree):
        # Only a card matched by the read-only recovery may supply the
        # single-copy caption. The journal and all comment refs stay original.
        displayed=getattr(self,"public_displayed",None)
        if displayed and ui.repeated_public_card(displayed,post):
            if len(displayed["title"])<len(post["title"]):post=displayed
        profile,panel,total,video=ui.detail(tree,post["author_name"])
        if not panel or not profile or video and not ui.video_author_matches(tree,post["author_name"]):
            raise LayoutUnavailable
        words=[label(n) for n in tree.iter("node") if n.get("package")==PACKAGE
               and label(n) and n.get("visible-to-user")!="false"]
        if not any(post["author_name"] in w for w in words):
            raise LayoutUnavailable
        # A search card often joins the headline, caption and tags. Retain
        # the selected card identity and require matching visible headline.
        if not any(title_matches(post["title"],w) or
                   (len(w.strip())>=4 and post["title"].startswith(w.strip()+" ")) for w in words):
            candidates=getattr(self,"public_candidates",())
            if not (folded_public_title(post,words,candidates) if video else
                    photo_public_title(post,tree,candidates)):raise LayoutUnavailable
        from ..device.hid_clearance import safe_point
        return safe_point(self.phone,tree,PACKAGE,panel),total

    def public_rows(self,post,tree):
        return xhs_threads.discussion(tree,post["ref"],post.get("legacy_ref"))[0]

    def comment_detail(self,target):
        tree,panel=self.verified_detail(target)
        from ..device.hid_clearance import safe_point
        panel=safe_point(self.phone,tree,PACKAGE,panel)
        return [n for n in tree.iter("node") if n.get("package")==PACKAGE and label(n) and len(bounds(n))==4],panel

    def verified_detail(self,target,*,reveal=False):
        tree = self.require_view(self.phone.layout())
        if self.dismiss_notification_offer(tree):tree=self.require_view(self.phone.layout())
        profile, panel, _, video = ui.detail(tree, target["author_name"])
        nodes = [n for n in tree.iter("node") if n.get("package") == PACKAGE and label(n) and len(bounds(n))==4]
        if not profile or not panel or not any(label(n) == target["author_name"] for n in nodes):
            raise TargetUnavailable
        if any(title_matches(target["title"], label(n)) for n in nodes
               if (not video and centre(n)[1] < self.height * .85)
               or n.get("resource-id", "").endswith("/noteContentText")):
            return tree, panel
        if not video:
            # A search card may concatenate the actual headline and body.
            blocks = [n for n in nodes if n.get("text") and bounds(n)[1] < self.height * .9]
            for head, body in zip(blocks, blocks[1:]):
                x, _, _, bottom = bounds(head)
                left, top, _, _ = bounds(body)
                if (abs(x - left) <= self.width * .04 and 0 <= top - bottom < self.height * .09
                        and re.sub(r"\s+","",label(head)+label(body)).startswith(re.sub(r"\s+","",target["title"]))):
                    return tree, panel
            if reveal:
                # Only after a matching author's photo has hidden the caption.
                from .hid_navigation import scroll_list
                scroll_list(self.phone,(self.width*.51,self.height*.72,self.width*.51,self.height*.37,520))
                self.phone.pause(.65)
                return self.verified_detail(target,reveal=False)
        raise TargetUnavailable

    def reply_rows(self, target):
        return next(self.reply_pages(target, 1))

    def reply_pages(self, target, screens):
        _, panel = self.comment_detail(target)
        self.phone.tap(*panel)
        self.phone.pause(.8)
        for page in range(screens):
            if page:
                x = int(self.width * .62)
                # Stay within either the video comment sheet or a full note panel.
                from .hid_navigation import scroll_list
                scroll_list(self.phone,(x,self.height*.82,x,self.height*.51,600))
                self.phone.pause(.6)
            tree = self.phone.layout()
            yield ui.comment_targets(tree, target["ref"])

    def comment_entry(self, target, reply):
        if reply is not None:
            return reply_target(self.reply_rows(target), reply)
        nodes, _ = self.comment_detail(target)
        return unique(centre(n) for n in nodes if label(n) in HINTS
                      and centre(n)[1] > self.height * .85 and centre(n)[0] < self.width * .5), None

    def open_search(self, keyword):
        self.visible = None
        self._notification_recovered = False
        self.position = 1
        from . import hid_navigation
        if hid_navigation.controller(self.phone) is not None:
            return hid_navigation.search(self.phone, "xhs", keyword, self.settings.get("search_wait_s", 1.6))
        url = "xhsdiscover://search/result?keyword=" + quote(keyword, safe="")
        self.phone.start("-a", "android.intent.action.VIEW", "-d", url, "-p", "com.xingin.xhs")
        self.phone.pause(self.settings.get("search_wait_s", 1.6))

    def select(self, ctx, target):
        # The result order may have changed during a pause. A public caption
        # only narrows the search. The selected author, title and ref stay fixed.
        post = ctx.item or {}
        missed = self.missing_ref == target and ctx.attempt > 1
        self.missing_ref = None
        lookup = None
        if ((missed or (post.get("previously_unread") and ctx.attempt == 1))
                and post.get("author_name") and "recovery_screens" not in post):
            text = re.split(r"[。！？!?\n]", post.get("title") or "", 1)[0][:20].strip()
            if len(text) >= 6 and text != post.get("keyword"):
                lookup = text
                self.phone.control.metrics["caption_searches"] += 1
        try:
            super().select(ctx, target, lookup=lookup)
            return bool(lookup)
        except NoteUnavailable:
            if not lookup:
                self.missing_ref = target
            raise
        finally:
            if lookup:
                # Never scroll the caption results for the next keyword target.
                self.position, self.visible = 0, None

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

    def read_comments(self, post, panel, total, video, screens, threads=None, *, context=None):
        from ..device.hid_control import controller
        control=controller(self.phone)
        if threads is not None and not 0 <= threads <= 12:
            raise ValueError
        if total == 0 or not screens:
            return empty_panel(post, context)
        if not panel:
            raise LayoutUnavailable
        self.phone.tap(*panel)
        self.phone.pause(0.75)
        if post.get("comment_limit"):
            def scroll():
                if control and control.link.get("pointer"):
                    control.scroll_content()
                    return self.phone.pause(.6)
                x = int(self.width * .62)
                self.phone.swipe(x, self.height * .82, x, self.height * (.51 if video else .32), 600)
                self.phone.pause(.6)

            def parse(tree, page):
                return xhs_threads.discussion(tree, post["ref"], post.get("legacy_ref"))

            post["comments_total"] = total
            rows = scan(self, post, scroll=scroll, parse=parse, context=context)
            if post.get("comment_stop")=="error":
                self.visible,self.position=None,0
            elif video:self.back()
            return rows
        records = {}
        expanded = set()
        linked = set()
        for page in range(screens):
            if page:
                if control and control.link.get("pointer"):
                    control.scroll_content()
                else:
                    x = int(self.width * 0.62)
                    end = 0.51 if video else 0.32
                    self.phone.swipe(x, self.height * 0.82, x, self.height * end, 600)
                self.phone.pause(0.6)
            tree = self.read_panel()
            before = len(records)
            while True:
                if threads is None:
                    rows = ui.comments(tree, post["ref"], post.get("legacy_ref"))
                    folds = []
                else:
                    rows, folds = xhs_threads.discussion(tree, post["ref"], post.get("legacy_ref"))
                for row in rows:
                    key = row.get("commenter_name"), row["text"]
                    if row.get("depth") and not row["thread_ref"] and key in linked:
                        continue
                    if row.get("depth") and row["thread_ref"]:
                        linked.add(key)
                    if row["id"] in records:
                        self.phone.control.metrics["comment_overlap"] += 1
                    records.setdefault(row["id"], row)
                pair = next((f for f in folds if f[0] not in expanded), None)
                if not pair or len(expanded) >= threads:
                    break
                # These are dedicated expand rows, never the Reply control beside a comment.
                expanded.add(pair[0])
                self.phone.tap(*pair[1])
                self.phone.control.metrics["thread_expansions"] += 1
                self.phone.pause(.6)
                tree = self.read_panel()
            # An image-only first screen can precede readable comments. Spend at
            # most one more of the requested screens without tapping the panel again.
            if page == 0 and not records and total:
                continue
            if len(records) == before or (total and len(records) >= total):
                break
        if video:
            self.back()
        return list(records.values())

    def paused_video(self):
        # Never send a pause gesture to a search page or an unrelated window.
        self.phone.require_focus(PACKAGE, activity="DetailFeedActivity")
        from .hid_navigation import controller,media_pause
        if controller(self.phone):
            if not media_pause(self.phone,PACKAGE):return self.phone.layout(timeout=6)
        else:self.phone.tap(self.width * .42, self.height * .40)
        self.phone.control.metrics["video_pauses"] += 1
        self.phone.pause(.55)
        return self.phone.layout(timeout=6)

    def collect(self, ctx, target, screens, include_author, threads=None, comment_limit=0):
        blocked, self.blocked_detail = self.blocked_detail, None
        if ctx.attempt == 2 and blocked is ctx.item and blocked is not None:
            tree = self.paused_video()
        else:
            relocated = self.select(ctx, target)
            try:
                tree = self.phone.layout(timeout=6)
            except (CommandTimeout, LayoutUnavailable):
                if ctx.attempt == 1:
                    self.blocked_detail = ctx.item
                    raise
                if not relocated:
                    raise
                # A caption retry can reach a playing video for the first time.
                # Correct that independent read failure in place, never search again.
                tree = self.paused_video()
        tree = self.require_view(tree)
        profile, panel, total, video = ui.detail(tree, ctx.item["author_name"])
        if video and profile and not ui.video_author_matches(tree, ctx.item["author_name"]):
            raise LayoutUnavailable
        if not profile and not panel:
            raise LayoutUnavailable
        account = self.read_profile(profile) if include_author else None
        note = {**ctx.item, "author_ref": account, "comments_total": total,
                "kind": "video" if video else "note"}
        if comment_limit:
            note["comment_limit"] = comment_limit
        from ..device.hid_clearance import safe_point
        panel=safe_point(self.phone,tree,PACKAGE,panel) if screens else panel
        rows = self.read_comments(note, panel, total, video, screens, threads, context=ctx)
        if note.get("comment_stop")!="error":self.back()
        # A stale detail can expose a count but neither the profile nor the
        # discussion. Spend only the existing retry, keeping any partial read.
        if ctx.attempt == 1 and include_author and screens and total and not account and not rows:
            self.missing_ref = target
            self.phone.control.metrics["empty_details"] += 1
            raise LayoutUnavailable
        return {**note, "comments": rows}

    def review(self, ctx, *, target, screens, threads=None, comment_limit=0):
        limit = validate(comment_limit or (ctx.item or {}).get("comment_limit", 0))
        if threads is None:
            threads = (ctx.item or {}).get("thread_limit")
        note = self.collect(ctx, target, screens, True, threads, limit)
        if threads is not None:
            note["thread_limit"] = threads
        return {"notes": [note]}

    def comments(self, ctx, *, target, screens):
        return {"rows": self.collect(ctx, target, screens, False)["comments"]}

    def author(self, ctx, *, target):
        note = self.collect(ctx, target, 0, True)
        author = {"name": note["author_name"], "author_ref": note["author_ref"]}
        return {"author": author, "authors": [author]}


class DraftNotes(Xiaohongshu):
    """Extra caption handling is limited to the non-publishing diagnostic."""

    def verified_detail(self,target,*,reveal=True):
        return super().verified_detail(target,reveal=reveal)
