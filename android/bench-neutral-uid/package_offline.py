"""Build a separate ordinary-UID test APK with official SDK tools; no device access."""
import argparse
import importlib.util
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT=Path(__file__).resolve().parent
_spec=importlib.util.spec_from_file_location("neutral_observer_packaging",ROOT.parent/"bench-neutral/package_offline.py")
_common=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_common)
require,run,digest,NS=_common.require,_common.run,_common.digest,_common.NS
PACKAGE="org.phoneflow.benchneutraluid"
AUTHORITY="org.phoneflow.benchneutral.state"


def validate_manifest(path):
    root=ET.parse(path).getroot()
    require(root.tag=="manifest" and root.attrib=={"package":PACKAGE},"UID package identity")
    require([n.tag for n in root]==["uses-sdk","queries","application"],"UID manifest surface")
    sdk,queries,app=root
    require(not list(sdk) and sdk.attrib=={NS+"minSdkVersion":"26",NS+"targetSdkVersion":"35"},"UID SDK contract")
    require(not queries.attrib and len(queries)==1 and queries[0].tag=="provider" and not list(queries[0]) and queries[0].attrib=={NS+"authorities":AUTHORITY},"UID queries only exact provider")
    require(app.attrib=={NS+"label":"PhoneFlow Neutral UID Check",NS+"allowBackup":"false",NS+"usesCleartextTraffic":"false",NS+"theme":"@android:style/Theme.Material.Light.NoActionBar"},"UID application flags")
    require(len(app)==1 and app[0].tag=="activity" and app[0].attrib=={NS+"name":".UidCheckActivity",NS+"exported":"true"},"UID components")
    activity=app[0]
    require(len(activity)==1 and activity[0].tag=="intent-filter" and not activity[0].attrib,"UID launcher")
    require([(n.tag,n.attrib) for n in activity[0]]==[("action",{NS+"name":"android.intent.action.MAIN"}),("category",{NS+"name":"android.intent.category.LAUNCHER"})],"UID launcher exact")


def validate_apk(apk,permissions,badging,manifest):
    require("uses-permission" not in permissions,"UID APK permissions not empty")
    require(re.search(r"^package: name='org\.phoneflow\.benchneutraluid'",badging,re.M) and "minSdkVersion:'26'" in badging and "targetSdkVersion:'35'" in badging and "application-debuggable" not in badging,"UID APK badging mismatch")
    require("launchable-activity: name='org.phoneflow.benchneutraluid.UidCheckActivity'" in badging,"UID launcher mismatch")
    tags=re.findall(r"^\s*E: ([\w-]+)",manifest,re.M)
    require(tags==["manifest","uses-sdk","queries","provider","application","activity","intent-filter","action","category"],"unexpected binary manifest elements")
    for token in (AUTHORITY,"allowBackup(0x01010280)=false","usesCleartextTraffic(0x010104ec)=false"):
        require(token in manifest,"UID binary manifest mismatch")
    with zipfile.ZipFile(apk) as z:
        names=z.namelist();require(len(names)==len(set(names)) and set(names)=={"AndroidManifest.xml","resources.arsc","classes.dex"} and z.testzip() is None,"unexpected UID APK payload")
        require(z.read("classes.dex").startswith(b"dex\n"),"UID DEX invalid")


