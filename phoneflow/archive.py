"""Read saved observations without running any workflow or device action."""

import json
import sqlite3
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from . import local, quality, tasks
from .platforms import SOURCES
from .storage import open_store


class NoObservations(Exception):
    pass


def latest(work_dir, *, device=None):
    with open_store(work_dir) as store:
        row = store.db.execute(
            """SELECT r.run_id FROM runs r WHERE (? IS NULL OR r.device=?) AND EXISTS
               (SELECT 1 FROM steps s WHERE s.run_id=r.run_id
                AND (s.status='completed' OR (s.status IN ('reading','deferred') AND s.output IS NOT NULL))
                AND (s.action LIKE '%.review' OR s.action LIKE '%.comments' OR s.action='data.research'))
               ORDER BY r.rowid DESC LIMIT 1""", (device, device)).fetchone()
        if not row:
            raise LookupError
        return row[0]


def history(work_dir, *, limit=10, status=None, gaps=False, before=None, device=None):
    if not 1 <= limit <= 200:
        raise ValueError("Expected 1 to 200 history entries")
    runs = []
    with open_store(work_dir) as store:
        # Resolve the stable run-id cursor and its current local row position
        # within the same SQLite read snapshot. The ordinal is not an identity.
        store.db.execute("BEGIN")
        where, params = [], []
        if device is not None:
            where.append("r.device=?")
            params.append(device)
        if before is not None:
            cursor = store.db.execute("SELECT rowid FROM runs WHERE run_id=?", (before,)).fetchone()
            if not cursor:
                raise LookupError("Unknown history cursor")
            where.append("r.rowid < ?")
            params.extend(cursor)
        if status and status not in {"running", "interrupted", "stop_requested"}:
            where.append("r.status=?")
            params.append(status)
        clause = " WHERE " + " AND ".join(where) if where else ""
        rows = store.db.execute(
            """SELECT r.run_id, r.workflow, r.created_at, r.status, c.summary, r.device,
                      COALESCE(json_extract(r.snapshot,'$.mode'),'mock'),
                      (SELECT count(*) FROM steps s WHERE s.run_id=r.run_id
                       AND (s.status='completed' OR (s.status IN ('reading','deferred') AND s.output IS NOT NULL))
                       AND (s.action LIKE '%.review' OR s.action LIKE '%.comments'))
               FROM runs r LEFT JOIN run_control c ON c.run_id=r.run_id""" + clause +
            " ORDER BY r.rowid DESC", params)
        for rid, flow, created, state, summary, alias, mode, saved in rows:
            if state == "running":
                state = next(tasks.records(store, work_dir, rid))[0]["status"]
            if status and state != status:
                continue
            info = json.loads(summary or "{}")
            if gaps and not (info.get("gaps") or info.get("unread") or info.get("skipped")
                             or state in {"interrupted", "partial", "failed"}):
                continue
            runs.append({"run_id": rid, "workflow": flow, "mode": mode, "created_at": created,
                         "device": alias,
                         "status": state, "saved_posts": saved,
                         **{k: info[k] for k in ("rows", "gaps", "comments", "posts", "path") if k in info}})
            if len(runs) == limit:
                break
    return {"status": "completed", "runs": runs}


def _observations(steps, keyword):
    """Rebuild missing aggregates from completed reads, including a stopped loop."""
    groups, rows, flat = {}, [], []
    aggregated, overview = None, {}
    completed_reads = set()
    for action, item_key, output in steps:
        if action in {"data.research", "data.supplement"}:
            aggregated = output
            continue
        if action == "data.merge":
            rows = output["rows"]
            continue
        platform, _, verb = action.partition(".")
        if platform not in SOURCES or verb not in {"search", "browse", "comments", "review", "creator", "interests"}:
            continue
        group = groups.setdefault(platform, {"platform": platform, "items": [], "notes": []})
        if verb in {"search", "browse", "creator", "interests"}:
            group["notes"].extend(output.get("notes", []))
            if verb in {"creator", "interests"}:
                overview.update({k: output[k] for k in ("visited", "matched", "passed", "excluded", "collected",
                                                          "with_comments", "shortfall", "gap") if k in output})
            flat.extend(output["items"])
            group["items"].extend({**item, "keyword": item.get("keyword", keyword)}
                                  for _, item in quality.referenced(output["items"]))
        elif verb == "review":
            group["notes"].extend(output["notes"])
        else:
            completed_reads.add((platform, item_key))
            rows.extend(output["rows"])
    if aggregated is not None:
        if overview:
            aggregated["overview"] = overview
        return aggregated, flat
    if not groups and not rows:
        raise NoObservations
    for group in groups.values():
        known = {p["ref"] for p in group["items"]}
        group["items"].extend(n for _, n in quality.referenced(group["notes"]) if n["ref"] not in known)
    data = local.research(None, groups=list(groups.values()))
    if overview:
        data["overview"] = overview
    if rows or completed_reads:
        data["rows"] = local.merge(None, sources=[rows])["rows"]
        read = completed_reads | {(r["platform"], str(r["post_ref"])) for r in rows}
        for item in data["items"]:
            item["read"] = item["read"] or (item["platform"], str(item["ref"])) in read
    return data, flat


