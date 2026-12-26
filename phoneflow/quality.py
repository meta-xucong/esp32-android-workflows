"""Shared sampling rules for saved reads, exports and offline corrections."""

import json
from collections import Counter, defaultdict

from .runner import item_ref

DISCUSSION_FIELDS = ("commenter_name", "commenter_ref", "reply_to", "parent_id", "thread_ref", "depth", "read_scope")
UNVERIFIED_THREADS = "thread_layout_unverified"
LIMITED_COMMENT_SCOPES = {"visible_top_level", "visible_compose_threads"}


def update_comment_scope(post, value):
    if value == "visible_compose_threads" or (value == "visible_top_level" and post.get("comment_scope") != "visible_compose_threads"):
        post["comment_scope"] = value


def repairable_issues(gaps):
    return [gap for gap in gaps if gap != UNVERIFIED_THREADS]


def referenced(items):
    """Use the same usable records as the loop, including on partial exports."""
    for item in items or ():
        try:
            key = item_ref(item)
        except (KeyError, TypeError):
            continue
        yield key, item


def unique_rows(rows):
    seen = set()
    for row in rows:
        key = (row.get("platform"), row.get("post_ref"), row.get("id"))
        if all(isinstance(v, (str, int)) and str(v).strip() for v in key):
            alias = row.get("legacy_id")
            keys = {key}
            if isinstance(alias, str) and alias.strip():
                keys.add((key[0], key[1], alias))
            duplicate = not keys.isdisjoint(seen)
            seen.update(keys)
            if duplicate:
                continue
        yield row


def limited_rows(rows, items):
    """Apply one per-work cap across batches and supplements, after de-duplication."""
    limits = {(p["platform"], p["ref"]): p["comment_limit"] for p in items if p.get("comment_limit", 0) > 0}
    counts = Counter()
    for row in unique_rows(rows):
        key = row.get("platform"), row.get("post_ref")
        if key in limits:
            if counts[key] >= limits[key]:
                continue
            counts[key] += 1
        yield row


def issues(post, sampled):
    if post.get("sample_requested") is False:
        return []
    if post.get("read") is False:
        return ["not_read"]
    missing = []
    if not post.get("author_ref"):
        missing.append("author_id_unavailable")
    if not sampled and post.get("comments_total") != 0:
        missing.append("no_visible_text")
    if post.get("comment_limit") == -1 and post.get("comment_scope") in LIMITED_COMMENT_SCOPES:
        missing.append(UNVERIFIED_THREADS)
    return missing


def notes(data):
    grouped = defaultdict(list)
    for row in unique_rows(data["rows"]):
        grouped[row["platform"], row["post_ref"]].append(row)
    result = []
    for post in data["items"]:
        rows = grouped[post["platform"], post["ref"]]
        record = dict(post)
        for row in rows:
            update_comment_scope(record, row.get("read_scope"))
        result.append({**record, "comments": rows, "gaps": issues(record, len(rows))})
    return result


def metrics(records, platforms, limit=None):
    by_platform = dict.fromkeys(platforms, 0)
    posts = Counter()
    reasons = Counter()
    for record in records:
        source = record["platform"]
        posts[source] += 1
        by_platform[source] = by_platform.get(source, 0) + len(record["comments"])
        reasons.update(record["gaps"])
    result = {"posts": len(records), "comments": sum(by_platform.values()),
              "gaps": sum(bool(n["gaps"]) for n in records), "gap_counts": dict(reasons),
              "posts_by_platform": {p: posts[p] for p in by_platform}, "by_platform": by_platform,
              "empty_sources": [p for p in by_platform if not posts[p]],
              "zero_comments": sum(n.get("comments_total") == 0 and not n["comments"] for n in records)}
    if limit is not None:
        result["requested"] = limit if isinstance(limit, dict) else dict.fromkeys(by_platform, limit)
    return result


