"""Shared decisions for the offline feed and live, single-pass Douyin reads."""
import re


def words(value):
    return tuple(w.strip().casefold() for w in re.split(r"[,，、\n]", value) if w.strip())


class Interests:
    def __init__(self, include, exclude, hit_ms, miss_ms, collect_limit, comment_screens, threads):
        if min(hit_ms, miss_ms, collect_limit, comment_screens, threads) < 0 or threads > 12:
            raise ValueError
        self.include, self.exclude = words(include), words(exclude)
        self.hit_ms, self.miss_ms = hit_ms, miss_ms
        self.limit = collect_limit if comment_screens else 0
        self.posts, self.notes = {}, []
        self.matched = self.excluded = self.visited = self.unread = self.requested = 0

    def visit(self, post):
        self.visited += 1
        title = (post or {}).get("title", "").casefold()
        if not title:
            self.unread += 1
            return self.miss_ms, None
        if post.get("ad") or post.get("kind") == "live" or any(w in title for w in self.exclude):
            self.excluded += 1
            return self.miss_ms, None
        hits = [w for w in self.include if w in title]
        if self.include and not hits:
            return self.miss_ms, None
        self.matched += 1
        if post["ref"] in self.posts:
            return self.hit_ms, None
        item = {k: v for k, v in post.items() if k != "comments"}
        item.update(platform="douyin", interest_hits=hits, sample_requested=self.requested < self.limit,
                    rank=len(self.posts) + 1)
        self.posts[item["ref"]] = item
        if not item["sample_requested"]:
            return self.hit_ms, None
        self.requested += 1
        return self.hit_ms, item

    def collect(self, item, rows, threads):
        self.notes.append({**item, "thread_limit": threads, "comments": rows})

    def result(self):
        return {"items": list(self.posts.values()), "notes": self.notes, "visited": self.visited,
                "matched": self.matched, "passed": self.visited - self.matched, "excluded": self.excluded,
                "collected": len(self.notes), "with_comments": sum(bool(n["comments"]) for n in self.notes),
                "unread": self.unread}


def budgets(count, seconds, ceiling):
    if min(count, seconds) < 0 or not (count or seconds):
        raise ValueError
    return min(count or ceiling, ceiling)


def creator_result(creator, account, posts, limit, sort, gap=None):
    if sort not in ("likes", "visible") or limit < 1:
        raise ValueError
    found = {}
    for post in posts:
        if post.get("ad") or post.get("kind") == "live" or post.get("author_name") != creator:
            continue
        if account and post.get("author_ref") != account:
            continue
        item = {k: v for k, v in post.items() if k != "comments"}
        previous = found.setdefault(post["ref"], item)
        previous.update(pinned=bool(post.get("pinned") or previous.get("pinned")))
    ranked = list(found.values())
    if sort == "likes":
        ranked.sort(key=lambda p: p["likes"] if p.get("likes") is not None else -1, reverse=True)
    items = [dict(p, platform="douyin", sample_requested=False, rank=i, selected_by=sort, ranked_by=sort,
                  rank_value=p.get("likes") if sort == "likes" else i)
             for i, p in enumerate(ranked[:limit], 1)]
    if not gap and len(items) < limit:
        gap = "insufficient_works"
    return {"author": {"name": creator, "author_ref": account} if account else None,
            "items": items, "selected_by": sort, "shortfall": max(0, limit - len(items)),
            "unread": int(bool(gap)), "gap": gap}
