"""Offline feed selection in the original order."""


def browse(ctx, *, posts, count, match):
    seen = posts[:count]
    return {
        "items": [
            {k: v for k, v in post.items() if k != "comments"}
            for post in seen if match in post["title"]
        ],
        "visited": len(seen),
    }
