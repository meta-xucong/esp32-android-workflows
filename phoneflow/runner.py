"""Sequential workflows with bounded recovery and per-item checkpoints."""

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from .device.commands import BudgetExpired, Control, DeviceOffline, StopRequested, UserActionRequired, HidUncertain
from .device.queue import Foreground
from . import pipeline
from .storage import Outcome, Store


@dataclass(frozen=True)
class Context:
    output_dir: Path
    item_key: str
    attempt: int
    control: Control
    item: dict | None = None
    step_id: str = ""
    interrupted: bool = False
    checkpoint: Callable[[dict], None] | None = None
    previous: dict | None = None


class RecoverableLayout(dict):
    """A read-only adapter failed before storing results; keep its public summary."""


@dataclass(frozen=True)
class Action:
    execute: Callable[..., dict | Callable[[], None]]
    collect: str = "rows"
    allow_missing: bool = False
    device: bool = False
    retry_safe: bool = True
    finalize: bool = False
    publish: bool = False
    derived: bool = False
    draft: bool = False


def conditional(flow):
    return any("when" in s or ("workflow" in s and conditional(s["workflow"])) for s in flow["steps"])


def resolve(value, scope, allow_missing=False):
    """Expand workflow references once. Never interpret text obtained from a source."""
    if isinstance(value, list):
        return [resolve(v, scope, allow_missing) for v in value]
    if isinstance(value, dict):
        return {k: resolve(v, scope, allow_missing) for k, v in value.items()}
    if isinstance(value, str) and value.startswith("$") and "." in value:
        if allow_missing:
            return pipeline.field(scope, value[1:], None)
        return pipeline.field(scope, value[1:])
    return value


def loop_items(step, scope):
    """An absent upstream collection is different from a successful empty list."""
    items = resolve(step["foreach"], scope)
    if not isinstance(items, list):
        raise KeyError("missing_input")
    return items


def comparison(rule, scope):
    try:
        expected = resolve(rule["value"], scope)
    except KeyError:
        return False
    actual = pipeline.read_field(scope, rule["field"][1:])
    return pipeline.matches(actual, rule["op"], expected)


def item_ref(item, fields=None):
    if fields:
        return pipeline.loop_key(item, fields)
    ref = item["ref"]
    if not isinstance(ref, (str, int)) or ref == "":
        raise KeyError("missing_ref")
    return str(ref)


