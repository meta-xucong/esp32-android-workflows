"""Per-work quotas for public comments, including visible replies. Zero keeps old workflows."""
from collections import Counter
from itertools import islice

from . import quality
from .device.android import LayoutUnavailable
from .device.commands import CommandTimeout
from .device.views import bounds, label

ALL = -1
MAX_LIMIT = 10_000
MAX_PAGES = 250
MAX_EXPANSIONS = 300
REASONS = {"limit": "已达到指定条数", "visible": "已读到页面显示的数量", "empty": "页面显示零评论",
           "changed": "页面现在显示零评论，已保留先前采到的内容",
           "stalled": "继续翻页没有新评论", "end": "已到评论末尾", "time": "已到本次时限",
           "pages": "已到单篇翻页上限", "error": "读取中断，已保留部分评论", "reading": "已保存当前进度"}


def validate(limit):
    if type(limit) is not int or not ALL <= limit <= MAX_LIMIT:
        raise ValueError("Invalid comment limit")
    return limit


def stop_label(post, count):
    limit = post.get("comment_limit")
    scope = {"visible_top_level": "仅可见一级评论，楼中楼未验证",
             "visible_compose_threads": "可见评论及已关联楼中楼，未确认采全"}.get(post.get("comment_scope"), "")
    if not limit:
        return scope
    reason = REASONS["limit"] if limit > 0 and count >= limit else REASONS.get(post.get("comment_stop"), "")
    if limit == ALL and scope and reason in (REASONS["visible"], REASONS["end"]):
        return scope
    return " · ".join(value for value in (reason, scope) if value)


def offline_rows(post, source, platform, limit):
    rows = ({**{k: v for k, v in row.items() if k != "collapsed_under"},
             "platform": platform, "post_ref": post["ref"]} for row in source
            if isinstance(row.get("text"), str) and row["text"].strip())
    it = quality.unique_rows(rows)
    result = list(islice(it, limit)) if validate(limit) > 0 else list(it)
    post["comment_limit"] = limit
    post["comment_stop"] = ("limit" if 0 < limit <= len(result) else
                            "empty" if post.get("comments_total") == 0 else "end")
    return result


END_MARKERS = {"没有更多评论了", "暂时没有更多评论", "已显示全部评论", "已加载全部评论", "已经到底了", "THE END"}


def previous_note(post, context):
    saved = getattr(context, "previous", None)
    if isinstance(saved, dict):
        for note in saved.get("notes", []):
            if note.get("ref") == post.get("ref") and note.get("platform") == post.get("platform"):
                if note.get("author_ref") and not post.get("author_ref"):
                    post["author_ref"] = note["author_ref"]
                quality.update_comment_scope(post, note.get("comment_scope"))
                return note.get("comments", [])
    return []


def empty_panel(post, context):
    """A changed count after resuming must not discard saved comments."""
    if not post.get("comment_limit"):
        return []
    rows = previous_note(post, context)
    post["comment_stop"] = "changed" if rows else "empty"
    return rows


def at_end(tree, visible):
    """Recognize a centred footer in the current panel, not a user's comment."""
    if not hasattr(tree, "iter"):
        return False
    root = tree.find("node")
    box = bounds(root) if root is not None else ()
    if len(box) != 4:
        return False
    width, height = box[2:]
    for node in tree.iter("node"):
        text = label(node)
        if (node.get("clickable") == "true" or text in visible or
                text.strip(" -·—~～") not in END_MARKERS):
            continue
        rect = bounds(node)
        if (len(rect) == 4 and rect[1] > height * .5 and
                abs((rect[0] + rect[2]) / 2 - width / 2) < width * .06):
            return True
    return False


def scan(app, post, *, scroll, parse, context=None, pause=.6, on_progress=None):
    """Read each visible screen once. Stop before another gesture when the goal is met."""
    limit = validate(post["comment_limit"])
    total = post.get("comments_total")
    control = app.phone.control
    records, linked, seen = {}, set(), set()
    replies, expanded, taps = Counter(), {}, 0
    # Re-opening a saved work starts at the top. Old pages count as progress
    # on this visit, but never count twice toward the user's quota.
    for row in previous_note(post, context):
        quality.update_comment_scope(post, row.get("read_scope"))
        records[row["id"]] = row
        if row.get("depth") and row.get("thread_ref"):
            linked.add((row.get("commenter_name"), row["text"]))

    def finish(reason):
        post["comment_stop"] = reason
        return list(records.values())

    def goal():
        if limit > 0 and len(records) >= limit:
            return "limit"
        if total and len(records) >= total:
            return "visible"

    if total == 0:
        return finish("changed" if records else "empty")
    if reason := goal():
        return finish(reason)
    stalled = 0
    try:
        for page in range(MAX_PAGES):
            if page:
                scroll()
            before = len(seen)
            tree = app.read_panel()
            while True:
                rows, folds = parse(tree, page)
                saved = len(records)
                visible = set()
                for row in rows:
                    quality.update_comment_scope(post, row.get("read_scope"))
                    visible.add(row["text"])
                    key = row.get("commenter_name"), row["text"]
                    if row.get("depth"):
                        if row.get("thread_ref"):
                            linked.add(key)
                        elif key in linked:
                            continue
                    uid = row["id"]
                    if uid not in seen and row.get("depth") and row.get("thread_ref"):
                        replies[row["thread_ref"]] += 1
                    seen.add(uid)
                    if uid in records:
                        control.metrics["comment_overlap"] += 1
                        continue
                    records[uid] = row
                    if reason := goal():
                        break
                if len(records) > saved:
                    if context and context.checkpoint:
                        context.checkpoint({"notes": [{**post, "comments": list(records.values()),
                                                       "comment_stop": "reading"}]})
                    if on_progress:
                        on_progress(list(records.values()))
                if reason := goal():
                    return finish(reason)
                # Some panels reveal one batch per tap. Only expand the same root
                # again if that discussion actually produced new replies.
                fold = next((p for p in folds if replies[p[0]] > expanded.get(p[0], -1)
                             and (post.get("comment_scope") not in quality.LIMITED_COMMENT_SCOPES
                                  or p[0] not in expanded)), None)
                if not fold or taps >= MAX_EXPANSIONS:
                    break
                expanded[fold[0]] = replies[fold[0]]
                taps += 1
                app.phone.tap(*fold[1])
                control.metrics["thread_expansions"] += 1
                app.phone.pause(pause)
                tree = app.read_panel()
            if at_end(tree, visible):
                return finish("end")
            stalled = stalled + 1 if len(seen) == before else 0
            if stalled >= 2:
                return finish("stalled")
        return finish("pages")
    except (LayoutUnavailable, CommandTimeout):
        if not records:
            raise
        return finish("error")
