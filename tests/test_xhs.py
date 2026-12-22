"""Synthetic XML for list, detail and public profile extraction."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree

import yaml

from phoneflow import local, runtime
from phoneflow.notes import render
from phoneflow.adapters import xhs_ui as ui
from phoneflow.adapters.cards import NoteUnavailable
from phoneflow.adapters.xhs_live import Xiaohongshu
from phoneflow.device.android import Android, LayoutUnavailable
from phoneflow.device.commands import CommandTimeout, Control, Scripted


def screen(*children):
    return ('<hierarchy><node bounds="[0,0][1000,2000]">' + "".join(children)
            + '</node></hierarchy>').encode()


def card(title, count, ad=False):
    badge = '<node text="广告"/>' if ad else ""
    return f"""
    <node clickable="true" bounds="[10,300][490,1200]">
      <node text="0:12" bounds="[420,700][470,800]"/>
      <node text="{title}" bounds="[20,820][470,950]"/>
      <node text="demo" clickable="true" bounds="[20,950][210,1030]"/>
      <node text="{count}" bounds="[410,950][470,1030]"/>
      {badge}
    </node>"""


def session(*responses):
    transport = Scripted(*responses)
    phone = Android(transport, Control())
    phone.pause = Mock()
    return Xiaohongshu(phone, {}), transport


class SearchTests(unittest.TestCase):
    def test_recollect_widens_only_the_retry_and_never_falls_back_to_rank(self):
        wanted = screen(card("target", "42"))
        other = screen(card("unrelated", "42"))
        ref = next(ui.cards(ElementTree.fromstring(wanted)))[0]["ref"]
        for attempt, reach, last, taps, reads in ((1, 4, wanted, 0, 2), (2, 4, wanted, 1, 3),
                                                 (2, 3, other, 0, 3), (2, None, wanted, 0, 2)):
            app, trace = session(b"", other, b"", other, b"", last)
            post = dict(keyword="test", ref=ref, screen=1, rank=1, search_screens=2)
            if reach:
                post["recovery_screens"] = reach
            ctx = Mock(item=post, attempt=attempt)
            if taps:
                app.select(ctx, ref)
            else:
                with self.assertRaises(NoteUnavailable):
                    app.select(ctx, ref)
            self.assertEqual(sum("input tap" in c[-1] for c in trace.calls), taps)
            self.assertEqual(sum("uiautomator" in c[-1] for c in trace.calls), reads)
            self.assertEqual(sum("input swipe" in c[-1] for c in trace.calls), reads - 1)

    def test_caption_retry_requires_original_author_and_resets_search(self):
        title = "A public note? The rest stays part of the identity"
        real = card(title, "40")
        other = real.replace('text="demo"', 'text="other"')
        post = next(ui.cards(ElementTree.fromstring(screen(real))))[0]
        post.update(keyword="course", screen=1, search_screens=1)
        ref = post["ref"]
        for shown, hit in ((screen(other), False), (screen(other, real), True)):
            app, trace = session(b"", screen(other), b"", shown, b"")
            with self.assertRaises(NoteUnavailable):
                app.select(Mock(item=post, attempt=1), ref)
            ctx = Mock(item=post, attempt=2)
            if hit:
                app.select(ctx, ref)
            else:
                with self.assertRaises(NoteUnavailable):
                    app.select(ctx, ref)
            starts = [c[-1] for c in trace.calls if "am start" in c[-1]]
            self.assertIn("keyword=course", starts[0])
            self.assertIn("keyword=A%20public%20note", starts[1])
            self.assertEqual(sum("input tap" in c[-1] for c in trace.calls), int(hit))
            self.assertEqual((app.position, app.visible, post["keyword"]), (0, None, "course"))

    def test_unread_repair_starts_with_caption_then_can_use_original_search(self):
        real = card("A public note", "40")
        post = next(ui.cards(ElementTree.fromstring(screen(real))))[0]
        post.update(keyword="course", screen=1, search_screens=1, previously_unread=True)
        app, trace = session(b"", screen(card("different", "41")), b"", screen(real), b"")
        with self.assertRaises(NoteUnavailable):
            app.select(Mock(item=post, attempt=1), post["ref"])
        app.select(Mock(item=post, attempt=2), post["ref"])
        starts = [c[-1] for c in trace.calls if "am start" in c[-1]]
        self.assertIn("keyword=A%20public%20note", starts[0])
        self.assertIn("keyword=course", starts[1])
        self.assertEqual(sum("input tap" in c[-1] for c in trace.calls), 1)

    def test_skip_promoted_and_live_badges_in_text_or_description(self):
        posts = [card("A", "8")]
        for badge in ("广告", "赞助", "直播", "直播中", "正在直播"):
            posts.append(card("B", "200", True).replace("广告", badge))
            posts.append(card("C", "220", True).replace('text="广告"', f'content-desc="{badge}"'))
        app, trace = session(b"", screen(*posts))
        found = app.search(None, keyword="a", screens=1, limit=10)
        self.assertEqual([p["title"] for p in found["items"]], ["A"])
        self.assertEqual(app.phone.control.metrics["ad_badges"], 4)
        self.assertEqual(app.phone.control.metrics["live_badges"], 6)
        self.assertEqual(len(trace.calls), 2)

    def test_bounded_search_deduplicates_excludes_ads_and_ranks(self):
        app, trace = session(b"",
            screen(card("A", "1.2万"), card("B", "2"), card("sponsor", "4万", ad=True)), b"",
            screen(card("B", "2"), card("C", "700"), card("D", "点赞")))
        result = app.search(None, keyword="红 & blue", screens=2, limit=2)
        self.assertEqual([p["title"] for p in result["items"]], ["A", "C"])
        self.assertEqual([p["rank"] for p in result["visits"]], [2, 1])
        self.assertEqual(result["items"][0]["likes"], 12000)
        self.assertNotIn("point", result["items"][0])
        self.assertEqual(len(trace.calls), 4)
        self.assertIn("%E7%BA%A2%20%26%20blue", trace.calls[0][1])
        self.assertIn("swipe", trace.calls[2][1])
        self.assertEqual(sum("uiautomator" in c[-1] for c in trace.calls), 2)

    def test_human_readable_counts(self):
        self.assertEqual(ui.number("1,234"), 1234)
        self.assertEqual(ui.number("3千+"), 3000)
        self.assertIsNone(ui.number("..."))


def thread(name, body):
    return f"""<node>
      <node text="{name}" clickable="true"/>
      <node text="作者"/>
      <node text="{body}"/>
      <node text="今天 北京 回复"/>
      <node text="5"/>
    </node>"""


def panel(*comments):
    return screen('<node class="androidx.recyclerview.widget.RecyclerView">'
                  + "".join(comments) + '</node>')


class ReviewTests(unittest.TestCase):
    def test_verification_stops_gestures_until_explicit_resume(self):
        prompt = screen('<node text="安全验证" package="com.xingin.xhs" bounds="[430,95][570,150]"/>')
        detail = screen('<node text="demo" bounds="[200,50][380,150]"/>',
                        '<node clickable="true" content-desc="评论 0" bounds="[880,1800][990,2000]"/>')
        result_page = screen(card("public", "120"))
        with tempfile.TemporaryDirectory() as temp:
            app, trace = session(b"", result_page, b"", detail, b"", prompt)
            flow = yaml.safe_load((Path(__file__).resolve().parents[1] / "examples/xhs-review.yaml")
                                  .read_text(encoding="utf-8"))
            flow["params"]["screens"] = 1
            first = runtime.execute(Path(temp), snapshot={"flow": flow}, control=app.phone.control,
                                    build_actions=lambda _: {**app.registry(), **local.registry()})
            self.assertEqual((first["status"], first["reason"]), ("interrupted", "XhsVerificationRequired"))
            self.assertEqual((len(trace.calls), app.phone.control.metrics["retries"]), (6, 0))
            app, trace = session(b"", result_page, b"", detail, b"", screen('<node text="小红书号：abc"/>'), b"", b"")
            done = runtime.execute(Path(temp), run_id=first["run_id"], control=app.phone.control,
                                   build_actions=lambda _: {**app.registry(), **local.registry()})
            self.assertEqual((done["status"], done["gaps"]), ("completed", 0))
            self.assertEqual(sum("am start" in c[-1] for c in trace.calls), 1)

    def test_verification_header_is_distinct_from_post_text(self):
        prompt = '<node package="com.xingin.xhs" text="安全验证" bounds="[430,95][570,150]"/>'
        for handler in (lambda xml: list(ui.cards(xml)), lambda xml: ui.detail(xml, "demo"),
                        ui.public_id, lambda xml: list(ui.comments(xml, "r"))):
            with self.assertRaises(ui.XhsVerificationRequired):
                handler(ElementTree.fromstring(screen(prompt)))
            handler(ElementTree.fromstring(screen(prompt.replace("95][570,150", "995][570,1150"))))
            handler(ElementTree.fromstring(screen(prompt.replace("com.xingin.xhs", "other"))))

    def test_empty_detail_recovers_only_once_and_preserves_partial_reads(self):
        for attempt, total, account, rows, retry in [
                (1, 12, None, [], True), (2, 12, None, [], False),
                (1, 0, None, [], False), (1, 12, "known", [], False),
                (1, 12, None, [{"text": "ok"}], False)]:
            with self.subTest(attempt=attempt, total=total, account=account, rows=rows):
                tree = screen(f'<node clickable="true" content-desc="评论 {total}" '
                              'bounds="[880,1800][990,2000]"/>')
                app, commands = session(tree, b"")
                app.select = Mock()
                app.read_profile = Mock(return_value=account)
                app.read_comments = Mock(return_value=rows)
                ctx = Mock(item={"ref": "id", "author_name": "demo"}, attempt=attempt)
                if retry:
                    with self.assertRaises(LayoutUnavailable):
                        app.collect(ctx, "id", 2, True)
                else:
                    note = app.collect(ctx, "id", 2, True)
                    self.assertEqual((note["author_ref"], note["comments"]), (account, rows))
                self.assertEqual(app.missing_ref, "id" if retry else None)
                self.assertEqual(len(commands.calls), 2)

    def test_video_found_on_caption_retry_gets_one_local_pause_not_another_search(self):
        real = card("A public video", "40")
        post = next(ui.cards(ElementTree.fromstring(screen(real))))[0]
        post.update(keyword="course", screen=1, search_screens=1)
        focus = b"mCurrentFocus=Window{window com.xingin.xhs/app.DetailFeedActivity}"
        detail = screen('<node clickable="true" content-desc="作者demo" bounds="[20,1500][260,1600]"/>',
                        '<node clickable="true" content-desc="评论 0" bounds="[880,1800][990,2000]"/>')
        for last in (detail, CommandTimeout()):
            app, trace = session(b"", screen(card("different", "41")), b"", screen(real), b"",
                                 CommandTimeout(), focus, b"", last, b"", b"")
            with self.assertRaises(NoteUnavailable):
                app.collect(Mock(item=post, attempt=1), post["ref"], 1, False)
            ctx = Mock(item=post, attempt=2)
            if isinstance(last, CommandTimeout):
                with self.assertRaises(CommandTimeout):
                    app.collect(ctx, post["ref"], 1, False)
            else:
                self.assertEqual(app.collect(ctx, post["ref"], 1, False)["kind"], "video")
            self.assertEqual(trace.calls.count(("shell", "input tap 420 800")), 1)
            self.assertEqual(sum("am start" in c[-1] for c in trace.calls), 2)

    def test_timeout_on_detail_pauses_only_once_and_never_taps_a_different_window(self):
        detail = screen('<node clickable="true" content-desc="作者demo" bounds="[20,1500][260,1600]"/>',
                        '<node clickable="true" content-desc="评论 0" bounds="[880,1800][990,2000]"/>')
        right = b"mCurrentFocus=Window{window com.xingin.xhs/app.DetailFeedActivity}"
        for focus, expected in ((right, True), (right.replace(b"DetailFeed", b"Search"), False),
                                (right.replace(b"com.xingin.xhs/", b"other/"), False)):
            with self.subTest(focus=focus), tempfile.TemporaryDirectory() as temp:
                app, commands = session(b"", screen(card("route", "120")), b"", CommandTimeout(),
                                        focus, b"", detail, b"", screen('<node text="小红书号：demo"/>'), b"", b"")
                example = Path(__file__).resolve().parents[1] / "examples" / "xhs-review.yaml"
                flow = yaml.safe_load(example.read_text(encoding="utf-8"))
                flow["params"]["screens"] = 1
                result = runtime.execute(Path(temp), snapshot={"flow": flow}, control=app.phone.control,
                                         build_actions=lambda _: {**app.registry(), **local.registry()})
                self.assertEqual(result["recovered"], int(expected))
                self.assertEqual(result["gaps"], int(not expected))
                self.assertEqual(commands.calls.count(("shell", "input tap 420 800")), int(expected))
                self.assertEqual(sum("am start" in c[-1] for c in commands.calls), 1)
                self.assertEqual(app.phone.control.metrics["retries"], 1)
                self.assertEqual(app.phone.control.metrics["screenshots"], 0)

    def test_empty_first_screen_uses_at_most_one_extra_screen_inside_budget(self):
        for total, limit, expected, calls in [(0, 2, 0, 0), (10, 1, 0, 2),
                                              (10, 2, 1, 4), (10, 5, 0, 4)]:
            with self.subTest(total=total, limit=limit):
                second = panel(thread("reader", "text")) if expected else panel()
                app, commands = session(b"", panel(), b"", second)
                app.width, app.height = 1000, 2000
                rows = app.read_comments({"ref": "note"}, (800, 1900), total, False, limit)
                self.assertEqual(len(rows), expected)
                self.assertEqual(len(commands.calls), calls)

    def test_report_cannot_run_code_from_a_comment_or_title(self):
        note = {"title": "<b>text</b>", "comments": [{"text": "<script>unsafe()</script>"}]}
        page = render([note])
        self.assertIn("&lt;b&gt;text&lt;/b&gt;", page)
        self.assertIn("&lt;script&gt;unsafe()&lt;/script&gt;", page)
        self.assertNotIn("<script>", page)

    def test_reply_prompts_are_not_comments(self):
        tree = ElementTree.fromstring(panel(thread("reader", "a visible comment"),
                                             '<node><node text="展开 2 条回复"/></node>'))
        rows = list(ui.comments(tree, "sample"))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["text"], rows[0]["likes"]), ("a visible comment", 5))
        self.assertNotIn("reader", json.dumps(rows))

    def test_note_and_video_preserve_ids_and_remove_screen_overlap(self):
        for video in (True, False):
            with self.subTest(video=video), tempfile.TemporaryDirectory() as temp:
                profile = ('<node clickable="true" content-desc="作者demo" bounds="[20,1500][260,1600]"/>'
                           if video else '<node text="demo" bounds="[200,50][380,150]"/>')
                detail = screen(profile,
                                '<node clickable="true" content-desc="评论 8" bounds="[880,1800][990,2000]"/>',
                                '<node clickable="true" content-desc="点赞 7" bounds="[500,1800][600,2000]"/>')
                app, commands = session(
                    b"", screen(card("route", "100")), b"", detail,
                    b"", screen('<node text="小红书号：001demo"/>'), b"",
                    b"", panel(thread("one", "bridge")),
                    b"", panel(thread("one", "bridge"), thread("two", "route")),
                )
                example = Path(__file__).resolve().parents[1] / "examples" / "xhs-review.yaml"
                flow = yaml.safe_load(example.read_text(encoding="utf-8"))
                flow["params"]["screens"] = 1
                result = runtime.execute(
                    Path(temp), snapshot={"flow": flow}, control=app.phone.control,
                    build_actions=lambda _: {**app.registry(), **local.registry()})
                self.assertEqual(result["status"], "completed", result)
                self.assertEqual((result["rows"], result["comments"], result["gaps"]), (1, 2, 0))
                note = json.loads(Path(result["path"]).read_text(encoding="utf-8"))[0]
                self.assertEqual(note["author_ref"], "001demo")
                self.assertEqual(note["kind"], "video" if video else "note")
                self.assertIn(("shell", "input tap 935 1900"), commands.calls)
                self.assertNotIn(("shell", "input tap 550 1900"), commands.calls)
                self.assertEqual(commands.calls.count(("shell", "input keyevent KEYCODE_BACK")),
                                 3 if video else 2)

    def test_report_explains_empty_and_unavailable_data(self):
        with tempfile.TemporaryDirectory() as temp:
            ctx = Mock(output_dir=Path(temp))
            result = local.report_notes(ctx, items=[{"ref": "a"}, {"ref": "b"}],
                                        notes=[{"ref": "a", "comments": [], "comments_total": 0}])
            notes = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
            self.assertEqual(notes[0]["gaps"], ["author_id_unavailable"])
            self.assertEqual(notes[1]["gaps"], ["not_read"])
