"""Offline search in the sample of visible posts."""


def search(ctx, *, posts, keyword, screens, limit, sort="likes"):
    matches = [
        post for post in posts
        if post.get("screen", 1) <= screens and keyword in post["title"]
        and not post.get("ad") and post.get("kind") != "live"
    ]
    if sort == "likes":
        matches.sort(key=lambda p: p["likes"], reverse=True)
    items = [
        {k: v for k, v in post.items() if k != "comments"}
        for post in matches[:limit]
    ]
    return {"items": items, "visits": items}
