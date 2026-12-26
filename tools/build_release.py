"""Build and exercise an offline source package from the current Git commit."""

import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = {".git", ".local", ".venv", "__pycache__", "dist", "outputs", "profiles", "captures",
           "screenshots", "recordings", "logs", "reports", "project.local.txt", "adbkey", "adbkey.pub",
           "secrets", "runtime", "artifacts", "venv", "node_modules", "build", "wheelhouse"}
BINARY = {".sqlite", ".sqlite3", ".db", ".log", ".xlsx", ".pem", ".key", ".jar", ".apk", ".dex",
          ".zip", ".bin", ".class", ".exe", ".png", ".jpg", ".jpeg", ".webp", ".whl", ".pyc",
          ".p12", ".pfx", ".har", ".mp4", ".mov", ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".webm", ".mkv", ".wma", ".aiff", ".amr", ".csv", ".jsonl", ".sqlite-wal", ".sqlite3-wal",
          ".sqlite-shm", ".sqlite3-shm", ".db-wal", ".db-shm"}
ASSETS = json.loads((ROOT / "contracts/public-assets.json").read_text(encoding="utf-8"))


def public_path(name):
    path = PurePosixPath(name)
    parts = {part.casefold() for part in path.parts}
    if (not path.name or path.is_absolute() or ".." in parts or "\\" in name or ":" in name
            or parts & PRIVATE or (path.suffix.lower() in BINARY and name not in ASSETS)
            or path.name.lower().startswith((".env", "adbkey"))
            or (".local." in path.name.lower() and name != "config/local.example.toml")
            or ("config" in parts and path.name.lower().startswith("local.")
                and name != "config/local.example.toml")):
        raise ValueError(f"Excluded file in Git snapshot: {name}")
    return path


def pack(tar_bytes, revision, timestamp, folder):
    # Use the committed bytes, even when the checkout contains private files.
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as archive:
        files = {}
        for member in archive:
            if member.isdir():
                continue
            path = public_path(member.name)
            if not member.isfile() or path in files:
                raise ValueError(f"Unexpected entry: {path}")
            data = archive.extractfile(member).read()
            if member.name in ASSETS and hashlib.sha256(data).hexdigest() != ASSETS[member.name]:
                raise ValueError(f"Review changed public asset before packaging: {path}")
            if path.suffix.lower() in {".cmd", ".bat", ".ps1"}:
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            files[path] = data
    version = re.search(rb'^__version__ = "([0-9]+\.[0-9]+\.[0-9]+(?:(?:-rc\.|\.dev)[0-9]+)?)"\r?$',
                        files[PurePosixPath("phoneflow/__init__.py")], re.MULTILINE)
    if not version:
        raise ValueError("Missing release version")
    name = f"phoneflow-{version[1].decode('ascii')}-{revision[:12]}"
    target = folder / (name + ".zip")
    stamp = datetime.fromtimestamp(timestamp, UTC).timetuple()[:6]
    with ZipFile(target, "x", compression=ZIP_STORED) as bundle:
        bundle.comment = revision.encode("ascii")
        for path, data in sorted(files.items()):
            info = ZipInfo(f"{name}/{path}", stamp)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, data)
    return target


def build():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, timeout=30)

    revision, timestamp = git("show", "-s", "--format=%H %ct", "HEAD").decode().split()
    if git("diff", "--name-only", revision, "--"):
        raise ValueError("Commit tracked changes before building a release")
    source = git("archive", "--format=tar", revision)
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=dist) as tmp:
        bundle = pack(source, revision, int(timestamp), Path(tmp))
        with ZipFile(bundle) as archive:
            archive.extractall(tmp)
        checkout = Path(tmp) / bundle.stem
        for tool in ("check_materials.py", "check_release.py"):
            subprocess.run([sys.executable, "tools/" + tool], cwd=checkout, check=True, timeout=120)
        digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
        checksum = bundle.with_suffix(".zip.sha256")
        checksum.write_bytes(f"{digest}  {bundle.name}\n".encode("ascii"))
        for file in (bundle, checksum):
            file.replace(dist / file.name)
        print(f"{digest}  dist/{bundle.name}")


if __name__ == "__main__":
    build()
