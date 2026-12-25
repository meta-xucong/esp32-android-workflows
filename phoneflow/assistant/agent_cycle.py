"""M52 occurrence bridge: use the existing Scheduler, not a second queue.

The caller supplies discovery and a native adapter; this layer owns no Android
operations, message content, target authorization, or send receipt. A charged
model call is one actual provider.complete invocation, including nested vision
and recovery calls. Original platform ledgers remain authoritative.
"""
from dataclasses import dataclass
import time
import math

from . import model
from .scheduler import Cancelled, ScopeChanged

PLATFORMS = {"wechat": "wechat", "douyin": "social", "xhs": "social"}
PHASES = {"agent", "social_media", "screen_recovery", "wechat", "draft"}


class BudgetExhausted(Exception):
    pass


@dataclass(frozen=True)
class Event:
    # Key is the native adapter's exact current event/source identity.
    key: str
    platform: str

    def __post_init__(self):
        if not isinstance(self.key, str) or not self.key or len(self.key) > 256:
            raise ValueError("event must have a stable host key")
        if not isinstance(self.platform, str) or self.platform not in PLATFORMS:
            raise ValueError("unsupported platform")


class Occurrence:
    """A finite existing worker lease; no persistent scheduling state here."""

    def __init__(self, scheduler, run, provider, *, monotonic=time.monotonic):
        self.scheduler = scheduler
        self.run = run
        self.provider = provider
        self.monotonic = monotonic
        spec = run["spec"]
        self.deadline = monotonic() + max(0, min(spec["seconds"], spec["end"]-scheduler.clock()))
        if spec.get("kind") == "wechat":
            platforms = ["wechat"]
        elif spec.get("kind") == "mobile_agent":
            platforms = spec.get("platforms")
        else:
            raise ScopeChanged()
        if not isinstance(platforms, list) or not platforms or any(
            not isinstance(p, str) or p not in PLATFORMS for p in platforms
        ):
            raise ScopeChanged()
        self.platforms = frozenset(platforms)
        frozen = spec.get("model")
        if not isinstance(frozen, dict):
            raise ScopeChanged()
        if "wechat" in self.platforms and frozen.get("allow_private") is not True:
            raise ScopeChanged()
        if self.platforms & {"douyin","xhs"}:
            # Match the newer model authorization contract without changing
            # its destination or granting an external provider private data.
            provider_kind = frozen.get("provider","openai")
            permission = (frozen.get("allow_private") if provider_kind=="harness"
                          else frozen.get("allow_social_private") if provider_kind=="openai" else False)
            if permission is not True:
                raise ScopeChanged()
        self._seen = set()
        self._scans = set()
        self.model_calls = 0
        self.reserved_calls = 0
        self.charged_items = 0

    def active(self):
        return self.monotonic() < self.deadline and self.scheduler.current(self.run)

    def check(self):
        if not self.active():
            if not self.scheduler.configuration_valid(self.run):
                raise ScopeChanged()
            raise Cancelled()

    def for_event(self, event):
        self.check()
        if not isinstance(event, Event):
            raise TypeError("only native host events are accepted")
        if event.platform not in self.platforms:
            raise ScopeChanged()
        identity = (event.platform, event.key)
        if identity in self._seen:
            return None
        if len(self._seen) >= self.run["spec"]["max_items"]:
            raise BudgetExhausted("event limit")
        self._seen.add(identity)
        return EventProvider(self, event)

    @property
    def remaining_items(self):
        return self.run["spec"]["max_items"] - len(self._seen)

    def for_scan(self, platform):
        # Unknown inbox navigation may need AI before an exact message exists.
        # It is charged as a model call but never masquerades as a contact.
        self.check()
        if platform not in self.platforms or platform in self._scans:
            raise ScopeChanged()
        self._scans.add(platform)
        return EventProvider(self, Event("inbox-recovery", platform), scan=True)


