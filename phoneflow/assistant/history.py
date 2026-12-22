"""Read related local history. No operations on a device and no outbound requests."""

import json

from ..storage import open_store
from . import discussion, sources


def protected_replies(work, source, posts):
    # Across reports require the same device binding, account and target. No chat bodies.
    with open_store(work) as store:
        rows = store.db.execute(
            """
            SELECT substr(r.action,1,instr(r.action,'.')-1), e.target_ref,
                   json_extract(r.args,'$.comment_ref.id'), e.status, e.run_id, r.account_ref,
                   json_extract(s.snapshot,'$.binding','$.source_profiles','$.flow.params.account')
            FROM reply_events e JOIN reply_routes r USING(request_id) JOIN runs s ON s.run_id=e.run_id
            WHERE s.device=? AND r.mode=? AND r.action LIKE '%.reply'
              AND e.target_ref IN (SELECT value FROM json_each(?))
              AND json_valid(s.snapshot) AND json_valid(r.args)
              AND e.status IN ('pending','preparing','submitted','unknown','simulated')
            ORDER BY e.updated_at""",
            (source["device"], source["mode"], json.dumps(sorted(posts))),
        )
        found = {}
        for platform, target, cid, status, run, account, raw in rows:
            if run != source["run_id"]:
                binding, profiles, alias = json.loads(raw)
                origin = sources.fingerprint(source["mode"], source["device"], binding)
                original = {"mode": source["mode"], "run_id": run, "profiles": profiles, "account": alias}
                if ((source["mode"] == "adb" and not binding) or origin != source["origin"]
                        or sources.account_for(original, platform) != account
                        or sources.account_for(source, platform) != account):
                    continue
            if discussion.reference(cid):
                key = (platform, str(target), cid)
                if found.get(key) != "unknown":
                    found[key] = status
        return found


def reserve_previous(db, job_id, only_new, *, by_author=False, ignore=()):
    if only_new:
        db.execute(
            """UPDATE items AS i SET state='seen' WHERE job=? AND state='new' AND EXISTS (
                       SELECT 1 FROM items h WHERE h.job!=i.job AND h.origin_key=i.origin_key
                       AND h.job NOT IN (SELECT value FROM json_each(?))
                       AND h.state IN ('drafted','kept','dismissed','chosen'))""",
            (job_id, json.dumps(ignore)),
        )
        if by_author:
            db.execute(
                """UPDATE items AS i SET state='seen' WHERE job=? AND state='new'
                   AND json_extract(i.context,'$._author') IS NOT NULL AND EXISTS (
                       SELECT 1 FROM items h WHERE json_extract(h.context,'$._author')=json_extract(i.context,'$._author')
                       AND h.job NOT IN (SELECT value FROM json_each(?))
                       AND ((h.job!=i.job AND h.state IN ('drafted','kept','dismissed','chosen'))
                            OR (h.job=i.job AND h.state='protected')))""",
                (job_id, json.dumps(ignore)),
            )


def recall(db, task, numbers):
    """One bounded page of prior public work. Never describe a local draft as an actual reply."""
    if not numbers or task["kind"] != "comment" or not task["settings"].get("recall"):
        return {}
    rows = db.execute(
        """WITH current AS (
            SELECT i.number, i.origin_key, json_extract(i.context,'$._author') author, j.rowid created
            FROM items i JOIN jobs j ON i.job=j.id
            WHERE i.job=? AND i.number IN (SELECT value FROM json_each(?))
        ), matches AS (
            SELECT c.number, h.rowid AS ref, h.origin_key, c.origin_key=h.origin_key AS same,
                   row_number() OVER (PARTITION BY c.number,h.origin_key ORDER BY j.rowid DESC) AS latest
            FROM current c JOIN items h ON (c.origin_key=h.origin_key
              OR (c.author IS NOT NULL AND json_extract(h.context,'$._author')=c.author))
            JOIN jobs j ON h.job=j.id AND j.kind='comment' AND j.rowid<c.created
            WHERE h.state IN ('chosen','dismissed','drafted','kept')
              AND h.job NOT IN (SELECT value FROM json_each(?))
        ), recent AS (
            SELECT *,row_number() OVER (PARTITION BY number ORDER BY same DESC,ref DESC) AS position
            FROM matches WHERE latest=1
        )
        SELECT r.number,r.same,h.state,substr(json_extract(h.context,'$.text'),1,180),substr(h.draft,1,180)
        FROM recent r JOIN items h ON h.rowid=r.ref WHERE r.position<=3 ORDER BY r.number,r.position""",
        (task["id"], json.dumps(numbers), json.dumps(task["source"].get("lineage", []))),
    )
    result = {}
    for n, same, state, comment, draft in rows:
        entry = {"same_comment": bool(same), "state": state}
        if state != "dismissed":
            entry["comment_excerpt"] = comment
            if draft:
                entry["draft_excerpt"] = draft
        result.setdefault(n, []).append(entry)
    return result


def log(db, job_id, after=0):
    rows = db.execute(
        """SELECT revision, operation, changed, recorded FROM events
                         WHERE job=? AND revision>? ORDER BY revision LIMIT 101""",
        (job_id, after),
    ).fetchall()
    return {"events": [dict(r) for r in rows[:100]], "more": len(rows) > 100}
