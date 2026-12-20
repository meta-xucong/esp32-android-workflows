"""Shared sampling rules for saved reads, exports and offline corrections."""

import json
from collections import Counter, defaultdict

from .runner import item_ref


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
            if key in seen:
                continue
            seen.add(key)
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
    return missing


def notes(data):
    grouped = defaultdict(list)
    for row in unique_rows(data["rows"]):
        grouped[row["platform"], row["post_ref"]].append(row)
    result = []
    for post in data["items"]:
        rows = grouped[post["platform"], post["ref"]]
        result.append({**post, "comments": rows, "gaps": issues(post, len(rows))})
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


def supplement(data, files):
    """Merge only addressed fields in this export. Preserve originals and unknown IDs."""
    targets = {(p["platform"], p["ref"]): p for p in data["items"]}
    seen, unmatched = set(), 0
    original = list(unique_rows(data["rows"]))
    added = []
    for path in files:
        changes = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(changes, list):
            raise ValueError("Expected an array of supplements")
        for change in changes:
            token = json.dumps(change, sort_keys=True)
            if token in seen:
                continue
            seen.add(token)
            try:
                key = (change["platform"], change["ref"])
                post = targets.get(key)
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
            comments = change.get("comments", [])
            if not isinstance(comments, list):
                unmatched += 1
                continue
            for row in comments:
                if not isinstance(row, dict) or (row.get("platform", key[0]), row.get("post_ref", key[1])) != key:
                    unmatched += 1
                    continue
                if isinstance(row.get("text"), str) and row["text"].strip():
                    added.append({"platform": key[0], "post_ref": key[1], "id": row.get("id"),
                                  "text": row["text"], "likes": row.get("likes"),
                                  "post_title": post.get("title"), "author_name": post.get("author_name"),
                                  "author_ref": post.get("author_ref"), "sample_origin": "supplement"})
                    post["read"] = True
            if post.get("comments_total") == 0 or change.get("read") is True:
                post["read"] = True
            if post.get("read"):
                post.pop("sample_requested", None)
    data["rows"] = list(unique_rows([
        {**r, "sample_origin": r.get("sample_origin", "initial"),
         "author_ref": r.get("author_ref") or targets.get((r.get("platform"), r.get("post_ref")), {}).get("author_ref")}
        for r in original] + added))
    return {"added": len(data["rows"]) - len(original), "unmatched": unmatched}
