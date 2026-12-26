"""Offline-only package and verify the address-bound Android 10 BLE observer."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import secrets
import subprocess
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parent
NS = "{http://schemas.android.com/apk/res/android}"
PACKAGE = "org.phoneflow.benchblescan"


def run(args, env=None):
    result = subprocess.run([str(x) for x in args], env=env, check=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", timeout=120)
    return result.stdout


def require(value, why):
    if not value:
        raise ValueError(why)


def validate_manifest(path):
    root = ET.parse(path).getroot()
    require(root.tag == "manifest" and root.attrib == {"package":PACKAGE}, "package mismatch")
    require([node.tag for node in root] == ["uses-sdk","uses-permission","uses-permission","uses-permission","application"],"manifest surface")
    sdk,*permissions,app=root
    require(sdk.attrib=={NS+"minSdkVersion":"29",NS+"targetSdkVersion":"29"} and not list(sdk),"API29 only")
    expected={"android.permission.BLUETOOTH","android.permission.BLUETOOTH_ADMIN","android.permission.ACCESS_FINE_LOCATION"}
    require(all(not list(n) and set(n.attrib)=={NS+"name"} for n in permissions) and {n.attrib[NS+"name"] for n in permissions}==expected,"permission drift")
    require(app.attrib=={NS+"label":"PhoneFlow BLE Scan Lab",NS+"allowBackup":"false",NS+"usesCleartextTraffic":"false",NS+"theme":"@android:style/Theme.Material.Light.NoActionBar"},"app flags")
    require(len(app)==1 and app[0].tag=="activity","unexpected components")
    activity=app[0]
    require(activity.attrib=={NS+"name":".ScanActivity",NS+"exported":"true"} and len(activity)==1 and activity[0].tag=="intent-filter" and not activity[0].attrib,"activity surface")
    require([(n.tag,n.attrib) for n in activity[0]]==[("action",{NS+"name":"android.intent.action.MAIN"}),("category",{NS+"name":"android.intent.category.LAUNCHER"})],"launcher filter")


def validate_packaged(apk, permission_dump, badging):
    permitted=set(re.findall(r"^uses-permission: name='([^']+)'",permission_dump,re.M))
    require(permitted=={"android.permission.BLUETOOTH","android.permission.BLUETOOTH_ADMIN","android.permission.ACCESS_FINE_LOCATION"},"packaged permission drift")
    require(re.search(r"^package: name='org\.phoneflow\.benchblescan'",badging,re.M),"wrong package")
    require("minSdkVersion:'29'" in badging and "targetSdkVersion:'29'" in badging,"API drift")
    require("launchable-activity: name='org.phoneflow.benchblescan.ScanActivity'" in badging and "application-debuggable" not in badging,"launcher/debug drift")
    with zipfile.ZipFile(apk) as z:
        names=z.namelist()
        require(len(names)==len(set(names)) and z.testzip() is None and set(names)=={"AndroidManifest.xml","classes.dex","resources.arsc"},"payload drift")
        require(z.read("classes.dex").startswith(b"dex\n"),"invalid DEX")

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(java_home, android_jar, r8, build_tools):
    validate_manifest(ROOT / "AndroidManifest.xml")
    exe = ".exe" if os.name == "nt" else ""
    java = java_home / "bin" / ("java" + exe)
    javac = java_home / "bin" / ("javac" + exe)
    keytool = java_home / "bin" / ("keytool" + exe)
    aapt2 = build_tools / ("aapt2" + exe)
    zipalign = build_tools / ("zipalign" + exe)
    signer = build_tools / "lib" / "apksigner.jar"
    require("Pkg.Revision=35.0.0" in (build_tools / "source.properties").read_text(), "expected SDK build-tools 35.0.0")
    local = ROOT.parents[1] / ".local" / "neutral-apk-builds"
    local.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="rf-", dir=local))
    with tempfile.TemporaryDirectory(prefix="package-", dir=output) as temp:
        tmp=Path(temp); classes=tmp/"classes"; test_classes=tmp/"test"; dex=tmp/"dex"
        for directory in (classes,test_classes,dex): directory.mkdir()
        address=os.environ.get("PF_BLE_TARGET","")
        require(re.fullmatch(r"[0-9A-F]{2}(:[0-9A-F]{2}){5}",address),"exact locally verified BLE address required")
        config=tmp/"TargetConfig.java"
        config.write_text('package org.phoneflow.benchblescan; final class TargetConfig { static final String ADDRESS="'+address+'"; }',encoding="ascii")
        run([javac,"--release","8","-encoding","UTF-8","-cp",android_jar,"-d",classes,config,*sorted((ROOT/"src").rglob("*.java"))])
        run([javac,"--release","8","-encoding","UTF-8","-cp",classes,"-d",test_classes,*sorted((ROOT/"test").rglob("*.java"))])
        print(run([java,"-cp",str(test_classes)+os.pathsep+str(classes),PACKAGE+".ScanEvidenceTest"]).strip())
        print(run([java,"-cp",str(test_classes)+os.pathsep+str(classes),PACKAGE+".PairGateTest"]).strip())
        run([java,"-cp",r8,"com.android.tools.r8.D8","--min-api","29","--lib",android_jar,"--output",dex,*sorted(classes.rglob("*.class"))])
        unsigned=tmp/"unsigned.apk"; aligned=tmp/"aligned.apk"; key=tmp/"test.p12"; apk=tmp/"signed.apk"
        run([aapt2,"link","-I",android_jar,"--manifest",ROOT/"AndroidManifest.xml","--version-code","2","--version-name","0.2-pair-offline","-o",unsigned])
        with zipfile.ZipFile(unsigned,"a",compression=zipfile.ZIP_DEFLATED) as z: z.write(dex/"classes.dex","classes.dex")
        run([zipalign,"-f","4",unsigned,aligned])
        env=dict(os.environ,PF_NEUTRAL_SIGN_PASSWORD=secrets.token_hex(24))
        run([keytool,"-genkeypair","-keystore",key,"-storetype","PKCS12","-storepass:env","PF_NEUTRAL_SIGN_PASSWORD","-keypass:env","PF_NEUTRAL_SIGN_PASSWORD","-alias","neutral-lab","-keyalg","RSA","-keysize","2048","-validity","365","-dname","CN=PhoneFlow BLE Scan Offline Test"],env)
        # v2/v3 signatures support API 26+, no legacy META-INF entry needed.
        sign=[java,"-jar",signer]
        run([*sign,"sign","--ks",key,"--ks-key-alias","neutral-lab","--ks-pass","env:PF_NEUTRAL_SIGN_PASSWORD","--key-pass","env:PF_NEUTRAL_SIGN_PASSWORD","--min-sdk-version","29","--v1-signing-enabled","false","--v2-signing-enabled","true","--v3-signing-enabled","true","--v4-signing-enabled","false","--out",apk,aligned],env)
        report=run([*sign,"verify","--verbose","--print-certs","--min-sdk-version","26",apk])
        require("Verified using v2 scheme (APK Signature Scheme v2): true" in report and "Verified using v3 scheme (APK Signature Scheme v3): true" in report and "Number of signers: 1" in report, "signature coverage missing")
        cert=re.search(r"^Signer #1 certificate SHA-256 digest: ([0-9a-f]{64})$",report,re.M)
        require(cert is not None,"certificate digest absent")
        alignment=run([zipalign,"-c","-v","4",apk]); print(alignment.strip())
        permission_dump=run([aapt2,"dump","permissions",apk]); badging=run([aapt2,"dump","badging",apk])
        validate_packaged(apk,permission_dump,badging)
        from check_pair_dex import inspect
        print(inspect(apk,build_tools/("dexdump"+exe)))
        manifest_dump=run([aapt2,"dump","xmltree",apk,"--file","AndroidManifest.xml"])
        for token in ("android.permission.BLUETOOTH","android.permission.BLUETOOTH_ADMIN","android.permission.ACCESS_FINE_LOCATION","allowBackup(0x01010280)=false","usesCleartextTraffic(0x010104ec)=false"):
            require(token in manifest_dump,"binary manifest missing "+token)
        require("E: provider" not in manifest_dump and "E: service" not in manifest_dump and "E: receiver" not in manifest_dump,"binary component drift")
                # A one-byte mutation in the signed DEX payload must be rejected by the
        # official verifier. Never publish a mutated artifact.
        with zipfile.ZipFile(apk) as z:
            header=z.getinfo("classes.dex").header_offset
        damaged=bytearray(apk.read_bytes())
        name_len,extra_len=struct.unpack_from("<HH",damaged,header+26)
        damaged[header+30+name_len+extra_len] ^= 1
        bad=tmp/"tampered.apk"; bad.write_bytes(damaged)
        try:
            run([*sign,"verify","--min-sdk-version","29",bad])
        except subprocess.CalledProcessError:
            pass
        else:
            raise ValueError("tampered signature accepted")
        for name,data in (("signature.txt",report),("manifest.txt",manifest_dump),("badging.txt",badging),("permissions.txt",permission_dump)):
            (output/name).write_text(data, encoding="utf-8")
        # Publish the local test APK only after all checks. The throwaway signing key
        # is deleted with the scratch directory and never enters source or artifacts.
        final=output/"phoneflow-ble-pair-test.apk"; final.write_bytes(apk.read_bytes())
        summary=f"APK SHA256={digest(final)}\nCertificate SHA256={cert.group(1)}\nAPK bytes={final.stat().st_size}\nSDK build-tools=35.0.0\naddress-bound API29 RF and explicit standard pairing only; offline; not installed\n"
        (output/"verification.txt").write_text(summary,encoding="ascii")
        print(summary+f"Output={final}")
    return output


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("java-home","android-jar","r8","build-tools"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args(); build(a.java_home,a.android_jar,a.r8,a.build_tools)
