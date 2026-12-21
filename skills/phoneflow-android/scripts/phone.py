"""Resolve this skill's installation and forward arguments without a shell."""

import json
import runpy
import subprocess
import sys
from pathlib import Path


def supported(args, catalog):
    if not args or args[0] not in catalog["SKILL_COMMANDS"]:
        return False
    # argparse accepts abbreviated long flags. No Skill command can supply a publish grant.
    if any(a.startswith("--p") and "--permit".startswith(a.partition("=")[0]) for a in args[1:]):
        return False
    if args[0] == "quick":
        values = iter(args[1:])
        for arg in values:
            if arg in ("--param", "--config", "--device", "--work-dir"):
                next(values, None)
            elif not arg.startswith("-"):
                return arg in catalog["presets_for"]("skill")
        return False
    return True


def main(args):
    folder = Path(__file__).resolve().parents[1]
    marker = folder / "project.local.txt"
    root = Path(marker.read_text(encoding="utf-8").strip()) if marker.is_file() else folder.parents[1]
    source = root / "phoneflow" / "catalog.py"
    if not source.is_file() or not (root / "phoneflow" / "__main__.py").is_file():
        print(json.dumps({"status": "failed", "error": "ProjectUnavailable"}))
        return 1
    catalog = runpy.run_path(str(source))
    if not supported(args, catalog):
        print(json.dumps({"status": "failed", "error": "UnsupportedShortcut"}))
        return 1
    venv = root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    python = str(venv) if venv.is_file() else sys.executable
    if args[0] in catalog["SUMMARY_COMMANDS"] and not {"--summary", "--details"}.intersection(args):
        args = [*args, "--summary"]
    if args[0] != "presets" and not any(a == "--work-dir" or a.startswith("--work-dir=") for a in args):
        args = [*args, "--work-dir", str(root)]
    return subprocess.call([python, "-m", "phoneflow", *args], cwd=root)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
