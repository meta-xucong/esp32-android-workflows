"""Local projections. Field paths address JSON objects and arrays only."""
import json
import math
import operator
from collections.abc import Mapping

from .device.commands import StopRequested

ORDER = {"lt": operator.lt, "lte": operator.le, "gt": operator.gt, "gte": operator.ge}
OPS = frozenset((*ORDER, "eq", "ne", "contains", "in", "exists"))
IDENTITY = ("platform", "ref", "legacy_ref", "post_ref", "id", "legacy_id", "parent_id", "thread_ref",
            "author_ref", "commenter_ref", "source_run_id", "keyword", "keywords", "path")
MISSING = object()


def field(obj, path, default=MISSING):
    """A missing value differs from false, zero, an empty list and an explicit null."""
    try:
        parts = path.split(".")
        for i, key in enumerate(parts):
            if isinstance(obj, Mapping):
                if i + 1 < len(parts) and (full := ".".join(parts[i:])) in obj:
                    return obj[full]
                obj = obj[key]
            elif isinstance(obj, list) and key.isascii() and key.isdecimal() and len(key) <= 12:
                obj = obj[int(key)]
            else:
                raise KeyError(path)
        return obj
    except (KeyError, IndexError):
        if default is MISSING:
            raise KeyError(path) from None
        return default


def numeric(v):
    return type(v) is int or type(v) is float and math.isfinite(v)


def matches(value, op, expected):
    if op == "exists":
        return (value is not MISSING) == expected
    if value is MISSING or expected is MISSING:
        return False
    if op in ("eq", "ne"):
        equal = value == expected and (type(value) is type(expected) or numeric(value) and numeric(expected))
        return equal if op == "eq" else not equal
    if op in ORDER:
        comparable = numeric(value) and numeric(expected) or isinstance(value, str) and isinstance(expected, str)
        return comparable and ORDER[op](value, expected)
    if op == "in":
        value, expected = expected, value
    elif op != "contains":
        raise ValueError("Unsupported operator")
    if isinstance(value, str):
        return isinstance(expected, str) and expected.casefold() in value.casefold()
    return isinstance(value, (list, dict)) and any(matches(v, "eq", expected) for v in value)


def read_field(record, name):
    try:
        return field(record, name)
    except KeyError:
        return MISSING


def loop_key(record, fields):
    parts = [field(record, k) for k in fields]
    if any(type(v) not in (int, str) or v == "" for v in parts):
        raise KeyError("missing_ref")
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def select(ctx, *, source, where=(), sort_by=None, order="desc", limit=None, fields=None,
           group_by=None, sum_by=None):
    """Filter and aggregate before truncating. Preserve provenance even with a narrow projection."""
    if (not isinstance(source, list) or order not in ("asc", "desc")
            or limit is not None and (type(limit) is not int or limit < 0)
            or fields is not None and not isinstance(fields, list)):
        raise ValueError
    tests = [(test["field"], test["op"], test["value"]) for test in where]
    if any(op not in OPS for _, op, _ in tests):
        raise ValueError("Unsupported operator")
    found, unknown, groups = [], [], {}
    total = 0
    for i, record in enumerate(source):
        if i % 128 == 0 and ctx and ctx.control.stop.is_set():
            raise StopRequested
        if not isinstance(record, dict) or not all(matches(read_field(record, k), op, expected)
                                                    for k, op, expected in tests):
            continue
        n = field(record, sum_by, None) if sum_by else None
        if numeric(n):
            total += n
        if group_by:
            key = field(record, group_by, None)
            if type(key) in (str, int) and key != "":
                token = loop_key(record, [group_by])
                group = groups.setdefault(token, {"ref": token, "key": key, "count": 0, "sum": 0})
                group["count"] += 1
                if numeric(n):
                    group["sum"] += n
        key = field(record, sort_by, None) if sort_by else 0
        if numeric(key) or isinstance(key, str) and key:
            found.append(((0, key) if numeric(key) else (1, key.casefold()), record))
        else:
            unknown.append(record)
    if sort_by:
        found.sort(key=lambda pair: pair[0], reverse=order == "desc")
    rows = [v for _, v in found] + unknown
    items = rows[:limit]
    if fields is not None:
        items = [{**{k: row[k] for k in IDENTITY if k in row},
                  **{k: field(row, k, None) for k in fields}} for row in items]
    return {"items": items, "count": len(rows), "selected": len(items), "sum": total,
            "groups": list(groups.values())}
