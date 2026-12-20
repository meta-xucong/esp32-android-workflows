"""Local transformations require no device or external service."""

import json

from . import quality
from .notes import render
from .runner import Action


def registry():
    return {
        "data.merge": Action(merge, allow_missing=True, finalize=True),
        "data.research": Action(research, allow_missing=True, finalize=True),
        "report.xlsx": Action(report_excel, allow_missing=True, finalize=True),
        "report.json": Action(report_json, finalize=True),
        "report.notes": Action(report_notes, allow_missing=True, finalize=True),
    }


def merge(ctx, *, sources):
    return {"rows": list(quality.unique_rows(row for source in sources for row in source or []))}


def research(ctx, *, groups):
    """Preserve the selected posts even if a source has no readable comments."""
    posts, sources, platforms, topics = {}, [], [], []
    for group in groups:
        platform = group["platform"]
        if platform not in platforms:
            platforms.append(platform)
        notes = {n["ref"]: n for n in group.get("notes") or []}
        topic_rows, topic_items = [], []
        for item in group.get("items") or []:
            if not item.get("ref"):
                continue
            ref = item["ref"]
            note = notes.get(ref)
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
                for field in ("author_name", "author_ref", "comments_total", "kind"):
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
    return {**merge(ctx, sources=sources), "items": list(posts.values()), "platforms": platforms,
            **({"topics": topics} if topics else {})}


def report_excel(ctx, **args):
    from .excel import export
    return export(ctx, **args)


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
