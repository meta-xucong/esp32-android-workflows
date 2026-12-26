import subprocess
import sys
import time
import unittest

from phoneflow.device.bench_native_shell import FixedNativeShell, FIXED
from phoneflow.device.bench_visibility import VisibilityError

# Real pipes and a local fake shell, never a phone; it returns only the fixed
# command and a synthetic independently generated marker.
CHILD=r"""
import sys,re,time
mode=sys.argv[1]
for line in sys.stdin:
    marker=re.search(r'PF_NATIVE_END_[0-9a-f]{16}',line)
    if not marker:sys.exit(9)
    if mode=='slow':time.sleep(.7)
    rows=['ID','Row: synthetic','ID',marker.group(0)]
    if mode=='wrong':rows[-1]='PF_NATIVE_END_bad'
    if mode=='extra':rows.insert(1,'stderr-line')
    if mode=='oversized':rows[1]='x'*3000
    if mode=='partial':sys.stdout.write('ID\n');sys.stdout.flush();sys.exit(0)
    sys.stdout.write('\n'.join(rows)+'\n');sys.stdout.flush()
"""

class ShellTests(unittest.TestCase):
    def shell(self,mode='ok',token=lambda:'0123456789abcdef'):
        def factory(args,**kwargs):
            self.assertEqual(args,['fixture-adb','-t','23','shell','-T'])
            return subprocess.Popen([sys.executable,'-u','-c',CHILD,mode],**kwargs)
        return FixedNativeShell('fixture-adb',23,factory=factory,token=token)
    def test_real_pipe_and_unique_correlation(self):
        ids=iter(('0123456789abcdef','1123456789abcdef'))
        shell=self.shell(token=lambda:next(ids))
        try:
            self.assertEqual(shell.read(1),'ID\nRow: synthetic\nID')
            self.assertEqual(shell.read(1),'ID\nRow: synthetic\nID')
            self.assertEqual(len(shell.used),2)
        finally:shell.close()
        self.assertTrue(shell.closed)
    def test_wrong_extra_partial_oversized_timeout_close(self):
        for mode in ('wrong','extra','partial','oversized','slow'):
            with self.subTest(mode=mode):
                s=self.shell(mode)
                with self.assertRaises(Exception):s.read(.3 if mode=='slow' else 1)
                self.assertTrue(s.closed)
                with self.assertRaises(VisibilityError):s.read(1)
    def test_repeated_nonce_invalidates_no_second_request(self):
        s=self.shell()
        try:
            s.read(1)
            with self.assertRaises(VisibilityError):s.read(1)
            self.assertTrue(s.closed)
        finally:s.close()
    def test_fixed_neutral_only(self):
        self.assertEqual(FIXED,"getprop ro.serialno && content query --uri content://org.phoneflow.benchneutral.state/state && getprop ro.serialno")
        self.assertNotIn("input",FIXED)

if __name__=='__main__':unittest.main()
