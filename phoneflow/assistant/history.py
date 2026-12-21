"""Read related local history. No operations on a device and no outbound requests."""

from ..storage import open_store


def protected_replies(work, source):
    # Match only M7 events from this exact source. Never infer delivery or inspect a chat.
    with open_store(work) as store:
        rows = store.db.execute(
            """
            SELECT substr(r.action,1,instr(r.action,'.')-1), e.target_ref,
                   json_extract(r.args,'$.comment_ref.id'), e.status
            FROM reply_events e JOIN reply_routes r USING(request_id)
            WHERE e.run_id=? AND r.mode=? AND r.action LIKE '%.reply'
              AND e.status IN ('pending','preparing','submitted','unknown','simulated')
            ORDER BY e.updated_at""",
            (source["run_id"], source["mode"]),
        )
        return {(p, str(target), str(cid)): status for p, target, cid, status in rows}


def reserve_previous(db, job_id, only_new, *, by_author=False):
    if only_new:
        db.execute(
            """UPDATE items AS i SET state='seen' WHERE job=? AND state='new' AND EXISTS (
                       SELECT 1 FROM items h WHERE h.job!=i.job AND h.origin_key=i.origin_key
                       AND h.state IN ('kept','dismissed','chosen'))""",
            (job_id,),
        )
        if by_author:
            db.execute(
                """UPDATE items SET state='seen' WHERE job=? AND state='new'
                   AND json_extract(context,'$._author') IN (
                       SELECT json_extract(context,'$._author') FROM items
                       WHERE job!=? AND state IN ('kept','dismissed','chosen'))""",
                (job_id, job_id),
            )


def log(db, job_id, after=0):
    rows = db.execute(
        """SELECT revision, operation, changed, recorded FROM events
                         WHERE job=? AND revision>? ORDER BY revision LIMIT 101""",
        (job_id, after),
    ).fetchall()
    return {"events": [dict(r) for r in rows[:100]], "more": len(rows) > 100}
