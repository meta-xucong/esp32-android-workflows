"""Shared helpers for one in-memory Android view tree."""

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
