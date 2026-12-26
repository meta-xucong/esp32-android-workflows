"""Strict, non-executing readback adapter for the neutral C1 visibility contract.

An injected *local* reader must independently bind the authorized native device,
actual visible page instance and exact host URL. This module does NOT issue ADB
commands, read any device, start a browser or capture a screenshot. In particular
it cannot infer the current URL from app focus/title, a launch Intent or config.
No authenticated continuous native/page reader is installed by this module.
Synthetic fixtures may validate parsing but cannot become an execution guard.
"""
from dataclasses import dataclass
import math
import re
from typing import Callable, Optional, Protocol

from .bench_visibility import EvidenceSource, LabTarget, PointerCounters, VisibilityError, VisibilitySample


# Accept only the agreed one-line visible marker, exactly, not nearby text or
# OCR guesses. The visible page emits E on any focus/visibility/counter/reset
# change. E is not itself proof of phone/native continuity.
_MARKER = re.compile(
    r"PF-LAB ([0-9a-f]{32}) VISIBLE ([01]) M (0|[1-9][0-9]{0,15}) "
    r"B (0|[1-9][0-9]{0,15}) T (0|[1-9][0-9]{0,15}) "
    r"U (0|[1-9][0-9]{0,15}) X (0|[1-9][0-9]{0,15}) E (0|[1-9][0-9]{0,15})"
)
_MAX_SAFE = (1 << 53) - 1
_MAX_RAW = 256 * 1024
_PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
_FOCUS = re.compile(r"Window\{[0-9a-fA-F]+ u0 ([A-Za-z0-9_.]+)/([A-Za-z0-9_.$]+)\}")


def _invalid(reason):
    raise VisibilityError(reason) from None


