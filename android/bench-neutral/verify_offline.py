"""Compile and test the isolated Android neutral observer; no device access."""
import argparse
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parent
NS="{http://schemas.android.com/apk/res/android}"

def checked(args, timeout=90):
    subprocess.run([str(value) for value in args], check=True, timeout=timeout)

def verify(java_home, android_jar, r8):
    manifest=ET.parse(ROOT/"AndroidManifest.xml").getroot()
    assert not manifest.findall("uses-permission")
    app=manifest.find("application")
    assert app is not None and app.get(NS+"allowBackup")=="false"
    provider=app.find("provider")
    assert provider is not None and provider.get(NS+"readPermission")=="android.permission.DUMP"
    assert provider.get(NS+"grantUriPermissions")=="false"
    exe=".exe" if __import__("os").name=="nt" else ""
    javac=java_home/"bin"/("javac"+exe)
    java=java_home/"bin"/("java"+exe)
    sources=sorted((ROOT/"src").rglob("*.java"))
    tests=sorted((ROOT/"test").rglob("*.java"))
    with tempfile.TemporaryDirectory(prefix="phoneflow-bench-neutral-") as temp:
        base=Path(temp); classes=base/"app"; test_classes=base/"test"; dex=base/"dex"
        for item in (classes,test_classes,dex):item.mkdir()
        checked([javac,"--release","8","-encoding","UTF-8","-cp",android_jar,"-d",classes,*sources])
        checked([javac,"--release","8","-encoding","UTF-8","-cp",classes,"-d",test_classes,*tests])
        checked([java,"-cp",str(test_classes)+__import__("os").pathsep+str(classes),"org.phoneflow.benchneutral.NeutralEpochTest"])
        checked([java,"-cp",str(test_classes)+__import__("os").pathsep+str(classes),"org.phoneflow.benchneutral.NeutralGesturesTest"])
        checked([java,"-cp",r8,"com.android.tools.r8.D8","--min-api","26","--lib",android_jar,
                 "--output",dex,*sorted(classes.rglob("*.class"))])
        result=(dex/"classes.dex").read_bytes()
        assert result.startswith(b"dex\n")
        print(f"Android proto DEX build: PASS ({len(result)} bytes; no APK/install/device)")
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for opt in ("java-home","android-jar","r8"):p.add_argument("--"+opt,type=Path,required=True)
    a=p.parse_args();verify(a.java_home,a.android_jar,a.r8)
