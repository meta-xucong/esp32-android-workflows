"""M52 release handoff: test only local fixture workspaces and loopback."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
import json
from phoneflow.console import __main__ as desktop
from phoneflow.assistant import records, reply_context, scheduler
from tools.check_materials import check_interfaces

class ReleaseTests(TestCase):
    def test_materials_and_public_assets(self):
        check_interfaces()

    def test_console_reopen_matches_source_work_and_config_not_port(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            with desktop.Desktop(root/"a", [], 0) as server:
                thread=Thread(target=server.serve_forever, daemon=True);thread.start()
                base=f"http://127.0.0.1:{server.server_port}/"
                try:
                    self.assertTrue(desktop.existing_instance(base, desktop.instance_id(root/"a", [])))
                    self.assertFalse(desktop.existing_instance(base, desktop.instance_id(root/"b", [])))
                    self.assertFalse(desktop.existing_instance(base, desktop.instance_id(root/"a", [root/"other.toml"])))
                    with patch.object(desktop,"ROOT",root/"older-install"):
                        self.assertFalse(desktop.existing_instance(base,desktop.instance_id(root/"a",[])))
                finally:
                    server.shutdown();thread.join(3)

    def test_stable_data_directory_config_selection(self):
        with TemporaryDirectory() as tmp:
            work=Path(tmp)
            (work/"config").mkdir()
            a=work/"config/local.toml";a.write_text("",encoding="utf-8")
            b=work/"config/local.B.toml";b.write_text("",encoding="utf-8")
            (work/"config/local.example.toml").write_text("",encoding="utf-8")
            with patch("sys.argv",["phoneflow.console","--work-dir",str(work),"--port","0"]), \
                 patch.object(desktop,"CLIENT",work),patch.object(desktop,"Desktop",side_effect=OSError) as start:
                (work/"index.html").write_text("",encoding="utf-8")
                with self.assertRaises(SystemExit):desktop.main()
            self.assertEqual(start.call_args.args,(work,[a,b],0))

    def test_upgrade_additive_history_and_inactive_legacy_plan(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            records.preferences(root,"remember",{"name":"old","persona":"fixture"})
            with records.database(root,write=True) as db:
                db.execute("DROP TABLE device_ai_bindings");db.execute("PRAGMA user_version=5")
            with scheduler.database(root,True) as db:
                db.execute("INSERT INTO plans(id,spec,resource,enabled,epoch,state) VALUES(?,?,?,?,?,?)",
                           ("old",json.dumps({"kind":"wechat","task":"old-task","name":"legacy plan","mode":"adb","device":"fixture",
                                              "names":["fixture"],"identity":"old",**scheduler.params({}, 1)}),"fixture",1,4,"active"))
                db.execute("INSERT INTO occurrences(id,plan,due,epoch,resource,status) VALUES(?,?,?,?,?,?)",
                           ("prior","old",1,4,"fixture","completed"))
                db.execute("INSERT INTO send_grants(id,plan,occurrence,target,context_revision,status) VALUES(?,?,?,?,?,?)",
                           ("previous","old","prior","fixture","oldrev","unknown"))
            with patch("phoneflow.assistant_worker.launch") as launch:
                with desktop.Desktop(root,[],0):
                    launch.assert_not_called()
                with desktop.Desktop(root,[],0):
                    launch.assert_not_called()
            with scheduler.database(root) as db:
                self.assertEqual(tuple(db.execute("SELECT enabled,epoch FROM plans").fetchone()),(0,5))
                self.assertEqual(db.execute("SELECT status FROM send_grants").fetchone()[0],"unknown")
                self.assertEqual(db.execute("SELECT status FROM occurrences").fetchone()[0],"completed")
            with records.database(root) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],6)
                self.assertEqual(records.profile(db,"old")["persona"],"fixture")
            settings={"_binding":{"stable":True,"device_id":"fixture"},"device":{"reply_profile":"old"}}
            self.assertEqual(reply_context.resolve(root,settings),reply_context.resolve(root,settings))
