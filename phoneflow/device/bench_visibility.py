"""Visibility admission contract for the isolated C1 neutral pointer bench.

No transport, screen reading, UI control, page serving or device discovery. A
separately trusted observer must provide fresh native power/foreground values
*and* evidence from the exact neutral page session. This validates the values,
not the observer's provenance. At present there is no production/native
observer. A browser being open, human confirmation alone, or synthetic fixtures
cannot satisfy the execution guard. This is a laboratory preflight, not proof
that an HID report reached the phone.
"""
from dataclasses import dataclass
from enum import Enum
import ipaddress
import math
import re
from typing import Callable, Protocol
from urllib.parse import urlsplit


class EvidenceSource(str, Enum):
    SIMULATION = "simulation"
    NATIVE_OBSERVER = "native_observer"  # trusted native + exact page observation


class VisibilityError(RuntimeError):
    """This visibility admission attempt permanently failed."""


# The C1 host serves one fixed neutral route, never arbitrary URLs or apps.
_NETWORKS = tuple(ipaddress.ip_network(s) for s in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "127.0.0.0/8", "::1/128",
))
_NONCE = re.compile(r"[0-9a-f]{32}")


def _valid_url(url):
    if type(url) is not str or not url or len(url) > 256:
        return False
    try:
        u = urlsplit(url)
        host = ipaddress.ip_address(u.hostname or "")
        if u.port is None:
            return False
    except (ValueError, TypeError):
        return False
    return (
        u.scheme == "http" and u.path == "/pointer" and not u.query
        and not u.fragment and u.username is None and u.password is None
        and 1 <= u.port <= 65535 and any(host in network for network in _NETWORKS)
        and url == f"http://{f'[{host}]' if host.version == 6 else host}:{u.port}/pointer"
    )


def _valid_device_id(value):
    # Opaque, stable expected identity from an independently authorized device
    # binding; never infer from a LAN endpoint, friendly alias or page content.
    return type(value) is str and 1 <= len(value) <= 128 and value == value.strip() and value.isascii() and value.isprintable()


def _valid_nonce(nonce):
    return type(nonce) is str and _NONCE.fullmatch(nonce) is not None and int(nonce, 16) != 0


@dataclass(frozen=True, repr=False)
class LabTarget:
    device_id: str
    page_url: str
    page_nonce: str

    def __post_init__(self):
        if not _valid_device_id(self.device_id) or not _valid_url(self.page_url) or not _valid_nonce(self.page_nonce):
            raise VisibilityError("invalid neutral lab target")


@dataclass(frozen=True, repr=False)
class PointerCounters:
    moves: int
    buttons: int
    touch_or_pen: int
    nonphysical: int
    positive_x: int

    def is_zero(self):
        return all(type(v) is int and v == 0 for v in (
            self.moves, self.buttons, self.touch_or_pen, self.nonphysical, self.positive_x,
        ))


@dataclass(frozen=True, repr=False)
class VisibilitySample:
    """One correlated/atomic observer snapshot, using the guard's monotonic clock.

    page_nonce identifies the actual page instance (reloads create a new
    instance); page_verified requires evidence from that instance and its
    counters, not the launched Intent, URL alone, or mere browser foreground.
    device_verified requires matching the native physical identity in this
    same sample; never substitute an unverified browser label or IP address.
    sequence advances on each newly observed snapshot; not each API request.
    continuity_verified requires a read-only source that covers the interval
    since the preceding snapshot (not two isolated screen captures).
    visibility_epoch advances on ANY intervening change of monitored visibility,
    authorization binding or page baseline, even if immediately restored.
    """
    source: EvidenceSource
    device_id: str
    page_url: str
    page_nonce: str
    sequence: int
    observed_at: float
    visibility_epoch: int
    continuity_verified: bool
    device_verified: bool
    page_verified: bool
    awake: bool
    display_on: bool
    secure_keyguard: bool
    unlocked: bool
    foreground: bool
    visible: bool
    counters: PointerCounters


class Observer(Protocol):
    def __call__(self) -> VisibilitySample: ...


