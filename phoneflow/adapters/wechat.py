"""Open a configured account through the Android launcher or the local chooser."""

from struct import unpack

from ..device.views import centre, label
from ..publishing import TargetUnavailable, unique
from ..runner import Action


class ProfileUnavailable(Exception):
    pass


def main_instance(tree, index):
    choices = sorted(centre(n) for n in tree.iter("node") if label(n) == "微信"
                     and n.get("package") == "com.zte.cn.doubleapp")
    if len(choices) != 2 or index not in (0, 1) or choices[0][0] == choices[1][0]:
        raise ProfileUnavailable
    return choices[index]


def share_picker(phone, target, *, dialog=False):
    """On this build the picker exposes a zero-size root. Use local text locations."""
    from ..device.windows_ocr import locations
    activity = "HalfScreenTransparentActivity" if dialog else "SelectConversationUI"
    png = phone.capture("com.tencent.mm", activity=activity)
    width, height = unpack(">II", png[16:24])

    def read(language):
        return locations(png, (0, 0, 1, 1), min(4, phone.control.remaining()), language)

    labels = read("zh-Hans-CN")
    names = read("en-US") if target.isascii() else labels
    return share_point(target, width, height, labels, names, dialog)


def share_point(target, width, height, labels, names, dialog):
    if not dialog:
        unique(p for s, p in labels if s == "选择一个聊天" and p[1] < height * .15)
        return unique(p for s, p in names if s == target and .16 * height < p[1] < .94 * height
                      and p[0] < width * .75)
    _, top = unique(p for s, p in labels if s in {"发送给：", "发送给:"} and p[0] < width * .5)
    send = unique(p for s, p in labels if s == "发送" and p[0] > width * .5 and p[1] > top)
    unique(p for s, p in names if s == target and top < p[1] < min(send[1], top + height * .13))
    return send


def registry(phone, settings):
    def open_wechat(ctx, *, account):
        if account != settings.get("profile", "main"):
            raise ProfileUnavailable
        fixed = settings.get("chooser") == "fixed"
        if fixed:
            x, y = settings["chooser_tap"]
        phone.start("-n", settings.get("component", "com.tencent.mm/.ui.LauncherUI"))
        if fixed:
            phone.pause(settings.get("chooser_wait_s", 0.8))
            phone.tap(x, y)
        return {"status": "submitted"}

    def prepare_send(ctx, *, account, target, text):
        if account != settings.get("profile", "main"):
            raise ProfileUnavailable
        allowed = settings.get("allowed_recipients", [])
        if not isinstance(allowed, list) or not target or target not in allowed or not text.strip():
            raise TargetUnavailable
        phone.start("-a", "android.intent.action.SEND", "-t", "text/plain", "--es",
                    "android.intent.extra.TEXT", text, "-n", "com.tencent.mm/.ui.tools.ShareImgUI")
        if settings.get("chooser") == "fixed":
            phone.pause(settings.get("chooser_wait_s", 0.8))
            phone.tap(*main_instance(phone.layout(), settings.get("share_chooser_index")))
        phone.pause(1.2)
        phone.tap(*share_picker(phone, target))
        phone.pause(0.95)
        button = share_picker(phone, target, dialog=True)
        return lambda: phone.tap(*button)

    return {"wechat.open": Action(open_wechat, device=True, retry_safe=False),
            "wechat.send": Action(prepare_send, device=True, publish=True)}
