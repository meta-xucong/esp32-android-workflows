"""Continue an interrupted public read under the original plan and execution budget."""
from ..device.hid_progress import digest
from ..device.human_priority import APPS


def defer(job, reason):
    """One fresh lease for a stalled observation, never for an outstanding press."""
    s = job.state
    stage = s["stage"]
    if (reason not in {"recovery_limit", "scene_changed", "model_deferred"}
            or stage not in {"seek", "results", "choose", "detail", "read", "draft"}
            or job.settings.get("device", {}).get("driver") != "cast"
            or not job.scheduled or not job.active() or not s.get("keyword")
            or s.get("flight") or s.get("sent") or s.get("unpressed_query")
            or s.get("permission_pending") or s.get("status") == "uncertain"
            or s["calls"] >= s["call_limit"]):
        return False
    listing = stage in {"results", "choose"}
    post = s.get("post") or {}
    if bool(post) != (stage in {"detail", "read", "draft"}):
        return False
    # Rebuilding a list is not progress. Switching between results and
    # choose, restarting the worker or changing activity must not refund it.
    point = digest([s["round"], s["keyword"], "list" if listing else stage,
                    s["result_page"], post.get("ref"), s["page"], len(s["works"])])
    spent = s.setdefault("deferred_steps", [])
    if point in spent:
        return False
    spent.append(point)
    if listing:
        # Re-read the exact query instead of resurrecting a stale card or a tap.
        s.update(stage="results", candidates=[], resume_results=True)
    s["attempts"] = 0
    job.trace("deferred_step", reason=reason, previous_stage=stage)
    return True


def pending(job, reason, previous_actions, previous_calls):
    """Give an interrupted public read first use of the next short slot.

    Pure offline polling cannot renew it. Human activity and lock handling
    always retain the existing priority rules.
    """
    s = job.state
    return (job.settings.get("device", {}).get("driver") == "cast"
            and reason in {"offline", "connection_changed", "disconnected", "observe",
                           "connection_timeout", "resume_failed", "provider_unavailable"}
            and not s.get("flight") and not s.get("sent") and job.scheduled
            and s["stage"] not in {"launch", "next", "done"}
            and (s["actions"] > previous_actions or s["calls"] > previous_calls))


def evidence(phone, platform):
    """An opaque reference to a public window, from the current cast sample."""
    if (getattr(phone, "cast_only", False) is not True or platform not in ("xhs", "douyin")
            or phone.owner_state is None or phone.owner_state.was_human()
            or phone.owner_stamp is None or phone.owner_package or getattr(phone, "_social_private", False)):
        return None
    q = phone.state()
    health = q.get("cast_health", {})
    window = q.get("public_window")
    if (not isinstance(health, dict) or q.get("package") != APPS[platform] or not q.get("activity")
            or type(window) is not int or window < 0 or q.get("human")
            or q.get("locked") or q.get("call") or not q.get("primary") or not q.get("awake")
            or q.get("app_layer") or q.get("viewer_layer") or q.get("permission_window")
            or q.get("dialog_scope") != 1 or getattr(phone, "_hid_modal_hint", False)
            or q.get("ime_top") != 0 or phone.keyboard_visible() is not False
            or any(type(health.get(k)) is not int or health[k] < 0
                   for k in ("seconds", "bindings", "reader_returns"))
            or type(q.get("touch")) is not int):
        return None
    stamp = digest([phone.owner_stamp, q["package"], q["activity"], window,
                    q["touch"], q["width"], q["height"], q["rotation"],
                    health.get("bindings"), health.get("reader_returns")])
    return stamp, health["seconds"]


def recover_transfer(job, record, clock):
    """A previously acknowledged edge gesture left the outgoing page in front.

    The scheduler consumed this transfer at claim time. The job can issue one
    different system action, never a tap on the other application's content.
    """
    from . import visual_interruptions as vision
    from ..device import hid_control
    from ..device.ble_navigation import LinkError
    p, s = job.phone, job.state
    if (not record or s["stage"] not in ("launch", "seek") or s.get("post")
            or s.get("flight") or s.get("permission_pending") or s.get("unpressed_query")
            or not job.scheduled or getattr(p, "cast_only", False) is not True):
        return
    platform, stamp, uptime, created = record
    if platform == job.platform or platform not in ("xhs", "douyin"):
        return
    # The normal admission still owns HOME, calls, lock screens, user touches
    # and unrelated apps. Never look at the contents of another application.
    before = p.foreground()
    if not before or before[0] != APPS[platform] or vision.SENSITIVE.search(before[1].encode()):
        return
    identity = evidence(p, platform)
    elapsed = clock() - created
    if (not identity or identity[0] != stamp or not 0 <= elapsed <= 120
            or abs(identity[1] - uptime - elapsed) > 2):
        return
    job.check_binding()
    p.guard_call(force=True)
    fresh = evidence(p, platform)
    if (p.foreground() != before or not fresh or fresh[0] != stamp
            or abs(fresh[1] - uptime - (clock() - created)) > 2):
        return
    if not job.active() or not job.current or not job.current():
        return
    p.hid.target(before[0])
    try:
        # Only a consumer HOME here. Never repeat a swipe, and do not let an
        # unavailable key cause a second physical action.
        p.hid.run((hid_control.Operation("key", "HOME"),), _origin=before)
    except hid_control.HidUnavailable as exc:
        if str(exc) != "consumer_unavailable":
            raise LinkError(str(exc)) from None
        return
    finally:
        p.hid.target(job.package)
    job.trace("recover_handoff", action="home")
    p.pause(.9)
