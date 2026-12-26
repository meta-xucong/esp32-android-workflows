"""Pure verification plan for the inactive, explicitly authorized C1 bench procedure.

Does not open serial ports, reset a device, read raw flash, write anything, or qualify
a device. A separately verified, single SDK ROM connection supplies flash_md5sum.
"""
from dataclasses import dataclass
import hashlib
import re
from typing import Protocol

FLASH_SIZE = 16 * 1024 * 1024
SECTOR_SIZE = 4096
APP0_OFFSET = 0x10000
CHUNK_SIZE = 225 * SECTOR_SIZE
APP0_RANGE_SIZE = CHUNK_SIZE  # original C1 image
APP0_EXTENDED_RANGE_SIZE = CHUNK_SIZE + SECTOR_SIZE  # C1 diagnostic image
_SHA256 = re.compile(r"[0-9a-fA-F]{64}")
_MD5 = re.compile(r"[0-9a-fA-F]{32}")


class RomSession(Protocol):
    CHIP_NAME: str
    IS_STUB: bool
    sync_stub_detected: bool

    def flash_md5sum(self, addr: int, size: int) -> str: ...


class VerificationError(RuntimeError):
    """The gate did not pass; no partial result may authorize an operation."""

    def __init__(self, phase, offset, size, reason):
        self.phase, self.offset, self.size, self.reason = phase, offset, size, reason
        super().__init__(f"{phase}: range 0x{offset:x}+0x{size:x} {reason}")


@dataclass(frozen=True)
class Verification:
    phase: str
    bytes_verified: int
    ranges_verified: int


def original_ranges():
    """Exact gapless sector-aligned cover, bounded by the previously observed range."""
    return tuple((offset, min(CHUNK_SIZE, FLASH_SIZE - offset))
                 for offset in range(0, FLASH_SIZE, CHUNK_SIZE))


def _source(image, sha256, size, phase):
    # SHA establishes the local source, not the target contents. It is required
    # here for the one-time restoration/bench gate, not routine device actions.
    if (type(image) is not bytes or len(image) != size or
            type(sha256) is not str or _SHA256.fullmatch(sha256) is None or
            hashlib.sha256(image).hexdigest() != sha256.lower()):
        raise VerificationError(phase, 0, size, "invalid local reference")


def _rom_digest(session):
    if (getattr(session, "CHIP_NAME", None) != "ESP32-S3" or
            getattr(session, "IS_STUB", None) is not False or
            getattr(session, "sync_stub_detected", None) is not False):
        raise VerificationError("session", 0, 0, "not an ESP32-S3 ROM session")
    return session.flash_md5sum


def _verify(digest, phase, offset, expected):
    size = len(expected)
    if offset < 0 or offset % SECTOR_SIZE or size % SECTOR_SIZE or not 0 < size <= CHUNK_SIZE:
        raise VerificationError(phase, offset, size, "invalid bounded range")
    if offset + size > FLASH_SIZE:
        raise VerificationError(phase, offset, size, "outside flash")
    try:
        value = digest(offset, size)
    except Exception:
        # Do not dump raw board replies or private image contents to logs.
        raise VerificationError(phase, offset, size, "ROM digest request failed") from None
    if type(value) is not str or _MD5.fullmatch(value) is None:
        raise VerificationError(phase, offset, size, "invalid ROM digest reply")
    if value.lower() != hashlib.md5(expected).hexdigest():
        raise VerificationError(phase, offset, size, "digest mismatch")


def _app0_ranges(size):
    # Approved historical C1 range and the one-sector-larger diagnostic build.
    # A future image size needs its own explicit restoration plan/review.
    if type(size) is not int or size not in (APP0_RANGE_SIZE, APP0_EXTENDED_RANGE_SIZE):
        raise VerificationError("app0-plan", APP0_OFFSET, 0, "unsupported bench range")
    return tuple((APP0_OFFSET + offset, min(CHUNK_SIZE, size - offset))
                 for offset in range(0, size, CHUNK_SIZE))


def verify_original(session: RomSession, image: bytes, *, expected_sha256: str,
                    app0_range_size=APP0_RANGE_SIZE):
    """All 16 MiB, then a distinct app0 range check; no retry or skipped block."""
    _source(image, expected_sha256, FLASH_SIZE, "original-source")
    digest = _rom_digest(session)
    app0 = _app0_ranges(app0_range_size)
    end = 0
    count = 0
    for offset, size in original_ranges():
        if offset != end:
            raise VerificationError("original", offset, size, "noncontiguous plan")
        _verify(digest, "original", offset, image[offset:offset + size])
        end += size
        count += 1
    if end != FLASH_SIZE:
        raise VerificationError("original", end, 0, "incomplete coverage")
    for offset, size in app0:
        _verify(digest, "original-app0", offset, image[offset:offset + size])
    return Verification("original", end, count + len(app0))


def verify_candidate(session: RomSession, aligned_image: bytes, *, expected_sha256: str,
                     app0_range_size=APP0_RANGE_SIZE):
    """Independently check the exact C1 candidate bytes, not the original image.

    This helper assumes the operator has externally checked the live ROM identity;
    successful digest verification is not a hardware-input certification.
    """
    app0 = _app0_ranges(app0_range_size)
    _source(aligned_image, expected_sha256, app0_range_size, "candidate-source")
    digest = _rom_digest(session)
    for offset, size in app0:
        relative = offset - APP0_OFFSET
        _verify(digest, "candidate-app0", offset, aligned_image[relative:relative + size])
    return Verification("candidate-app0", app0_range_size, len(app0))
