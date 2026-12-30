"""Native album controls for a single, locally generated calibration card.

No path, ordinal, gallery image or coordinate may be chosen by the planner.
Only the dedicated test fixture can reach a commit point.
"""
from .. import private_test_card as card
from ..device.android import LayoutUnavailable
from ..device.views import bounds, centre, label
from ..device.windows_ocr import pixels
from ..publishing import TargetUnavailable, unique
from . import social_identity as native, social_private_native as view
from .douyin_private_media import _sticker_toolbar
from .private_media_common import Ready


XHS_PICK = "com.xingin.capa.material.select.core.MaterialSelectActivity"
XHS_VIEW = "com.xingin.im.ui.activity.AlbumPreviewActivity"
DY_PICK = "com.ss.android.ugc.aweme.im.business.mediaselectpage.choose.MediaChooseActivity"


class _Obscured(TargetUnavailable):
    """Exactly one selected photo control, but the tile is obscured."""


def require(ok):
    if not ok:
        raise TargetUnavailable


def enabled(n):
    return n.get("clickable") == "true" and n.get("enabled") == "true"


def toolbar(tree, platform, field):
    if platform == "douyin":
        point = _sticker_toolbar(tree, field, {"更多面板"})
        require(point and point[0] > bounds(field)[2])
        return point
    require(platform == "xhs")
    _, top, edge, bottom = bounds(field)
    icons = sorted(centre(n) for n in native.nodes(tree, platform)
                   if view.cls(n) == "ImageView" and enabled(n)
                   and bounds(n)[0] > edge and top <= centre(n)[1] <= bottom)
    require(len(icons) == 2 and icons[0][0] < icons[1][0])
    return icons[-1]


def album(tree, platform, field):
    w, h = view.viewport(tree)
    parents = {c:p for p in tree.iter("node") for c in p.findall("node")}
    item = unique(n for n in native.nodes(tree, platform) if label(n) == "相册"
                  and view.cls(n) == "TextView" and bounds(n)[1] > bounds(field)[3])
    tile = parents.get(item)
    require(tile is not None and tile.get("package") == native.SPECS[platform].package)
    l, t, r, b = bounds(tile)
    require(0 <= l < centre(item)[0] < r <= w and bounds(field)[3] <= t < centre(item)[1] < b <= h
            and .09*w < r-l < .33*w and .045*h < b-t < .22*h
            and (enabled(tile) or platform == "xhs" and view.cls(tile) == "LinearLayout"
                 and tile.get("enabled") != "false"))
    return centre(tile)