def build(java_home,android_jar,r8,build_tools):
    validate_manifest(ROOT/"AndroidManifest.xml")
    exe=".exe" if os.name=="nt" else ""
    java=java_home/"bin"/("java"+exe);javac=java_home/"bin"/("javac"+exe);keytool=java_home/"bin"/("keytool"+exe)
    aapt=build_tools/("aapt2"+exe);align=build_tools/("zipalign"+exe);signer=build_tools/"lib"/"apksigner.jar"
    require("Pkg.Revision=35.0.0" in (build_tools/"source.properties").read_text(),"official SDK35 tools required")
    local=ROOT.parents[1]/".local"/"neutral-apk-builds";local.mkdir(parents=True,exist_ok=True)
    output=Path(tempfile.mkdtemp(prefix="uid-",dir=local))
    with tempfile.TemporaryDirectory(prefix="package-",dir=output) as scratch:
        tmp=Path(scratch);classes=tmp/"classes";dex=tmp/"dex";classes.mkdir();dex.mkdir()
        run([javac,"--release","8","-encoding","UTF-8","-cp",android_jar,"-d",classes,*sorted((ROOT/"src").rglob("*.java"))])
        run([java,"-cp",r8,"com.android.tools.r8.D8","--min-api","26","--lib",android_jar,"--output",dex,*sorted(classes.rglob("*.class"))])
        unsigned=tmp/"unsigned.apk";aligned=tmp/"aligned.apk";key=tmp/"test.p12";apk=tmp/"signed.apk"
        run([aapt,"link","-I",android_jar,"--manifest",ROOT/"AndroidManifest.xml","--version-code","1","--version-name","0.1-uid-check","-o",unsigned])
        with zipfile.ZipFile(unsigned,"a",compression=zipfile.ZIP_DEFLATED) as z:z.write(dex/"classes.dex","classes.dex")
        run([align,"-f","4",unsigned,aligned]); env=dict(os.environ,PF_NEUTRAL_SIGN_PASSWORD=secrets.token_hex(24))
        run([keytool,"-genkeypair","-keystore",key,"-storetype","PKCS12","-storepass:env","PF_NEUTRAL_SIGN_PASSWORD","-keypass:env","PF_NEUTRAL_SIGN_PASSWORD","-alias","neutral-uid","-keyalg","RSA","-keysize","2048","-validity","365","-dname","CN=PhoneFlow Neutral UID Offline Test"],env)
        sign=[java,"-jar",signer]
        run([*sign,"sign","--ks",key,"--ks-key-alias","neutral-uid","--ks-pass","env:PF_NEUTRAL_SIGN_PASSWORD","--key-pass","env:PF_NEUTRAL_SIGN_PASSWORD","--min-sdk-version","26","--v1-signing-enabled","false","--v2-signing-enabled","true","--v3-signing-enabled","true","--v4-signing-enabled","false","--out",apk,aligned],env)
        report=run([*sign,"verify","--verbose","--print-certs","--min-sdk-version","26",apk]);require("Number of signers: 1" in report and "Verified using v2 scheme (APK Signature Scheme v2): true" in report and "Verified using v3 scheme (APK Signature Scheme v3): true" in report,"UID signature coverage")
        cert=re.search(r"^Signer #1 certificate SHA-256 digest: ([0-9a-f]{64})$",report,re.M);require(cert is not None,"UID cert absent")
        run([align,"-c","-v","4",apk]);permissions=run([aapt,"dump","permissions",apk]);badging=run([aapt,"dump","badging",apk]);manifest=run([aapt,"dump","xmltree",apk,"--file","AndroidManifest.xml"]);validate_apk(apk,permissions,badging,manifest)
        with zipfile.ZipFile(apk) as z:header=z.getinfo("classes.dex").header_offset
        damaged=bytearray(apk.read_bytes());n,e=struct.unpack_from("<HH",damaged,header+26);damaged[header+30+n+e]^=1
        bad=tmp/"tampered.apk";bad.write_bytes(damaged)
        try:run([*sign,"verify","--min-sdk-version","26",bad])
        except subprocess.CalledProcessError:pass
        else:raise ValueError("tampered UID APK accepted")
        for name,data in (("signature.txt",report),("manifest.txt",manifest),("badging.txt",badging),("permissions.txt",permissions)):(output/name).write_text(data,encoding="utf-8")
        final=output/"phoneflow-neutral-uid-test.apk";final.write_bytes(apk.read_bytes())
        summary=f"APK SHA256={digest(final)}\nCertificate SHA256={cert.group(1)}\nAPK bytes={final.stat().st_size}\nOffline only; not installed\n"
        (output/"verification.txt").write_text(summary,encoding="ascii");print(summary+f"Output={final}")
    return output

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("java-home","android-jar","r8","build-tools"):p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args();build(a.java_home,a.android_jar,a.r8,a.build_tools)
