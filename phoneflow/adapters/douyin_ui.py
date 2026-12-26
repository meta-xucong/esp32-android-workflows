"""Parse public Douyin cards, detail buttons and complete visible text comments."""

import re
from collections import Counter

from ..device.views import bounds, centre, label, number, reference, size
from .cards import FOLDED, excluded_card, identities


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
        rectangle=bounds(container)
        if len(rectangle)!=4:continue
        x, y, right, bottom = rectangle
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
        if len(bounds(title))!=4:continue
        point = centre(title)
        if not 0.16 * height < point[1] < 0.94 * height:
            continue
        author = next((label(n) for n in fields[fields.index(title) + 1:]
                       if n.get("text") and len(bounds(n))==4 and bounds(n)[0] < x + 0.55 * (right - x)), "")
        text = label(title)
        if not author or not text:continue
        yield {"platform": "douyin", "title": text, "likes": count, "author_name": author,
               **identities("douyin", author, text, 40), "kind": "video"}, point


def feed(root):
    """Extract one foreground video. Only explicit comment controls are tap targets."""
    width, height = size(root)
    titles, authors, like_values, panels = set(), set(), set(), set()
    for node in root.iter("node"):
        value = label(node)
        if not value or len(bounds(node))!=4 or node.get("package") not in (None,"","com.ss.android.ugc.aweme"):
            continue
        x, y = centre(node)
        desc = node.get("content-desc", "")
        if x > width * 0.74 and node.get("clickable") == "true" and desc.startswith("评论"):
            panels.add(((x,y),metric(desc)))
        elif x > width * 0.74 and ("点赞" in desc or "喜欢" in desc):
            count=metric(desc)
            if count is not None:like_values.add(count)
        elif x < width * 0.8 and y > height * 0.38:
            if value.startswith("@") and rid(node) in {"title", ""}:
                authors.add(value[1:].strip())
            elif rid(node) == "desc":
                titles.add(value)
    title=next(iter(titles)) if len(titles)==1 else ""
    author=next(iter(authors)) if len(authors)==1 else ""
    likes=next(iter(like_values)) if len(like_values)==1 else None
    panel,total=next(iter(panels)) if len(panels)==1 else (None,None)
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


def comment_blocks(root, ref, *, include_replies=False):
    for node in root.iter("node"):
        kind = node.get("class", "")
        if not node.get("content-desc") or not (kind.endswith("FrameLayout") or
                include_replies and kind.endswith("ViewGroup") and (rid(node) == "fkl" or
                any(rid(k) in {"avatar", "title", "content"} for k in node))):
            continue
        fields = list(node.iter("node"))
        authors = [n for n in fields if rid(n) == "title"]
        contents = [n for n in fields if rid(n) == "content" and n is not node]
        avatars = [n for n in fields if rid(n) == "avatar"]
        if not (len(authors) == len(contents) == len(avatars) == 1):
            continue
        author, text = label(authors[0]), label(contents[0])
        if not author or not text:
            continue
        likes = next((metric(label(n)) for n in fields if label(n).startswith("赞")
                      and "选中" in label(n)), None)
        row = {"platform": "douyin", "post_ref": ref, "text": text, "likes": likes,
               "id": reference(ref, author, text)}
        buttons = [n for n in fields if label(n) == "回复" and n.get("clickable") == "true"
                   and rid(n) not in {"content", "title"}]
        yield node, row, author, buttons[0] if len(buttons) == 1 else None


