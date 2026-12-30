"""A finite, operator-requested native test image on an existing test chat.

This is deliberately separate from an incoming event. The card cannot arm
a normal reply or retire, confirm or replace the previous pending source.
"""
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import NAMESPACE_URL, uuid5

from . import mobile_agent as agent
from .scheduler import ScopeChanged, database
from .wechat_watch import Stop
from .. import live, ownership, social_private_once as social, social_media_reply as media
from ..adapters import private_photo, social_identity as native, social_private_native as view
from ..adapters.social_private_view import inbox_rows
from ..adapters.xhs_private_inbox import token, require_direct
from ..device import hid_control
from ..device.commands import PhoneOwnerActive
from ..device.views import label
from ..publishing import Permit, TargetUnavailable, unique


CARD = "phoneflow-pf-native-v1"


def digest(row):
    return sha256(json.dumps(row, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def revision(spec):
    # Independent of scheduler occurrence, retry, UI coordinates or model.
    return str(uuid5(NAMESPACE_URL, digest([CARD, spec["identity"], spec["auto"]["targets"],
                                            spec["test_card"]["previous"]])))


def make_spec(work, config, alias, scope, previous, tail):
    """Called by local acceptance tooling only, never from a model decision."""
    platform, device, account, contact = scope
    if platform not in agent.SOCIAL:
        raise ScopeChanged()
    bound = agent.snapshot(work, config, alias, [platform], incoming=True)
    target = agent.target_key(platform, account, contact)
    spec = dict(kind="mobile_agent", task=None, name="向原测试单聊发送一张专用测试图",
                mode="adb", device=alias, identity=device, config=str(Path(config).resolve()),
                platforms=[platform], bound=bound,
                test_card=dict(previous=previous, tail=list(tail)),
                auto=dict(mode="social_dynamic", targets=[target], policy=CARD, max_sends=1))
    validate(work, spec)
    return spec, "mobile-agent/"+bound["physical_key"]


def validate(work, spec):
    """Same phone, account, conversation and test consent as the submitted turn."""
    from .. import social_followup_receipts
    try:
        platform, = spec["platforms"]
        auto, card = spec["auto"], spec["test_card"]
        target, = auto["targets"]
        app, account, contact = json.loads(target)
        if (platform not in agent.SOCIAL or app != platform or "goal" in spec
                or auto != dict(mode="social_dynamic", targets=[agent.target_key(app, account, contact)],
                                policy=CARD, max_sends=1)
                or type(auto["max_sends"]) is not int or set(card) != {"previous","tail"}
                or not isinstance(card["tail"], list) or len(card["tail"]) != 2
                or not all(re.fullmatch("[0-9a-f]{64}", d) for d in card["tail"])):
            raise ScopeChanged()
        bound = agent.snapshot(work, spec["config"], spec["device"], [platform], incoming=True)
        settings = live.binding(Path(spec["config"]), spec["device"])[0]
        device = bound["binding"]["device_id"]
        if (spec["bound"] != bound or device != spec["identity"] or not bound.get("hid_profile")
                or settings["device"]["driver"] != "cast"):
            raise ScopeChanged()
        scope = (platform, device, account, contact)
        past = media.get_pending(work, scope)
        if (not past or past["status"] not in ("confirmed", "pending")
                or social_followup_receipts.active(work, scope) is not None
                or not past["source"] or social.source_request_id(scope, past["source"]) != card["previous"]):
            raise ScopeChanged()
        evidence = json.loads(past["evidence"])
        auth = evidence["prepared_context"]["auto"]
        if (auth["target"] != target or auth.get("media") is not True
                or evidence["request_id"] != card["previous"]
                or not evidence["outgoing_text"].endswith(social.TEST_MARKER)):
            raise ScopeChanged()
        with database(work) as db:
            grant = db.execute("SELECT p.spec FROM plans p JOIN send_grants g ON p.id=g.plan "
                "WHERE g.plan=? AND g.target=? AND g.context_revision=? AND g.status='submitted'",
                (auth["plan"], target, card["previous"])).fetchone()
        if not grant:
            raise ScopeChanged()
        prior = json.loads(grant["spec"])
        if (prior["platforms"] != [platform] or prior["identity"] != device
                or prior["device"] != spec["device"] or prior["bound"]["binding"]["device_id"] != device):
            raise ScopeChanged()
        if platform == "xhs":
            if (prior["auto"]["xhs_incoming"]["account"] != account or not contact.startswith("xhs-inbox-")
                    or prior["auto"].get("xhs_media") is not True):
                raise ScopeChanged()
        elif (target not in prior["auto"]["media_targets"] or
              not any(c.scope == scope and c.enabled and not c.held and c.test and c.alias == spec["device"]
                      and social.bound_history(c, past) for c in social.contacts(work, platform, bound["binding"]))):
            raise ScopeChanged()
        return bound
    except (ValueError, LookupError, TypeError, AttributeError, OSError, live.DeviceNotConfigured) as exc:
        raise ScopeChanged() from exc


def authorized(run, target, request, text, kind, refs):
    spec = run["spec"]
    return (run.get("_test_card") is _READY and target == spec["auto"]["targets"][0]
            and request == revision(spec) and text == CARD and kind == "native_media" and refs == [])


_READY = object()


def commit(occurrence, ready, guard):
    scheduler, run = occurrence.scheduler, occurrence.run
    spec = run["spec"]
    binding = spec["bound"]["binding"]
    target = spec["auto"]["targets"][0]
    request = revision(spec)
    action = spec["platforms"][0]+".test_card"
    args = dict(target=target, fixture=CARD)
    permit = Permit(request, action, args, scope=ownership.enroll(scheduler.work, binding))
    fence = ownership.Fence(scheduler.work, binding, permit)
    if not fence.available() or ready.details != {"kind":"test_card"}:
        raise TargetUnavailable()
    send = ready.prepare()
    guard()
    run["_test_card"] = _READY
    try:
        ticket = scheduler.reserve_send(run, target, request, CARD, reply_kind="native_media",
                                        refs=[], auto_eligible=True, retry=True)
    finally:
        run.pop("_test_card", None)
    if not ticket:
        raise TargetUnavailable()
    status = "not_submitted"
    def reserve():
        nonlocal status
        guard()
        if not fence.available(reserve=True):
            raise TargetUnavailable()
        status = "unknown"
    try:
        send(reserve)
        if status != "unknown":
            raise TargetUnavailable()
        status = "submitted"
    finally:
        scheduler.record_send(ticket, status)
    return status


def recipient(tree, platform, account, contact, contacts):
    spec = native.SPECS[platform]
    if platform == "xhs":
        box, title, _, _ = view.inbox_parts(tree, spec)
        names = {label(node) for row in box.findall("node")
                 if (node := title(row)) is not None and "xhs-inbox-"+token(label(node)) == contact}
    else:
        names = {row[2] for row in contacts if row[:2] == [account, contact] and row[4] is True}
    # Use parsed conversations, not the number of matching titles: the same
    # name can also appear in a follow notification.
    row = unique(inbox_rows(tree, [unique(names)], spec))
    if row.unread:
        raise TargetUnavailable()
    return row.name


def editor(phone, proof, tree, tail):
    spec = native.SPECS[proof.platform]
    if proof.resolver(phone, tree) != (proof.account, proof.contact):
        raise TargetUnavailable()
    if proof.platform == "xhs":
        require_direct(tree)
    rows, field = social.observed_rows(tree, proof.name, spec)
    last = media.signature(rows)[-2:]
    if ([digest(row) for row in last] != tail
            or not any(r[1] == "text" and r[2].endswith(social.TEST_MARKER) for r in last)
            or any(r[0] != "operator" or r[1] not in ("text", "image", "file") or r[-1] for r in last)
            or view.editor_busy(field, spec) or phone.keyboard_visible() is not False):
        raise TargetUnavailable()
    return field



def checkpoint(occurrence, phone, phase=None):
    """No saved gesture or media. A handoff stamp can only authorize going back."""
    run = occurrence.run
    key = (run["plan"], run["epoch"], revision(run["spec"]))
    with database(occurrence.scheduler.work, bool(phase)) as db:
        if phase:
            db.execute("INSERT OR REPLACE INTO card_position VALUES(?,?,?,?,?,?)",
                       (*key, phone.owner_stamp, phone.state()["touch"], phase))
            return
        row = db.execute("SELECT * FROM card_position WHERE plan=? AND epoch=? AND request=?", key).fetchone()
    if row:
        if phone.owner_stamp != row["owner"] or phone.state()["touch"] != row["touch"]:
            raise PhoneOwnerActive()
        return row["phase"]


def chat_name(tree, platform, contact, contacts):
    if platform == "douyin":
        return unique(c[2] for c in contacts if c[1] == contact and c[4] is True)
    names = {label(n) for n in native.nodes(tree, platform)
             if view.cls(n) == "TextView" and label(n) and "xhs-inbox-"+token(label(n)) == contact}
    return unique(names)


def history_state(occurrence):
    scheduler, run = occurrence.scheduler, occurrence.run
    req = revision(run["spec"])
    binding = run["spec"]["bound"]["binding"]
    with database(scheduler.work) as db:
        # A recovered reservation might already have reached the board.
        row = db.execute("SELECT plan,status FROM send_grants WHERE context_revision=? "
                         "AND status!='not_submitted' LIMIT 1", (req,)).fetchone()
    if row:
        return "handoff" if row["plan"] == run["plan"] and row["status"] == "submitted" else "closed"
    if ownership.spent(scheduler.work, binding, req):
        return "closed"
    return "new" if agent.fence_available(scheduler.work, binding, req) else "wait"


def finish_card(phone, proof):
    phone.pause(1.35)
    social.go_inbox(phone, proof)
    phone.pause(.8)
    if not social.park_idle_inbox(phone, proof.platform):
        raise TargetUnavailable()
    return "done", "已向原测试会话提交一张原生图片并退出。"


def drive(app, occurrence):
    run = occurrence.run
    spec = run["spec"]
    target = spec["auto"]["targets"][0]
    platform, account, contact = json.loads(target)
    bound = spec["bound"]
    package = native.SPECS[platform].package
    alias = spec["device"]
    current = history_state(occurrence)
    if current == "closed":
        return "done", "本次专用图已有提交或未决记录，不重放。"
    if current == "wait":
        return "device_wait", "短暂停顿 · 本地提交记录暂不可读，保留专用图待办。"
    stop = Stop(occurrence.active, occurrence.deadline)
    step = "进入原收件箱"
    try:
        with social.session(app, alias, stop, timeout=spec["seconds"], expected_binding=bound["binding"],
                            background_platform=platform) as (phone, binding, _):
            if getattr(phone, "cast_only", False) is not True:
                raise ScopeChanged()
            settings = live.binding(Path(spec["config"]), alias)[0]
            hid_control.require_binding(phone, settings["ble_navigation"]).target(package)
            def guard():
                occurrence.check()
                phone.guard_call(force=True)
                phone.require_focus(package)
                phone.check_owner(phone.state())
            state = phone.state()
            # A fresh M51 admission at the launcher gives no permission to
            # dismiss an old sheet. Start over at the account instead.
            at_home = state["package"] and state["package"] == state.get("home","").split("/")[0]
            resumed = None if at_home else checkpoint(occurrence, phone)
            match = None
            if resumed and phone.state()["package"] == package:
                if resumed == "picker" and current == "new":
                    private_photo.recover_picker(phone, platform, guard,
                        lambda:exit_lost_gallery(phone, occurrence.active))
                tree = phone.layout()
                if any(view.cls(n) == "EditText" for n in native.nodes(tree, platform)):
                    match = chat_name(tree, platform, contact, bound["contacts"][platform])
                    proof = native.ContactProof(platform, account, contact, match, phone.focused_component(package))
                    if proof.resolver(phone, tree) != (account, contact):
                        raise TargetUnavailable()
                    if current == "handoff":
                        return finish_card(phone, proof)
                    editor(phone, proof, tree, spec["test_card"]["tail"])
            if current == "handoff":
                if not at_home and not (resumed and phone.state()["package"] == package
                                        and social.park_idle_inbox(phone, platform)):
                    raise TargetUnavailable()
                return "done", "专用图已提交，不重复发送。"
            found, inbox = native.own_inbox(phone, platform, match)
            if found != account:
                raise ScopeChanged()
            step = "定位原测试会话"
            name = recipient(inbox, platform, account, contact, bound["contacts"][platform])
            guard()
            checkpoint(occurrence, phone, "chat")
            social.open_contact(phone, platform, name, inbox, swipe_budget=0)
            phone.pause(1.2)
            step = "读取原会话"
            guard()
            proof = native.ContactProof(platform, account, contact, name, phone.focused_component(package))
            def chat(tree):
                return editor(phone, proof, tree, spec["test_card"]["tail"])
            step = "打开会话相册并选择专用图"
            ready = private_photo.select(phone, platform, chat, guard,
                                         lambda:checkpoint(occurrence, phone, "picker"))
            step = "识别唯一待发送的专用图"
            commit(occurrence, ready, guard)
            return finish_card(phone, proof)
    except TargetUnavailable:
        current = history_state(occurrence)
        if current == "handoff":
            return "device_wait", "短暂停顿 · 专用图已提交，仅剩退出原会话，不重发。"
        if current == "closed":
            return "done", "专用图提交结果未知，不重放。"
        if current == "wait":
            return "device_wait", "短暂停顿 · 本地提交记录暂不可读，保留专用图待办。"
        return "partial", step+"未完成，未提交。"


def exit_lost_gallery(phone, active):
    """Only for the XHS preview-to-gallery transition with no cast root.

    The existing opt-in USB observer identifies the activity and toolbar.
    It never selects an item or supplies the send target.
    """
    from ..device import usb_return
    from ..device.windows_ocr import pixels, locations
    from .visual_interruptions import close_marks
    if not usb_return.enabled():
        raise TargetUnavailable()
    package = native.SPECS["xhs"].package
    port = usb_return.bind(phone)
    if not port:
        raise TargetUnavailable()
    previous = usb_return.scope(phone, package, port, window=True)
    if previous[0] != (package, private_photo.XHS_PICK):
        raise TargetUnavailable()
    def verify():
        if not active() or usb_return.scope(phone, package, port, window=True) != previous:
            raise TargetUnavailable()
    raw = port.run(("exec-out","screencap","-p"),phone.control).output
    w, h, frame = pixels(raw, min(5,phone.control.remaining()))
    if (w,h) != previous[3:5]:
        raise TargetUnavailable()
    tabs = {word for word,_ in locations(raw,(0.,.04,1.,.146),min(5,phone.control.remaining()))}
    if not {"照片","视频"} <= tabs:
        raise TargetUnavailable()
    # Only the single navigation cross above the photo/video tab strip.
    x,y = unique((x,y) for x,y in close_marks(w,h//7,frame[:w*(h//7)*4])
                 if .03*w < x < .18*w and .035*h < y < .09*h)
    verify()
    control = hid_control.controller(phone)
    if not control or control.package != package:
        raise TargetUnavailable()
    tap = control.display().precision().gesture("tap",x,y)
    control._send_batch((tap,),verify)
    phone.pause(1.3)
