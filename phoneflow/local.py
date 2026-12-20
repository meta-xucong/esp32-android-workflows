"""Local transformations require no device or external service."""

import json

from .runner import Action


def registry():
    return {
        "data.merge": Action(merge, allow_missing=True, finalize=True),
        "report.json": Action(report_json, finalize=True),
    }


def merge(ctx, *, sources):
    rows, seen = [], set()
    for source in sources:
        for row in source or []:
            if row.get("id") not in (None, ""):
                key = (row["platform"], row["post_ref"], row["id"])
                if key in seen:
                    continue
                seen.add(key)
            rows.append(row)
    return {"rows": rows}


def report_json(ctx, *, rows):
    ctx.output_dir.mkdir(parents=True, exist_ok=True)
    path = ctx.output_dir / "review.json"
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
    return {"path": str(path), "count": len(rows)}
