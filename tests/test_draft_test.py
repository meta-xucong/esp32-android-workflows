"""M9.4. Run the real navigation and editor adapters with in-memory device responses."""

import io
import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from threading import Event
from unittest.mock import patch

from phoneflow import draft_test
from phoneflow.__main__ import main, parse_args
from phoneflow.adapters.xhs_live import DraftNotes, Xiaohongshu
from phoneflow.device.android import Android
from phoneflow.device.commands import CommandTimeout, Control, DeviceOffline, Scripted, StopRequested
from phoneflow.device.queue import Foreground
from phoneflow.device.text_input import DRAFT_COMMAND
from phoneflow.device.views import reference
from phoneflow.publishing import TargetUnavailable

ROOT = Path(__file__).resolve().parents[1]
OK = b"Warning: deprecated\r\n.\r\nOK (1 test)\r\n"
SAMPLE_AUTHOR = "示例作者"
TITLE = "湖边的清晨"


def page(xml):
    return ('<hierarchy><node bounds="[0,0][1000,2000]">' + xml + '</node></hierarchy>').encode()


def results(platform):
    if platform == "xhs":
        body = (f'<node text="{TITLE}" bounds="[50,800][350,900]"/>'
                f'<node text="{SAMPLE_AUTHOR}" clickable="true" bounds="[50,950][180,980]"/>'
                '<node text="123" bounds="[360,950][450,980]"/>')
    else:
        body = (f'<node text="{TITLE}" resource-id="id/desc" bounds="[50,800][350,900]"/>'
                f'<node text="{SAMPLE_AUTHOR}" bounds="[50,950][180,980]"/>'
                '<node content-desc="喜欢123" bounds="[360,950][450,980]"/>')
    return page('<node clickable="true" bounds="[0,350][470,990]">' + body + '</node>')


def detail(platform):
    package = draft_test.APPS[platform][1]
    if platform == "xhs":
        body = (f'<node text="{SAMPLE_AUTHOR}" bounds="[10,120][500,210]"/>'
                f'<node text="{TITLE}" bounds="[10,850][500,960]"/>'
                '<node text="说点什么..." bounds="[10,1800][400,1900]"/>')
    else:
        body = (f'<node resource-id="id/title" text="@{SAMPLE_AUTHOR}" bounds="[10,1000][500,1090]"/>'
                f'<node resource-id="id/desc" text="{TITLE}" bounds="[10,1200][500,1300]"/>')
    return page(body.replace('<node ', f'<node package="{package}" ') +
                '<node clickable="true" content-desc="评论 15" bounds="[850,1700][950,1800]"/>')


def panel(platform):
    package = draft_test.APPS[platform][1]
    if platform == "xhs":
        return page('<node class="RecyclerView"><node><node clickable="true" text="示例网友"/>'
                    '<node text="好风景"/><node text="昨天 回复" bounds="[200,900][320,980]"/>'
                    '</node></node>')
    return page('<node class="FrameLayout" content-desc="comment"><node resource-id="id/avatar"/>'
                '<node resource-id="id/title" text="示例网友"/><node resource-id="id/content" text="好风景"/>'
                '<node text="回复" clickable="true" bounds="[200,900][320,980]"/></node>'
                f'<node class="android.widget.EditText" package="{package}" text="留个言" '
                'clickable="true" focused="false" bounds="[10,1800][400,1900]"/>')


