"""Sequential v1 runner for read-only and local actions."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .storage import Outcome, Store


@dataclass(frozen=True)
class Context:
    output_dir: Path
    item_key: str
    attempt: int


@dataclass(frozen=True)
class Action:
    execute: Callable[..., dict]
    collect: str = "rows"
    allow_missing: bool = False


def resolve(value, scope, allow_missing=False):
    """Expand workflow references once. Never interpret text obtained from a source."""
    if isinstance(value, list):
        return [resolve(v, scope, allow_missing) for v in value]
    if isinstance(value, dict):
        return {k: resolve(v, scope, allow_missing) for k, v in value.items()}
    if isinstance(value, str) and value.startswith("$") and "." in value:
        source, field = value[1:].split(".", 1)
        if allow_missing:
            return scope.get(source, {}).get(field)
        return scope[source][field]
    return value


class Runner:
    def __init__(self, store: Store, run_id: str, work_dir: Path, actions: dict[str, Action],
                 saved: dict[tuple[str, str], Outcome]):
        self.store = store
        self.run_id = run_id
        self.output_dir = work_dir / "outputs" / run_id
        self.actions = actions
        self.results = saved

    def record(self, step, key, result):
        self.store.save(self.run_id, step, key, result)
        self.results[step["id"], key] = result
        return result.output

    def perform(self, step, action, scope, key="-"):
        previous = self.results.get((step["id"], key))
        if previous and previous.status != "running":
            return previous.output
        try:
            args = resolve(step.get("args", {}), scope, action.allow_missing)
        except KeyError:
            return self.record(step, key, Outcome("skipped", 0, error_code="missing_input"))

        # Persist a failed first attempt so resuming cannot reset the retry budget.
        consumed = previous.attempts if previous else 0
        for attempt in range(consumed + 1, 3):
            ctx = Context(self.output_dir, key, attempt)
            try:
                output = action.execute(ctx, **args)
            except Exception as exc:
                # Only this action is isolated. Never turn a storage failure into a retry.
                status = "running" if attempt == 1 else "skipped"
                self.record(step, key, Outcome(status, attempt, error_code=type(exc).__name__))
            else:
                return self.record(step, key, Outcome("completed", attempt, output))
        return None

    def run(self, flow):
        scope = {"params": flow.get("params", {})}
        for step in flow["steps"]:
            name = step["id"]
            action = self.actions.get(step["action"])
            if action is None:
                self.record(step, "-", Outcome("skipped", 0, error_code="unsupported_action"))
                continue
            if "foreach" not in step:
                result = self.perform(step, action, scope)
                if result is not None:
                    scope[name] = result
                continue
            try:
                items = resolve(step["foreach"], scope)
            except KeyError:
                self.record(step, "-", Outcome("skipped", 0, error_code="missing_input"))
                continue

            collected = []
            for position, item in enumerate(items):
                try:
                    key = item["ref"]
                except (KeyError, TypeError):
                    self.record(step, f"missing:{position}", Outcome("skipped", 0, error_code="missing_ref"))
                    continue
                output = self.perform(step, action, {**scope, "item": item}, key)
                if output is not None:
                    collected.extend(output[action.collect])
            scope[name] = {action.collect: collected}

    def summary(self, status=None):
        outcomes = self.results.values()
        errors = Counter(r.error_code for r in outcomes if r.status == "skipped")
        report = next((r.output for r in reversed(self.results.values())
                       if r.output and "path" in r.output), {})
        return {
            "run_id": self.run_id,
            "status": status or ("partial" if errors else "completed"),
            "rows": report.get("count", 0),
            "skipped": sum(errors.values()),
            "recovered": sum(r.status == "completed" and r.attempts > 1 for r in outcomes),
            "errors": dict(errors),
            "path": report.get("path"),
        }
