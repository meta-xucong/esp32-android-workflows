"""Offline feed selection in the original order."""
from .douyin_strategy import Interests, budgets, creator_result


def browse(ctx, *, posts, count, match="", dwell_ms=1000, seconds=0, comment_screens=0):
    budget = min(count, (seconds * 1000 + dwell_ms - 1) // max(1, dwell_ms)) if seconds else count
    seen = posts[:max(0, budget)]
    return {
        "items": [
            {k: v for k, v in post.items() if k != "comments"}
            for post in seen if match and match.casefold() in post["title"].casefold()
        ],
        "visited": len(seen),
        "unread": 0,
    }


def search(ctx, *, posts, keyword, screens, limit):
    matches = [item for item in posts if item.get("screen", 1) <= screens
               and keyword.casefold() in item["title"].casefold()
               and not item.get("ad") and item.get("kind") != "live"]
    matches.sort(key=lambda item: item.get("likes", 0), reverse=True)
    items = [{**{k: v for k, v in item.items() if k != "comments"}, "screen": item.get("screen", 1),
              "keyword": keyword, "search_screens": screens, "rank": i}
             for i, item in enumerate(matches[:limit], 1)]
    return {"items": items, "visits": items}


def interests(ctx, *, posts, count, seconds, include, exclude, hit_ms, miss_ms,
              collect_limit, comment_screens, threads, comment_limit=0):
    from .cards import sample
    plan = Interests(include, exclude, hit_ms, miss_ms, collect_limit, comment_screens, threads)
    remaining = seconds * 1000 if seconds else float("inf")
    for post in posts[:budgets(count, seconds, len(posts))]:
        if remaining <= 0:
            break
        dwell, item = plan.visit(post)
        if item is not None:
            item.setdefault("comments_total", len(post.get("comments", [])))
            if comment_limit:
                from ..comment_sampling import offline_rows
                rows = offline_rows(item, post.get("comments", []), "douyin", comment_limit)
            else:
                rows = list(sample((r for r in post.get("comments", []) if r.get("screen", 1) <= comment_screens),
                                   threads))
            plan.collect(item, rows, threads)
        remaining -= dwell
    return plan.result()


def creator(ctx, *, posts, creator, account, screens, limit, sort):
    candidates = [p for p in posts if p.get("author_name") == creator
                  and p.get("screen", 1) <= screens and not p.get("ad") and p.get("kind") != "live"]
    accounts = {p.get("author_ref") for p in candidates if p.get("author_ref")}
    if not account and len(accounts) == 1:
        account = accounts.pop()
    elif not account or account not in accounts:
        return creator_result(creator, None, [], limit, sort, "ambiguous_creator" if len(accounts) > 1
                              and not account else "creator_not_found")
    return creator_result(creator, account, [dict(p, origin="creator", search_screens=screens)
                                            for p in candidates], limit, sort)
