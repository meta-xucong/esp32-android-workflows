"""Move a public shortlist forward inside one group, never a draft, grant or new source."""

import json

from . import records, sources


def read(work, group, position, task):
    with records.database(work) as db:
        row = db.execute("SELECT job FROM sequence_parts WHERE list_id=? AND position=? AND issue IS NULL",
                         (group, position)).fetchone()
        if not row or not row["job"]:
            raise LookupError
        parent = records.job(db, row["job"])
        if (parent["policy"] != "discover" or parent["kind"] not in ("post", "comment")
                or parent["phase"] not in ("review", "done") or parent["paused"]):
            raise ValueError
        selected = db.execute(
            """SELECT origin_key,platform,context,reason,priority FROM items
               WHERE job=? AND state='chosen' ORDER BY number""", (parent["id"],)
        ).fetchall()
    if not selected:
        raise records.StaleRevision
    src = parent["source"]
    src["lineage"] = [*src.get("lineage", []), parent["id"]]
    kind = task.get("kind", "comment")
    platform = records.text(task["platform"], 48) if "platform" in task else None
    chosen = {r["origin_key"]: r for r in selected if not platform or platform == r["platform"]}
    direct = False
    if kind == parent["kind"]:
        # Work from the exact public snapshot. A missing report cannot redirect a shortlist.
        items = []
        for key, row in chosen.items():
            context = json.loads(row["context"])
            context.pop("previous_reply", None)
            items.append((key, context))
        direct = (task.get("policy") == "draft" and "criteria" not in task
                  and not task.get("targeting", {}).get("direct_only"))
    elif parent["kind"] == "post" and kind == "comment":
        posts = {(r["platform"], json.loads(r["context"])["ref"]) for r in chosen.values()}
        items = []
        if posts:
            original = sources.describe(work, src["run_id"])
            if any(src.get(key) != original.get(key) for key in ("origin", "profiles", "account", "workflow")):
                raise PermissionError
            items = [(key, row) for key, row in sources.observations(work, src, "comment", platform=platform)
                     if (row["platform"], row["post_ref"]) in posts]
    else:
        raise ValueError
    return {"parent": parent["id"], "revision": parent["revision"], "source": src, "items": items,
            "direct": direct, "chosen": chosen}


def adopt(db, task_id, data):
    """Use the previous ranking only for direct drafting. A changed list cannot be silently adopted."""
    from . import selection

    if db.execute("SELECT revision FROM jobs WHERE id=?", (data["parent"],)).fetchone()[0] != data["revision"]:
        raise records.StaleRevision
    if not data["direct"]:
        return
    db.executemany(
        """UPDATE items SET state='candidate',reason=?,priority=?
           WHERE job=? AND origin_key=? AND state='new'""",
        ((row["reason"], row["priority"], task_id, key) for key, row in data["chosen"].items()),
    )
    selection.rank(db, records.job(db, task_id), "selected")
