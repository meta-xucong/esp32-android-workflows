"""Local transformations require no device or external service."""

import json
from collections import defaultdict

from . import pipeline, quality
from .notes import render
from .runner import Action


def registry():
    from .weekly import draft
    return {
        "report.draft": Action(draft, finalize=True, derived=True),
        "data.select": Action(pipeline.select, "items", finalize=True, derived=True),
        "data.merge": Action(merge, allow_missing=True, finalize=True, derived=True),
        "data.research": Action(research, allow_missing=True, finalize=True, derived=True),
        "data.gaps": Action(gap_targets, "items", allow_missing=True, derived=True),
        "data.supplement": Action(supplement, allow_missing=True, finalize=True, derived=True),
        "report.xlsx": Action(report_excel, allow_missing=True, finalize=True, derived=True),
        "report.json": Action(report_json, finalize=True, derived=True),
        "report.notes": Action(report_notes, allow_missing=True, finalize=True, derived=True),
    }


def merge(ctx, *, sources):
    return {"rows": list(quality.unique_rows(row for source in sources for row in source or []))}


def research(ctx, *, groups, coverage=False):
    """Preserve the selected posts even if a source has no readable comments."""
    posts, sources, platforms, topics = {}, [], [], []
    for group in groups:
        platform = group["platform"]
        if platform not in platforms:
            platforms.append(platform)
        notes = dict(quality.referenced(group.get("notes")))
        topic_rows, topic_items = [], []
        for key, item in quality.referenced(group.get("items")):
            ref = item["ref"]
            note = notes.get(key)
            record = {**item, **(note or {}), "platform": platform}
            rows = record.pop("comments", [])
            record["read"] = note is not None
            word = group.get("keyword", record.get("keyword"))
            if word:
                record["keyword"] = word
            previous = posts.setdefault((platform, ref), record)
            if word and word not in previous.setdefault("keywords", []):
                previous["keywords"].append(word)
            if note is not None:
                previous["read"] = True
                quality.update_comment_scope(previous, record.get("comment_scope"))
                for field in ("author_name", "author_ref", "comments_total", "kind", "comment_limit", "comment_stop"):
                    if previous.get(field) in (None, "") and record.get(field) is not None:
                        previous[field] = record[field]
            topic_items.append(record.copy())
            topic_rows.extend({**row, "platform": platform, "post_ref": ref,
                               "post_title": record.get("title"), "author_name": record.get("author_name"),
                               "author_ref": record.get("author_ref")} for row in rows)
        sources.append(topic_rows)
        if group.get("part"):
            records = quality.notes({"items": topic_items, "rows": topic_rows})
            topics.append({**{k: group[k] for k in ("part", "platform", "keyword", "limit", "status")},
                           "matches": [{"ref": n["ref"], "comments": len(n["comments"]),
                                        "gaps": n["gaps"]} for n in records]})
    all_rows = (r for source in sources for r in source)
    data = {"rows": list(quality.limited_rows(all_rows, posts.values())), "items": list(posts.values()),
            "platforms": platforms,
            **({"topics": topics} if topics else {})}
    if coverage:
        paused = bool(getattr(ctx, "interrupted", False))
        states = {g["platform"]: {"state": "empty" if g.get("items") is not None else
                                  "interrupted" if paused else "unavailable"} for g in groups}
        data["coverage"] = quality.coverage(quality.notes(data), states, interrupted=paused)
    return data


def gap_targets(ctx, *, items, rows, platform, limit):
    from .entry import review_target
    notes = quality.notes({"items": items or [], "rows": rows or []})
    eligible = [n for n in notes if n["platform"] == platform and quality.repairable_issues(n["gaps"])]
    return {"items": [review_target(n, device=None) for n in eligible[:max(0, limit)]]}


def supplement(ctx, *, items, rows, platforms, groups, coverage=None):
    from .repair import merge
    data = {"items": [dict(item) for item in items or []], "rows": rows or [], "platforms": platforms or []}
    initial = {(n["platform"], n["ref"]): n for n in quality.notes(data)}
    selected, replies = set(), defaultdict(list)
    for group in groups:
        platform = group["platform"]
        if coverage is None or group.get("notes") is not None:
            selected.update((platform, t["ref"]) for _, t in quality.referenced(group.get("targets")))
        for _, note in quality.referenced(group.get("notes")):
            if note.get("platform", platform) == platform:
                replies[platform, note["ref"]].append(note)
    changes, detail = [], []
    for key, note in initial.items():
        if not note["gaps"]:
            continue
        row = {k: note[k] for k in ("platform", "ref", "gaps")}
        detail.append(row)
        if coverage is not None and getattr(ctx, "interrupted", False) and not replies[key]:
            row["decision"] = "pending"
        elif key not in selected:
            row["decision"] = "budget"
        elif len(replies[key]) != 1:
            row["decision"] = "ambiguous" if replies[key] else "unknown"
        else:
            changes.append({**replies[key][0], "platform": key[0], "read": True})
    summary = merge(data, initial, detail, changes)
    if coverage is not None:
        data["coverage"] = quality.coverage(quality.notes(data), coverage,
                                            interrupted=bool(getattr(ctx, "interrupted", False)))
    return {**data, "follow_up": {"repair": summary, "detail": detail}}


def report_excel(ctx, **args):
    from .excel import export
    follow = args.pop("follow_up", None)
    if follow:
        args["repair"] = follow["detail"]
    result = export(ctx, **args)
    return {**result, **follow["repair"]} if follow else result


def report_json(ctx, *, rows):
    ctx.output_dir.mkdir(parents=True, exist_ok=True)
    path = ctx.output_dir / "review.json"
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
    return {"path": str(path), "count": len(rows)}


def report_notes(ctx, *, items, notes, limit=None):
    source = next((n["platform"] for n in (notes or items or []) if n.get("platform")), "xhs")
    data = research(ctx, groups=[{"platform": source, "items": items, "notes": notes}])
    return write_notes(ctx, data, limit)


def write_notes(ctx, data, limit=None):
    results = quality.notes(data)
    result = report_json(ctx, rows=results)
    result.update(quality.metrics(results, data["platforms"], limit))
    view = ctx.output_dir / "review.html"
    try:
        temp = view.with_suffix(".html.tmp")
        temp.write_text(render(results), encoding="utf-8")
        temp.replace(view)
        result["html"] = str(view)
    except OSError:
        result["html"] = None
    return result