def _weekly_progress(db, run_id, flow):
    """A stop can precede either merge. Use committed observations, never a stale provisional export."""
    from .runner import resolve

    scope, flat, failed = {"params": flow.get("params", {})}, [], set()
    for name, action, status, raw in db.execute(
            """SELECT step_id,action,status,output FROM steps WHERE run_id=?
               AND (action LIKE '%.search' OR action LIKE '%.review' OR action='data.select')
               AND status IN ('completed','skipped','reading','deferred') ORDER BY rowid""", (run_id,)):
        if status == "skipped":
            if action.endswith(".search"):
                failed.add(action.partition(".")[0])
            continue
        if not raw:
            continue
        output = json.loads(raw)
        if action.endswith(".review"):
            scope.setdefault(name, {"notes": []})["notes"].extend(output["notes"])
        else:
            scope[name] = output
            if action.endswith(".search"):
                flat.extend(output["items"])

    paused, data = SimpleNamespace(interrupted=True), None
    for step in flow["steps"]:
        if step.get("action") == "data.research":
            data = local.research(paused, **resolve(step["args"], scope, allow_missing=True))
            for platform in failed.intersection(data.get("coverage", {})):
                data["coverage"][platform]["state"] = "unavailable"
            scope[step["id"]] = data
        elif step.get("action") == "data.supplement" and data:
            data = local.supplement(paused, **resolve(step["args"], scope, allow_missing=True))
    if data is None:
        raise NoObservations
    return data, flat


def snapshot(work_dir, run_id):
    with open_store(work_dir) as store:
        db = store.db
        db.execute("BEGIN")
        row = db.execute("""SELECT json_extract(snapshot,'$.flow'), json_extract(snapshot,'$.batch'),
                                   json_extract(snapshot,'$.repair')
                            FROM runs WHERE run_id=?""", (run_id,)).fetchone()
        if row is None:
            raise LookupError("No saved run")
        if row[2]:
            from .repair import combine
            spec = json.loads(row[2])
            return combine(spec["base"], spec, store.outcomes(run_id))
        flow = json.loads(row[0])
        state = next(tasks.records(store, work_dir, run_id))[0]["status"]
        params = flow.get("params", {})
        keyword = params.get("keyword", params.get("creator", params.get("include", "")))
        if row[1] is not None:
            from .batch import groups
            saved = store.outcomes(run_id, parts_only=True)
            inputs = groups(json.loads(row[1]), tasks.parts(db, run_id), saved)
            data, flat = local.research(None, groups=inputs), []
        elif flow.get("name") == "weekly_feedback" and state == "interrupted":
            data, flat = _weekly_progress(db, run_id, flow)
        else:
            steps = db.execute(
                """SELECT action,item_key,output FROM steps WHERE run_id=? AND status IN ('completed','reading','deferred')
                   AND output IS NOT NULL ORDER BY rowid""", (run_id,))
            data, flat = _observations(((a, k, json.loads(s)) for a, k, s in steps), keyword)
    limit = params.get("comment_limit")
    if row[1] is not None:
        limit = {part["platform"]: part["params"].get("comment_limit") for part in json.loads(row[1])["parts"]}
    for item in data["items"]:
        target = limit.get(item["platform"]) if isinstance(limit, dict) else limit
        if target:
            item.setdefault("comment_limit", target)
    actions = [s.get("action") for s in flow["steps"]]
    for step in flow["steps"]:
        # An unread item has no review output yet. Preserve the original thread
        # budget (including zero) when a follow-up reads it for the first time.
        if (step.get("action", "").endswith(".review")
                and step.get("args", {}).get("threads") == "$params.threads"
                and type(params.get("threads")) is int):
            platform = step["action"].split(".")[0]
            for item in data["items"]:
                if item.get("platform") == platform and not item.get("read"):
                    item.setdefault("thread_limit", params["threads"])
        if step.get("action") == "data.research" and isinstance(step["args"]["groups"], list):
            for group in step["args"]["groups"]:
                if isinstance(group, dict) and group.get("platform") not in data["platforms"]:
                    data["platforms"].append(group["platform"])
    style = ("feedback" if any(s.get("action") == "report.xlsx" and s.get("args", {}).get("feedback") is True
                               for s in flow["steps"]) else
             "xlsx" if "report.xlsx" in actions else "notes" if "report.notes" in actions
             else "rows" if "data.merge" in actions else "items" if "report.json" in actions else "xlsx")
    if style == "items" and not any(a and a.endswith((".review", ".comments")) for a in actions):
        for item in data["items"]:
            item["sample_requested"] = False
    follow = data.pop("follow_up", {})
    return {"source_status": state, "data": data, "keyword": keyword, "style": style, "flat": flat, **follow,
            "limit": params.get("posts")}


