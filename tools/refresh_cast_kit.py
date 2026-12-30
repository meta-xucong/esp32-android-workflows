"""Build the standard viewer and refresh this PC's QR and offline copies together.

Run from the project root with python -m tools.refresh_cast_kit.
No phone, network service or ADB is used.
"""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory, mkdtemp
from zipfile import ZipFile

from .build_hid_ime import ROOT, build
from .cast_install import KIT, artifact

APK = Path("phoneflow-cast-test.apk")
SUM = APK.with_suffix(".apk.sha256")
FOLDER = Path("PhoneFlow-M67")
VIEWER = FOLDER / "01-PhoneFlow-本地投屏.apk"
LIST = FOLDER / "SHA256.txt"
ARCHIVE = FOLDER.with_suffix(".zip")
JDK = ROOT / ".local/input/jdk"
TOOLS = KIT / "android-15"


def signer(path):
    report = subprocess.check_output([
        str(JDK / "bin/java.exe"), "-jar", str(TOOLS / "lib/apksigner.jar"),
        "verify", "--print-certs", str(path)
    ], timeout=30)
    ids = re.findall(rb"Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})", report)
    if len(ids) != 1:
        raise ValueError("无法确认投屏包签名")
    return ids[0]


def offline_files(root, viewer):
    # Keep the original IME, calibration APK, instructions and zip layout.
    directory = root / FOLDER
    old = (root / VIEWER).read_bytes()
    before = sha256(old).hexdigest() + "  " + VIEWER.name
    after = sha256(viewer).hexdigest() + "  " + VIEWER.name
    index = (root / LIST).read_text("utf8")
    if index.splitlines().count(before) != 1:
        raise ValueError("离线投屏包与清单不一致")
    files = {VIEWER: viewer, LIST: index.replace(before, after).encode("utf8")}
    data = BytesIO()
    with ZipFile(root / ARCHIVE) as previous, ZipFile(data, "w") as new:
        expected = {(FOLDER / p.name).as_posix() for p in directory.iterdir() if p.is_file()}
        if set(previous.namelist()) != expected or len(previous.namelist()) != len(expected):
            raise ValueError("压缩包目录与离线目录不一致")
        for info in previous.infolist():
            name = Path(info.filename)
            body = previous.read(info)
            if body != (root / name).read_bytes():
                raise ValueError("离线包存在独立修改，已保留")
            new.writestr(info, files.get(name, body))
    files[ARCHIVE] = data.getvalue()
    return files


def publish(root, stage):
    viewer = artifact(stage)
    artifact(root)
    with ZipFile(BytesIO(viewer)) as package:
        if b"Lorg/phoneflow/cast/PopupExercise;" in package.read("classes.dex"):
            raise ValueError("请使用未加入弹窗演练的普通包")
    if len({signer(p) for p in (stage / APK, root / APK, root / VIEWER)}) != 1:
        raise ValueError("新旧签名不一致，已保留原安装包")
    files = offline_files(root, viewer)
    files.update({APK: viewer, SUM: (stage / SUM).read_bytes()})
    backup = Path(mkdtemp(prefix="before-viewer-", dir=root))
    replaced = []
    with TemporaryDirectory(dir=root) as tmp:
        for name, body in files.items():
            (backup / name).parent.mkdir(exist_ok=True)
            (backup / name).write_bytes((root / name).read_bytes())
            (Path(tmp) / name.name).write_bytes(body)
        try:
            for name in files:
                os.replace(Path(tmp) / name.name, root / name)
                replaced.append(name)
            artifact(root)
        except BaseException:
            for name in reversed(replaced):
                restore = Path(tmp) / name.name
                restore.write_bytes((backup / name).read_bytes())
                os.replace(restore, root / name)
            raise
    return backup


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        build(TOOLS, JDK, ROOT / ".local/input/sdk-35", temp, cast=True, local_sign=True)
        print("已同步扫码、离线目录和压缩包，原文件保存在", publish(KIT, Path(temp)))
