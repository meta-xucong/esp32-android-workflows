"""Exercise the offline packager in scratch directories with no Android dependencies."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from tools import refresh_cast_kit as kit


class Fixture(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stage = self.root / "staging"
        self.stage.mkdir()
        (self.root / kit.FOLDER).mkdir()
        (self.root / kit.APK).write_bytes(b"PKoriginal QR")
        (self.root / kit.SUM).write_text(sha256(b"PKoriginal QR").hexdigest(), "ascii")
        self.ime = kit.FOLDER / "02-键盘.apk"
        (self.root / self.ime).write_bytes(b"keep other apks")
        (self.root / kit.VIEWER).write_bytes(b"original offline")
        index = "".join(sha256((self.root / f).read_bytes()).hexdigest() + "  " + f.name + "\n"
                        for f in [kit.VIEWER, self.ime])
        (self.root / kit.LIST).write_text(index, "utf8")
        with ZipFile(self.root / kit.ARCHIVE, "w") as archive:
            for f in [kit.VIEWER, kit.LIST, self.ime]:
                archive.write(self.root / f, f.as_posix())
        self.before = self.snapshot()
        self.package(b"standard")
        check = patch.object(kit, "signer", return_value=b"same")
        self.signer = check.start()
        self.addCleanup(check.stop)

    def snapshot(self):
        return {f: (self.root / f).read_bytes() for f in
                (kit.APK, kit.SUM, kit.ARCHIVE, kit.LIST, kit.VIEWER, self.ime)}

    def package(self, code):
        with ZipFile(self.stage / kit.APK, "w") as app:
            app.writestr("classes.dex", code)
        data = (self.stage / kit.APK).read_bytes()
        (self.stage / kit.SUM).write_text(sha256(data).hexdigest(), "ascii")


class Product(Fixture):
    def test_one_standard_viewer_and_complete_backup(self):
        backup = kit.publish(self.root, self.stage)
        viewer = kit.artifact(self.stage)
        self.assertEqual(kit.artifact(self.root), viewer)
        self.assertEqual((self.root / kit.VIEWER).read_bytes(), viewer)
        with ZipFile(self.root / kit.ARCHIVE) as data:
            self.assertEqual(data.read(kit.VIEWER.as_posix()), viewer)
            self.assertIn(sha256(viewer).hexdigest().encode(), data.read(kit.LIST.as_posix()))
            self.assertEqual(data.read(self.ime.as_posix()), self.before[self.ime])
        for f, body in self.before.items():
            if f != self.ime:
                self.assertEqual((backup / f).read_bytes(), body)


class Compatibility(Fixture):
    def test_busy_qr_file_rolls_back_all_offline_files(self):
        replace = os.replace
        def fail(source, dest):
            if dest == self.root / kit.SUM:
                raise PermissionError("locked")
            replace(source, dest)
        with patch.object(kit.os, "replace", fail), self.assertRaises(PermissionError):
            kit.publish(self.root, self.stage)
        self.assertEqual(self.snapshot(), self.before)

    def test_independent_keyboard_change_is_preserved(self):
        (self.root / self.ime).write_bytes(b"new keyboard")
        original = self.snapshot()
        with self.assertRaises(ValueError):
            kit.publish(self.root, self.stage)
        self.assertEqual(self.snapshot(), original)


class Counterexamples(Fixture):
    def test_never_publish_exercise_or_mismatched_signer(self):
        self.signer.side_effect = [b"new key", b"old key", b"old key"]
        with self.assertRaisesRegex(ValueError, "签名"):
            kit.publish(self.root, self.stage)
        self.package(b"Lorg/phoneflow/cast/PopupExercise;")
        with self.assertRaisesRegex(ValueError, "弹窗"):
            kit.publish(self.root, self.stage)
        self.assertEqual(self.snapshot(), self.before)

    def test_damaged_staging_file_keeps_all_installers(self):
        (self.stage / kit.SUM).write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            kit.publish(self.root, self.stage)
        self.assertEqual(self.snapshot(), self.before)
