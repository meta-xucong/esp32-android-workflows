"""Bounded read-only follow-ups, each independently exportable from its checkpoints."""

from collections import Counter
from pathlib import Path

from . import archive, entry, live, offline, quality, runtime
from .platforms import SOURCES
from .storage import open_store

LABELS = {"filled": "已补齐", "remaining": "仍有缺口", "budget": "超出预算",
          "ambiguous": "引用不唯一", "unmatched": "未命中", "unavailable": "缺定位信息",
          "failed": "读取失败", "pending": "尚未读取", "unknown": "无法判断",
          "unsupported": "楼中楼暂不可补看"}


def start(work_dir, run_id, *, limit=5, seconds=180, screens=2, search_screens=None,
          device=None, config=Path("config/local.toml"), only_target=None, reserved_id=None, expected_binding=None,
          expected_profiles=None,expected_input=None):
    if not 0 <= limit <= 10000 or min(seconds, screens) < 1 or (search_screens is not None and search_screens < 1):
        raise ValueError("Invalid follow-up budget")
    with open_store(work_dir) as store:
        source = store.snapshot(run_id)
        parent = source.get("repair")
        fixture = source.get("fixture", {})
        if parent and "round" not in parent and fixture:
            # M11 copied only the current round. At most one lookup for legacy fixtures.
            try:
                fixture = store.snapshot(parent["source"]).get("fixture", fixture)
            except LookupError:
                pass
    alias = source.get("device", "mock")
    if (source.get("mode", "mock"), alias) != (("adb", device) if device else ("mock", alias)):
        raise runtime.DeviceMismatch
    saved = archive.snapshot(work_dir, run_id)
    if parent and (not limit or not saved["repair"]["remaining_targets"]):
        # A re-export preserves the last real round (including per-row gains).
        # Only this invocation's work counters are zero.
        return {**archive.export(work_dir, run_id, prepared=saved), "attempted": 0, "added": 0}
    prior = {(r["platform"], str(r["ref"])): r for r in saved.get("detail", [])} if parent else {}
    number = parent.get("round", 1) + 1 if parent else 1
    duplicates = Counter((p, str(item["ref"])) for p, posts in fixture.items()
                         if p in SOURCES for _, item in quality.referenced(posts))
    gaps, groups = [], {}
    remaining = limit
    for note in quality.notes(saved["data"]):
        p, key = note["platform"], str(note["ref"])
        old = prior.get((p, key))
        if old and old["decision"] not in {"pending", "budget"}:
            gaps.append({k: old[k] for k in ("platform", "ref", "gaps", "decision", "initial")} |
                        {"handled_round": old.get("handled_round", number - 1)})
            continue
        if not note["gaps"]:
            continue
        row = {"platform": p, "ref": note["ref"], "gaps": note["gaps"]}
        gaps.append(row)
        if not quality.repairable_issues(note["gaps"]):
            row["decision"] = "unsupported"
        elif p not in SOURCES or (parent and not device and not duplicates[p, key]):
            row["decision"] = "unavailable"
        elif duplicates[p, key] > 1:
            row["decision"] = "ambiguous"
        elif not remaining or (only_target is not None and (p, key) != only_target):
            row["decision"] = "budget"
        else:
            try:
                target = entry.review_target(note, device=device, search_screens=search_screens)
            except LookupError:
                row["decision"] = "unavailable"
                continue
            groups.setdefault(p, []).append(target)
            remaining -= 1
    spec = {"source": parent["source"] if parent else run_id, "previous": run_id,
            "round": number, "gaps": gaps, "seconds": seconds}
    if parent:
        spec["initial_comments"] = saved["repair"]["initial_comments"]
    if only_target is not None and not groups:
        raise LookupError("The requested gap is no longer eligible")
    if not groups:
        # The original source, or a legacy snapshot with no usable target.
        # Describe the rejected candidates without inventing a child run.
        spec["round"] = number - 1
        if parent:
            spec["previous"] = saved["repair"]["previous_run_id"]
        return archive.export(work_dir, run_id, prepared=combine(saved, spec, {}))
    # Keep the projected observations immutable even if the parent is resumed or
    # the child is archived alone. Do not copy the full source workflow or fixture.
    spec["base"] = {k: v for k, v in saved.items() if k not in {"flat", "repair", "detail"}}
    flow = {"name": "repair_gaps", "version": 1, "params": groups, "steps": [
        {"id": p, "action": p + ".review", "foreach": "$params." + p,
         "args": {"target": "$item.ref", "screens": screens}} for p in groups]}
    snapshot = {"flow": flow, "repair": spec, "source_run_id": run_id}
    if device:
        return live.execute(work_dir, snapshot=snapshot, alias=device, config=config, reserved_id=reserved_id,
                            expected_binding=expected_binding,expected_profiles=expected_profiles,expected_input=expected_input)
    # Keep only current and still eligible mock targets so an isolated archive can continue.
    selected = {(g["platform"], str(g["ref"])) for g in gaps if g.get("decision") in (None, "budget")}
    snapshot["fixture"] = {p: [item for key, item in quality.referenced(posts) if (p, key) in selected]
                           for p, posts in fixture.items() if p in SOURCES}
    return offline.execute(work_dir, snapshot=snapshot, alias=alias, reserved_id=reserved_id)


