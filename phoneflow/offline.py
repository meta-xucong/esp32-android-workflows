"""Compose offline actions without importing any device or model clients."""

from dataclasses import replace
from functools import partial
from pathlib import Path

from . import local
from .adapters import douyin, xhs
from .runner import Action
from . import runtime


def comments(ctx, *, posts, platform, target, screens):
    post = next(p for p in posts if p.get("ref") == target)
    rows = [
        {**c, "platform": platform, "post_ref": target,
         "post_title": post.get("title"), "author_ref": post.get("author_ref")}
        for c in post["comments"] if c.get("screen", 1) <= screens
    ]
    return {"rows": rows}


def review(ctx, *, posts, platform, target, screens):
    post = next(p for p in posts if p.get("ref") == target)
    rows = comments(ctx, posts=posts, platform=platform, target=target, screens=screens)["rows"]
    total = post.get("comments_total", len({c.get("id", i) for i, c in enumerate(post["comments"])}))
    return {"notes": [{**post, "platform": platform, "comments": rows, "comments_total": total}]}


def simulate_faults(name, action, failures):
    def call(ctx, **args):
        key = f"{name}/{ctx.item_key}"
        prefix = ctx.step_id.rpartition("/")[0]
        if ctx.attempt <= failures.get(f"{prefix}/{key}", failures.get(key, 0)):
            raise TimeoutError("Simulated source timeout")
        return action.execute(ctx, **args)

    return replace(action, execute=call)


def registry(snapshot):
    data = snapshot["fixture"]
    def navigate(ctx, **args):
        return {"status": "simulated"}

    def author(ctx, *, platform, target):
        post = next(p for p in data.get(platform, []) if p.get("ref") == target)
        info = {"name": post.get("author_name"), "author_ref": post.get("author_ref")}
        return {"author": info, "authors": [info]}

    actions = {
        **{name: Action(navigate) for name in ("android.settings", "android.home", "android.back", "wechat.open")},
        **{name: Action(lambda ctx, **args: lambda: None, publish=True)
           for name in ("wechat.send", "douyin.comment", "douyin.reply", "xhs.comment", "xhs.reply")},
        "douyin.browse": Action(partial(douyin.browse, posts=data.get("douyin", [])), "items"),
        "douyin.search": Action(partial(douyin.search, posts=data.get("douyin", [])), "items"),
        "xhs.search": Action(partial(xhs.search, posts=data.get("xhs", [])), "items"),
        **local.registry(),
    }
    for platform in ("douyin", "xhs"):
        actions[f"{platform}.author"] = Action(partial(author, platform=platform), "authors")
        handler = partial(comments, platform=platform, posts=data.get(platform, []))
        actions[f"{platform}.comments"] = Action(handler)
        actions[f"{platform}.review"] = Action(
            partial(review, platform=platform, posts=data.get(platform, [])), "notes")
    failures = snapshot.get("failures", {})
    if failures:
        return {name: simulate_faults(name, action, failures) for name, action in actions.items()}
    return actions


def execute(work_dir: Path, *, snapshot=None, run_id=None, build_actions=registry, permit=None, control=None, part=None):
    return runtime.execute(work_dir, snapshot=snapshot, run_id=run_id,
                           build_actions=build_actions, permit=permit, control=control, part=part)
