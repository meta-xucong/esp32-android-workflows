"""Parse visible Xiaohongshu cards, author fields and comment rows."""

import re

from ..device.commands import UserActionRequired
from ..device.views import bounds, centre, label, number, reference, size
from .cards import excluded_card, identities


def _paired_caption(text):
    """A single full caption or two identical, space-separated copies."""
    # Spaces inside identifiers or numbers can change meaning. Only drop
    # layout spaces around CJK text, punctuation and before topic delimiters.
    text=" ".join(text.split())
    clean=re.sub(r"(?<=[\u3400-\u9fff，。？！]) | (?=[\u3400-\u9fff，。？！#])","",text)
    mid=len(clean)//2
    if mid>=24 and clean[:mid]==clean[mid:]:
        # Do not fold ordinary repetitions inside a headline.
        remaining=len(clean[:mid].replace(" ",""))
        for part in text.split(" "):
            remaining-=len(part)
            if not remaining:return clean[:mid],True
            if remaining<0:break
    return clean,False


def repeated_public_card(card,post):
    """Read-only search recovery. Never used to address replies or interactions."""
    date=post.get("published")
    if (not re.fullmatch(r"\d{4}[-./年]\d{1,2}[-./月]\d{1,2}日?",date or "")
            or date!=card.get("published") or not post.get("author_name")
            or card.get("author_name")!=post["author_name"]):return False
    for row in (card,post):
        if row.get("platform")!="xhs" or not row.get("title"):return False
        expected=identities("xhs",row["author_name"],row["title"],24)
        if any(row.get(key)!=val for key,val in expected.items()):return False
    first,twice=_paired_caption(post["title"])
    second,again=_paired_caption(card["title"])
    return (twice!=again and first==second and "#" in first
            and post["legacy_ref"]==card["legacy_ref"])


def result_sort(tree):
    """Recognise the two mutually exclusive native search sort buttons, never a note."""
    width,height=size(tree)
    choices={}
    for n in tree.iter("node"):
        if (n.get("class","").split(".")[-1]!="Button" or n.get("clickable")!="true"
                or n.get("enabled")!="true" or len(n)!=1 or len(n[0])!=1):continue
        item=n[0][0]
        name=label(item)
        if (name not in ("综合","最新") or len(item) or not item.get("class","").endswith("TextView")
                or item.get("selected") not in ("true","false")
                or n[0].get("selected")!=item.get("selected")
                or any(m.get("package")!="com.xingin.xhs" or m.get("visible-to-user")=="false"
                       or len(bounds(m))!=4 or label(m) not in ("",name)
                       or m is not n and m.get("clickable")=="true" for m in (n,n[0],item))):continue
        l,t,r,b=bounds(n)
        x,y=centre(item)
        if not (0<=l<x<r<width*.48 and height*.1<t<y<b<=height*.82
                and width*.08<=r-l<=width*.22 and height*.03<=b-t<=height*.1):continue
        if name in choices:return
        choices[name]=(item.get("selected")=="true",bounds(n))
    if set(choices)!={"综合","最新"}:return
    a,(_,top,right,bottom)=choices["综合"]
    b,(left,y,_,end)=choices["最新"]
    if a==b or not 0<=left-right<.08*width or max(abs(top-y),abs(bottom-end))>.01*height:return
    return ("综合" if a else "最新"),{key:box for key,(_,box) in choices.items()}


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


def _avatar_author(container, fields, left, width):
    """Some cards expose a clickable avatar and non-clickable author/date rows."""
    avatars=[n for n in container.iter("node") if n.get("clickable")=="true"
             and n.get("class","").endswith("ImageView") and len(bounds(n))==4
             and centre(n)[0]<left+width*.25]
    if len(avatars)!=1:
        return None
    _,top,right,bottom=bounds(avatars[0])
    candidates=[]
    for index,field in enumerate(fields):
        if not index or len(bounds(field))!=4 or len(bounds(fields[index-1]))!=4:
            continue
        x,y,_,b=bounds(field)
        if (right<=x<left+width*.52 and y<(top+bottom)//2<=b+(bottom-top)*.2
                and b>=top and bounds(fields[index-1])[3]<=y):
            candidates.append(index)
    return candidates[0] if len(candidates)==1 else None


CARD_DATE = re.compile(r"(?:(?:\d{4}[-./年])?\d{1,2}[-./月]\d{1,2}日?|\d+(?:小时|天|分钟)前|昨天|今天|刚刚|前天)")


