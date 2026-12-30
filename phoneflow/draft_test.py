"""Standalone comment / reply editor exercise. No grant, publishing action or arbitrary text."""

import json
import re

from .adapters import douyin_live, xhs_live
from .adapters.composer import open_editor, reply_target
from .device.input_port import mode_options
from .device.android import Android
from .device.commands import BudgetExpired, CommandError, Control, DeviceOffline, StopRequested
from .device.queue import Foreground
from .device.text_input import DraftInUse, helper_input
from .live import binding
from .publishing import TargetUnavailable

APPS = {"xhs": (xhs_live.DraftNotes, xhs_live.PACKAGE),
        "douyin": (douyin_live.Douyin, douyin_live.PACKAGE)}


def _selection(platform, kind, keyword, target_file):
    if platform not in APPS or kind not in {"comment", "reply"} or bool(keyword) == bool(target_file):
        raise ValueError("Select a platform, an editor and one source")
    if keyword:
        if not keyword.strip():
            raise ValueError("Empty search")
        return None, None
    spec = json.loads(target_file.read_text(encoding="utf-8-sig"))
    target, reply = spec["target"], spec.get("comment_ref")
    if (target.get("platform") != platform or not all(target.get(k) for k in
            ("ref", "author_name", "title", "keyword", "search_screens"))):
        raise TargetUnavailable
    if kind == "reply":
        if (not reply or not reply.get("id") or not reply.get("text")
                or reply.get("post_ref", target["ref"]) != target["ref"]):
            raise TargetUnavailable
    elif reply is not None:
        raise TargetUnavailable
    return target, reply


def _select_visible(app, keyword):
    app.open_search(keyword)
    app.read_list()
    candidates = [(post, point) for post, point in app.visible.values()
                  if post.get("author_name") and post.get("title")]
    if not candidates:
        raise TargetUnavailable
    post, point = max(candidates, key=lambda pair: pair[0]["likes"])
    app.phone.tap(*point)
    app.phone.pause(.85)
    return post


def _reply_entry(app, target, selected):
    rows = list(app.reply_rows(target))
    if selected is None:
        selected = next((row for row, name, button in rows if name and button is not None), None)
        if selected is None:
            raise TargetUnavailable
    return reply_target(rows, selected)


def _locate_reply(app, target, selected):
    # Comment order can change between collection and read-only relocation.
    for rows in app.reply_pages(target, 3):
        matches = [item for item in rows
                   if item[0]["id"] == selected["id"] and item[0]["text"] == selected["text"]]
        if matches:
            return reply_target(matches, selected)
    raise TargetUnavailable


def run(config, alias, *, platform, kind, keyword=None, target_file=None, locate_only=False, stop=None):
    if locate_only and not target_file:
        raise ValueError("Read-only location requires an exact saved target file")
    target, selected = _selection(platform, kind, keyword, target_file)
    settings, serial, service = binding(config, alias)
    if "ble_navigation" in settings:
        return {"status": "failed", "error": "LegacyAdbEditorDisabled"}
    adapter, package = APPS[platform]
    control = Control(run_timeout=65, call_timeout=settings.get("execution", {}).get("call_timeout_s", 10),
                      stop=stop)
    phone = Android.adb(settings["device"].get("adb_path", "adb"), serial, control,
                        wireless_service=service, usb_serial=settings["device"].get("usb_serial"), **mode_options(settings))
    lock = Foreground(settings["_lock_key"])
    result = {"platform": platform, "kind": kind, "draft": "untouched"}
    if not lock.try_acquire():
        return {**result, "status": "failed", "error": "DeviceBusy"}
    try:
        if not locate_only:
            result["stage"] = "helper"
            payload = helper_input(package)
        app = adapter(phone, settings.get("apps", {}).get(platform, {}))
        result["stage"] = "post"
        if target is None:
            target = _select_visible(app, keyword)
        elif locate_only and platform == "xhs":
            caption = re.split(r"[。！？!?\n]", target["title"], 1)[0][:20].strip()
            app.address_post(target, recovery_keyword=caption if len(caption) >= 6 else None)
        else:
            app.address_post(target)
        result["stage"] = "entry"
        if kind == "reply":
            point, name = (_locate_reply(app, target, selected) if locate_only
                           else _reply_entry(app, target, selected))
        else:
            point, name = app.comment_entry(target, None)
        if locate_only:
            return {**result, "status": "completed", "stage": "located"}
        result["stage"] = "editor"
        # Both apps rotate the focused editor's placeholder. Require an inactive Send
        # control for a top-level draft. Android then distinguishes a hint from text.
        open_editor(phone, package, None, point, reply=kind == "reply", name=name)
        result.update(stage="exercise", draft="unknown")
        phone.exercise_draft(payload)
        # No subsequent device call, even on success. A diagnostic never submits.
        return {**result, "status": "completed", "draft": "cleared"}
    except DraftInUse:
        return {**result, "status": "failed", "draft": "untouched", "error": "DraftInUse"}
    except (KeyboardInterrupt, StopRequested, BudgetExpired, DeviceOffline) as exc:
        return {**result, "status": "interrupted", "error": type(exc).__name__}
    except (CommandError, TargetUnavailable, OSError, ValueError) as exc:
        return {**result, "status": "failed", "error": type(exc).__name__}
    finally:
        lock.release()