def _time(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


class VisibilityGuard:
    """Fail-closed, single attempt, callable pre-input guard.

    Call check once before requesting physical observation, repeatedly
    during both physical waits and before/after other slow operations, and
    immediately before prepare/execute. A missed polling gap, stale sample,
    cancellation, source/identity/page change or any nonzero count permanently
    invalidates this instance. It never clears counters or obtains a new
    authorization. After sending the single report, evaluate its observed
    outcome separately; do not use this zero-baseline gate to certify delivery.

    `check` supports a simulation-only guard for unit tests. The callable used
    by execution refuses that mode. Even a successful native check provides
    only visibility admission; independent firmware consent remains required.
    """
    def __init__(self, target: LabTarget, *, observe: Observer, clock: Callable[[], float],
                 source=EvidenceSource.NATIVE_OBSERVER, max_age=1.0, max_gap=2.0):
        if type(target) is not LabTarget or not callable(observe) or not callable(clock):
            raise VisibilityError("invalid observer configuration")
        if type(source) is not EvidenceSource:
            raise VisibilityError("invalid observer source")
        if not _time(max_age) or not _time(max_gap) or not 0 < max_age <= max_gap <= 5:
            raise VisibilityError("invalid visibility deadline")
        self._target = target
        self._observe = observe
        self._clock = clock
        self._source = source
        self._max_age = max_age
        self._max_gap = max_gap
        self._failed = False
        self._last_check = None
        self._last_observed = None
        self._last_sequence = None
        self._visibility_epoch = None

    @property
    def blocked(self):
        return self._failed

    def cancel(self):
        """Latch cancellation; no fresh sample can reopen this attempt."""
        self._failed = True

    def _reject(self, reason):
        self.cancel()
        raise VisibilityError(reason) from None

    def check(self):
        if self._failed:
            raise VisibilityError("visibility attempt invalidated")

        # No blocking call, including an injected observer or clock, may turn
        # missing observations into an implicit valid interval.
        try:
            start = self._clock()
        except (KeyboardInterrupt, SystemExit):
            self.cancel()
            raise
        except Exception:
            self._reject("visibility clock unavailable")
        if not _time(start):
            self._reject("invalid visibility clock")
        if self._last_check is not None and not 0 <= start - self._last_check <= self._max_gap:
            self._reject("visibility polling gap")
        try:
            sample = self._observe()
            end = self._clock()
        except (KeyboardInterrupt, SystemExit):
            self.cancel()
            raise
        except Exception:
            self._reject("visibility observer unavailable")

        if self._failed:
            raise VisibilityError("visibility attempt invalidated")
        if not _time(end) or not 0 <= end - start <= self._max_gap:
            self._reject("visibility observer deadline")
        if self._last_check is not None and not 0 <= end - self._last_check <= self._max_gap:
            self._reject("visibility polling gap")
        if type(sample) is not VisibilitySample or sample.source is not self._source:
            self._reject("invalid visibility evidence source")
        if not _time(sample.observed_at) or not 0 <= end - sample.observed_at <= self._max_age:
            self._reject("stale visibility evidence")
        if type(sample.sequence) is not int or sample.sequence <= 0:
            self._reject("invalid visibility evidence sequence")
        if self._last_sequence is not None and sample.sequence <= self._last_sequence:
            self._reject("replayed visibility evidence")
        if self._last_observed is not None and sample.observed_at <= self._last_observed:
            self._reject("visibility evidence time did not advance")
        if sample.continuity_verified is not True or type(sample.visibility_epoch) is not int or sample.visibility_epoch < 0:
            self._reject("visibility continuity unverified")
        if self._visibility_epoch is not None and sample.visibility_epoch != self._visibility_epoch:
            self._reject("intervening visibility change")

        if (type(sample.device_id) is not str or sample.device_id != self._target.device_id
                or type(sample.page_url) is not str or sample.page_url != self._target.page_url
                or type(sample.page_nonce) is not str or sample.page_nonce != self._target.page_nonce
                or sample.device_verified is not True or sample.page_verified is not True):
            self._reject("neutral device or page binding unverified")
        if (sample.awake is not True or sample.display_on is not True
                or sample.secure_keyguard is not False or sample.unlocked is not True):
            self._reject("neutral phone not visibly awake and unlocked")
        if sample.foreground is not True or sample.visible is not True:
            self._reject("neutral page not visible in foreground")
        if type(sample.counters) is not PointerCounters or not sample.counters.is_zero():
            self._reject("neutral page zero baseline changed")

        self._last_check, self._last_observed, self._last_sequence = end, sample.observed_at, sample.sequence
        self._visibility_epoch = sample.visibility_epoch
        if self._failed:
            raise VisibilityError("visibility attempt invalidated")
        return True

    def __call__(self, phase: str):
        # phase is supplied by the isolated serial orchestrator for hook sites;
        # the same checks apply to every phase, unknown phases cannot weaken them.
        if self._source is not EvidenceSource.NATIVE_OBSERVER:
            self._reject("simulation cannot admit bench execution")
        return self.check()
