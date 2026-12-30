"""Prepare one editor write without putting Unicode text on either command line."""

import base64
from pathlib import Path

from .commands import CommandError

HELPER = Path(__file__).resolve().parents[2] / ".local/input/phoneflow-input.jar"
# Only code is written to the private temporary directory. The next two lines on
# stdin go straight to the helper. No text, package or path is interpolated.
INPUT_COMMAND = """umask 077
work=$(mktemp -d /data/local/tmp/phoneflow-input-XXXXXXXX) || exit 1
jar="$work/input.jar"
trap 'rm -f "$jar"; rmdir "$work"' EXIT
IFS= read -r code &&
printf %s "$code" | base64 -d > "$jar" &&
chmod 400 "$jar" &&
timeout 7 uiautomator runtest "$jar" -c org.phoneflow.input.FocusedInput#"""
WRITE_COMMAND = INPUT_COMMAND + "testWrite -s"
DRAFT_COMMAND = INPUT_COMMAND + "testDraft -s"
SNAPSHOT_COMMAND = INPUT_COMMAND.replace("FocusedInput#", "LayoutSnapshot#") + "testRead -s"


class InputHelperUnavailable(CommandError):
    """The optional host-side dex jar could not be read."""


class EditorUnavailable(CommandError):
    """UI Automator could not write the requested editor."""


class DraftInUse(CommandError):
    """No test write was allowed on this field."""


class DraftUncertain(CommandError):
    """Do not issue other gestures after an inconclusive edit."""


def helper_input(package):
    if not package or not package.isascii() or not package.isprintable():
        raise ValueError("Invalid editor package")
    try:
        code = base64.b64encode(HELPER.read_bytes())
    except OSError as exc:
        raise InputHelperUnavailable from exc
    return code + b"\n" + package.encode("ascii") + b"\n"


def prepare_text(phone, package, value, *, local_test=False, focused=False):
    """Bind the input before navigation. Return only a write, never a submit."""
    if (not isinstance(value, str) or not value.strip()
            or not value.replace("\u3000", " ").isprintable()):
        raise ValueError("Unsupported Android input text")
    from .hid_control import controller
    hid = controller(phone)
    if hid is not None:
        return hid.prepare_text(value, package)
    if value.isascii() and not local_test and not focused:
        if "%s" in value:
            raise ValueError("Reserved Android space escape")
        return lambda: phone.text(value)
    payload = helper_input(package) + value.encode("utf-8") + b"\n"
    return lambda: phone.write_editor(payload, local_test=local_test)


def write_in_editor(phone, writer, field):
    """Reuse an adapter's exact empty-field evidence without changing legacy writers."""
    from .hid_control import controller
    if controller(phone) is not None:
        return writer(verified_field=field)
    return writer()
