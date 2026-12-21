"""Bounded projections for local automation. Never serialize raw job inputs or observations."""

import os
import re
from collections import Counter
from datetime import datetime

from .catalog import SUMMARY_COUNTS, SUMMARY_IDS, SUMMARY_PATHS
from .platforms import SOURCES

ISSUE_LIMIT = 3
LIST_LIMIT = 5
STATES = {"ok", "refresh_required", "completed", "partial", "interrupted", "failed", "running", "not_running", "queued",
          "stop_requested", "too_late", "stop_failed", "ambiguous", "skipped", "unknown", "cancelled"}
ERROR_CODES = frozenset("""
AlreadyRunning AmbiguousNote BoardUnavailable BudgetExpired CommandError CommandTimeout DeviceMismatch
DeviceNotConfigured DeviceOffline DraftInUse DraftUncertain EditorUnavailable InputHelperUnavailable
LayoutUnavailable NoObservations NoteUnavailable ProfileUnavailable StopRequested TargetUnavailable
AttachmentUnavailable MemberUnavailable
creator_not_found ambiguous_creator account_unavailable account_mismatch insufficient_works
TriggerDisabled QueueTimeout QueueCancelled QueuePaused WorkerLost WorkerTimeout WorkerUnresponsive
SerialException ValueError PermissionError OSError LookupError FileNotFoundError
NotADirectoryError StopIteration RuntimeError TimeoutError KeyError TypeError JSONDecodeError TOMLDecodeError
OperationalError IntegrityError DatabaseError interrupted_action interrupted_submission missing_input
missing_output missing_ref request_used unsupported_action not_authorized
""".split())
IDENTITY = re.compile(r"[a-f0-9]{32}")
ARTIFACTS = frozenset({"review.json", "review.xlsx", "review.html", "gaps.json", "repair.json", "stress.json",
                       "wechat.json", "weekly.txt"})


class Projection(dict):
    """A database projection already reduced to the same public fields as compact()."""


class FleetSummary(Projection):
    """A single multi-device plan."""


def artifact(value):
    if not isinstance(value, str) or not value or len(value) > 1024:
        return None
    if "://" in value or value.startswith(("//", "\\\\")) or any(c in value for c in "\r\n@\0"):
        return None
    # Match a literal file leaf, including when a Windows plan uses forward slashes.
    path = value.replace("\\", "/") if os.name == "nt" else value
    if path.rpartition("/")[2] in ARTIFACTS:
        return value


def code(value):
    return value if isinstance(value, str) and value in ERROR_CODES else "UnknownError"


def item_summary(row):
    result = {"status": row["status"] if row.get("status") in STATES else "unknown"}
    if type(row.get("active")) is bool:
        result["active"] = row["active"]
    if row.get("snapshot_mode") in ("legacy", "frozen"):
        result["snapshot_mode"] = row["snapshot_mode"]
    for key in SUMMARY_IDS:
        if isinstance(row.get(key), str) and IDENTITY.fullmatch(row[key]):
            result[key] = row[key]
    if row.get("mode") in ("mock", "adb", "simulated"):
        result["mode"] = row["mode"]
    if row.get("created_at"):
        try:
            result["created_at"] = datetime.fromisoformat(row["created_at"]).isoformat()
        except (TypeError, ValueError):
            pass
    for key in ("error", "reason", "export_error"):
        if row.get(key):
            result[key] = code(row[key])
    return result


def issue(row, index, *, fleet):
    item = item_summary(row)
    item["index"] = index
    if not fleet and re.fullmatch("p[0-9]{1,8}", str(row.get("id"))):
        item["part"] = row["id"]
    return item


def jobs(out, rows, *, fleet):
    counts = Counter()
    issues, paths = [], []
    reports = unknown = 0
    for i, row in enumerate(rows):
        state = row.get("status")
        counts[state if state in STATES else "unknown"] += 1
        unknown += row.get("unknown", 0) if type(row.get("unknown")) is int else int(state == "unknown")
        if path := artifact(row.get("path")):
            reports += 1
            if len(paths) < ISSUE_LIMIT:
                paths.append(path)
        if state in ("completed", "running", "queued"):
            continue
        if len(issues) < ISSUE_LIMIT:
            issues.append(issue(row, i, fleet=fleet))
    apply_counts(out, counts, issues, fleet=fleet, paths=paths, reports=reports, unknown=unknown)