class EventProvider:
    """Meter every provider call made for one event, even within a tool."""

    def __init__(self, occurrence, event, *, scan=False):
        self.occurrence = occurrence
        self.event = event
        self.scan = scan
        self.calls = 0
        self._finished = False

    @property
    def deadline(self):
        return self.occurrence.deadline

    def active(self):
        return not self._finished and self.occurrence.active()

    def close(self):
        self._finished = True

    def complete(self, request, deadline):
        o = self.occurrence
        if self._finished:
            raise Cancelled()
        o.check()
        if type(deadline) not in (int,float) or not math.isfinite(deadline) or o.monotonic() >= deadline:
            raise model.ModelTimeout()
        if not isinstance(request, dict) or not isinstance(request.get("phase"),str) or request["phase"] not in PHASES:
            raise model.ModelInvalid("unexpected event model phase")
        phase = request["phase"]
        if self.scan and phase not in {"agent","screen_recovery"}:
            raise model.ModelInvalid("scan cannot invoke message generation")
        expected_scope = PLATFORMS[self.event.platform]
        if request.get("private") is not True or request.get("private_scope") != expected_scope:
            raise model.ModelInvalid("event private scope mismatch")
        if phase == "agent" and request.get("platform") != self.event.platform:
            raise model.ModelInvalid("event platform mismatch")
        if phase == "wechat" and self.event.platform != "wechat":
            raise model.ModelInvalid("event platform mismatch")
        if phase == "social_media" and self.event.platform == "wechat":
            raise model.ModelInvalid("event platform mismatch")
        if phase == "screen_recovery":
            items = request.get("items", [])
            if not isinstance(items, list) or not items or any(
                not isinstance(r, dict) or r.get("app") != self.event.platform for r in items
            ):
                raise model.ModelInvalid("recovery application mismatch")
        first = self.calls == 0 and not self.scan
        try:
            # The durable transaction in Scheduler is the only authority for
            # model-call/item allowance. No charging again in Commander.charge.
            o.scheduler.reserve_call(o.run, int(first))
        except ValueError as exc:
            if str(exc) != "本轮预算已用完":
                raise
            raise BudgetExhausted("model call/item allowance") from exc
        self.calls += 1
        o.reserved_calls += 1
        o.charged_items += int(first)
        o.check()
        o.model_calls += 1
        response = o.provider.complete(request, min(deadline, o.deadline))
        o.check()
        if o.monotonic() >= deadline:
            raise model.ModelTimeout()
        return response


def drive(scheduler, run, provider, *, discover, handle, monotonic=time.monotonic):
    """One cycle; deterministic discovery, then bounded model-led events.

    discover(active, deadline) returns a bounded iterable of native Events.
    handle(event, provider, active, deadline) runs the already-bound platform
    adapter and persists its own receipts. The callback must not independently
    count model calls. Neither the model nor this driver can create a new plan
    or grant a send, and a completed handler is not replayed in this occurrence.
    """
    occurrence = Occurrence(scheduler, run, provider, monotonic=monotonic)
    occurrence.check()
    processed = 0
    encountered = False
    completed = 0
    events = iter(discover(occurrence.active, occurrence.deadline))
    while True:
        # Discovery may be lazy: do not advance another native scan after the
        # user stops, the device lease is lost, or the deadline expires.
        occurrence.check()
        try:
            event = next(events)
        except StopIteration:
            # An empty scan is only meaningful when its scope is still active.
            occurrence.check()
            break
        encountered = True
        try:
            scoped = occurrence.for_event(event)
        except BudgetExhausted:
            return "partial", "本轮达到事件上限，保留其余待办。"
        if scoped is None:
            continue
        processed += 1
        try:
            # Existing adapter returns a local outcome; it owns all evidence
            # and submission state. Keep this driver out of message semantics.
            outcome = handle(event, scoped, scoped.active, scoped.deadline)
            occurrence.check()
            if isinstance(outcome,str) and outcome in {"drafted", "confirmed", "already_replied", "no_reply"}:
                completed += 1
        except BudgetExhausted:
            return "partial", "本轮模型预算已用完，保留剩余待办。"
        finally:
            scoped.close()
    if not encountered:
        # A standing inbox plan is not complete merely because it is empty.
        return "partial", "本轮没有新增事件，等待后续消息。"
    return "partial", f"本轮处理 {processed} 项，完成 {completed} 项；模型调用 {occurrence.model_calls} 次。"
