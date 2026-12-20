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
    posts, sources, platforms = {}, [], []
    for group in groups:
        platform = group["platform"]
        platforms.append(platform)
        notes = {n["ref"]: n for n in group.get("notes") or []}
        for item in group.get("items") or []:
            ref = item["ref"]
            note = notes.get(ref)
            record = {**item, **(note or {}), "platform": platform}
            rows = record.pop("comments", [])
            record["read"] = note is not None
            posts[platform, ref] = record
            sources.append([{**row, "platform": platform, "post_ref": ref,
                             "post_title": record.get("title"), "author_name": record.get("author_name"),
                             "author_ref": record.get("author_ref")} for row in rows])
    return {**merge(ctx, sources=sources), "items": list(posts.values()), "platforms": platforms}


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
