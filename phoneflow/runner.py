"""Sequential workflows with bounded recovery and per-item checkpoints."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .device.commands import BudgetExpired, Control, DeviceOffline, StopRequested
from .device.queue import Foreground
from .storage import Outcome, Store


@dataclass(frozen=True)
class Context:
    output_dir: Path
    item_key: str
    attempt: int
    control: Control
    item: dict | None = None
    step_id: str = ""


@dataclass(frozen=True)
class Action:
    execute: Callable[..., dict | Callable[[], None]]
    collect: str = "rows"
    allow_missing: bool = False
    device: bool = False
    retry_safe: bool = True
    finalize: bool = False
    publish: bool = False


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


def loop_items(step, scope):
    """An absent upstream collection is different from a successful empty list."""
    items = resolve(step["foreach"], scope)
    if not isinstance(items, list):
        raise KeyError("missing_input")
    return items


def item_ref(item):
    ref = item["ref"]
    if not isinstance(ref, (str, int)) or ref == "":
        raise KeyError("missing_ref")
    return str(ref)


class Runner:
    def __init__(self, store: Store, run_id: str, work_dir: Path, actions: dict[str, Action],
                 saved: dict[tuple[str, str], Outcome], control: Control, foreground: Foreground,
                 *, permit=None, mode="mock", recover_device=None):
        self.store = store
        self.run_id = run_id
        self.output_dir = work_dir / "outputs" / run_id
        self.actions = actions
        self.results = saved
        self.control = control
        self.foreground = foreground
        self.paused = None
        self.permit, self.mode = permit, mode
        self.recover_device = recover_device

    def record(self, step, key, result):
        if self.paused and result.status in {"completed", "skipped"}:
            # A partial report must be rebuilt after the remaining items arrive.
            result = Outcome("provisional", result.attempts, result.output, result.error_code)
        reply_id = self.permit.request_id if self.permit and self.permit.reply else None
        self.store.save(self.run_id, step, key, result, reply_id=reply_id)
        self.results[step["id"], key] = result
        return result.output

    def perform(self, step, action, scope, key="-"):
        previous = self.results.get((step["id"], key))
        if previous and previous.status in {"completed", "skipped", "unknown", "submitted", "simulated"}:
            return previous.output
        if action.publish:
            return self.publish(step, action, scope, key)
        try:
            args = resolve(step.get("args", {}), scope, action.allow_missing)
        except KeyError:
            return self.record(step, key, Outcome("skipped", 0, error_code="missing_input"))

        if action.device:
            self.foreground.acquire(self.control)
        # Persist a failed first attempt so resuming cannot reset the retry budget.
        consumed = previous.attempts if previous and previous.status == "running" else 0
        limit = 2 if action.retry_safe else 1
        for attempt in range(consumed + 1, limit + 1):
            ctx = Context(self.output_dir, key, attempt, self.control, scope.get("item"), step["id"])
            if self.control.stop.is_set():
                raise StopRequested
            if not action.finalize:
                self.control.remaining()
            if attempt > 1:
                self.control.metrics["retries"] += 1
            if not action.retry_safe:
                # A process crash after dispatch cannot cause a second gesture.
                self.record(step, key, Outcome("unknown", attempt, error_code="interrupted_action"))
            try:
                output = action.execute(ctx, **args)
            except (StopRequested, BudgetExpired):
                raise
            except Exception as exc:
                if attempt < limit:
                    status = "running"
                elif isinstance(exc, DeviceOffline) and action.retry_safe:
                    self.record(step, key, Outcome("deferred", attempt, error_code="DeviceOffline"))
                    raise
                else:
                    status = "skipped" if action.retry_safe else "unknown"
                self.record(step, key, Outcome(status, attempt, error_code=type(exc).__name__))
                if (status == "running" and action.device and isinstance(exc, DeviceOffline)
                        and self.recover_device):
                    # The failed attempt is durable. Other tasks can use the phone while
                    # this run waits for its original transport, with no extra action retry.
                    self.foreground.release()
                    try:
                        self.recover_device()
                        self.foreground.acquire(self.control)
                    except (DeviceOffline, StopRequested, BudgetExpired):
                        self.record(step, key, Outcome("deferred", attempt, error_code="DeviceOffline"))
                        raise
            else:
                return self.record(step, key, Outcome("completed", attempt, output))
        return None

    def publish(self, step, action, scope, key):
        # Only publish steps see the in-memory grant. It never enters the flow snapshot.
        permit = self.permit

        def skip(error, attempts=0):
            return self.record(step, key, Outcome("skipped", attempts, error_code=error))

        if not permit or step["action"] != permit.action:
            return skip("not_authorized")
        try:
            args = resolve(step.get("args", {}), {**scope, "permit": permit.args})
        except KeyError:
            return skip("missing_input")
        if not permit.allows(step["action"], args):
            return skip("not_authorized")
        if action.device:
            self.foreground.acquire(self.control)
        if self.store.dispatched(self.mode, permit.request_id, include_reserved=not permit.reply):
            return self.reuse_or_skip(step, key)
        ctx = Context(self.output_dir, key, 1, self.control, scope.get("item"))
        try:
            dispatch = action.execute(ctx, **args)
            if not callable(dispatch):
                raise TypeError
        except (StopRequested, BudgetExpired, DeviceOffline):
            raise
        except Exception as exc:
            return skip(type(exc).__name__, 1)
        self.control.remaining()
        if not self.store.claim(self.mode, permit.request_id, self.run_id, step, key,
                                reply=permit.reply):
            return self.reuse_or_skip(step, key)
        self.results[step["id"], key] = Outcome("unknown", 1, error_code="interrupted_submission")
        try:
            dispatch()
        except (StopRequested, BudgetExpired):
            raise
        except Exception as exc:
            return self.record(step, key, Outcome("unknown", 1, error_code=type(exc).__name__))
        state = "simulated" if self.mode == "mock" else "submitted"
        return self.record(step, key, Outcome(state, 1, {"status": state}))

    def reuse_or_skip(self, step, key):
        # A concurrent resume may have finished after this process loaded its snapshot.
        _, saved = self.store.load(self.run_id)
        previous = saved.get((step["id"], key))
        if previous:
            self.results[step["id"], key] = previous
            return previous.output
        return self.record(step, key, Outcome("skipped", 0, error_code="request_used"))

    def run(self, flow):
        try:
            self.run_steps(flow)
        finally:
            self.foreground.release()

    def run_steps(self, flow, prefix="", params=None):
        scope = {"params": {**flow.get("params", {}), **(params or {})}}
        for spec in flow["steps"]:
            if self.control.stop.is_set():
                raise StopRequested
            name = spec["id"]
            step = {**spec, "id": prefix + name}
            if "workflow" in step:
                if not self.paused:
                    self.run_child(step, name, scope)
                continue
            action = self.actions.get(step["action"])
            if action is None:
                self.record(step, "-", Outcome("skipped", 0, error_code="unsupported_action"))
                continue
            if self.paused and not action.finalize:
                continue
            if not action.device:
                self.foreground.release()
            try:
                if not action.finalize:
                    self.control.remaining()
                self.run_step(step, name, action, scope)
            except (DeviceOffline, BudgetExpired) as exc:
                self.foreground.release()
                self.paused = type(exc).__name__
        return resolve(flow.get("outputs", {}), scope, allow_missing=True)

    def run_child(self, step, name, scope):
        child = step["workflow"]
        loop = "foreach" in step
        try:
            items = loop_items(step, scope) if loop else [None]
        except (KeyError, TypeError):
            self.record({**step, "action": "workflow"}, "-", Outcome("skipped", 0, error_code="missing_input"))
            return
        scope[name] = {k: [] for k in child.get("outputs", {})}
        for position, item in enumerate(items):
            if self.paused:
                break
            try:
                key = item_ref(item) if loop else "-"
                args = resolve(step.get("args", {}), {**scope, "item": item})
            except (KeyError, TypeError):
                self.record({**step, "action": "workflow"}, f"missing:{position}",
                            Outcome("skipped", 0, error_code="missing_input"))
                continue
            part = "[" + quote(key, safe="") + "]" if loop else ""
            outputs = self.run_steps(child, step["id"] + part + "/", args)
            if not loop:
                scope[name] = outputs
            else:
                for field, value in outputs.items():
                    if value is not None:
                        scope[name][field].extend(value if isinstance(value, list) else [value])

    def run_step(self, step, name, action, scope):
        if "foreach" not in step:
            result = self.perform(step, action, scope)
            if result is not None:
                scope[name] = result
            return
        try:
            items = loop_items(step, scope)
        except (KeyError, TypeError):
            self.record(step, "-", Outcome("skipped", 0, error_code="missing_input"))
            return

        collected = []
        field = "status" if action.publish else action.collect
        scope[name] = {field: collected}
        for position, item in enumerate(items):
            if self.control.stop.is_set():
                raise StopRequested
            try:
                key = item_ref(item)
            except (KeyError, TypeError):
                self.record(step, f"missing:{position}", Outcome("skipped", 0, error_code="missing_ref"))
                continue
            output = self.perform(step, action, {**scope, "item": item}, key)
            if action.publish:
                if output is not None:
                    collected.append(output[field])
                continue
            saved = self.results[step["id"], key]
            if saved.status not in {"completed", "provisional"}:
                continue
            try:
                values = output[field]
                if not isinstance(values, list):
                    raise TypeError
                collected.extend(values)
            except (KeyError, TypeError):
                self.record(step, key, Outcome("skipped", saved.attempts, error_code="missing_output"))

    def summary(self, status=None):
        outcomes = self.results.values()
        errors = Counter(r.error_code for r in outcomes if r.error_code and r.status != "running")
        submissions = Counter(r.status for r in outcomes if r.status in {"submitted", "simulated"})
        if self.paused:
            status = "interrupted"
        unread = sum(r.output.get("unread", 0) for r in outcomes if r.output)
        report = next((r.output for r in reversed(self.results.values())
                       if r.output and "path" in r.output), {})
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "status": status or ("partial" if errors or unread else "completed"),
            "rows": report.get("count", 0),
            **{key: report[key] for key in ("comments", "gaps", "html", "posts", "by_platform",
                                           "posts_by_platform", "requested", "gap_counts", "zero_comments",
                                           "empty_sources") if key in report},
            **({"visited": sum(r.output.get("visited", 0) for r in outcomes if r.output)}
               if any(r.output and "visited" in r.output for r in outcomes) else {}),
            **({"unread": unread}
               if any(r.output and "unread" in r.output for r in outcomes) else {}),
            "skipped": sum(r.status == "skipped" for r in outcomes),
            **submissions,
            **({"reason": self.paused} if self.paused else {}),
            **({"unknown": sum(r.status == "unknown" for r in outcomes)}
               if any(r.status == "unknown" for r in outcomes) else {}),
            "recovered": sum(r.status == "completed" and r.attempts > 1 for r in outcomes),
            "errors": dict(errors),
            "path": report.get("path"),
        }