def _check(nodes, box, state):
    l, t, r, b = box
    check = unique(n for n in nodes if label(n) == state+"/复选框" and enabled(n)
                   and (l+r)//2 < centre(n)[0] < r and t < centre(n)[1] < (t+b)//2)
    return centre(check)


def tile(tree, platform, image):
    nodes = native.nodes(tree, platform)
    w, h = view.viewport(tree)
    require((w, h) == image[:2] and not any(
        label(n).startswith(("已选中/复选框", "发送(", "发送（")) or
        label(n) == "发送" and enabled(n) for n in nodes))
    name = "关闭" if platform == "xhs" else "取消"
    unique(n for n in nodes if label(n) == name and enabled(n) and centre(n)[1] < .16*h)
    box = unique(bounds(n) for n in nodes if view.cls(n) == "ImageView" and enabled(n)
                 and card.matches(image, bounds(n)))
    if platform == "xhs":
        l, t, r, b = box
        return (l+r)//2, (t+b)//2
    return _check(nodes, box, "未选中")


def submission(tree, platform, image):
    nodes = native.nodes(tree, platform)
    w, h = view.viewport(tree)
    require((w, h) == image[:2])
    send = unique(n for n in nodes if label(n).startswith("发送") and enabled(n))
    require(centre(send)[0] > .6*w and centre(send)[1] > .83*h)
    if platform == "xhs":
        require(label(send) == "发送" and view.cls(send) == "TextView")
        unique(n for n in nodes if label(n) == "返回" and centre(n)[1] < .18*h)
        unique(n for n in nodes if view.cls(n) == "ImageView" and bounds(n)[2]-bounds(n)[0] > .8*w
               and card.preview(image, bounds(n)))
    else:
        require(platform == "douyin" and label(send) in ("发送(1)", "发送（1）")
                and view.cls(send) == "Button")
        index = unique(n for n in nodes if label(n) == "已选中/复选框")
        boxes = [bounds(n) for n in nodes if view.cls(n) == "ImageView" and enabled(n)
                 and card.selected(image, bounds(n))]
        if not boxes:
            raise _Obscured()
        box = unique(boxes)
        require(_check(nodes, box, "已选中") == centre(index))
    return centre(send)


def observe(phone, package, read, *, guard=None):
    """Refresh a stale accessible window once. Never retry a gesture here."""
    try:
        return read(phone.layout())
    except (TargetUnavailable, LayoutUnavailable) as exc:
        if isinstance(exc, _Obscured) and guard:
            # Only an obscured, selected Douyin photo permits moving the
            # pointer. Other failures get a normal read-only refresh.
            guard()
            s = phone.state()
            require(s["activity"] == DY_PICK)
            phone.hid.pointer("point", s["width"]//3, s["height"]//16)
        phone.pause(.65)
        phone.renew_window(package)
        return read(phone.layout())


def select(phone, platform, chat, guard, entering=None):
    package = native.SPECS[platform].package
    def panel(tree):
        field = chat(tree)
        return toolbar(tree, platform, field)
    def menu(tree):
        return album(tree, platform, chat(tree))
    def gallery(tree, final):
        guard()
        state = phone.state()
        activity = (XHS_VIEW if final else XHS_PICK) if platform == "xhs" else DY_PICK
        require(state["activity"] == activity)
        frame = pixels(phone.capture(package), min(6, phone.control.remaining()))
        point = (submission if final else tile)(tree, platform, frame)
        return point, (state["activity"], state.get("public_window"), state["touch"],
                       state["width"], state["height"], state["rotation"])

    for read in (panel, menu, lambda tree:gallery(tree, False)[0]):
        point = observe(phone, package, read)
        guard()
        if read is menu and entering:
            entering()
        phone.tap(*point)
        phone.pause(1.1)
    def prepare():
        point, owner = observe(phone, package, lambda tree:gallery(tree, True),
                               guard=guard)
        def send(reserve):
            guard()
            s = phone.state(fresh=True)
            phone.check_owner(s)
            require(s["primary"] and s["package"] == package and not s["locked"]
                    and owner == (s["activity"], s.get("public_window"), s["touch"],
                                  s["width"], s["height"], s["rotation"]))
            reserve()
            phone.tap(*point)
        return send
    return Ready({"kind":"test_card"}, prepare)


def recover_picker(phone, platform, guard, missing=None):
    """Abandon only our recognized pre-submit selection. Never submit on resume."""
    package = native.SPECS[platform].package
    allowed = (XHS_VIEW, XHS_PICK) if platform == "xhs" else (DY_PICK,)
    for activity in allowed:
        s = phone.state(fresh=True)
        if activity == XHS_PICK and missing and s.get("focus_gap") == "missing_source":
            missing()
            s = phone.state(fresh=True)
        if s["activity"] != activity:
            continue
        def exit_control(tree):
            guard()
            require(phone.state()["activity"] == activity)
            nodes = native.nodes(tree, platform)
            image = pixels(phone.capture(package), min(6, phone.control.remaining()))
            if activity == XHS_VIEW or any(label(n) == "已选中/复选框" for n in nodes):
                submission(tree, platform, image)
            else:
                tile(tree, platform, image)
            title = {XHS_VIEW:"返回", XHS_PICK:"关闭", DY_PICK:"取消"}[activity]
            return centre(unique(n for n in nodes if label(n) == title and enabled(n)
                                 and centre(n)[1] < image[1]*.16 and centre(n)[0] < image[0]*.25))
        point = observe(phone, package, exit_control, guard=guard)
        guard()
        phone.tap(*point)
        phone.pause(1.3)
    require(phone.state(fresh=True)["activity"] not in allowed)
    guard()