def avatar_card_fields(node, fields):
    """New search card: a separate headline and footer with avatar/name/date.

    Do not infer an author from a generic text list. Require the distinct
    footer shape observed on current Android10 XHS and on-screen geometry.
    """
    children = node.findall("node")
    if node.get("package") != "com.xingin.xhs" or len(children) != 3:
        return None
    cover, title, footer = children
    if (title.get("class") != "android.widget.TextView" or not label(title)
            or not any(n.get("class") == "android.widget.ImageView" for n in cover.iter("node"))):
        return None
    groups = footer.findall("node")
    if len(groups) != 2:
        return None
    identity, reaction = groups
    profile = identity.findall("node")
    reaction_children = reaction.findall("node")
    if (len(profile) != 2 or reaction.get("clickable") != "true" or len(reaction_children) != 2
            or reaction_children[0].get("class") != "android.widget.ImageView"
            or reaction_children[1].get("class") != "android.widget.TextView"
            # A bare like label occupies the counter slot when no number
            # is displayed. Keep it unknown, never infer a zero or an author.
            or (number(label(reaction_children[1])) is None and
                (label(reaction_children[1])!="赞" or reaction_children[1].get("clickable")=="true"
                 or any(n.get("package")!=node.get("package") for n in reaction_children)))):
        return None
    avatar, meta = profile
    names = meta.findall("node")
    if (avatar.get("class") != "android.widget.ImageView" or avatar.get("clickable") != "true"
            or len(names) != 2 or any(n.get("class") != "android.widget.TextView" for n in names)):
        return None
    author, date = names
    if (any(n.get("package") != "com.xingin.xhs" for n in (cover,title,footer,avatar,author,date,reaction))
            or not label(author) or not CARD_DATE.fullmatch(label(date)) or CARD_DATE.fullmatch(label(author))):
        return None
    rects = [bounds(n) for n in (node, cover, title, footer, avatar, author, date, reaction)]
    if any(len(r) != 4 or r[0] >= r[2] or r[1] >= r[3] for r in rects):
        return None
    card, c, t, f, a, u, d, like = rects
    if not (card[0] <= c[0] <= t[0] and c[3] <= t[1] <= t[3] <= f[1]
            and f[3] <= card[3] and f[1] <= a[1] < a[3] <= f[3]
            and a[2] <= u[0] < u[2] <= like[0] and u[3] <= d[1] < d[3] <= f[3]
            and u[1] >= f[1] and d[0] >= a[2] and d[2] <= like[0]
            and f[1] <= like[1] < like[3] <= f[3] and card[0]+.6*(card[2]-card[0]) <= like[0] < like[2] <= card[2]):
        return None
    if author not in fields or title not in fields:
        return None
    return [title], fields.index(author)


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
        separated = len(node)==3 and node[1].get("class")=="android.widget.TextView"
        if (separated and author_index is not None and len(node[2])==2
                and fields[author_index] in node[2][1].iter("node")
                and any(n.get("class")=="android.widget.ImageView" and n.get("clickable")=="true"
                        for n in node[2][0].iter("node"))):
            # A clickable counter belongs to the reaction control, not the author.
            continue
        if author_index is None and not separated:
            author_index = _avatar_author(node,fields,x,right-x)
        if not author_index:
            variant = avatar_card_fields(node, fields)
            if variant is None:
                continue
            titles, author_index = variant
        else:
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


def recycler_owner(node, parents):
    """Nearest list owner; nested lists cannot impersonate an outer row."""
    current = parents.get(node)
    while current is not None:
        if current.get("class", "").endswith("RecyclerView"):
            return current
        current = parents.get(current)
    return None


def comment_targets(root, ref):
    """Use complete visible comment rows, excluding prompts and folded replies."""
    check_prompt(root)
    parents = {child: node for node in root.iter("node") for child in node.findall("node")}
    for group in root.iter("node"):
        if not group.get("class", "").endswith("RecyclerView"):
            continue
        for row in group.findall("node"):
            texts = [n for n in row.iter("node") if n.get("text", "").strip() and recycler_owner(n, parents) is group]
            ends = [i for i, n in enumerate(texts) if re.search(r"\s回复$", label(n))]
            if len(ends) != 1:
                continue
            end = ends[0]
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