def combine(saved, spec, outcomes):
    data = saved["data"]
    initial = {(n["platform"], n["ref"]): n for n in quality.notes(data)}
    changes, detail = [], []
    attempts = 0
    for gap in spec["gaps"]:
        row = dict(gap)
        detail.append(row)
        p, ref = row["platform"], row["ref"]
        result = outcomes.get((p, str(ref)))
        if "decision" in row:
            continue
        if not result:
            row["decision"] = "pending"
            continue
        attempts += 1
        if result.status in {"reading", "deferred"}:
            row["decision"] = "pending"
            if not (result.output or {}).get("notes"):
                continue
        elif result.status != "completed":
            row["decision"] = ("unmatched" if result.error_code in {"NoteUnavailable", "StopIteration", "LookupError"}
                               else "unknown" if result.status == "unknown" else "failed")
            continue
        notes = (result.output or {}).get("notes", [])
        if len(notes) != 1:
            row["decision"] = "ambiguous" if notes else "unmatched"
            continue
        note = notes[0]
        if (note.get("platform", p), note.get("ref")) != (p, ref) or (p, ref) not in initial:
            row["decision"] = "unmatched"
            continue
        changes.append({**note, "platform": p, "read": True})

    summary = merge(data, initial, detail, changes)
    first_count = spec.get("initial_comments", summary["initial_comments"])
    for row in detail:
        if row["decision"] not in {"pending", "budget"}:
            row.setdefault("handled_round", spec.get("round", 1))
    summary.update(source_run_id=spec["source"], previous_run_id=spec.get("previous", spec["source"]),
                   round=spec.get("round", 1), attempted=attempts, initial_comments=first_count,
                   cumulative_added=len(data["rows"]) - first_count,
                   remaining_targets=sum(r["decision"] in {"pending", "budget"} for r in detail))
    return {**saved, "repair": summary, "detail": detail,
            "style": "notes" if saved["style"] == "items" else saved["style"]}


def merge(data, initial, detail, changes):
    delta = quality.merge_changes(data, [changes])
    final = {(n["platform"], n["ref"]): n for n in quality.notes(data)}
    for row in detail:
        key = row["platform"], row["ref"]
        before, after = initial.get(key, {}), final.get(key, {})
        count = len(before.get("comments", []))
        row.update(initial=row.get("initial", count), added=len(after.get("comments", [])) - count,
                   remaining=after.get("gaps", row["gaps"]))
        row.setdefault("decision", "remaining" if row["remaining"] else "filled")
    counts = Counter(r["decision"] for r in detail)
    return {"initial_comments": sum(len(n["comments"]) for n in initial.values()),
            "decisions": dict(counts), **delta,
            "undetermined": sum(counts[s] for s in ("ambiguous", "unmatched", "unavailable", "failed", "unknown", "unsupported"))}


def finish(runner, result):
    if result["status"] == "interrupted":
        return result
    report = archive.export(runner.store.work_dir, runner.run_id, control=runner.control)
    if report["status"] == "failed":
        return {**result, "status": "partial", "export_error": report["error"]}
    return {**result, **report, "status": "partial" if result["status"] == "partial" else report["status"]}
