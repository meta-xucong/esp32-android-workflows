"""Parse public Douyin cards, detail buttons and complete visible text comments."""

import re

from ..device.views import bounds, centre, label, number, reference, size
from .cards import excluded_card


def rid(node):
    return node.get("resource-id", "").split("/")[-1]


def metric(value):
    match = re.search(r"\d[\d.,万千wWkK+]*", value)
    return number(match[0]) if match else None


def cards(root, *, counters=None):
    width, height = size(root)
    for container in root.iter("node"):
        if container.get("clickable") != "true" or not len(container):
            continue
        x, y, right, bottom = bounds(container)
        if not 0.35 * width < right - x < 0.60 * width or bottom - y < height * 0.08:
            continue
        if excluded_card(container, counters):
            continue
        fields = [n for n in container.iter("node") if label(n)]
        title = next((n for n in fields if rid(n) == "desc"), None)
        likes = next((n for n in fields if "喜欢" in n.get("content-desc", "")), None)
        if title is None or likes is None:
            continue
        count = metric(likes.get("content-desc"))
        if count is None:
            continue
        point = centre(title)
        if not 0.16 * height < point[1] < 0.94 * height:
            continue
        author = next((label(n) for n in fields[fields.index(title) + 1:]
                       if n.get("text") and bounds(n)[0] < x + 0.55 * (right - x)), "")
        text = label(title)
        ref = reference(author, re.sub(r"\s+", "", text)[:40])
        yield {"platform": "douyin", "title": text, "likes": count, "author_name": author,
               "ref": ref, "kind": "video"}, point


def feed(root):
    """Extract one foreground video. Only explicit comment controls are tap targets."""
    width, height = size(root)
    title, author, likes, total, panel = "", "", None, None, None
    for node in root.iter("node"):
        value = label(node)
        if not value:
            continue
        x, y = centre(node)
        desc = node.get("content-desc", "")
        if x > width * 0.74 and node.get("clickable") == "true" and desc.startswith("评论"):
            panel, total = (x, y), metric(desc)
        elif x > width * 0.74 and ("点赞" in desc or "喜欢" in desc):
            likes = metric(desc)
        elif x < width * 0.8 and y > height * 0.38:
            if value.startswith("@") and rid(node) in {"title", ""}:
                author = value[1:].strip()
            elif rid(node) == "desc":
                title = value
    return ({"ref": reference(author, title), "platform": "douyin", "title": title,
             "author_name": author, "likes": likes, "comments_total": total, "kind": "video"}, panel)


def profile_link(root):
    return next((centre(n) for n in root.iter("node") if rid(n) == "title"
                 and label(n).startswith("@") and n.get("clickable") == "true"), None)


def caption(lines):
    """Do not infer clickable controls, counters or account IDs from OCR."""
    for i, line in enumerate(lines):
        if not line.startswith(("@", "＠")):
            continue
        author = line[1:].split("·", 1)[0].strip()
        parts = []
        for part in lines[i + 1:i + 5]:
            if part.startswith(("相关搜索", "作者声明", "首页", "合集", "听抖音")):
                break
            parts.append(part)
        title = "".join(parts).strip()
        if title and author:
            return {"platform": "douyin", "ref": reference(author, title), "title": title,
                    "author_name": author, "kind": "video", "source": "ocr"}
    return None


def public_id(root):
    for node in root.iter("node"):
        match = re.search(r"抖音号\s*[:：]\s*([A-Za-z0-9_.-]+)", label(node))
        if match:
            return match[1]
    return None


def comment_targets(root, ref):
    for node in root.iter("node"):
        if not node.get("class", "").endswith("FrameLayout") or not node.get("content-desc"):
            continue
        fields = list(node.iter("node"))
        author = next((label(n) for n in fields if rid(n) == "title"), "")
        text = next((label(n) for n in fields if rid(n) == "content"), "")
        if not author or not text or not any(rid(n) == "avatar" for n in fields):
            continue
        likes = next((metric(label(n)) for n in fields if label(n).startswith("赞")
                      and "选中" in label(n)), None)
        row = {"platform": "douyin", "post_ref": ref, "text": text, "likes": likes,
               "id": reference(ref, author, text)}
        buttons = [n for n in fields if label(n) == "回复" and n.get("clickable") == "true"
                   and rid(n) not in {"content", "title"}]
        yield row, author, buttons[0] if len(buttons) == 1 else None


def comments(root, ref):
    for row, _, _ in comment_targets(root, ref):
        yield row