def gaps(work_dir, run_id):
    try:
        saved = snapshot(work_dir, run_id)
        data = saved["data"]
        notes = quality.notes(data)
        missing = [{"platform": n["platform"], "ref": n["ref"], "gaps": n["gaps"]}
                   for n in notes if n["gaps"]]
        folder = version_dir(work_dir, run_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "gaps.json"
        path.write_text(json.dumps(missing, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"status": "completed", "run_id": run_id, "path": str(path),
                **quality.metrics(notes, data["platforms"], saved["limit"])}
    except (OSError, LookupError, NoObservations, sqlite3.Error) as exc:
        return {"status": "failed", "run_id": run_id, "error": type(exc).__name__}


def version_dir(work_dir, run_id):
    if not run_id or not all(c.isalnum() or c in "_-" for c in run_id):
        raise ValueError("Invalid run ID")
    version = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:10]
    return work_dir / "outputs" / run_id / "exports" / version


def write(ctx, saved, fmt, *, rules=None):
    data, style = saved["data"], saved["style"]
    if fmt == "auto":
        fmt = style if style in {"xlsx", "feedback"} else "json"
    if fmt == "draft":
        from .weekly import export_draft
        return export_draft(ctx, data, saved["keyword"], rules)
    if rules is not None and fmt != "feedback":
        raise ValueError("Use --format feedback with --rules")
    if fmt in {"xlsx", "feedback"}:
        return local.report_excel(ctx, **data, keyword=saved["keyword"], limit=saved["limit"],
                                  repair=saved.get("detail"), feedback=fmt == "feedback", rules=rules)
    if fmt == "html" or style == "notes":
        report = local.write_notes(ctx, data, saved["limit"])
        if fmt == "html":
            if not report.get("html"):
                raise OSError("HTML export failed")
            report["json"], report["path"] = report["path"], report["html"]
        return report
    rows = saved["flat"] if style == "items" else data["rows"] if style == "rows" else quality.notes(data)
    return local.report_json(ctx, rows=rows)


def export(work_dir, run_id, *, fmt="auto", supplements=(), prepared=None, control=None, rules=None):
    try:
        saved = prepared or snapshot(work_dir, run_id)
        added = quality.supplement(saved["data"], supplements) if supplements else {}
        if supplements and saved["style"] == "items":
            saved["style"] = "notes"
        for attempt in range(2):
            try:
                ctx = SimpleNamespace(output_dir=version_dir(work_dir, run_id), control=control)
                if "detail" in saved:
                    ctx.output_dir.mkdir(parents=True, exist_ok=True)
                    gap_path = ctx.output_dir / "repair.json"
                    gap_path.write_text(json.dumps(saved["detail"], ensure_ascii=False, indent=2), encoding="utf8")
                report = write(ctx, saved, fmt, rules=rules) if rules else write(ctx, saved, fmt)
                if "detail" in saved:
                    report["gap_path"] = str(gap_path)
                break
            except PermissionError:
                if attempt:
                    raise
    except (OSError, LookupError, NoObservations, sqlite3.Error, ValueError) as exc:
        return {"status": "failed", "run_id": run_id, "error": type(exc).__name__}
    data = saved["data"]
    stats = quality.metrics(quality.notes(data), data["platforms"], saved["limit"])
    partial = (saved["source_status"] != "completed" or stats["gaps"] or added.get("unmatched")
               or saved.get("repair", {}).get("unmatched"))
    return {"status": "partial" if partial else "completed", "source_status": saved["source_status"],
            "run_id": run_id, **stats, **saved.get("repair", {}), **added,
            "saved_posts": sum(bool(p.get("read")) for p in data["items"]),
            "rows": report.pop("count"), **report}
