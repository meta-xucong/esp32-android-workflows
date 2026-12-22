"""Business content from WeChat accessibility trees. No screenshots or UI dumps on disk."""
import re
from dataclasses import dataclass

from ..device.android import LayoutUnavailable
from ..device.views import bounds, centre, label, size
from . import wechat_message_meta as meta

PACKAGE = "com.tencent.mm"
SECTIONS = {"联系人": "contact", "群聊": "group"}
END = {"聊天记录", "公众号", "小程序", "服务", "搜一搜", "视频号", "网络结果", "搜索建议", "最近使用"}
TIME = re.compile(r"(?:(?:昨天|前天|星期[一二三四五六日天]|周[一二三四五六日天]|(?:\d{4}年)?\d{1,2}月\d{1,2}日)\s*)?"
                  r"(?:凌晨|早上|上午|中午|下午|晚上)?\s*\d{1,2}[:：]\d{2}")
MEDIA = {"[图片]": "image", "[语音]": "voice", "[文件]": "file", "[视频]": "video", "[表情]": "sticker"}


@dataclass(frozen=True)
class Candidate:
    kind: str
    name: str
    point: tuple | None = None
    members: int | None = None
    index: int = 0

    def public(self):
        return {"kind": self.kind, "name": self.name,
                **({"members": self.members} if self.members is not None else {})}


def visible(tree):
    for node in tree.iter("node"):
        if node.get("package") != PACKAGE or node.get("visible-to-user") == "false":
            continue
        box = bounds(node)
        if len(box) == 4 and box[2] > box[0] and box[3] > box[1]:
            yield node


def editor(node):
    return node.get("class", "").endswith(("EditText", "AutoCompleteTextView"))


def group_title(title):
    match = re.fullmatch(r"(.+?)\s*[（(](\d+)[）)]", title)
    return (match[1], int(match[2])) if match else (title, None)


def search_results(tree):
    """Only primary names in the local contacts/groups sections can be opened."""
    section, targets, hidden = None, [], set()
    nodes = sorted((n for n in visible(tree) if label(n) and not editor(n)),
                   key=lambda n: (bounds(n)[1], bounds(n)[0]))
    for node in nodes:
        text = label(node)
        if text in SECTIONS:
            section = SECTIONS[text]
        elif text in END or text.startswith(("搜索网络", "搜一搜", "更多聊天记录")):
            section = None
        elif section and re.match(r"^(?:查看)?更多(?:联系人|群聊|结果)?", text):
            hidden.add(section)
            section = None
        elif section and node.get("text", "").strip() and not text.startswith(
                ("微信号", "昵称：", "群成员", "包含：", "备注：", "地区：", "群聊名称：", "匹配群成员")):
            name, count = group_title(text) if section == "group" else (text, None)
            targets.append(Candidate(section, name, centre(node), count))
    return targets, hidden


def chat_name(tree, candidate):
    """Identify the conversation which owns a list/editor, on that same content read."""
    _, height = size(tree)
    list_items = {child for parent in visible(tree)
                  if parent.get("class", "").endswith(("ListView", "RecyclerView"))
                  for child in parent.iter("node")}
    for node in visible(tree):
        if node in list_items or editor(node) or centre(node)[1] > height * .16:
            continue
        name = label(node)
        if candidate.kind == "group":
            name = group_title(name)[0]
        if name == candidate.name:
            return
    raise LayoutUnavailable


def media(node, value):
    if value in MEDIA:
        return MEDIA[value]
    if value.startswith("[语音]") or re.fullmatch(r'\d{1,3}["″]', value):
        return "voice"
    if node.get("text"):
        return None
    for prefix, kind in (("图片", "image"), ("语音", "voice"), ("文件", "file"), ("视频", "video")):
        if value.startswith(prefix):
            return kind
    return None


def message_page(tree, candidate):
    chat_name(tree, candidate)
    width, _ = size(tree)
    lists = [n for n in visible(tree) if n.get("class", "").endswith(("ListView", "RecyclerView"))]
    if not lists:
        raise LayoutUnavailable
    region = max(lists, key=lambda n: bounds(n)[3] - bounds(n)[1])
    rows = []
    pending_time = None
    for row in region.findall("node"):
        fields = [n for n in visible(row) if label(n) and not editor(n)]
        avatars = [n for n in fields if n.get("content-desc", "").endswith("头像")]
        values = [n for n in fields if n not in avatars and not n.findall("node")]
        clock = pending_time
        if values and TIME.fullmatch(label(values[0])) and (len(values) > 1 or not avatars):
            clock = label(values.pop(0))
        if not values:
            pending_time = clock
            continue
        pending_time = None
        # An embedded reply/quote can itself contain an avatar: only the
        # actual outer left/right message rail is sender evidence.
        outer=[n for n in avatars if centre(n)[0]<width*.16 or centre(n)[0]>width*.84]
        avatar=outer[0] if len(outer)==1 else None
        own=avatar is not None and centre(avatar)[0]>width*.84
        sender="我" if own else None
        if avatar is not None and not own:
            if candidate.kind=="contact":sender=candidate.name
            else:
                name=label(avatar).removesuffix("头像").removesuffix("的").strip()
                if name and name not in {"我","群成员","联系人","用户"}:
                    sender=name
                    # Never mistake the first line of a multiline message or
                    # a quoted speaker for its author. Strip an explicit
                    # displayed nickname only when the avatar agrees.
                    if len(values)>1 and label(values[0])==sender and not media(values[0],label(values[0])):
                        values.pop(0)
        quotes=[(n,q) for n in values if (q:=meta.semantic_quote(n))]
        quote=quotes[0][1] if len(quotes)==1 else None
        if quote:values=[n for n in values if n is not quotes[0][0]]
        if not values:continue
        kind = next((m for n in values if (m := media(n, label(n)))), "text")
        text = "\n".join(label(n) for n in values) if kind == "text" else None
        if not avatars and len(values) == 1 and abs(centre(values[0])[0] - width * .5) < width * .07:
            sender = None
            if kind == "text":
                kind = "system"
        record={"time":clock,"sender":sender,"type":kind,"text":text}
        if quote:record["quote_text"]=quote
        if kind=="file":
            visible_name=meta.filename([label(n) for n in values])
            if visible_name:record["filename"]=visible_name
        if kind=="voice":
            seconds=meta.duration([label(n) for n in values])
            if seconds is not None:record["duration_seconds"]=seconds
        rows.append(record)
    return rows, bounds(region)
