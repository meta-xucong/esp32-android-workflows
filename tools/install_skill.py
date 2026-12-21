"""Install the bundled skill while keeping machine-specific paths out of Git."""

import os
from pathlib import Path
from shutil import copyfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "phoneflow-android"


def install(home):
    source = ROOT / "skills" / NAME
    target = home / "skills" / NAME
    marker = target / "project.local.txt"
    if target.exists() and (not marker.is_file() or
                            Path(marker.read_text(encoding="utf-8").strip()).resolve() != ROOT):
        raise FileExistsError("Another skill already owns this directory")
    for relative in ("SKILL.md", "agents/openai.yaml", "scripts/phone.py", "references/assistant.md"):
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source / relative, path)
    marker.write_text(str(ROOT), encoding="utf-8")
    return target


if __name__ == "__main__":
    print(install(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")))
