"""Capability and source adapters. Never launch a workflow or read device settings."""

import hashlib
import json
from pathlib import Path

from .. import archive, workflows
from ..catalog import PRESETS, presets_for
from ..storage import open_store
from . import discussion

ROOT = Path(__file__).resolve().parents[2]


def capabilities():
    spec = json.loads((ROOT / "contracts/actions.json").read_text(encoding="utf-8"))

    def actions(flow):
        for step in flow["steps"]:
            if "workflow" in step:
                yield from actions(step["workflow"])
            else:
                yield step["action"]

    presets = {}
    for name, filename in presets_for("skill").items():
        flow = workflows.load(ROOT / "examples" / filename)
        steps = list(dict.fromkeys(actions(flow)))
        if any(spec["actions"][a]["kind"] not in ("local", "navigation", "read") for a in steps):
            raise PermissionError
        presets[name] = {
            "params": list(flow.get("params", {})),
            "steps": steps,
            "channels": sorted(PRESETS[name].entries),
        }
    return {
        "v": spec["version"],
        "presets": presets,
        "actions": {
            name: {**details, "separate_permission": details["kind"] == "publish"}
            for name, details in spec["actions"].items()
        },
    }


def fingerprint(*values):
    encoded = json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def describe(work, run_id):
    with open_store(work) as store:
        record = store.db.execute(
            "SELECT status, device, workflow, snapshot, created_at FROM runs WHERE run_id=?", (run_id,)
        ).fetchone()
        if not record:
            raise LookupError
        status, device, workflow, raw, created = record
        spec = json.loads(raw)
        if status not in ("completed", "partial") or "permit_digest" in spec:
            raise PermissionError
        mode = spec.get("mode", "mock")
        if mode not in ("mock", "adb"):
            raise PermissionError
        return {
            "run_id": run_id,
            "created_at": created,
            "keyword": spec["flow"].get("params", {}).get("keyword") if not workflow.startswith("wechat_") else None,
            "device": device,
            "mode": mode,
            "source_status": status,
            "workflow": workflow,
            "account": spec["flow"].get("params", {}).get("account"),
            "profiles": spec.get("source_profiles"),
            "origin": fingerprint(mode, device, spec.get("binding")),
            **({"device_identity":spec["binding"]["device_id"],
                **({"source_reply_profile":spec["source_reply_profile"]} if "source_reply_profile" in spec else {})} if mode=="adb" and isinstance(spec.get("binding"),dict) and spec["binding"].get("stable") is True and spec["binding"].get("device_id") else {}),
        }


def _fields(item, *names):
    return {k: item[k] for k in names if item.get(k) is not None}


def public_rows(data, kind):
    if kind == "post":
        for item in data["items"]:
            if item.get("platform") and item.get("ref"):
                yield _fields(
                    item,
                    "platform",
                    "ref",
                    "title",
                    "author_name",
                    "keyword",
                    "likes",
                    "published",
                    "comments_total",
                    "read",
                    "description",
                    "text",
                )
        return
    if kind != "comment":
        raise ValueError
    parents = discussion.index(data["rows"])
    posts = {(p["platform"], p["ref"]): p for p in data.get("items", []) if p.get("ref")}
    for row in data["rows"]:
        if not row.get("text"):
            continue
        context = _fields(
            row,
            "platform",
            "post_ref",
            "post_title",
            "author_name",
            "id",
            "commenter_name",
            "commenter_ref",
            "text",
            "likes",
            "thread_ref",
            "depth",
            "reply_to",
            "parent_id",
        )
        post = posts.get((row["platform"], row["post_ref"]), {})
        if post.get("title") and not context.get("post_title"):
            context["post_title"] = post["title"]
        excerpt = post.get("description") or post.get("text")
        if isinstance(excerpt, str) and excerpt.strip():
            context["post_excerpt"] = excerpt.strip()[:360]
        context.update(discussion.context(row, parents))
        yield context


def messages(work, run_id):
    # Only the designated recent-message report, never search candidates or arbitrary paths.
    with open_store(work) as store:
        (step,) = store.db.execute(
            "SELECT output FROM steps WHERE run_id=? AND action='wechat.recent' AND status='completed'",
            (run_id,),
        ).fetchall()
    path = Path(json.loads(step[0])["path"]).resolve()
    folder = (work / "outputs" / run_id).resolve()
    if (
        not folder.is_relative_to((work / "outputs").resolve())
        or path.parent.parent != folder
        or path.name != "wechat.json"
    ):
        raise PermissionError
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("state") == "read":
        for row in data["messages"]:
            if row.get("type") == "text" and row.get("text"):
                yield {
                    "platform": "wechat",
                    **_fields(row, "position", "sender", "time", "text"),
                    "conversation": _fields(data["conversation"], "kind", "name"),
                }


def account_for(source, platform):
    # Old real reports without a recorded account must stay run-local.
    fallback = source["run_id"] if source["mode"] == "adb" else "main"
    return source.get("account") or (source.get("profiles") or {}).get(platform) or fallback


def observations(work, source, kind, *, private=False, platform=None):
    if kind == "message":
        if private is not True or source["workflow"] != "wechat_recent":
            raise PermissionError
        rows = messages(work, source["run_id"])
    else:
        rows = public_rows(archive.snapshot(work, source["run_id"])["data"], kind)
    seen = set()
    for position, row in enumerate(rows):
        if platform and row["platform"] != platform:
            continue
        # References are scoped to an origin. Identical text at different positions is distinct.
        if kind == "message":
            identity = row
        elif kind == "post":
            identity = [row["platform"], row["ref"]]
        else:
            # Match quality.unique_rows: two unnumbered observations can have identical text.
            # Derive their ordinal before applying the platform filter, never across reports.
            ref = row.get("id")
            if not discussion.reference(ref):
                # New presentation fields must not change previous unnumbered observation keys.
                original = {k: v for k, v in row.items() if k not in ("earlier", "context_issue")}
                ref = [source["run_id"], position, original]
            identity = [row["platform"], row["post_ref"], ref]
        account = account_for(source, row["platform"])
        if kind == "comment":
            # Keep an opaque, source-scoped key only. A nickname is not an account.
            author = row.pop("commenter_ref", None)
            if type(author) in (str, int) and str(author).strip():
                row["_author"] = fingerprint(source["origin"], account, row["platform"], str(author).strip())
        key = fingerprint(source["origin"], account, kind, identity)
        if key not in seen:
            seen.add(key)
            yield key, row
