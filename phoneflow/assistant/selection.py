"""Rank decisions across the entire source, irrespective of page size."""

from collections import Counter


def rank(db, task, target):
    """Earlier selections keep their slots. Don't charge an author for an over-quota post."""
    key, settings = task["id"], task["settings"]
    rules = settings.get("targeting", {})
    distinct = settings.get("by_author")
    per_post = rules.get("per_post")
    remaining = task["max_targets"]
    if not (distinct or per_post):
        # Common case: no need to decode every public comment or return it to Python.
        used = db.execute(
            """SELECT count(*) FROM items WHERE job=? AND priority IS NOT NULL
               AND state IN ('chosen','selected','drafted','kept','hold')""", (key,)
        ).fetchone()[0]
        db.execute(
            """UPDATE items SET state=? WHERE job=? AND number IN (
                   SELECT number FROM items WHERE job=? AND state='candidate'
                   ORDER BY priority DESC,number LIMIT ?)""", (target, key, key, max(0, remaining - used))
        )
        db.execute("UPDATE items SET state='reserve' WHERE job=? AND state='candidate'", (key,))
        return
    posts, authors, changes = Counter(), set(), []
    rows = db.execute(
        """SELECT number,state,platform,json_extract(context,'$.post_ref'),
                  json_extract(context,'$._author') FROM items
           WHERE job=? AND priority IS NOT NULL
             AND state IN ('candidate','selected','chosen','drafted','kept','hold')
           ORDER BY state='candidate',priority DESC,number""", (key,)
    )
    for number, state, platform, ref, author in rows:
        post = (platform, ref)
        if state == "candidate":
            note = None
            if rules.get("known_only") and not author:
                state, note = "skip", "这次只选能区分的账号，这条评论没有显示账号。"
            elif distinct and author and author in authors:
                state = "repeated"
            elif remaining <= 0 or (per_post and posts[post] >= per_post):
                state = "reserve"
            else:
                state = target
            changes.append((state, note, key, number))
            if state != target:
                continue
        remaining -= 1
        if per_post:
            posts[post] += 1
        if distinct and author:
            authors.add(author)
    db.executemany("UPDATE items SET state=?,reason=coalesce(?,reason) WHERE job=? AND number=?", changes)
