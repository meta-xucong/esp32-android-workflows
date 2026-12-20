"""Compose offline actions without importing any device or model clients."""

from functools import partial
from pathlib import Path

from . import local
from .adapters import douyin, xhs
from .runner import Action, Runner
from .storage import open_store


def comments(ctx, *, posts, platform, target, screens):
    post = next(p for p in posts if p.get("ref") == target)
    rows = [
        {**c, "platform": platform, "post_ref": target,
         "post_title": post.get("title"), "author_ref": post.get("author_ref")}
        for c in post["comments"] if c.get("screen", 1) <= screens
    ]
    return {"rows": rows}


def simulate_faults(name, action, failures):
    def call(ctx, **args):
        if ctx.attempt <= failures.get(f"{name}/{ctx.item_key}", 0):
            raise TimeoutError("Simulated source timeout")
        return action.execute(ctx, **args)

    return Action(call, action.collect, action.allow_missing)


def registry(snapshot):
    data = snapshot["fixture"]
    actions = {
        "douyin.browse": Action(partial(douyin.browse, posts=data.get("douyin", [])), "items"),
        "xhs.search": Action(partial(xhs.search, posts=data.get("xhs", [])), "items"),
        "data.merge": Action(local.merge, allow_missing=True),
        "report.json": Action(local.report_json),
    }
    for platform in ("douyin", "xhs"):
        handler = partial(comments, platform=platform, posts=data.get(platform, []))
        actions[f"{platform}.comments"] = Action(handler)
    failures = snapshot.get("failures", {})
    if failures:
        return {name: simulate_faults(name, action, failures) for name, action in actions.items()}
    return actions


def execute(work_dir: Path, *, snapshot=None, run_id=None, build_actions=registry):
    with open_store(work_dir) as store:
        if run_id is None:
            run_id = store.create(snapshot)
            saved = {}
        else:
            snapshot, saved = store.load(run_id)
            store.set_status(run_id, "running")
        try:
            runner = Runner(store, run_id, work_dir, build_actions(snapshot), saved)
            try:
                runner.run(snapshot["flow"])
            except KeyboardInterrupt:
                result = runner.summary("interrupted")
            else:
                result = runner.summary()
        except Exception as exc:
            result = {"status": "failed", "run_id": run_id, "error": type(exc).__name__}
        store.set_status(run_id, result["status"])
        return result
