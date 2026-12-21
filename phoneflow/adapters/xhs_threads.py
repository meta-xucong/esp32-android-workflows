"""Optional public discussion metadata. Never visit a commenter's profile or tap Reply."""
import re

from ..device.views import bounds, centre, label, reference, size
from .cards import FOLDED
from .xhs_ui import comment_targets

REPLY = re.compile(r"^回复\s*@?(.{1,48}?)[：:]")
ACCOUNT = re.compile(r"小红书号\s*[:：]\s*([A-Za-z0-9_.-]+)")


def discussion(tree, ref, legacy=None):
    width, height = size(tree)
    by_button = {button: (row, name) for row, name, button in comment_targets(tree, ref)}
    records, folds = [], []
    for panel in tree.iter("node"):
        if not panel.get("class", "").endswith("RecyclerView"):
            continue
        root, known = None, {}
        for block in panel.findall("node"):
            kids = list(block.iter("node"))
            entry = next((by_button[n] for n in kids if n in by_button), None)
            if not entry:
                labelled = [n for n in kids if label(n)]
                if (root and len(labelled) == 1 and FOLDED.fullmatch(label(labelled[0]))
                        and len(bounds(labelled[0])) == 4):
                    x, y = centre(labelled[0])
                    if .10 * width < x < .8 * width and .12 * height < y < .9 * height:
                        folds.append((root["id"], (x, y)))
                continue
            row, name = entry
            if legacy:
                row["legacy_id"] = reference(legacy, name, row["text"])
            author = next(n for n in kids if n.get("clickable") == "true" and n.get("text", "").strip()
                          and label(n) == name)
            identity = ACCOUNT.search(author.get("content-desc", ""))
            match = REPLY.match(row["text"])
            nested = bool(match or (len(bounds(block)) == 4 and bounds(block)[0] >= width * .08))
            if not nested:
                root, known = row, {}
            reply_to = match[1].strip() if match else root["commenter_name"] if nested and root else None
            parents = known.get(reply_to, []) if match else [root["id"]] if nested and root else []
            row.update(commenter_name=name, commenter_ref=identity[1] if identity else None,
                       reply_to=reply_to, parent_id=parents[0] if len(parents) == 1 else None,
                       thread_ref=root["id"] if root else None, depth=int(nested))
            if nested and root:
                # Identical short replies under distinct roots must stay separate.
                row["id"] = reference(ref, root["id"], name, row["text"])
                if legacy:
                    row["legacy_id"] = reference(legacy, root["legacy_id"], name, row["text"])
            known.setdefault(name, []).append(row["id"])
            records.append(row)
    return records, folds
