"""Local fallback for the WeChat build that exposes a single zero-area node."""
import re
from struct import unpack

from ..device.android import LayoutUnavailable
from ..publishing import TargetUnavailable
from .wechat_views import PACKAGE, Candidate

HEADINGS = {"联系人", "群聊", "最常使用", "聊天记录", "小程序", "公众号", "服务",
            "更多联系人", "更多群聊", "文件", "视频号", "搜一搜", "搜索建议"}


def contact_rows(target, width, height, scan):
    """Only contact sections and explicitly labelled frequent contacts. Never chat snippets."""
    labels = scan((0, .095, 1, .82), "zh-Hans-CN")
    sections = sorted((y, s) for s, (x, y) in labels if x < width * .16 and s in HEADINGS)
    hidden = {"contact"} if any(s == "更多联系人" for _, s in sections) else set()
    found = []
    for i, (top, title) in enumerate(sections):
        if title not in {"最常使用", "联系人"}:
            continue
        end = sections[i + 1][0] if i + 1 < len(sections) else int(height * .91)
        if end <= top:
            continue
        region = (.146, top / height, .84, (end - top) / height)
        for text, (x, y) in scan(region, "en-US"):
            if not (top < y < end and .16 * width < x < .78 * width):
                continue
            # A faint underscore can be read as a space. Re-crop in memory, accept exact text only.
            if text != target and "_" in target and text.replace(" ", "_") == target:
                line = (.15, y / height - .025, .80, .05)
                matches = [s for s, _ in scan(line, "en-US") if s == target]
                if len(matches) == 1:
                    text = target
            if target not in text:
                continue
            if title == "最常使用" and not any(
                    s == "联系人" and .16 * width < sx < .48 * width and top < sy < end
                    and 0 < sy - y < height * .047 for s, (sx, sy) in labels):
                continue
            found.append(Candidate("contact", text, (x, y)))
    return found, hidden


def search(phone, target, kind, settings):
    from ..device.windows_ocr import locations
    if kind != "contact" or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", target):
        raise TargetUnavailable

    def scan(region, language="zh-Hans-CN"):
        return locations(png, region, min(4, phone.control.remaining()), language)

    try:
        png = phone.capture(PACKAGE, activity="LauncherUI")
    except LayoutUnavailable:
        # A previous search can remain at the top of this instance's activity stack.
        phone.require_focus(PACKAGE, activity="FTSMainUI")
        phone.key("BACK")
        phone.pause(.45)
        try:
            png = phone.capture(PACKAGE, activity="LauncherUI")
        except LayoutUnavailable:
            phone.require_focus(PACKAGE, activity="FTSMainUI")
            phone.key("BACK")
            phone.pause(.45)
            png = phone.capture(PACKAGE, activity="LauncherUI")
    width, height = unpack(">II", png[16:24])
    titles = [(x, y) for name, (x, y) in scan((0, .037, 1, .058))
              if re.fullmatch(r"微信(?:[（(]\d+[）)])?", name) and .38 * width < x < .62 * width]
    if len(titles) != 1 or width >= height:
        raise LayoutUnavailable
    phone.tap(round(width * .831), titles[0][1])
    phone.pause(.85)
    # This is a package-scoped editor write, never send raw keys to an arbitrary app.
    phone.require_focus(PACKAGE, activity="FTSMainUI")
    if settings.get("search_shift"):
        phone.key("SHIFT_LEFT")
        phone.pause(.4)
    # Some physical-keyboard IMEs deliver shifted symbols ahead of pending letters.
    for token in re.findall(r"[a-zA-Z0-9]+|[^a-zA-Z0-9]", target):
        phone.text(token)
        phone.pause(.25)
    phone.pause(1.2)
    png = phone.capture(PACKAGE, activity="FTSMainUI")
    width, height = unpack(">II", png[16:24])
    return contact_rows(target, width, height, scan)
