"""Production capability inventory, distinct from a bench probe.

A compiled firmware or bench keyboard report cannot certify a production
capability. There is deliberately no activation API in this build.
"""
from enum import Enum


class Capability(str, Enum):
    TAP = "tap"
    SWIPE = "swipe"
    LONG_PRESS = "long_press"
    DOUBLE_TAP = "double_tap"
    SYSTEM_KEYS = "system_keys"
    NORMAL_UNLOCK = "normal_unlock"
    ASCII_EDITOR = "ascii_editor"
    UNICODE_EDITOR = "unicode_editor"
    APP_NAVIGATION = "app_navigation"
    ACCOUNT_SELECTION = "account_selection"
    MEDIA_NAVIGATION = "media_navigation"
    HUMAN_PRIORITY = "human_priority"
    SAFE_PARK = "safe_park"


COMMON = frozenset({Capability.TAP, Capability.SWIPE, Capability.SYSTEM_KEYS,
                    Capability.APP_NAVIGATION, Capability.ACCOUNT_SELECTION,
                    Capability.HUMAN_PRIORITY, Capability.SAFE_PARK})
PLATFORM_REQUIREMENTS = {
    "wechat": COMMON | {Capability.DOUBLE_TAP, Capability.LONG_PRESS, Capability.MEDIA_NAVIGATION},
    "douyin": COMMON | {Capability.MEDIA_NAVIGATION},
    "xhs": COMMON | {Capability.MEDIA_NAVIGATION},
}
EDITOR_REQUIREMENTS = frozenset({Capability.ASCII_EDITOR, Capability.UNICODE_EDITOR})


def required(platform, *, edit=False, locked=False):
    if type(platform) is not str or platform not in PLATFORM_REQUIREMENTS:
        raise ValueError("unknown platform")
    if type(edit) is not bool or type(locked) is not bool:
        raise ValueError("invalid capability request")
    return PLATFORM_REQUIREMENTS[platform] | (EDITOR_REQUIREMENTS if edit else set()) | (
        {Capability.NORMAL_UNLOCK} if locked else set()
    )


def status():
    """Only real production certification could change this, never UI fields."""
    return {"ready": False, "capabilities": {c.value: "unverified" for c in Capability}}


def missing(platform, *, edit=False, locked=False):
    return sorted(c.value for c in required(platform, edit=edit, locked=locked))


def production_hardware_ready():
    # A physical bench keyboard is not a certified production input port.
    return False
