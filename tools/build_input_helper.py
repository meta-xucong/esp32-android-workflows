"""Build the optional Android UI Automator text helper from local SDK tools."""

import argparse
import base64
import hashlib
import os
import subprocess
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [ROOT / "android/input" / name for name in ("FocusedInput.java", "DraftProbe.java", "LayoutSnapshot.java")]
OUTPUT = ROOT / ".local/input/phoneflow-input.jar"
SDK = OUTPUT.parent / "sdk-35"
PLATFORM = ("https://android.googlesource.com/platform/prebuilts/sdk/+/"
            "3af7c93524be6f51e092b87b17f009f13ee98b43/35/public/")
R8 = "https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.7.18/r8-8.7.18.jar"
DIGESTS = {
    "android.jar": "ee568219aa3754977207a8fd849fdbf3a299658dd26dd0907d39ca830587f8aa",
    "uiautomator.jar": "2bab71ad826ba74668a53b9b9b062c0ee5d54cb6b2f1c8a3a3ccbe66b8d42ba2",
    "android.test.base.jar": "c9583729e5cd1695ba93f9aa8e83adeb621fa028e765520b53c6e23f92f25b96",
    "r8.jar": "58366f77067207c39a17d469de7b05701d2877212a9c55201bcb0af43e59e903",
}


def fetch_sdk():
    """Explicit build-time option only. A cached tool must match the pinned release."""
    SDK.mkdir(exist_ok=True, parents=True)
    for name, digest in DIGESTS.items():
        path = SDK / name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        url = R8 if name == "r8.jar" else PLATFORM + name + "?format=TEXT"
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(48 * 1024 * 1024)
        if name != "r8.jar":
            data = base64.b64decode(data)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected SDK artifact: {name}")
        path.write_bytes(data)


def build(platform, java_home, compiler):
    jars = [platform / name for name in ("android.jar", "uiautomator.jar", "android.test.base.jar")]
    # Some platform packages expose JUnit in an optional jar or in android.jar.
    if not jars[-1].is_file():
        jars[-1] = platform / "optional/android.test.base.jar"
    jars = [jar for jar in jars if jar.is_file()]

    def java(command):
        return str(java_home / "bin" / command) if java_home else command

    if compiler.suffix.lower() == ".jar":
        d8 = [java("java"), "-cp", str(compiler), "com.android.tools.r8.D8"]
    else:
        d8 = [str(compiler)]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as temp:
        classes = Path(temp) / "classes"
        classes.mkdir()
        subprocess.run([java("javac"), "--release", "8", "-encoding", "UTF-8",
                        "-cp", os.pathsep.join(map(str, jars)), "-d", str(classes),
                        *map(str, SOURCES)], check=True, timeout=60)
        target = Path(temp) / OUTPUT.name
        libs = [arg for jar in jars for arg in ("--lib", str(jar))]
        subprocess.run([*d8, "--min-api", "26", *libs, "--output", str(target),
                        *map(str, sorted(classes.rglob("*.class")))], check=True, timeout=90)
        target.replace(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch-sdk", action="store_true", help="Fetch pinned SDK stubs and D8 from Google")
    parser.add_argument("--platform", type=Path, help="SDK platforms/android-35 directory")
    parser.add_argument("--java-home", type=Path, help="JDK 17 home, defaults to PATH")
    parser.add_argument("--d8", type=Path, help="Android build-tools lib/d8.jar or R8 jar")
    args = parser.parse_args()
    if args.fetch_sdk:
        if args.platform or args.d8:
            parser.error("Use either --fetch-sdk or --platform with --d8")
        fetch_sdk()
        args.platform, args.d8 = SDK, SDK / "r8.jar"
    elif not (args.platform and args.d8):
        parser.error("Specify --fetch-sdk or both --platform and --d8")
    print(build(args.platform, args.java_home, args.d8).relative_to(ROOT))