def compose_public_blocks(tree, ref):
    """Read top-level Compose comments without granting any new reply target.

    Current Android10 Douyin exposes a fixed row of eight children, no IDs:
    author/avatar buttons, one body, two metadata labels, reply, two reactions.
    An incomplete row or disputed identity is deliberately not parsed.
    Nested geometry is identified separately and must be bound to a visible
    root before it is returned as a public discussion row.
    """
    width, height = size(tree)
    for node in tree.iter("node"):
        children = node.findall("node")
        if (node.get("package") != "com.ss.android.ugc.aweme" or rid(node)
                or node.get("class") != "android.view.View" or len(children) not in (8, 9)):
            continue
        avatar, author, body, stamp, place, reply = children[:6]
        reaction, other = children[-2:]
        if len(children) == 9 and (children[6].get("class") != "android.widget.TextView"
                                   or children[6].get("clickable") != "true"):
            continue
        if (any(n.get("package") != "com.ss.android.ugc.aweme" for n in children)
                or avatar.get("class") != "android.widget.Button" or author.get("class") != "android.widget.Button"
                or avatar.get("clickable") != "true" or author.get("clickable") != "true"
                or body.get("class") != "android.view.View"
                or any(n.get("class") != "android.widget.TextView" for n in (stamp, place, reply))
                or label(reply) != "回复" or reply.get("clickable") != "true"
                or any(n.get("clickable") != "true" for n in (reaction, other))):
            continue
        name = author.get("text", "").strip()
        if not name or avatar.get("text") or avatar.get("content-desc") != name + "的头像":
            continue
        text_nodes = [n for n in body.findall("node") if n.get("class") == "android.widget.TextView"
                      and n.get("text", "").strip()]
        if len(text_nodes) != 1:
            continue
        content = text_nodes[0]
        if content.get("package") != "com.ss.android.ugc.aweme" or content.get("clickable") == "true":
            continue
        rects = [bounds(n) for n in (node, avatar, author, body, content, stamp, place, reply, reaction, other)]
        if any(len(r) != 4 or r[0] >= r[2] or r[1] >= r[3] for r in rects):
            continue
        row, a, u, b, t, st, pl, rep, like, end = rects
        nested = .12*width <= row[0] < .32*width
        if len(children) == 9 and not nested:
            continue
        if not (0 <= row[0] < .32*width and row[2] >= .85*width
                and row[1] == a[1] == u[1] and a[0] == row[0] and a[2] <= u[0] == b[0]
                and u[3] <= b[1] <= t[1] < t[3] <= b[3] <= st[1]
                and b[0] <= t[0] < t[2] <= b[2] <= row[2]
                and st[0] == b[0] and st[2] <= pl[0] < pl[2] <= rep[0] < rep[2] <= like[0]
                and st[1] == pl[1] == rep[1] and rep[3] <= row[3] <= height
                and like[2] <= end[0] < end[2] <= row[2]):
            continue
        text = content.get("text", "").strip()
        if not text or re.match(r"回复\s*@?[^：:]{1,48}[：:]", text):
            continue
        likes = next((metric(label(n)) for n in reaction.iter("node")
                      if label(n).startswith("赞") and "选中" in label(n)), None)
        result = {"platform": "douyin", "post_ref": ref, "text": text, "likes": likes,
                  "id": reference(ref, name, text), "read_scope": "visible_top_level"}
        yield node, result, name, nested


def compose_public_rows(tree, ref):
    for _, row, name, nested in compose_public_blocks(tree, ref):
        if not nested:
            yield row, name


def compose_discussion(tree, ref, legacy=None, *, allow_folds=False):
    """Bind only contiguous, complete rows within the same native list group."""
    parents = {child: node for node in tree.iter("node") for child in node.findall("node")}
    blocks = {n: (r, a, nested) for n, r, a, nested in compose_public_blocks(tree, ref)}
    wrappers = {parents[n]: n for n in blocks if n in parents and len(parents[n]) == 1}
    root_counts = Counter(row["id"] for row, _, nested in blocks.values() if not nested)
    groups = dict.fromkeys(parents[w] for w in wrappers if w in parents and
                           parents[w].get("package") == "com.ss.android.ugc.aweme")
    entries, folds = [], []
    for group in groups:
        root = None
        last_row = None
        for wrapper in group.findall("node"):
            if wrapper in wrappers:
                node = wrappers[wrapper]
                result, name, nested = blocks[node]
                row = dict(result)
                if nested:
                    if root is None or last_row is None or bounds(node)[1] < last_row[3]:
                        root = last_row = None
                        continue
                    row["id"] = reference(ref, root["id"], name, row["text"])
                    row["read_scope"] = "visible_compose_threads"
                    if legacy:
                        row["legacy_id"] = reference(legacy, root["legacy_id"], name, row["text"])
                    row.update(commenter_name=name, commenter_ref=None, reply_to=None, parent_id=None,
                               thread_ref=root["id"], depth=1)
                else:
                    if legacy:
                        row["legacy_id"] = reference(legacy, name, row["text"])
                    row.update(commenter_name=name, commenter_ref=None, reply_to=None, parent_id=None,
                               thread_ref=row["id"], depth=0)
                    root = row if root_counts[row["id"]] == 1 else None
                entries.append((row, name, None))
                last_row = bounds(node)
                continue
            # One standard fold is adjacent to the verified row group. The
            # exact control must contain the visible label, not a comment body.
            action = wrapper[0] if len(wrapper) == 1 else None
            labels = [n for n in action.findall("node") if FOLDED.fullmatch(label(n))] if action is not None else []
            outer, hit = bounds(wrapper), bounds(action) if action is not None else ()
            if (root is not None and last_row is not None and wrapper.get("clickable") == "true" and action is not None
                    and all(n.get("package") == "com.ss.android.ugc.aweme" for n in (wrapper, action))
                    and action.get("clickable") == "true" and len(labels) == 1
                    and labels[0].get("class") == "android.widget.TextView"
                    and len(outer) == len(hit) == len(bounds(labels[0])) == 4):
                lab = bounds(labels[0])
                if (outer[1] == last_row[3] and labels[0].get("package") == "com.ss.android.ugc.aweme"
                        and outer[0] <= hit[0] <= lab[0] < lab[2] <= hit[2] <= outer[2]
                        and outer[1] <= hit[1] <= lab[1] < lab[3] <= hit[3] <= outer[3]):
                    if allow_folds:
                        folds.append((root["id"], centre(action)))
                    # A fold is a boundary; no subsequent unrelated wrapper
                    # can be attached to this root until another root appears.
                    root = last_row = None
                    continue
            root = last_row = None
    return entries, folds


