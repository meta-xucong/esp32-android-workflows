"""Scoped WeChat editor actions. A draft and a send require different requests."""
import re

from ..device.text_input import DraftInUse, prepare_text
from ..device.views import bounds, centre, label, size
from ..publishing import TargetUnavailable, unique
from .wechat_dialog import ProfileUnavailable, locate
from .wechat_views import PACKAGE, chat_name, editor, visible


class AttachmentUnavailable(TargetUnavailable):
    """No readable choice for the single requested MediaStore item."""


class MemberUnavailable(TargetUnavailable):
    """No unique individual in the visible mention picker."""


def require_recipient(settings, account, target):
    if account != settings.get("profile", "main"):
        raise ProfileUnavailable
    allowed = settings.get("allowed_recipients", [])
    if not isinstance(allowed, list) or not isinstance(target, str) or not target.strip() or target not in allowed:
        raise TargetUnavailable


def member_point(tree, member):
    nodes = list(visible(tree))
    headings = {"选择提醒的人", "选择要提醒的人", "选择要提醒的群成员", "选择群成员"}
    headers = [n for n in nodes if label(n) in headings]
    if len(headers) != 1 or not individual(member):
        raise MemberUnavailable
    top = bounds(headers[0])[3]
    points = [centre(n) for n in nodes if bounds(n)[1] >= top and not editor(n)
              and n.get("text") == member]
    if len(points) != 1:
        raise MemberUnavailable
    return points[0]


def individual(member):
    return (isinstance(member, str) and member.strip() == member and member.isprintable()
            and member.lstrip("@＠") not in {"", "所有人", "全体成员", "所有成员", "全部成员", "全员"})


def compose(source, settings, send, /, ctx, *, account, target, kind, text, member):
    require_recipient(settings, account, target)
    if (kind not in {"contact", "group"} or not isinstance(text, str) or not text.strip()
            or not isinstance(member, str) or member and (kind != "group" or not individual(member))):
        raise TargetUnavailable
    phone = source.phone
    write = None if send else prepare_text(phone, PACKAGE, text, focused=True)
    _, candidate, _ = locate(source, ctx, account, target, kind)
    if candidate is None:
        raise TargetUnavailable
    source.open(candidate)
    phone.pause(.7)
    tree = phone.layout()
    chat_name(tree, candidate)
    _, height = size(tree)
    field = unique(n for n in visible(tree) if editor(n) and centre(n)[1] > height * .35)
    existing = field.get("text", "")
    if send:
        # Select only an existing, explicitly requested draft and its own adjacent send button.
        # WeChat's mention suffix includes a four-per-em space. Never omit a missing mention.
        expected = text + ("@" + member + "\u2005" if member else "")
        if existing != expected:
            raise TargetUnavailable
        _, top, right, bottom = bounds(field)
        button = unique(centre(n) for n in visible(tree) if label(n) == "发送" and not editor(n)
                        and centre(n)[0] > right and top <= centre(n)[1] <= bottom
                        and n.get("enabled") != "false")
        return lambda: phone.tap(*button)
    if existing:
        raise DraftInUse

    def draft():
        phone.tap(*centre(field))
        phone.pause(.35)
        write()
        if member:
            # Append a native mention after writing the body, so ACTION_SET_TEXT cannot erase it.
            phone.key("MOVE_END")
            from ..device.hid_control import controller
            hid = controller(phone)
            if hid is not None:
                hid.prepare_text("@", PACKAGE)(expected_prefix=text)
            else:
                phone.text("@")
            phone.pause(.55)
            phone.tap(*member_point(phone.layout(), member))

    return draft


def attachment_type(phone, uri, mime, *, image):
    """Resolve one exact existing phone-side item. Never fall back to sharing text or a folder."""
    if not isinstance(uri, str) or not isinstance(mime, str):
        raise AttachmentUnavailable
    resource = re.fullmatch(r"content://media/(?:external|external_primary)/(images/media|file|downloads)/([1-9]\d*)", uri)
    if (not resource or not re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", mime)
            or image != mime.startswith("image/") or resource[1] == "images/media" and not image):
        raise AttachmentUnavailable
    result = phone.shell("content", "query", "--uri", uri, "--projection", "_id:mime_type:_size")
    rows = [row.strip() for row in result.decode("utf8", "replace").splitlines() if row.startswith("Row:")]
    if len(rows) != 1:
        raise AttachmentUnavailable
    fields = dict(re.findall(r"(_id|mime_type|_size)=([^,\s]+)", rows[0]))
    if (fields.get("_id") != resource[2] or fields.get("mime_type") != mime
            or not re.fullmatch(r"[1-9]\d*", fields.get("_size", ""))):
        raise AttachmentUnavailable
    return mime
