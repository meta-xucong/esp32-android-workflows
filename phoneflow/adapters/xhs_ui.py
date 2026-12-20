"""Parse public Xiaohongshu views in memory. Coordinates expire with each view."""

import hashlib
import re


def bounds(node):
    return tuple(map(int, re.findall(r"\d+", node.get("bounds", ""))))


def centre(node):
    x, y, right, bottom = bounds(node)
    return (x + right) // 2, (y + bottom) // 2


def size(root):
    return bounds(root.find("node"))[2:]


def label(node):
    return (node.get("text") or node.get("content-desc") or "").strip()


def number(value):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(万|千|[wWkK])?\+?", value.replace(",", ""))
    if not match:
        return None
    scale = {"万": 10000, "千": 1000, "w": 10000, "k": 1000}
    return int(float(match[1]) * scale.get((match[2] or "").lower(), 1))


def reference(*fields):
    """Local grouping key. No stable platform ID is exposed in the list."""
    return hashlib.sha256("\x1f".join(fields).encode()).hexdigest()[:20]


def cards(root):
    width, height = size(root)
    for node in root.iter("node"):
        if node.get("clickable") != "true" or len(node) == 0:
            continue
        x, y, right, bottom = bounds(node)
        if not 0.36 * width < right - x < 0.59 * width or bottom - y < 0.10 * height:
            continue
        fields = [n for n in node.iter("node") if n.get("text", "").strip()]
        if any(label(n) in {"广告", "赞助"} for n in fields):
            continue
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
