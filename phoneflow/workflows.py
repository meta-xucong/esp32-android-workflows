"""Load child definitions once into the parent snapshot, including nested calls."""

from pathlib import Path

import yaml

from .pipeline import OPS


def count(value):
    return type(value) is int and value >= 0


def parameter(value):
    return isinstance(value, str) and value.startswith("$params.") and len(value) > 8


def reference(value):
    return isinstance(value, str) and value.startswith("$") and "." in value


def options(flow, *, nested=False):
    """Parse only the declarative options. Never evaluate input as code."""
    if "budget" in flow:
        budget = flow["budget"]
        if (nested or not isinstance(budget, dict) or set(budget) - {"items", "seconds"}
                or any(not (count(n) or parameter(n)) for n in budget.values()) or budget.get("seconds") == 0):
            raise ValueError("Use a root item budget and/or positive seconds")
    for step in flow["steps"]:
        if "key_fields" in step:
            keys = step["key_fields"]
            if ("foreach" not in step or not isinstance(keys, list) or not keys
                    or any(not isinstance(k, str) or not k for k in keys)):
                raise ValueError("key_fields requires a loop and field names")
        if "max_items" in step and ("foreach" not in step or not count(step["max_items"])):
            raise ValueError("max_items requires a loop and a nonnegative integer")
        condition = step.get("when", {})
        if not isinstance(condition, dict) or set(condition) - {"empty", "nonempty", "min_seconds", "all", "any"}:
            raise ValueError("Unsupported condition")
        for name, value in condition.items():
            if name in ("all", "any"):
                if not isinstance(value, list) or not value:
                    raise ValueError("Expected a list of comparisons")
                for rule in value:
                    if (not isinstance(rule, dict) or set(rule) != {"field", "op", "value"}
                            or not reference(rule["field"]) or rule["op"] not in OPS):
                        raise ValueError("Expected an explicit field comparison")
            elif name == "min_seconds":
                if not (count(value) or parameter(value)):
                    raise ValueError("Expected nonnegative seconds")
            elif not reference(value):
                raise ValueError("Expected a reference to existing data")


def load(path: Path, ancestors=()):
    path = path.resolve()
    if path in ancestors:
        raise ValueError("Recursive workflow reference")
    flow = yaml.safe_load(path.read_text(encoding="utf-8"))
    options(flow, nested=bool(ancestors))
    for step in flow["steps"]:
        if "workflow" in step:
            child = path.parent / step["workflow"]
            step["workflow"] = load(child, (*ancestors, path))
    return flow
