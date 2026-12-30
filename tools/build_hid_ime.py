"""Offline APK build for the optional PhoneFlow physical keyboard. No ADB."""
from argparse import ArgumentParser
from hashlib import sha256
import os
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory
import zipfile
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android/hid-ime"


def cast_signer(stage, generate):
    """One local test identity, kept out of the project and user artifacts."""
    sys.path.insert(0,str(ROOT))
    try:
        from phoneflow.device.cast_transport import _dpapi
    finally:
        sys.path.pop(0)
    context=b"PhoneFlow local Android viewer signing key v1"
    home=Path.home()/".phoneflow"/"android-signing"
    home.mkdir(exist_ok=True,parents=True)
    path=home/"viewer.dpapi"
    key=stage/"test.p12"
    if path.exists():
        blob=_dpapi(path.read_bytes(),context,seal=False)
        password,store=blob.split(b"\n",1)
        if len(password)!=43 or not store:raise ValueError("invalid local signing identity")
        key.write_bytes(store)
        return dict(os.environ,PHONEFLOW_BUILD_SECRET=password.decode("ascii"))
    password=secrets.token_urlsafe(32)
    env=dict(os.environ,PHONEFLOW_BUILD_SECRET=password)
    generate(env)
    sealed=_dpapi(password.encode("ascii")+b"\n"+key.read_bytes(),context,seal=True)
    with path.open("xb") as out:out.write(sealed)
    return env


def build(tools, jdk, sdk, output, test_sign=False, calibration=False, *, cast=False, local_sign=False,
          cast_exercise=False):
    if cast_exercise and not cast:
        raise ValueError("The popup exercise requires the local viewer")
    if local_sign and (not cast or test_sign):
        raise ValueError("Use --local-sign only for the cast viewer")
    if cast and calibration:
        raise ValueError("Select one APK")
    tools, jdk, sdk, output = [Path(p).resolve() for p in (tools, jdk, sdk, output)]
    suffix = ".exe" if os.name == "nt" else ""
    java = jdk / "bin" / ("java"+suffix)
    android = sdk / "android.jar"
    aapt = tools / ("aapt2"+suffix)
    signer = tools / "lib/apksigner.jar"
    with TemporaryDirectory(prefix="phoneflow-ime-") as name:
        stage = Path(name)

        def run(*args, env=None):
            subprocess.run([str(part) for part in args], cwd=stage, check=True,
                           stdin=subprocess.DEVNULL, env=env, timeout=80)

        source = ROOT/"android/cast" if cast else ROOT/"android/hid-calibration" if calibration else SOURCE
        shutil.copytree(source, stage/"app")
        if cast_exercise:
            shutil.copyfile(ROOT/"tests/android/PopupExercise.java",stage/"app/src/PopupExercise.java")
        # AAPT on Windows may misinterpret non-ASCII absolute project paths.
        shutil.copyfile(android, stage/"android.jar")
        (stage/"classes").mkdir()
        run(jdk/"bin"/("javac"+suffix), "-encoding", "UTF-8", "--release", "8", "-cp", android,
            "-d", "classes", *sorted((stage/"app/src").rglob("*.java")))
        run(jdk/"bin"/("jar"+suffix), "cf", "ime.jar", "-C", "classes", ".")
        run(java, "-cp", sdk/"r8.jar", "com.android.tools.r8.D8", "--lib", android,
            "--min-api", "29" if cast else "26", "--output", ".", "ime.jar")
        run(aapt, "compile", "--dir", "app/res", "-o", "res.zip")
        run(aapt, "link", "-I", "android.jar", "--manifest", "app/AndroidManifest.xml",
            "--version-code", "18" if cast else "1", "--version-name", "0.9.5" if cast else "0.1",
            "-o", "resources.apk", "res.zip")
        with zipfile.ZipFile(stage/"resources.apk", "a", zipfile.ZIP_DEFLATED) as apk:
            apk.write(stage/"classes.dex", "classes.dex")
        run(tools/("zipalign"+suffix), "-f", "4", "resources.apk", "unsigned.apk")
        artifact = "unsigned.apk"
        if test_sign or local_sign:
            def generate(env):
                run(jdk/"bin"/("keytool"+suffix), "-genkeypair", "-keystore", "test.p12",
                    "-alias", "test", "-storetype", "PKCS12", "-keyalg", "RSA", "-keysize", "2048",
                    "-validity", "3650" if local_sign else "365", "-dname", "CN=PhoneFlow offline test",
                    "-storepass:env", "PHONEFLOW_BUILD_SECRET", env=env)
            if local_sign:
                env=cast_signer(stage,generate)
            else:
                env=dict(os.environ,PHONEFLOW_BUILD_SECRET=secrets.token_urlsafe(32))
                generate(env)
            run(java, "-jar", signer, "sign", "--ks", "test.p12", "--ks-pass",
                "env:PHONEFLOW_BUILD_SECRET", "--out", "test.apk", "unsigned.apk", env=env)
            run(java, "-jar", signer, "verify", "--verbose", "test.apk")
            artifact = "test.apk"
        run(aapt, "dump", "permissions", artifact)
        run(aapt, "dump", "badging", artifact)
        output.mkdir(parents=True, exist_ok=True)
        prefix = "phoneflow-cast-" if cast else "pointer-calibration-" if calibration else "physical-keyboard-"
        target = output / (prefix + artifact)
        shutil.copyfile(stage/artifact, target)
        if test_sign or local_sign:
            target.with_suffix(".apk.sha256").write_text(sha256(target.read_bytes()).hexdigest()+"\n",encoding="ascii")
        print("Built", target.name, target.stat().st_size)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--build-tools", required=True, type=Path)
    parser.add_argument("--jdk", type=Path, default=ROOT/".local/input/jdk")
    parser.add_argument("--sdk", type=Path, default=ROOT/".local/input/sdk-35")
    parser.add_argument("--output", type=Path, default=ROOT/".local/m53-offline")
    parser.add_argument("--test-sign", action="store_true")
    parser.add_argument("--local-sign", action="store_true", help="Keep a per-Windows-user viewer test signer")
    parser.add_argument("--cast", action="store_true", help="Build the opt-in local observation app")
    parser.add_argument("--cast-exercise",action="store_true",help="Include opt-in local popup exercises in a test viewer")
    parser.add_argument("--calibration", action="store_true", help="Build only the neutral local pointer test")
    args = parser.parse_args()
    build(args.build_tools, args.jdk, args.sdk, args.output, args.test_sign, args.calibration,
          cast=args.cast,local_sign=args.local_sign,cast_exercise=args.cast_exercise)