def apply_counts(out, counts, issues, *, fleet, paths, reports, unknown):
    size = sum(counts.values())
    total_issues = size - counts["completed"] - counts["running"] - counts["queued"]
    out.update(failed=counts["failed"], status_counts=dict(counts), issues=issues,
               other_issues=total_issues - len(issues))
    if fleet:
        out.update(job_count=size, completed=counts["completed"],
                   remaining=sum(counts[k] for k in ("queued", "running", "interrupted")))
        if paths:
            out.update(reports=paths, report_count=reports)
        if unknown:
            out["unknown"] = unknown
    else:
        out.update(part_count=size, parts_completed=counts["completed"])


def base_summary(result):
    out = item_summary(result)
    for key in SUMMARY_COUNTS:
        if type(result.get(key)) in (int, float):
            out[key] = result[key]
    return out


def continuation(view_id, anchor):
    # A compact page can end earlier than its detailed source.
    fields = {"next_before": anchor}
    if isinstance(view_id, str) and re.fullmatch("[0-9a-f]{24}", view_id):
        fields["next_cursor"] = f"{view_id}.{anchor}"
    return fields


def fields(result):
    out = base_summary(result)
    if result.get("weekly_state") in ("clues", "coverage", "insufficient"):
        out["weekly_state"] = result["weekly_state"]
        if isinstance(result.get("source_states"), dict):
            out["source_states"] = {p: v for p, v in result["source_states"].items() if p in SOURCES and
                                    v in ("sampled", "partial", "empty", "zero", "unread", "unavailable", "interrupted")}
    for key in SUMMARY_PATHS:
        if path := artifact(result.get(key)):
            out[key] = path
    for key in ("posts_by_platform", "by_platform"):
        if isinstance(result.get(key), dict):
            out[key] = {p: n for p, n in result[key].items() if p in SOURCES and type(n) is int}
    if result.get("errors"):
        counts = Counter()
        for key, n in result["errors"].items():
            if type(n) is int:
                counts[code(key)] += n
        out["errors"] = dict(counts.most_common(ISSUE_LIMIT))
        out["other_errors"] = sum(counts.values()) - sum(out["errors"].values())
    if "stress" in result:
        metrics = result["stress"]
        if path := artifact(metrics.get("path")):
            out["stress"] = {k: metrics[k] for k in ("elapsed_ms", "screen_overlap", "repeat_comments")
                             if type(metrics.get(k)) in (int, float)}
            out["stress"]["path"] = path
        else:
            out["stress"] = {"error": code(metrics.get("error"))}
    return out


def compact(result):
    if isinstance(result, Projection):
        return result
    out = fields(result)
    if "jobs" in result:
        jobs(out, result["jobs"], fleet=True)
    if "parts" in result:
        jobs(out, result["parts"], fleet=False)
    for key in ("runs", "active", "fleets"):
        rows = result.get(key)
        if not isinstance(rows, list):
            continue
        out["listed_count"] = len(rows)
        out["omitted"] = max(0, len(rows) - LIST_LIMIT)
        if key == "fleets":
            ordered = sorted(rows, key=lambda r: (not r["active"], r.get("status") != "interrupted"))
            out[key] = [item_summary({**r, "status": r.get("status", "running" if r["active"] else "unknown")})
                        for r in ordered[:LIST_LIMIT]]
            for field in ("total", "matched_count", "active_count", "interrupted_count"):
                if type(result.get(field)) is int:
                    out[field] = result[field]
            out["status_counts"] = {s: n for s, n in result.get("status_counts", {}).items()
                                    if s in STATES and type(n) is int}
            out["remaining_count"] = result.get("remaining_count", 0) + out["omitted"]
            if out["remaining_count"] and out[key] and "fleet_id" in out[key][-1]:
                out.update(continuation(result.get("view_id"), out[key][-1]["fleet_id"]))
        else:
            out[key] = [compact(r) for r in rows[:LIST_LIMIT]]
        break
    return with_hints(out)


def with_hints(out):
    if (out["status"] == "interrupted" and not out.get("unknown")
            and not out.get("status_counts", {}).get("unknown")):
        if "fleet_id" in out:
            out["resume_hint"] = "fleet-resume " + out["fleet_id"]
        elif "run_id" in out:
            out["resume_hint"] = "resume " + out["run_id"]
        if "resume_hint" in out and out.get("mode") == "adb":
            out["resume_hint"] += " --configured"
    if "export_error" in out and "run_id" in out:
        out["export_hint"] = "export " + out["run_id"]
    return out
