"""Optional public discussion metadata. Never visit a commenter's profile or tap Reply."""
import re
from collections import Counter

from ..device.views import bounds, centre, label, reference, size
from .cards import FOLDED
from .xhs_ui import comment_targets, recycler_owner

REPLY = re.compile(r"^回复\s*@?(.{1,48}?)[：:]")
ACCOUNT = re.compile(r"小红书号\s*[:：]\s*([A-Za-z0-9_.-]+)")


def discussion(tree, ref, legacy=None):
    width, height = size(tree)
    by_button = {button: (row, name) for row, name, button in comment_targets(tree, ref) if button is not None}
    counts = Counter(row["id"] for row, _ in by_button.values())
    tree_parents = {child: node for node in tree.iter("node") for child in node.findall("node")}
    records, folds = [], []
    for panel in tree.iter("node"):
        if not panel.get("class", "").endswith("RecyclerView"):
            continue
        root, known = None, {}
        for block in panel.findall("node"):
            kids = [n for n in block.iter("node") if recycler_owner(n, tree_parents) is panel]
            entries = [by_button[n] for n in kids if n in by_button]
            if len(entries) != 1:
                labelled = [n for n in kids if label(n)]
                if (not entries and root and len(labelled) == 1 and FOLDED.fullmatch(label(labelled[0]))
                        and len(bounds(labelled[0])) == 4):
                    x, y = centre(labelled[0])
                    if .10 * width < x < .8 * width and .12 * height < y < .9 * height:
                        folds.append((root["id"], (x, y)))
                        continue
                # A different/ambiguous list row invalidates the visible
                # context. Do not bind a later reply to a stale root.
                root, known = None, {}
                continue
            row, name = entries[0]
            if legacy:
                row["legacy_id"] = reference(legacy, name, row["text"])
            authors = [n for n in kids if n.get("clickable") == "true" and n.get("text", "").strip()
                       and label(n) == name]
            identity = ACCOUNT.search(authors[0].get("content-desc", "")) if len(authors) == 1 else None
            match = REPLY.match(row["text"])
            nested = bool(match or (len(bounds(block)) == 4 and bounds(block)[0] >= width * .08))
            if not nested:
                root, known = (row if counts[row["id"]] == 1 and len(authors) == 1 else None), {}
            reply_to = match[1].strip() if match else root["commenter_name"] if nested and root else None
            parents = known.get(reply_to, []) if match and root else [root["id"]] if nested and root else []
            row.update(commenter_name=name, commenter_ref=identity[1] if identity else None,
                       reply_to=reply_to, parent_id=parents[0] if len(parents) == 1 else None,
                       thread_ref=root["id"] if root else None, depth=int(nested))
            if nested and root:
                # Identical short replies under distinct roots must stay separate.
                row["id"] = reference(ref, root["id"], name, row["text"])
                if legacy:
                    row["legacy_id"] = reference(legacy, root["legacy_id"], name, row["text"])
            if root is not None:
                known.setdefault(name, []).append(row["id"])
            records.append(row)
    return records, folds