def coverage(records, sources, *, interrupted=False):
    """Keep a failed search distinct from an empty one, even after a partial merge."""
    by_source = defaultdict(list)
    for record in records:
        by_source[record["platform"]].append(record)
    result = {}
    for platform, prior in sources.items():
        posts = by_source[platform]
        read = sum(bool(p.get("read")) and p.get("comment_stop") != "reading" for p in posts)
        comments = sum(len(p["comments"]) for p in posts)
        gaps = sum(bool(p["gaps"]) for p in posts)
        if not posts:
            state = prior["state"]
        elif interrupted and read < len(posts):
            state = "interrupted"
        elif not comments:
            state = "zero" if read == len(posts) and all(p.get("comments_total") == 0 for p in posts) else "unread"
        else:
            state = "partial" if gaps else "sampled"
        result[platform] = dict(state=state, selected=len(posts), read=read, comments=comments, gaps=gaps)
    return result


def alternate(targets, change):
    """Map an old reference only when its complete visible identity is unique."""
    if not change["ref"]:
        return None
    matches = []
    for post in targets.values():
        if post["platform"] != change["platform"]:
            continue
        if (post.get("legacy_ref") == change["ref"] or post["ref"] == change.get("legacy_ref")):
            matches.append(post)
    if len(matches) == 1 and all(change.get(k) and matches[0].get(k) == change[k]
                                 for k in ("title", "author_name")):
        return matches[0]


def supplement(data, files):
    """Merge only addressed fields in this export. Preserve originals and unknown IDs."""
    return merge_changes(data, (json.loads(path.read_text(encoding="utf-8-sig")) for path in files))


def merge_changes(data, batches):
    """Share the same address resolution and de-duplication with stored follow-up reads."""
    targets = {(p["platform"], p["ref"]): p for p in data["items"]}
    seen, unmatched = set(), 0
    original = list(unique_rows(data["rows"]))
    added = []
    for changes in batches:
        if not isinstance(changes, list):
            raise ValueError("Expected an array of supplements")
        for change in changes:
            token = json.dumps(change, sort_keys=True)
            if token in seen:
                continue
            seen.add(token)
            try:
                key = (change["platform"], change["ref"])
                post = targets.get(key) or alternate(targets, change)
            except (KeyError, TypeError):
                unmatched += 1
                continue
            if not post:
                unmatched += 1
                continue
            if not post.get("author_ref") and change.get("author_ref"):
                post.update(author_ref=change["author_ref"], author_origin="supplement")
            if post.get("comments_total") is None and change.get("comments_total") is not None:
                post["comments_total"] = change["comments_total"]
            if change.get("comment_limit") and not post.get("comment_limit"):
                post["comment_limit"] = change["comment_limit"]
            if change.get("comment_stop") and change.get("comments"):
                post["comment_stop"] = change["comment_stop"]
            update_comment_scope(post, change.get("comment_scope"))
            comments = change.get("comments", [])
            if not isinstance(comments, list):
                unmatched += 1
                continue
            for row in comments:
                if not isinstance(row, dict) or (row.get("platform", key[0]), row.get("post_ref", key[1])) != key:
                    unmatched += 1
                    continue
                if isinstance(row.get("text"), str) and row["text"].strip():
                    added.append({"platform": key[0], "post_ref": post["ref"], "id": row.get("id"),
                                  **{field: row[field] for field in DISCUSSION_FIELDS if field in row},
                                  **({"legacy_id": row["legacy_id"]} if row.get("legacy_id") else {}),
                                  "text": row["text"], "likes": row.get("likes"),
                                  "post_title": post.get("title"), "author_name": post.get("author_name"),
                                  "author_ref": post.get("author_ref"), "sample_origin": "supplement"})
                    post["read"] = True
            if post.get("comments_total") == 0 or change.get("read") is True:
                post["read"] = True
            if post.get("read"):
                post.pop("sample_requested", None)
    data["rows"] = list(limited_rows([
        {**r, "sample_origin": r.get("sample_origin", "initial"),
         "author_ref": r.get("author_ref") or targets.get((r.get("platform"), r.get("post_ref")), {}).get("author_ref")}
        for r in original] + added, data["items"]))
    return {"added": len(data["rows"]) - len(original), "unmatched": unmatched}
