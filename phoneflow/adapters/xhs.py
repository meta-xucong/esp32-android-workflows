"""Offline search in the sample of visible posts."""


from .xhs_ranking import rank


def search(ctx, *, posts, keyword, screens, limit, sort="likes", **filters):
    matches = [
        post for post in posts
        if post.get("screen", 1) <= screens and keyword in post["title"]
        and not post.get("ad") and post.get("kind") != "live"
    ]
    matches = rank(matches, sort, **filters)
    items = [
        {**{k: v for k, v in post.items() if k != "comments"},
         "search_screens": screens, "keyword": keyword}
        for post in matches[:limit]
    ]
    return {"items": items, "visits": items}
