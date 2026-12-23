import json,sqlite3,tempfile,unittest
from pathlib import Path
from phoneflow.presentation import link_output

class Links(unittest.TestCase):
    def test_exact_default_workspace_real_run_and_mock_separation(self):
        with tempfile.TemporaryDirectory() as temp:
            work=Path(temp);folder=work/".local";folder.mkdir();db=sqlite3.connect(folder/"runs.sqlite3")
            db.execute("CREATE TABLE runs(run_id TEXT,workflow TEXT,status TEXT,snapshot TEXT)")
            a,b,c="a"*32,"b"*32,"c"*32
            db.executemany("INSERT INTO runs VALUES(?,?,?,?)",[(a,"xhs_feedback","completed",json.dumps({"mode":"adb"})),(b,"douyin_review","running",json.dumps({"mode":"adb"})),(c,"xhs_feedback","completed",json.dumps({"mode":"mock"}))]);db.commit();db.close()
            out=link_output({"runs":[{"run_id":i} for i in (a,b,c,"fake")]},"history",work,root=work)
            self.assertEqual(out["runs"][0]["console_url"],"http://127.0.0.1:8765/?view=results&platform=xhs&run="+a)
            self.assertEqual(out["runs"][1]["console_url"],"http://127.0.0.1:8765/?view=tasks&platform=douyin&run="+b)
            self.assertNotIn("console_url",out["runs"][2]);self.assertNotIn("console_url",out["runs"][3])
            self.assertNotIn("console_url",link_output({"run_id":a},"quick",work,root=work/"other"))
    def test_assistant_link_bound_to_real_local_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Path(tmp);i="a"*32
            result=link_output({"id":i,"mode":"adb","kind":"comment"},"assistant",w,root=w)
            self.assertEqual(result["console_url"],"http://127.0.0.1:8765/?view=assistant&task="+i)
            self.assertNotIn("console_url",link_output({"id":i,"mode":"mock","kind":"comment"},"assistant",w,root=w))