def _finite_time(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _bounded_text(value, limit=_MAX_RAW):
    if type(value) is not str or not 0 < len(value) <= limit or "\x00" in value:
        _invalid("invalid native readback text")
    return value.replace("\r\n", "\n")


def _only_value(text, prefix, allowed, *, optional=False):
    # Unrecognised or duplicate values fail. In particular, a native dump may
    # include contradictory field repetitions during transitions; do not take
    # its first/last match as a safe state.
    rows = [line.strip()[len(prefix):].strip() for line in text.splitlines()
            if line.strip().startswith(prefix)]
    if not rows and optional:
        return None
    if len(rows) != 1 or rows[0] not in allowed:
        _invalid("missing or ambiguous native state")
    return rows[0]


def parse_power(raw):
    text = _bounded_text(raw)
    state = _only_value(text, "mWakefulness=", {"Awake", "Asleep", "Dreaming", "Dozing"})
    display = _only_value(text, "Display Power: state=", {"ON", "OFF", "DOZE", "DOZE_SUSPEND", "UNKNOWN"})
    return state == "Awake", display == "ON"


def parse_keyguard(raw):
    text = _bounded_text(raw)
    valid = {"true", "false"}
    secure = _only_value(text, "secure=", valid)
    showing = _only_value(text, "showing=", valid)
    restricted = _only_value(text, "inputRestricted=", valid)
    # Some OEMs also expose these secondary fields. If present, require them to
    # agree rather than letting one positive/negative field overrule another.
    for prefix, primary in (("mIsShowing=", showing), ("mInputRestricted=", restricted)):
        extra = _only_value(text, prefix, valid, optional=True)
        if extra is not None and extra != primary:
            _invalid("contradictory keyguard readback")
    return secure == "true", showing == "false" and restricted == "false"


def parse_focus(raw, *, expected_package):
    if type(expected_package) is not str or not _PACKAGE.fullmatch(expected_package):
        _invalid("invalid expected neutral app")
    text = _bounded_text(raw)
    values = [line.strip()[len("mCurrentFocus="):].strip() for line in text.splitlines()
              if line.strip().startswith("mCurrentFocus=")]
    # The known OEM dump can have one null display and one focused application.
    # Multiple non-null windows (even identical ones) cannot prove target focus.
    nonnull = [value for value in values if value != "null"]
    if len(nonnull) != 1 or values.count("null") > 1:
        _invalid("missing or ambiguous Android focus")
    match = _FOCUS.fullmatch(nonnull[0])
    if match is None:
        _invalid("unrecognized Android focus")
    return match.group(1) == expected_package


def _marker_value(value):
    if type(value) is not str:
        _invalid("invalid page marker")
    # Permit exactly one terminal newline from a readback line, not multiple
    # lines or hidden/trailing characters.
    marker = value.removesuffix("\r\n") if value.endswith("\r\n") else value.removesuffix("\n")
    match = _MARKER.fullmatch(marker)
    if match is None:
        _invalid("invalid page marker")
    nonce, visible, *numbers = match.groups()
    values = list(map(int, numbers))
    if nonce == "0" * 32 or any(number > _MAX_SAFE for number in values):
        _invalid("invalid page marker")
    return nonce, visible == "1", PointerCounters(*values[:5]), values[5]


@dataclass(frozen=True, repr=False)
class NativePageReadback:
    """Non-persistent, one correlation from an externally authorized reader.

    raw_identity is an independently read native device identity (not an IP,
    alias or marker). page_instance_url/registered_nonce are from independent
    host instance registration paired to the current visible marker, not launch
    Intent/config. marker_from_visible_surface and marker_count attest the
    exact marker observed in this current visible surface. The reader must
    authenticate that correlation and monitor interval continuity separately for
    native and page events. A polling screenshot alone cannot assert continuity.
    """
    source: EvidenceSource
    raw_identity: str
    raw_power: str
    raw_policy: str
    raw_focus: str
    page_instance_url: str
    registered_nonce: str
    visible_marker: str
    marker_from_visible_surface: bool
    marker_count: int
    page_binding_verified: bool
    native_identity_verified: bool
    native_continuity_verified: bool
    page_continuity_verified: bool
    native_epoch: int
    sequence: int
    observed_at: float
    receipt: bytes = b""


class ReadOnlyReader(Protocol):
    def __call__(self, deadline: float) -> NativePageReadback:
        """Return one fresh correlated, bounded observation by deadline."""
        ...


class ReadbackObserver:
    """Convert native/page readbacks to the visibility gate.

    Defaults to explicit simulation. Native-labelled readbacks additionally
    require a nonempty authenticated receipt and a separate verification hook
    supplied by an authorized host adapter. Passing a bool/config flag cannot
    confer provenance. An injected verifier is part of the trust boundary:
    this parser cannot establish that the verifier, or the data, is genuine.
    No actual native observer/receipt verifier exists in this implementation.
    """
    def __init__(self, target: LabTarget, *, expected_package: str, reader: ReadOnlyReader,
                 clock: Callable[[], float], source=EvidenceSource.SIMULATION,
                 verify_receipt: Optional[Callable[[NativePageReadback], bool]]=None,
                 max_read_time=1.0):
        if (type(target) is not LabTarget or type(expected_package) is not str
                or not _PACKAGE.fullmatch(expected_package) or not callable(reader)
                or not callable(clock) or type(source) is not EvidenceSource
                or not _finite_time(max_read_time) or not 0 < max_read_time <= 5):
            _invalid("invalid readback observer configuration")
        if source is EvidenceSource.NATIVE_OBSERVER and not callable(verify_receipt):
            _invalid("native evidence receipt verifier unavailable")
        self._target = target
        self._expected_package = expected_package
        self._reader = reader
        self._clock = clock
        self._source = source
        self._verify_receipt = verify_receipt
        self._max_read_time = max_read_time

    def __call__(self):
        try:
            start = self._clock()
            if not _finite_time(start):
                _invalid("invalid readback clock")
            deadline = start + self._max_read_time
            raw = self._reader(deadline)
            now = self._clock()
        except Exception:
            _invalid("readback observer unavailable")
        if not _finite_time(now) or not start <= now <= deadline:
            _invalid("readback observer deadline")
        if type(raw) is not NativePageReadback or raw.source is not self._source:
            _invalid("readback source mismatch")
        if self._source is EvidenceSource.NATIVE_OBSERVER:
            if type(raw.receipt) is not bytes or not 0 < len(raw.receipt) <= 4096:
                _invalid("native evidence receipt absent")
            try:
                verified = self._verify_receipt(raw)
            except Exception:
                _invalid("native evidence receipt invalid")
            if verified is not True:
                _invalid("native evidence receipt invalid")
            try:
                now = self._clock()
            except Exception:
                _invalid("readback observer unavailable")
            if not _finite_time(now) or not start <= now <= deadline:
                _invalid("readback observer deadline")

        if (type(raw.sequence) is not int or not 0 < raw.sequence <= _MAX_SAFE
                or not _finite_time(raw.observed_at) or not start <= raw.observed_at <= now
                or type(raw.native_epoch) is not int or not 0 <= raw.native_epoch <= _MAX_SAFE
                or raw.native_continuity_verified is not True or raw.page_continuity_verified is not True):
            _invalid("readback continuity unverified")

        identity = _bounded_text(raw.raw_identity, 256).removesuffix("\n")
        if identity != self._target.device_id or raw.native_identity_verified is not True:
            _invalid("readback native identity mismatch")
        if (type(raw.page_instance_url) is not str or raw.page_instance_url != self._target.page_url
                or type(raw.registered_nonce) is not str or raw.registered_nonce != self._target.page_nonce
                or raw.page_binding_verified is not True or raw.marker_from_visible_surface is not True
                or type(raw.marker_count) is not int or raw.marker_count != 1):
            _invalid("readback page binding mismatch")
        nonce, visible, counts, page_epoch = _marker_value(raw.visible_marker)
        if nonce != raw.registered_nonce:
            _invalid("readback page instance mismatch")
        awake, display_on = parse_power(raw.raw_power)
        secure, unlocked = parse_keyguard(raw.raw_policy)
        foreground = parse_focus(raw.raw_focus, expected_package=self._expected_package)
        # Injective pairing: distinct native/page epochs cannot cancel each
        # other out even if a defective reader regresses one while advancing the
        # other. The visibility guard insists the combined epoch is unchanged.
        total = raw.native_epoch + page_epoch
        epoch = total * (total + 1) // 2 + page_epoch
        return VisibilitySample(
            source=self._source, device_id=identity, page_url=raw.page_instance_url,
            page_nonce=nonce, sequence=raw.sequence, observed_at=raw.observed_at,
            visibility_epoch=epoch, continuity_verified=True, device_verified=True,
            page_verified=True, awake=awake, display_on=display_on, secure_keyguard=secure,
            unlocked=unlocked, foreground=foreground, visible=visible, counters=counts,
        )
