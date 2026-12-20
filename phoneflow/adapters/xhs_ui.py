"""Parse visible Xiaohongshu cards, author fields and comment rows."""

import re

from ..device.views import bounds, centre, label, number, reference, size
from .cards import excluded_card


def cards(root, *, counters=None):
    width, height = size(root)
    for node in root.iter("node"):
        if node.get("clickable") != "true" or len(node) == 0:
            continue
        x, y, right, bottom = bounds(node)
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
        likes = next((number(label(n)) for n in reversed(fields[author_index + 1:])
                      if bounds(n)[0] > x + 0.60 * (right - x)), None)
        if likes is None:
            continue
        point = centre(titles[-1])
        if point[1] < height * 0.16 or point[1] > height * 0.95:
            continue
        ref = reference(author, re.sub(r"\s+", "", title)[:24])
        yield ({"platform": "xhs", "ref": ref, "title": title, "author_name": author,
                "likes": likes}, point)


def detail(root, author_name):
    """Extract both destinations from one detail view. Never tap a social counter by index."""
    _, height = size(root)
    profile = panel = total = None
    video = False
    for node in root.iter("node"):
        description = node.get("content-desc", "")
        if description.startswith("作者") and node.get("clickable") == "true":
            profile, video = centre(node), True
        elif node.get("text") == author_name and centre(node)[1] < height * 0.17:
            profile = centre(node)
        match = re.fullmatch(r"评论\s*([\d.,万千wWkK+]+)?", description)
        if match and node.get("clickable") == "true" and centre(node)[1] > height * 0.8:
            panel = centre(node)
            total = number(match[1] or "")
    return profile, panel, total, video


def public_id(root):
    for node in root.iter("node"):
        match = re.search(r"小红书号\s*[:：]\s*([A-Za-z0-9_.-]+)", label(node))
        if match:
            return match[1]
    return None


def comment_targets(root, ref):
    """Use complete visible comment rows, excluding prompts and folded replies."""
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


def comments(root, ref):
    for row, _, _ in comment_targets(root, ref):
        yield row
