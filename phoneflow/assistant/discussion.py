"""Follow explicit reply links inside a single post. Never infer links from display names."""

MAX_PARENTS = 4


def reference(value):
    return type(value) in (str, int) and bool(str(value).strip())


def index(rows):
    parents = {}
    for row in rows:
        if reference(row.get("id")):
            key = row["platform"], row["post_ref"], row["id"]
            if key not in parents:
                parents[key] = row
            elif parents[key] is not None and any(
                parents[key].get(field) != row.get(field)
                for field in ("text", "commenter_name", "commenter_ref", "parent_id", "thread_ref", "reply_to", "depth")
            ):
                parents[key] = None  # More than one possible parent. Never take the last one.
    return parents


def context(row, parents):
    scope = row["platform"], row["post_ref"]
    chain = []
    seen = {row["id"]} if reference(row.get("id")) else set()
    thread = row.get("thread_ref")
    issue = None
    while True:
        pointer = row.get("parent_id")
        if not reference(pointer):
            if row.get("depth") or row.get("reply_to"):
                issue = "missing"
            break
        if pointer in seen:
            return {"context_issue": "cycle"}
        if len(chain) == MAX_PARENTS:
            issue = "limit"
            break
        key = (*scope, pointer)
        parent = parents.get(key)
        if not parent:
            issue = "ambiguous" if key in parents else "missing"
            break
        linked_thread = parent.get("thread_ref")
        if reference(linked_thread):
            if reference(thread) and thread != linked_thread:
                issue = "conflict"
                break
            thread = linked_thread
        body = parent.get("text")
        if not isinstance(body, str) or not body.strip():
            issue = "missing"
            break
        excerpt = {"text": body}
        if chain and len(body) > 240:
            excerpt.update(text=body[:240], truncated=True)
        if parent.get("commenter_name"):
            excerpt["commenter_name"] = parent["commenter_name"]
        chain.append(excerpt)
        seen.add(pointer)
        row = parent
    result = {}
    if chain:
        result["parent"] = chain[0]
    if len(chain) > 1:
        result["earlier"] = chain[:0:-1]
    if issue:
        result["context_issue"] = issue
    return result
