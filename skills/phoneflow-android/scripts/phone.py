"""Resolve this skill's installation and forward arguments without a shell."""

import json
import subprocess
import sys
from pathlib import Path


def main(args):
    if not args or args[0] not in {"quick", "presets", "batch", "stress", "history", "export", "gaps", "recollect",
                                  "stats", "status", "stop", "resume"}:
        print(json.dumps({"status": "failed", "error": "UnsupportedShortcut"}))
        return 1
    folder = Path(__file__).resolve().parents[1]
    marker = folder / "project.local.txt"
    root = Path(marker.read_text(encoding="utf-8").strip()) if marker.is_file() else folder.parents[1]
    if not (root / "phoneflow" / "__main__.py").is_file():
        print(json.dumps({"status": "failed", "error": "ProjectUnavailable"}))
        return 1
    venv = root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    python = str(venv) if venv.is_file() else sys.executable
    if args[0] != "presets" and not any(a == "--work-dir" or a.startswith("--work-dir=") for a in args):
        args = [*args, "--work-dir", str(root)]
    return subprocess.call([python, "-m", "phoneflow", *args], cwd=root)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
