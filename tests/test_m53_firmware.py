"""Offline only. Compile the real main loop with radio and USB replaced by test doubles."""
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Timer
import unittest

ROOT = Path(__file__).resolve().parents[1]
STUB = ROOT/"tests/m53"


class Host(unittest.TestCase):
    def loopback(self, binary):
        """The production Python sender talks directly to the compiled C++ parser."""
        from phoneflow.device import ble_navigation as ble
        from phoneflow.device.hid_profile import Display, Operation, encode_text

        class Pipe:
            buffer = b""
            usages = []

            def write(self, data):
                child.stdin.write(data)
                child.stdin.flush()
                line = child.stdout.readline()
                if not line:
                    raise AssertionError("firmware loopback exited")
                self.buffer += line
                self.usages.extend(map(int, child.stdout.readline().split()))
                return len(data)

            @property
            def in_waiting(self):
                return len(self.buffer)

            def read(self, n):
                part, self.buffer = self.buffer[:n], self.buffer[n:]
                return part

        with subprocess.Popen([str(binary),"--loopback"],cwd=binary.parent,stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as child:
            timer = Timer(15, child.kill)
            timer.start()
            try:
                wire = Pipe()
                state = ble.status(wire)
                board = ble.fingerprint(state)
                session = ble.session(state,board)
                guard = lambda: None
                for i in range(27):
                    result = ble.send(wire,state,"scroll",board,session,guard)
                    self.assertEqual(result["sequence"], i+1)
                    state = ble.status(wire)
                display = Display(1080,2400,1023,2080)
                for op in [display.gesture("tap",200,300),display.gesture("drag",400,1840,
                           end=(500,320),ms=450),Operation("key","BACK")]:
                    self.assertTrue(ble.gesture(wire,state,op,board,session,guard)["board_accepted"])
                    state = ble.status(wire)
                self.assertEqual(state["count"],30)
                fine=Display(1200,2670,600,1335,2).gesture("tap",456,2123)
                for op in (fine.approach(),fine):
                    self.assertTrue(ble.gesture(wire,state,op,board,session,guard)["board_accepted"])
                    state=ble.status(wire)
                self.assertEqual(state["count"],32)
                self.assertEqual(state["corners"],1)
                for mode in (5,4,3,6):
                    display=Display(1216,2688,594,1316,mode)
                    drag=display.gesture("drag",851,2460,end=(127,312),ms=340)
                    for op in (drag.approach(),drag):
                        self.assertTrue(ble.gesture(wire,state,op,board,session,guard)["board_accepted"])
                        state=ble.status(wire)
                self.assertEqual(state["count"],40)
                self.assertEqual(state["rapid"],1)
                for mode in (8,9,10,11):
                    d=Display(1216,2688,591,1309,mode,1254,1142)
                    for op in (d.gesture("tap",851,2460),d.gesture("drag",340,2097,end=(340,1021),ms=520)):
                        self.assertIsNone(op.approach())
                        self.assertTrue(ble.gesture(wire,state,op,board,session,guard)["board_accepted"])
                        state=ble.status(wire)
                self.assertEqual(state["count"],48)
                self.assertEqual(state["guided"],1)
                d=Display(1216,2688,593,1310,98,1254,1142,330,734)
                for op in (d.gesture("tap",851,2460),d.gesture("drag",340,2097,end=(340,1021),ms=520)):
                    ble.gesture(wire,state,op.approach(),board,session,guard)
                    state=ble.status(wire)
                    ble.gesture(wire,state,op,board,session,guard,trim=(-10,12))
                    state=ble.status(wire)
                self.assertEqual(state["count"],52)
                text = "跨端离线验收 🌏"
                for op in encode_text(text,"phoneflow"):
                    ble.gesture(wire,state,op,board,session,guard)
                    state = ble.status(wire)
                self.assertEqual((wire.usages[0],wire.usages[-1]),(68,69))
                digits = "".join(str(v-58) for v in wire.usages[1:-1])
                raw = bytes(int(digits[i:i+3]) for i in range(0,len(digits),3))
                self.assertEqual(int.from_bytes(raw[:2],"big"),len(raw)-2)
                self.assertEqual(raw[2:].decode("utf8"),text)
            finally:
                child.stdin.close()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    raise
                finally:
                    timer.cancel()
            self.assertEqual(child.returncode,0)

    def run_ok(self, args, directory, limit=45):
        p = subprocess.run(args, cwd=directory, capture_output=True, timeout=limit)
        self.assertEqual(p.returncode, 0, (p.stdout+p.stderr).decode(errors="replace"))
        return p.stdout

    def test_real_firmware_loop_and_lease(self):
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            for name in ("main.cpp","Gestures.h","Navigation.h","BenchBleDiag.h","BenchButton.h","BondRoute.h"):
                shutil.copyfile(ROOT/"firmware/BleNavigation"/name, folder/name)
            for name in ("Radio.h","protocol.cpp"):
                shutil.copyfile(STUB/name, folder/name)
            for source in (ROOT/"tests/ble_navigation_host.cpp",folder/"protocol.cpp",ROOT/"tests/m53/fleet.cpp"):
                # Windows can keep the first just-exited image open briefly.
                binary = folder/(source.stem+".exe")
                if shutil.which("g++"):
                    command = ["g++","-std=c++17",str(source),"-o",str(binary)]
                elif shutil.which("cl"):
                    command = ["cl","/EHsc","/utf-8","/std:c++17","/D_CRT_SECURE_NO_WARNINGS",
                               str(source),"/Fe:"+str(binary)]
                else:
                    self.skipTest("No host C++ compiler")
                self.run_ok(command, folder)
                self.run_ok([str(binary)], folder, 10)
                if source.name == "protocol.cpp":
                    self.loopback(binary)

    def test_physical_keyboard_decoder(self):
        jdk = ROOT/".local/input/jdk/bin"
        java, javac = [str(jdk/(name+".exe")) if (jdk/(name+".exe")).exists()
                       else shutil.which(name) for name in ("java","javac")]
        if not javac or not java:
            self.skipTest("No JDK installed")
        with tempfile.TemporaryDirectory() as path:
            self.run_ok([javac,"-encoding","UTF-8","-d",path,str(STUB/"DecoderTest.java"),
                         str(ROOT/"android/hid-ime/src/org/phoneflow/hid/Decoder.java")], path)
            self.run_ok([java,"-cp",path,"DecoderTest"], path)