def form(platform, kind, hint=None, enabled=False):
    package = draft_test.APPS[platform][1]
    if hint is None:
        hint = "说点什么..." if kind == "comment" else "回复 @示例网友："
    return page(f'<node package="{package}" class="android.widget.EditText" focused="true" '
                f'text="{hint}" bounds="[50,800][900,1000]"/>'
                f'<node package="{package}" class="android.widget.TextView" text="发送" '
                f'enabled="{str(enabled).lower()}" bounds="[800,1050][900,1150]"/>')


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.root / "example.toml"
        self.config.write_text('[device]\ndriver="adb"\nalias="test"\nserial="example"\n', encoding="utf-8")
        self.jar = self.root / "helper.jar"
        self.jar.write_bytes(b"fake")
        self.enterContext(patch("phoneflow.device.text_input.HELPER", self.jar))
        self.enterContext(patch.object(Control, "pause"))
        self.lock = Foreground("example", self.root)
        self.enterContext(patch("phoneflow.draft_test.Foreground", return_value=self.lock))
        self.process = self.enterContext(patch("phoneflow.device.android.Process"))
        # The publication route is never used, even when the exercise fails.
        for name in ("Composer.prepare", "send_point"):
            self.enterContext(patch("phoneflow.adapters.composer." + name, side_effect=AssertionError))

    def scripted(self, platform, kind, *, hint=None, ack=OK, enabled=False):
        responses = [b"", results(platform), b""]
        if platform == "douyin":
            responses.append(b"")
        responses.append(detail(platform))
        if platform == "douyin" or kind == "reply":
            responses.extend((b"", panel(platform)))
        fake = Scripted(*responses, b"", form(platform, kind, hint, enabled), ack)
        self.process.return_value = fake
        return fake

    def run_case(self, platform="xhs", kind="comment", **kwargs):
        if "target_file" not in kwargs:
            kwargs["keyword"] = "湖景"
        record = draft_test.run(self.config, "test", platform=platform, kind=kind, **kwargs)
        self.assertIsNone(self.lock.owner)
        return record

    def test_all_four_live_adapter_paths_stop_at_one_atomic_exercise(self):
        for platform in draft_test.APPS:
            for kind in ("comment", "reply"):
                with self.subTest(platform=platform, kind=kind):
                    fake = self.scripted(platform, kind)
                    result = self.run_case(platform, kind)
                    self.assertEqual(result["status"], "completed", result)
                    self.assertEqual(result["draft"], "cleared")
                    self.assertEqual(fake.calls[-1], ("shell", "-T", DRAFT_COMMAND))
                    self.assertEqual(sum(bool(p) for p in fake.inputs), 1)
                    self.assertEqual(fake.inputs[-1].splitlines(), [b"ZmFrZQ==", draft_test.APPS[platform][1].encode()])
                    self.assertNotIn(("shell", "input tap 850 1100"), fake.calls)
                    self.assertFalse(any("input text" in c[-1] or "KEYCODE_ENTER" in c[-1]
                                         or "#testWrite" in c[-1] for c in fake.calls))
                    self.assertNotIn(SAMPLE_AUTHOR, str(result))

    def test_unknown_clear_or_break_never_sends_a_followup_command(self):
        for ack in (b"FAILURES!!!", b"", b"OK (0 tests)", b"java.lang.IllegalStateException: draft-clear",
                    b"No such test method", DeviceOffline(), StopRequested(), CommandTimeout()):
            with self.subTest(answer=type(ack).__name__):
                fake = self.scripted("xhs", "reply", ack=ack)
                result = self.run_case(kind="reply")
                self.assertNotEqual(result["status"], "completed")
                self.assertEqual(result["draft"], "unknown")
                self.assertEqual(fake.calls[-1], ("shell", "-T", DRAFT_COMMAND))
                self.assertEqual(sum(bool(p) for p in fake.inputs), 1)

    def test_wrong_recipient_and_existing_drafts_are_untouched(self):
        for kind, hint in (("reply", "回复 @示例网友2："), ("comment", "私人草稿")):
            fake = self.scripted("xhs", kind, hint=hint, enabled=True)
            result = self.run_case(kind=kind)
            self.assertEqual(result["draft"], "untouched")
            self.assertFalse(any(fake.inputs))
        fake = self.scripted("douyin", "reply", ack=b"java.lang.IllegalStateException: draft-in-use")
        result = self.run_case("douyin", "reply")
        self.assertEqual((result["draft"], result["error"]), ("untouched", "DraftInUse"))
        self.assertEqual(fake.calls[-1], ("shell", "-T", DRAFT_COMMAND))

    def test_rotating_xhs_hint_and_disabled_send_still_respect_android_draft_check(self):
        self.scripted("xhs", "comment", hint="变化的评论框提示语")
        self.assertEqual(self.run_case()["draft"], "cleared")
        self.scripted("xhs", "comment", hint="私人草稿", ack=b"IllegalStateException: draft-in-use")
        self.assertEqual(self.run_case()["draft"], "untouched")
        self.scripted("xhs", "comment", hint="回复 @其他人：")
        self.assertEqual(self.run_case()["stage"], "editor")

    def test_photo_caption_split_is_verified_but_scroll_remains_diagnostic_only(self):
        target = {"author_name": SAMPLE_AUTHOR, "title": TITLE + " 映着群山倒影的湖面"}
        hidden = detail("xhs").replace(TITLE.encode(), b"")
        body = '<node package="com.xingin.xhs" text="映着群山倒影的湖面" bounds="[10,970][500,1200]"/>'
        split = detail("xhs").replace(b'<node package="com.xingin.xhs" text="' + "说点".encode(),
                                      body.encode() + b'<node package="com.xingin.xhs" text="' + "说点".encode())
        for cls, reads, success in ((DraftNotes, [hidden, b"", split], True),
                                    (DraftNotes, [hidden, b"", hidden], False),
                                    (DraftNotes, [split], True), (Xiaohongshu, [split], True),
                                    (Xiaohongshu, [hidden], False)):
            fake = Scripted(*reads)
            app = cls(Android(fake, Control()), {})
            app.width, app.height = 1000, 2000
            if success:
                self.assertEqual(app.comment_entry(target, None), ((205, 1850), None))
            else:
                with self.assertRaises(TargetUnavailable):
                    app.comment_entry(target, None)
            self.assertEqual(len(fake.calls), len(reads))
            self.assertLessEqual(sum("input swipe" in op[-1] for op in fake.calls), 1)

    def test_target_file_cannot_redirect_a_reply_to_another_post_or_comment(self):
        path = self.root / "target.json"
        ref = reference(SAMPLE_AUTHOR, TITLE)
        args = dict(target=dict(platform="xhs", ref=ref, author_name=SAMPLE_AUTHOR, title=TITLE,
                                keyword="湖景", search_screens=1),
                    comment_ref=dict(id=reference(ref, "示例网友", "好风景"), text="好风景", post_ref=ref))
        path.write_text(json.dumps(args), encoding="utf-8")
        self.scripted("xhs", "reply")
        self.assertEqual(self.run_case(kind="reply", target_file=path)["draft"], "cleared")
        args["comment_ref"]["id"] = "changed"
        path.write_text(json.dumps(args), encoding="utf-8")
        fake = self.scripted("xhs", "reply")
        self.assertEqual(self.run_case(kind="reply", target_file=path)["error"], "TargetUnavailable")
        self.assertFalse(any(fake.inputs))
        args["comment_ref"]["post_ref"] = "wrong"
        path.write_text(json.dumps(args), encoding="utf-8")
        with self.assertRaises(TargetUnavailable):
            self.run_case(kind="reply", target_file=path)

    def test_locate_only_stops_before_opening_or_typing_in_the_editor(self):
        for platform in draft_test.APPS:
            with self.subTest(platform=platform):
                ref = reference(SAMPLE_AUTHOR, TITLE)
                args = dict(target=dict(platform=platform, ref=ref, author_name=SAMPLE_AUTHOR, title=TITLE,
                                        keyword="湖景", search_screens=1),
                            comment_ref=dict(id=reference(ref, "示例网友", "好风景"), text="好风景", post_ref=ref))
                path = self.root / "locate.json"
                path.write_text(json.dumps(args), encoding="utf-8")
                fake = self.scripted(platform, "reply")
                with patch("phoneflow.draft_test.helper_input", side_effect=AssertionError), patch(
                        "phoneflow.draft_test.open_editor", side_effect=AssertionError):
                    result = self.run_case(platform, "reply", target_file=path, locate_only=True)
                self.assertEqual((result["status"], result["stage"], result["draft"]),
                                 ("completed", "located", "untouched"))
                self.assertFalse(any(fake.inputs))
                good = panel(platform)
                other = good.replace("示例网友".encode(), "同文另一人".encode())
                missing = page("")
                pre = [b"", results(platform), b""] + ([b""] if platform == "douyin" else [])
                pre += [detail(platform), b""]
                # The same words from a different comment cannot capture the reply.
                fake = self.process.return_value = Scripted(*pre, other, b"", good)
                with patch("phoneflow.draft_test.open_editor", side_effect=AssertionError):
                    result = self.run_case(platform, "reply", target_file=path, locate_only=True)
                self.assertEqual(result["stage"], "located")
                self.assertEqual(sum("input swipe" in c[-1] for c in fake.calls), 1)
                self.assertFalse(any(fake.inputs))
                fake = self.process.return_value = Scripted(*pre, other, b"", missing, b"", other)
                result = self.run_case(platform, "reply", target_file=path, locate_only=True)
                self.assertEqual((result["stage"], result["error"]), ("entry", "TargetUnavailable"))
                self.assertEqual(sum("input swipe" in c[-1] for c in fake.calls), 2)
                self.assertFalse(any(fake.inputs))

    def test_locate_only_xhs_retries_by_caption_without_switching_post(self):
        title = TITLE + "映着群山"
        ref = reference(SAMPLE_AUTHOR, title)
        path = self.root / "target.json"
        path.write_text(json.dumps(dict(target=dict(platform="xhs", ref=ref, author_name=SAMPLE_AUTHOR,
                                                    title=title, keyword="湖景", search_screens=1),
                                        comment_ref=dict(id=reference(ref, "示例网友", "好风景"),
                                                         text="好风景", post_ref=ref))), encoding="utf-8")
        card = results("xhs").replace(TITLE.encode(), title.encode())
        form = detail("xhs").replace(TITLE.encode(), title.encode())
        fake = self.process.return_value = Scripted(b"", results("xhs"), b"", card, b"", form, b"", panel("xhs"))
        self.assertEqual(self.run_case("xhs", "reply", target_file=path, locate_only=True)["stage"], "located")
        self.assertEqual(sum("xhsdiscover://" in op[-1] for op in fake.calls), 2)
        self.assertFalse(any(fake.inputs))

    def test_locate_only_disallows_keyword_fallback(self):
        with self.assertRaisesRegex(ValueError, "exact saved target"):
            self.run_case(kind="reply", locate_only=True)
        self.process.assert_not_called()

    def test_busy_cancelled_or_missing_jar_never_touches_device(self):
        fake = self.scripted("xhs", "comment")
        with patch.object(self.lock, "try_acquire", return_value=False):
            self.assertEqual(self.run_case()["error"], "DeviceBusy")
        stop = Event()
        stop.set()
        self.assertEqual(self.run_case(stop=stop)["status"], "interrupted")
        self.jar.unlink()
        self.assertEqual(self.run_case()["error"], "InputHelperUnavailable")
        self.assertFalse(fake.calls)

    def test_no_cli_send_or_custom_text_options_and_no_private_output(self):
        argv = ["draft-test", "--platform", "xhs", "--kind", "reply", "--keyword", "湖景"]
        with redirect_stderr(io.StringIO()):
            for args in ([], ["--configured", "--send"], ["--device", "test", "--text", "abc"],
                         ["--configured", "--permit", "permit.json"]):
                with self.assertRaises(SystemExit):
                    parse_args(argv + args)
        self.scripted("xhs", "reply")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(argv + ["--configured", "--config", str(self.config)]), 0)
        self.assertEqual(json.loads(out.getvalue())["draft"], "cleared")
        for private in ("湖景", "好风景", "示例网友", "example"):
            self.assertNotIn(private, out.getvalue())


class JavaTests(unittest.TestCase):
    def test_on_device_algorithm_with_simulated_field(self):
        local = ROOT / ".local/input/jdk/bin"
        javac = shutil.which("javac", path=str(local)) or shutil.which("javac")
        java = shutil.which("java", path=str(local)) or shutil.which("java")
        if not (javac and java):
            self.skipTest("optional JDK 17 unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([javac, "--release", "8", "-encoding", "UTF-8", "-d", tmp,
                            str(ROOT / "android/input/DraftProbe.java"), str(ROOT / "tests/android/DraftProbeTest.java")],
                           check=True, timeout=30, capture_output=True)
            result = subprocess.run([java, "-cp", tmp, "org.phoneflow.input.DraftProbeTest"], timeout=15,
                                    check=True, capture_output=True)
            self.assertIn(b"10 draft state transitions passed", result.stdout)
