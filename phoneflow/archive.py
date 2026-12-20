"""Read saved observations without running any workflow or device action."""

import json
import sqlite3
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from . import local, quality, tasks
from .storage import open_store


class NoObservations(Exception):
    pass


def latest(work_dir):
    with open_store(work_dir) as store:
        row = store.db.execute(
            """SELECT r.run_id FROM runs r WHERE EXISTS
               (SELECT 1 FROM steps s WHERE s.run_id=r.run_id AND s.status='completed'
                AND (s.action LIKE '%.review' OR s.action LIKE '%.comments' OR s.action='data.research'))
               ORDER BY r.created_at DESC,r.rowid DESC LIMIT 1""").fetchone()
        if not row:
            raise LookupError
        return row[0]


def history(work_dir, *, limit=10, status=None, gaps=False):
    if not 1 <= limit <= 200:
        raise ValueError("Expected 1 to 200 history entries")
    runs = []
    with open_store(work_dir) as store:
        rows = store.db.execute(
            """SELECT r.run_id, r.workflow, r.created_at, r.status, c.summary,
                      COALESCE(json_extract(r.snapshot,'$.mode'),'mock'),
                      (SELECT count(*) FROM steps s WHERE s.run_id=r.run_id
                       AND s.status='completed' AND (s.action LIKE '%.review' OR s.action LIKE '%.comments'))
               FROM runs r LEFT JOIN run_control c ON c.run_id=r.run_id
               ORDER BY r.created_at DESC, r.rowid DESC""")
        for rid, flow, created, state, summary, mode, saved in rows:
            if state == "running":
                state = next(tasks.records(store, work_dir, rid))[0]["status"]
            if status and state != status:
                continue
            info = json.loads(summary or "{}")
            if gaps and not (info.get("gaps") or info.get("unread") or info.get("skipped")
                             or state in {"interrupted", "partial", "failed"}):
                continue
            runs.append({"run_id": rid, "workflow": flow, "mode": mode, "created_at": created,
                         "status": state, "saved_posts": saved,
                         **{k: info[k] for k in ("rows", "gaps", "comments", "posts", "path") if k in info}})
            if len(runs) == limit:
                break
    return {"status": "completed", "runs": runs}


def _observations(steps, keyword):
    """Rebuild missing aggregates from completed reads, including a stopped loop."""
    groups, rows, flat = {}, [], []
    aggregated = None
    completed_reads = set()
    for action, item_key, output in steps:
        if action == "data.research":
            aggregated = output
            continue
        if action == "data.merge":
            rows = output["rows"]
            continue
        platform, _, verb = action.partition(".")
        if verb not in {"search", "browse", "comments", "review"}:
            continue
        group = groups.setdefault(platform, {"platform": platform, "items": [], "notes": []})
        if verb in {"search", "browse"}:
            flat.extend(output["items"])
            group["items"].extend({**item, "keyword": item.get("keyword", keyword)}
                                  for _, item in quality.referenced(output["items"]))
        elif verb == "review":
            group["notes"].extend(output["notes"])
        else:
            completed_reads.add((platform, item_key))
            rows.extend(output["rows"])
    if aggregated is not None:
        return aggregated, flat
    if not groups and not rows:
        raise NoObservations
    for group in groups.values():
        known = {p["ref"] for p in group["items"]}
        group["items"].extend(n for _, n in quality.referenced(group["notes"]) if n["ref"] not in known)
    data = local.research(None, groups=list(groups.values()))
    if rows or completed_reads:
        data["rows"] = local.merge(None, sources=[rows])["rows"]
        read = completed_reads | {(r["platform"], str(r["post_ref"])) for r in rows}
        for item in data["items"]:
            item["read"] = item["read"] or (item["platform"], str(item["ref"])) in read
    return data, flat


def snapshot(work_dir, run_id):
    with open_store(work_dir) as store:
        db = store.db
        db.execute("BEGIN")
        row = db.execute("""SELECT json_extract(snapshot,'$.flow'), json_extract(snapshot,'$.batch')
                            FROM runs WHERE run_id=?""", (run_id,)).fetchone()
        if row is None:
            raise LookupError("No saved run")
        flow = json.loads(row[0])
        state = next(tasks.records(store, work_dir, run_id))[0]["status"]
        steps = db.execute(
            """SELECT action,item_key,output FROM steps WHERE run_id=? AND status='completed'
               AND output IS NOT NULL ORDER BY rowid""", (run_id,))
        keyword = flow.get("params", {}).get("keyword", "")
        if row[1] is not None:
            from .batch import groups
            saved = store.outcomes(run_id, parts_only=True)
            inputs = groups(json.loads(row[1]), tasks.parts(db, run_id), saved)
            data, flat = local.research(None, groups=inputs), []
        else:
            data, flat = _observations(((a, k, json.loads(s)) for a, k, s in steps), keyword)
    actions = [s.get("action") for s in flow["steps"]]
    for step in flow["steps"]:
        if step.get("action") == "data.research" and isinstance(step["args"]["groups"], list):
            for group in step["args"]["groups"]:
                if isinstance(group, dict) and group.get("platform") not in data["platforms"]:
                    data["platforms"].append(group["platform"])
    style = ("xlsx" if "report.xlsx" in actions else "notes" if "report.notes" in actions
             else "rows" if "data.merge" in actions else "items" if "report.json" in actions else "xlsx")
    if style == "items" and not any(a and a.endswith((".review", ".comments")) for a in actions):
        for item in data["items"]:
            item["sample_requested"] = False
    return {"source_status": state, "data": data, "keyword": keyword, "style": style, "flat": flat,
            "limit": flow.get("params", {}).get("posts")}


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


def write(ctx, saved, fmt):
    data, style = saved["data"], saved["style"]
    if fmt == "auto":
        fmt = "xlsx" if style == "xlsx" else "json"
    if fmt == "xlsx":
        return local.report_excel(ctx, **data, keyword=saved["keyword"], limit=saved["limit"])
    if fmt == "html" or style == "notes":
        report = local.write_notes(ctx, data, saved["limit"])
        if fmt == "html":
            if not report.get("html"):
                raise OSError("HTML export failed")
            report["json"], report["path"] = report["path"], report["html"]
        return report
    rows = saved["flat"] if style == "items" else data["rows"] if style == "rows" else quality.notes(data)
    return local.report_json(ctx, rows=rows)


def export(work_dir, run_id, *, fmt="auto", supplements=()):
    try:
        saved = snapshot(work_dir, run_id)
        added = quality.supplement(saved["data"], supplements) if supplements else {}
        if supplements and saved["style"] == "items":
            saved["style"] = "notes"
        for attempt in range(2):
            try:
                ctx = SimpleNamespace(output_dir=version_dir(work_dir, run_id))
                report = write(ctx, saved, fmt)
                break
            except PermissionError:
                if attempt:
                    raise
    except (OSError, LookupError, NoObservations, sqlite3.Error, ValueError) as exc:
        return {"status": "failed", "run_id": run_id, "error": type(exc).__name__}
    data = saved["data"]
    stats = quality.metrics(quality.notes(data), data["platforms"], saved["limit"])
    partial = saved["source_status"] != "completed" or stats["gaps"] or added.get("unmatched")
    return {"status": "partial" if partial else "completed", "source_status": saved["source_status"],
            "run_id": run_id, **stats, **added,
            "saved_posts": sum(bool(p.get("read")) for p in data["items"]),
            "rows": report.pop("count"), **report}