class Runner:
    def __init__(self, store: Store, run_id: str, work_dir: Path, actions: dict[str, Action],
                 saved: dict[tuple[str, str], Outcome], control: Control, foreground: Foreground,
                 *, permit=None, mode="mock", recover_device=None, fence=None, recover_screen=None):
        self.fence = fence
        self.store = store
        self.run_id = run_id
        self.output_dir = work_dir / "outputs" / run_id
        self.actions = actions
        self.results = saved
        self.control = control
        self.foreground = foreground
        self.paused = None
        self.items_left = None
        self.reserved = set()
        self.limited_items = 0
        self.conditional_skips = 0
        self.time_deferred = 0
        self.held_branches = set()
        self.input_keys = None
        self.permit, self.mode = permit, mode
        self.recover_device = recover_device
        self.recover_screen = recover_screen

    def record(self, step, key, result, *, input_key=None):
        if self.paused and result.status in {"completed", "skipped"}:
            # A partial report must be rebuilt after the remaining items arrive.
            result = Outcome("provisional", result.attempts, result.output, result.error_code)
        reply_id = self.permit.request_id if self.permit and self.permit.reply else None
        self.store.save(self.run_id, step, key, result, reply_id=reply_id, input_key=input_key)
        self.results[step["id"], key] = result
        return result.output

    def invoke(self,step,action,ctx,args):
        """Recover a failed pre-dispatch action once, never the dispatch itself."""
        def resume():
            self.control.remaining()
            self.control.metrics["screen_resume_attempts"]+=1
            try:
                result=action.execute(ctx,**args)
            except Exception:
                self.control.metrics["screen_resume_failed"]+=1
                raise
            if isinstance(result,dict) and result.get("unsupported"):
                self.control.metrics["screen_resume_failed"]+=1
            else:
                # A publish preparation is not a successful external send.
                metric="screen_resume_prepared" if action.publish else "screen_resume_completed"
                self.control.metrics[metric]+=1
            return result

        try:
            result=action.execute(ctx,**args)
        except (StopRequested,BudgetExpired,UserActionRequired,DeviceOffline,HidUncertain):
            raise
        except Exception as exc:
            if (self.recover_screen and action.device and (action.retry_safe or action.publish)
                    and self.recover_screen(step["action"],exc)):
                return resume()
            raise
        if self.recover_screen and action.device and not action.publish and isinstance(result,RecoverableLayout):
            from .device.android import LayoutUnavailable
            if self.recover_screen(step["action"],LayoutUnavailable()):
                return resume()
        return result

    def perform(self, step, action, scope, key="-"):
        previous = self.results.get((step["id"], key))
        if "_defer" in step:
            # A partially consumed loop is still subject to its time gate on resume.
            if previous and previous.status in {"completed", "skipped", "unknown", "submitted", "simulated"}:
                return previous.output
            self.held_branches.add(step["_defer"])
            return None
        derived = self.input_keys is not None and action.derived and not (action.publish or action.device)
        if previous and (previous.status in {"unknown", "submitted", "simulated"}
                         or previous.status == "skipped" and not (derived and previous.error_code == "missing_input")
                         or previous.status == "completed" and not derived):
            return previous.output
        if action.device:
            # One identity for this item, including any in-step error handling.
            self.control.device_step = object()
        if action.publish:
            return self.publish(step, action, scope, key)
        try:
            args = resolve(step.get("args", {}), scope, action.allow_missing)
        except KeyError:
            return self.record(step, key, Outcome("skipped", 0, error_code="missing_input"))

        input_key = None
        directory = self.output_dir
        if derived:
            # Only replayable local transformations depend on changing branch inputs.
            raw = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            input_key = hashlib.sha256(raw.encode()).hexdigest()
            if previous and previous.status == "completed" and self.input_keys.get((step["id"], key)) == input_key:
                return previous.output
        if previous and previous.output and {"path", "draft_path"}.intersection(previous.output) and action.derived:
            directory = directory / "revisions" / uuid4().hex
        if action.device:
            self.foreground.acquire(self.control)
        # Persist a failed first attempt so resuming cannot reset the retry budget.
        consumed = previous.attempts if previous and previous.status == "running" else 0
        limit = 2 if action.retry_safe else 1
        def checkpoint(output):
            self.record(step, key, Outcome("reading", attempt, output))

        for attempt in range(consumed + 1, limit + 1):
            partial = self.results.get((step["id"], key))
            ctx = Context(directory, key, attempt, self.control, scope.get("item"), step["id"],
                          bool(self.paused or self.held_branches),
                          checkpoint if action.device and action.retry_safe else None,
                          partial.output if partial and partial.status in {"reading", "deferred"} else None)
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
                started = time.monotonic_ns()
                try:
                    output = self.invoke(step,action,ctx,args)
                finally:
                    phase = "export_us" if step["action"].startswith("report.") else "execution_us"
                    self.control.metrics[phase] += (time.monotonic_ns() - started) // 1000
            except (StopRequested, BudgetExpired):
                raise
            except HidUncertain:
                saved = self.results.get((step["id"], key))
                return self.record(step, key, Outcome("unknown", attempt, saved.output if saved else None,
                                                      "HidUncertain"))
            except UserActionRequired as exc:
                if action.retry_safe:
                    saved = self.results.get((step["id"], key))
                    self.record(step, key, Outcome("deferred", attempt, saved.output if saved else None,
                                                   type(exc).__name__))
                raise
            except Exception as exc:
                saved = self.results.get((step["id"], key))
                if saved and saved.status in {"reading", "deferred"} and saved.output and action.retry_safe:
                    if isinstance(exc, DeviceOffline):
                        self.record(step, key, Outcome("deferred", attempt, saved.output, "DeviceOffline"))
                        raise
                    # Never discard a partial read because the final navigation failed.
                    return self.record(step, key, Outcome("completed", attempt, saved.output, type(exc).__name__))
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
                if input_key is not None:
                    self.input_keys[step["id"], key] = input_key
                return self.record(step, key, Outcome("completed", attempt, output), input_key=input_key)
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
        if (self.store.dispatched(self.mode, permit.request_id, include_reserved=not permit.reply)
                or self.fence and not self.fence.available()):
            return self.reuse_or_skip(step, key)
        ctx = Context(self.output_dir, key, 1, self.control, scope.get("item"))
        try:
            dispatch = self.invoke(step,action,ctx,args)
            if not callable(dispatch):
                raise TypeError
        except (StopRequested, BudgetExpired, DeviceOffline, UserActionRequired):
            raise
        except Exception as exc:
            return skip(type(exc).__name__, 1)
        self.control.remaining()
        if not self.store.claim(self.mode, permit.request_id, self.run_id, step, key,
                                reply=permit.reply):
            return self.reuse_or_skip(step, key)
        self.results[step["id"], key] = Outcome("unknown", 1, error_code="interrupted_submission")
        try:
            if self.fence and not self.fence.available(reserve=True):
                return self.record(step, key, Outcome("unknown", 1, error_code="request_used"))
            dispatch()
        except (StopRequested, BudgetExpired):
            raise
        except Exception as exc:
            if action.draft:
                # A draft cannot send. Keep the consumed request, without counting a submission.
                return self.record(step, key, Outcome("completed", 1, {"status": "incomplete"}, type(exc).__name__))
            return self.record(step, key, Outcome("unknown", 1, error_code=type(exc).__name__))
        if action.draft and self.mode != "mock":
            return self.record(step, key, Outcome("completed", 1, {"status": "drafted"}))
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
        if conditional(flow):
            self.input_keys = {(s, k): h for s, k, h in self.store.db.execute(
                "SELECT step_id,item_key,fingerprint FROM derived_inputs WHERE run_id=?", (self.run_id,))}
        budget = resolve(flow.get("budget", {}), {"params": flow.get("params", {})})
        if any(type(n) is not int or n < 0 for n in budget.values()) or budget.get("seconds") == 0:
            raise ValueError("Invalid workflow budget")
        self.items_left = budget.get("items")
        if self.items_left is not None and self.input_keys is not None:
            # A newly enabled earlier branch may not spend a later loop's saved quota.
            for step, key in self.results:
                if key != "-":
                    self.reserved.add(step + "[" + quote(key, safe="") + "]")
                parts = step.split("/")
                for i, part in enumerate(parts[:-1]):
                    if part.endswith("]"):
                        self.reserved.add("/".join(parts[:i + 1]))
            self.items_left = max(0, self.items_left - len(self.reserved))
        if "seconds" in budget:
            self.control.deadline = min(self.control.deadline, time.monotonic() + budget["seconds"])
        try:
            self.run_steps(flow)
        finally:
            self.foreground.release()

    def enabled(self, step, scope):
        condition, step_id = step["when"], step["id"]
        if "all" in condition or "any" in condition:
            # Evaluate all rules at one instant. An unlimited item quota has no numeric value.
            budget = {"seconds": max(0, self.control.deadline - time.monotonic())}
            if self.items_left is not None:
                budget["items"] = self.items_left
            scope = {"budget": budget, **scope}
        for name, value in condition.items():
            if name in ("all", "any"):
                if not (all if name == "all" else any)(comparison(r, scope) for r in value):
                    return False
            elif name != "min_seconds":
                output = resolve(value, scope, allow_missing=True)
                if output is None or bool(output) != (name == "nonempty"):
                    return False
        minimum = resolve(condition.get("min_seconds", 0), scope, allow_missing=True)
        if type(minimum) is not int or minimum < 0:
            return False
        if "min_seconds" in condition and self.control.deadline - time.monotonic() < minimum:
            if any(s == step_id or s.startswith((step_id + "/", step_id + "[")) for s, _ in self.results):
                step["_defer"] = step_id
                return True
            self.time_deferred += 1
            return False
        return True

    def iterations(self, step, items):
        # Advance for saved positions too. Resuming a loop must not enlarge its quota.
        cap = step.get("max_items", len(items))
        for position, item in enumerate(items):
            if position >= cap or self.items_left == 0 and not self.reserved:
                self.limited_items += len(items) - position
                break
            if self.items_left is not None and not self.reserved:
                self.items_left -= 1
            elif self.items_left is not None:
                try:
                    key = item_ref(item, step.get("key_fields"))
                except (TypeError, KeyError):
                    key = f"missing:{position}"
                token = step["id"] + "[" + quote(key, safe="") + "]"
                if token in self.reserved:
                    self.reserved.remove(token)
                elif self.items_left:
                    self.items_left -= 1
                else:
                    self.limited_items += 1
                    continue
            yield position, item

    def run_steps(self, flow, prefix="", params=None, *, defer=None):
        scope = {"params": {**flow.get("params", {}), **(params or {})}}
        for spec in flow["steps"]:
            if self.control.stop.is_set():
                raise StopRequested
            name = spec["id"]
            step = {**spec, "id": prefix + name}
            if defer is not None:
                step["_defer"] = defer
            elif "when" in step and not self.enabled(step, scope):
                self.conditional_skips += 1
                continue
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
            except (DeviceOffline, BudgetExpired, UserActionRequired) as exc:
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
        entries = self.iterations(step, items) if loop else enumerate(items)
        for position, item in entries:
            if self.paused:
                break
            try:
                key = item_ref(item, step.get("key_fields")) if loop else "-"
                args = resolve(step.get("args", {}), {**scope, "item": item})
            except (KeyError, TypeError):
                self.record({**step, "action": "workflow"}, f"missing:{position}",
                            Outcome("skipped", 0, error_code="missing_input"))
                continue
            part = "[" + quote(key, safe="") + "]" if loop else ""
            outputs = self.run_steps(child, step["id"] + part + "/", args, defer=step.get("_defer"))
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
        for position, item in self.iterations(step, items):
            if self.control.stop.is_set():
                raise StopRequested
            try:
                key = item_ref(item, step.get("key_fields"))
            except (KeyError, TypeError):
                self.record(step, f"missing:{position}", Outcome("skipped", 0, error_code="missing_ref"))
                continue
            try:
                output = self.perform(step, action, {**scope, "item": item}, key)
            except (BudgetExpired, DeviceOffline, UserActionRequired):
                saved = self.results.get((step["id"], key))
                if saved and saved.status in {"reading", "deferred"} and saved.output:
                    collected.extend(saved.output.get(field, []))
                raise
            if action.publish:
                if output is not None:
                    collected.append(output[field])
                continue
            saved = self.results.get((step["id"], key))
            if not saved or saved.status not in {"completed", "provisional"}:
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
        errors.update(r.output["gap"] for r in outcomes if r.output and isinstance(r.output.get("gap"), str))
        submissions = Counter(r.status for r in outcomes if r.status in {"submitted", "simulated"})
        drafted = sum(1 for r in outcomes if r.output and r.output.get("status") == "drafted")
        paused = self.paused or ("BudgetExpired" if self.held_branches else None)
        if paused:
            status = "interrupted"
        skips = self.conditional_skips + len(self.held_branches)
        deferred = self.time_deferred + len(self.held_branches)
        unread = sum(r.output.get("unread", 0) for r in outcomes if r.output)
        report = next((r.output for r in reversed(self.results.values())
                       if r.output and "path" in r.output), {})
        draft = next((r.output["draft_path"] for r in reversed(self.results.values())
                      if r.output and "draft_path" in r.output), None)
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "status": status or ("partial" if errors or unread or self.limited_items else "completed"),
            **({"limited_items": self.limited_items} if self.limited_items else {}),
            **({"conditional_skips": skips} if skips else {}),
            **({"time_deferred": deferred} if deferred else {}),
            "rows": report.get("count", 0),
            **{key: report[key] for key in ("comments", "gaps", "html", "posts", "by_platform",
                                           "posts_by_platform", "requested", "gap_counts", "zero_comments",
                                           "empty_sources", "initial_comments", "added", "undetermined",
                                           "decisions", "candidate_count", "exact_count", "truncated", "opened",
                                           "messages_requested", "messages_read", "messages_matched",
                                           "negative_comments", "positive_comments", "mixed_comments",
                                           "pending_comments", "clue_count", "weekly_state",
                                           "source_states") if key in report},
            **({"draft_path": draft} if draft else {}),
            **{key: sum(r.output.get(key, 0) for r in outcomes if r.output)
               for key in ("visited", "matched", "excluded", "passed", "collected", "with_comments", "shortfall")
               if any(r.output and key in r.output for r in outcomes)},
            **({"unread": unread}
               if any(r.output and "unread" in r.output for r in outcomes) else {}),
            "skipped": sum(r.status == "skipped" for r in outcomes),
            **submissions,
            **({"drafted": drafted} if drafted else {}),
            **({"reason": paused} if paused else {}),
            **({"unknown": sum(r.status == "unknown" for r in outcomes)}
               if any(r.status == "unknown" for r in outcomes) else {}),
            "recovered": sum(r.status == "completed" and r.attempts > 1 for r in outcomes),
            "errors": dict(errors),
            "path": report.get("path"),
        }
