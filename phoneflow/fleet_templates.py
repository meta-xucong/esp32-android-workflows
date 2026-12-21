"""Freeze business inputs separately from live device routing."""
from . import batch, entry, workflows


def freeze(jobs, defaults):
    templates, sources, result = {}, {}, []
    for raw in jobs:
        alias = raw["device"]
        job = {"device": alias}
        try:
            if "preset" in raw:
                name = raw["preset"]
                if name not in templates:
                    templates[name] = workflows.load(entry.EXAMPLES / entry.PRESETS[name])
                fields = templates[name].get("params", {})
                supplied = {**defaults.get(alias, {}).get(name, {}), **raw.get("params", {})}
                params = {k: supplied[k] for k in fields if k in supplied}
                job.update(preset=name, template=name, params=entry.parameters(fields, params))
            else:
                prepared = batch.prepare(raw["batch"], entry.EXAMPLES, cache=sources)
                report, spec = prepared["flow"], prepared["batch"]
                params = report.pop("params")
                templates.setdefault("batch", report)
                keys = {}
                for name, flow in spec["templates"].items():
                    keys[name] = "source/" + name
                    templates.setdefault(keys[name], flow)
                job.update(template="batch", params=params, batch={**spec, "templates": keys})
        except (AttributeError, KeyError, ValueError, TypeError, OSError) as exc:
            # A malformed job must not prevent independent aliases from running.
            job["error"] = type(exc).__name__
        result.append(job)
    return {"snapshot_version": 1, "templates": templates, "jobs": result}


def expand(job, templates):
    # Nothing in the scheduler mutates the shared step definitions.
    flow = {**templates[job["template"]], "params": job["params"]}
    snapshot = {"flow": flow}
    if "batch" in job:
        spec = job["batch"]
        snapshot["batch"] = {**spec, "templates": {p: templates[k] for p, k in spec["templates"].items()}}
    return snapshot
