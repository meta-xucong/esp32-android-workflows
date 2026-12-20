"""Offline feed selection in the original order."""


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
    items = [{k: v for k, v in item.items() if k != "comments"} for item in matches[:limit]]
    return {"items": items, "visits": items}
