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
timeout 7 uiautomator runtest "$jar" -c org.phoneflow.input.FocusedInput#testWrite -s"""


class InputHelperUnavailable(CommandError):
    """The optional host-side dex jar could not be read."""


class EditorUnavailable(CommandError):
    """UI Automator could not write the requested editor."""


def prepare_text(phone, package, value, *, local_test=False):
    """Bind the input before navigation. Return only a write, never a submit."""
    if (not isinstance(value, str) or not value.strip()
            or not value.replace("\u3000", " ").isprintable()):
        raise ValueError("Unsupported Android input text")
    if value.isascii() and not local_test:
        if "%s" in value:
            raise ValueError("Reserved Android space escape")
        return lambda: phone.text(value)
    if not package or not package.isascii() or not package.isprintable():
        raise ValueError("Invalid editor package")
    try:
        code = base64.b64encode(HELPER.read_bytes())
    except OSError as exc:
        raise InputHelperUnavailable from exc
    payload = code + b"\n" + f"{package}\n{value}\n".encode("utf-8")
    return lambda: phone.write_editor(payload, local_test=local_test)
