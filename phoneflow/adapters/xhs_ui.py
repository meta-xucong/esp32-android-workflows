"""Parse visible Xiaohongshu cards, author fields and comment rows."""

import re

from ..device.commands import UserActionRequired
from ..device.views import bounds, centre, label, number, reference, size
from .cards import excluded_card, identities


class XhsVerificationRequired(UserActionRequired):
    """Only the owner can complete the verification shown in the app."""


def check_prompt(root):
    # A comment or a result containing these words is not a verification page.
    # Use only the app's centered title in the existing business read.
    for node in root.iter("node"):
        if node.get("package") != "com.xingin.xhs" or label(node) != "安全验证":
            continue
        if len(bounds(node)) != 4 or len(bounds(root.find("node"))) != 4:
            continue
        width, height = size(root)
        x, y = centre(node)
        if .4 * width < x < .6 * width and 0 < y < .13 * height:
            raise XhsVerificationRequired


def cards(root, *, counters=None):
    check_prompt(root)
    width, height = size(root)
    for node in root.iter("node"):
        if node.get("clickable") != "true" or len(node) == 0:
            continue
        rectangle=bounds(node)
        if len(rectangle)!=4:continue
        x, y, right, bottom = rectangle
        if not 0.36 * width < right - x < 0.59 * width or bottom - y < 0.10 * height:
            continue
        if excluded_card(node, counters):
            continue
        fields = [n for n in node.iter("node") if n.get("text", "").strip()]
        author_index = next((i for i, n in enumerate(fields)
                             if n.get("clickable") == "true"), None)
        if not author_index:
            continue
        titles = [n for n in fields[:author_index] if not re.fullmatch(r"\d+:\d\d", label(n))]
        if not titles:
            continue
        title = label(titles[-1])
        author = label(fields[author_index])
        metadata = [label(n) for n in node.iter("node") if label(n)]
        counters_on_card = {}
        for value in metadata:
            match = re.fullmatch(r"(点赞|评论)\s*([\d.,万千wWkK+]+)", value)
            if match:
                counters_on_card[match[1]] = number(match[2])
        likes = counters_on_card.get("点赞")
        if likes is None:
            likes = next((number(label(n)) for n in reversed(fields[author_index + 1:])
                          if len(bounds(n)) == 4 and bounds(n)[0] > x + 0.60 * (right - x)
                          and number(label(n)) is not None), None)
        published = next((v for v in metadata if re.fullmatch(
            r"(?:(?:\d{4}[-./年])?\d{1,2}[-./月]\d{1,2}日?|\d+(?:小时|天|分钟)前|昨天|今天|刚刚|前天)", v)), None)
        if not title or not author or len(bounds(titles[-1]))!=4:continue
        point = centre(titles[-1])
        if point[1] < height * 0.16 or point[1] > height * 0.95:
            continue
        yield ({"platform": "xhs", **identities("xhs", author, title, 24),
                "title": title, "author_name": author,
                "likes": likes, "comments_total": counters_on_card.get("评论"), "published": published}, point)


def detail(root, author_name):
    """Extract both destinations from one detail view. Never tap a social counter by index."""
    check_prompt(root)
    _, height = size(root)
    profiles, video_profiles, panels = set(), set(), set()
    for node in root.iter("node"):
        if len(bounds(node))!=4 or node.get("package") not in (None,"","com.xingin.xhs"):continue
        description = node.get("content-desc", "")
        if description.startswith("作者") and node.get("clickable") == "true":
            video_profiles.add(centre(node))
        elif node.get("text") == author_name and centre(node)[1] < height * 0.17:
            profiles.add(centre(node))
        match = re.fullmatch(r"评论\s*([\d.,万千wWkK+]+)?", description)
        if match and node.get("clickable") == "true" and centre(node)[1] > height * 0.8:
            panels.add((centre(node),number(match[1] or "")))
    chosen=video_profiles or profiles
    profile=next(iter(chosen)) if len(chosen)==1 else None
    panel,total=next(iter(panels)) if len(panels)==1 else (None,None)
    return profile,panel,total,bool(video_profiles)


def video_author_matches(root, author):
    # New layouts may expose only a generic author control; reject an explicit
    # conflicting name, but do not invent one from an unlabelled control.
    names = []
    for n in root.iter("node"):
        if n.get("content-desc", "").startswith("作者") and n.get("clickable") == "true":
            match = re.match(r"作者[：:]\s*(.+)", n.get("content-desc", ""))
            if match:
                names.append(match[1].split("，",1)[0].strip())
    return not names or set(names) == {author}


def public_id(root):
    check_prompt(root)
    for node in root.iter("node"):
        match = re.search(r"小红书号\s*[:：]\s*([A-Za-z0-9_.-]+)", label(node))
        if match:
            return match[1]
    return None


def comment_targets(root, ref):
    """Use complete visible comment rows, excluding prompts and folded replies."""
    check_prompt(root)
    for group in root.iter("node"):
        if not group.get("class", "").endswith("RecyclerView"):
            continue
        for row in group.findall("node"):
            texts = [n for n in row.iter("node") if n.get("text", "").strip()]
            end = next((i for i, n in enumerate(texts)
                        if re.search(r"\s回复$", label(n))), None)
            if end is None:
                continue
            name = next((i for i, n in enumerate(texts[:end])
                         if n.get("clickable") == "true"), None)
            if name is None:
                continue
            bodies = [label(n) for n in texts[name+1:end]
                      if label(n) not in {"作者", "置顶", "笔记作者", "作者赞过"}]
            if not bodies:
                continue
            text = "\n".join(bodies)
            likes = next((number(label(n)) for n in texts[end+1:] if number(label(n)) is not None), None)
            author = label(texts[name])
            record = {"platform": "xhs", "post_ref": ref, "text": text, "likes": likes,
                      "id": reference(ref, author, text)}
            yield record, author, texts[end]


def comments(root, ref, legacy_ref=None):
    for row, author, _ in comment_targets(root, ref):
        if legacy_ref:
            row["legacy_id"] = reference(legacy_ref, author, row["text"])
        yield row