def comment_targets(root, ref):
    for _, row, author, button in comment_blocks(root, ref):
        yield row, author, button


def comments(root, ref, legacy_ref=None):
    existing = list(comment_targets(root, ref))
    rows = ((row, author) for row, author, _ in existing) if existing else compose_public_rows(root, ref)
    for row, author in rows:
        if legacy_ref:
            row["legacy_id"] = reference(legacy_ref, author, row["text"])
        yield row


def discussion(tree, ref, legacy=None, *, allow_compose_folds=False):
    """Keep the public author and hierarchy of visible rows. Do not infer an unseen parent."""
    width, height = size(tree)
    blocks = {n: (row, name, button) for n, row, name, button in comment_blocks(tree, ref, include_replies=True)}
    if not blocks:
        # Native Compose support remains read-only; no external reply points.
        entries, folds = compose_discussion(tree, ref, legacy, allow_folds=allow_compose_folds)
        if entries:
            return entries, folds
        # A root-only standalone tree can support sampling but not an inferred
        # thread. This also preserves simple synthetic/older fixtures.
        for row, name in compose_public_rows(tree, ref):
            if legacy:
                row["legacy_id"] = reference(legacy, name, row["text"])
            row.update(commenter_name=name, commenter_ref=None, reply_to=None, parent_id=None,
                       thread_ref=row["id"], depth=0)
            entries.append((row, name, None))
        return entries, []
    inside = {kid for n in blocks for kid in n.iter("node") if kid is not n}
    containers = {child: parent for parent in tree.iter("node") for child in parent.findall("node")}
    def nesting(node, row):
        avatar = next(k for k in node.iter("node") if rid(k) == "avatar")
        match = re.match(r"回复\s*@?(.{1,48}?)[：:]", row["text"])
        return bool(match or (len(bounds(avatar)) == 4 and bounds(avatar)[0] >= width * .12)), match
    root_counts = Counter(row["id"] for node, (row, _, _) in blocks.items() if not nesting(node, row)[0])
    entries, folds = [], []
    root, known, root_parent = None, {}, None
    for n in tree.iter("node"):
        if n in inside:
            continue
        if n not in blocks:
            if (root and containers.get(n) is root_parent and FOLDED.fullmatch(label(n)) and len(bounds(n)) == 4
                    and rid(n) not in {"title", "content"} and not len(n)):
                x, y = centre(n)
                if .1 * width < x < .8 * width and .12 * height < y < .91 * height:
                    folds.append((root["id"], (x, y)))
                    continue
            if root is not None and containers.get(n) is root_parent:
                root, known, root_parent = None, {}, None
            continue
        row, name, button = blocks[n]
        fields = list(n.iter("node"))
        names = [node for node in fields if rid(node) == "title"]
        account = re.search(r"抖音号\s*[:：]\s*([A-Za-z0-9_.-]+)", names[0].get("content-desc", ""))
        nested, match = nesting(n, row)
        if legacy:
            row["legacy_id"] = reference(legacy, name, row["text"])
        if not nested:
            root, known = (row if root_counts[row["id"]] == 1 else None), {}
            root_parent = containers.get(n) if root else None
        elif root is not None and containers.get(n) is not root_parent:
            root, known, root_parent = None, {}, None
        reply_to = match[1].strip() if match else root["commenter_name"] if nested and root else None
        parents = known.get(reply_to, []) if match and root else [root["id"]] if nested and root else []
        if nested and root:
            row["id"] = reference(ref, root["id"], name, row["text"])
            if legacy:
                row["legacy_id"] = reference(legacy, root["legacy_id"], name, row["text"])
        row.update(commenter_name=name, commenter_ref=account[1] if account else None,
                   reply_to=reply_to, parent_id=parents[0] if len(parents) == 1 else None,
                   thread_ref=root["id"] if root else None, depth=int(nested))
        if root is not None:
            known.setdefault(name, []).append(row["id"])
        entries.append((row, name, button))
    return entries, folds


def tiles(tree):
    """A public works grid exposes popularity next to the cover, often without a title."""
    width, height = size(tree)
    for group in tree.iter("node"):
        if rid(group) != "container" or len(bounds(group)) != 4:
            continue
        left, top, right, bottom = bounds(group)
        if not (.26 * width < right - left < .4 * width and bottom - top > .30 * width
                and top > .09 * height and bottom < .99 * height):
            continue
        fields = list(group.iter("node"))
        if not any(rid(n) == "cover" for n in fields) or excluded_card(group, None):
            continue
        points = [centre(n) for n in fields if n.get("clickable") == "true"
                  and len(bounds(n)) == 4 and bounds(n)[2] - bounds(n)[0] > .25 * width]
        if len(set(points)) != 1:
            continue
        counts = [number(label(n)) for n in fields if label(n) and len(bounds(n)) == 4
                  and bounds(n)[1] > top + (bottom - top) * .65 and number(label(n)) is not None]
        yield {"point": points[0], "pinned": any(label(n) == "置顶" for n in fields),
               "likes": counts[0] if len(counts) == 1 else None}
