"""Paired list pages with full titles, prefix collisions and ambiguous targets."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import test_douyin as dy
import test_xhs as xhs
from phoneflow import quality
from phoneflow.adapters.cards import NoteUnavailable
from phoneflow.device.views import reference


def card(platform, title, badge=""):
    if platform == "xhs":
        raw = xhs.card(title, "42")
    else:
        raw = f"""<node clickable="true" bounds="[10,420][480,1200]">
        <node resource-id="app:id/desc" text="{title}" bounds="[20,840][470,930]"/>
        <node text="demo" bounds="[60,970][200,1050]"/>
        <node content-desc="喜欢42" bounds="[320,970][460,1050]"/></node>"""
    return raw.replace("</node>", f'<node text="{badge}"/></node>') if badge else raw


class ReferenceTests(unittest.TestCase):
    def test_six_variants_five_lengths_each_platform(self):
        for platform, driver, cutoff in (("xhs", xhs, 24), ("douyin", dy, 40)):
            for length in (cutoff - 1, cutoff, cutoff + 1, 64, 120):
                prefix = "题" * length
                for variant in ("suffix", "author", "duplicate", "ad", "live", "cut"):
                    with self.subTest(platform=platform, variant=variant, length=length):
                        left = card(platform, prefix + "A")
                        second = {"author": "A", "duplicate": "A", "cut": "…"}.get(variant, "B")
                        badge = {"live": "直播中", "ad": "广告"}.get(variant, "")
                        right = card(platform, prefix + second, badge)
                        if variant == "author":
                            right = right.replace('"demo"', '"demo2"')
                        app, trace = driver.session(b"", xhs.screen(left), b"", xhs.screen(right))
                        items = app.search(None, keyword="sample", screens=2, limit=2)["items"]
                        expected = 1 if variant in {"duplicate", "ad", "live"} else 2
                        self.assertEqual(len(items), expected)
                        self.assertTrue(all(p["ref"].startswith("v2-") for p in items))
                        self.assertEqual(len(trace.calls), 4)

    def test_legacy_read_requires_one_exact_visible_title(self):
        for platform, driver, length in (("douyin", dy, 40), ("xhs", xhs, 24)):
            prefix = "x" * length
            ref = reference("demo", prefix)
            title = prefix + "1"
            wanted = card(platform, title)
            other = card(platform, prefix + "2")
            target = dict(author_name="demo", title=title, ref=ref,
                          keyword="test", search_screens=1, screen=1)
            for page, valid in ((wanted, True), (other, False), (wanted + other, False),
                                (wanted + wanted, False)):
                app, trace = driver.session(b"", xhs.screen(page), b"")
                ctx = SimpleNamespace(item=target, attempt=1)
                if valid:
                    app.select(ctx, ref)
                else:
                    with self.assertRaises(NoteUnavailable):
                        app.select(ctx, ref)
                self.assertEqual(sum("input tap" in c[-1] for c in trace.calls), int(valid))

    def test_ambiguity_never_taps_or_silently_overwrites(self):
        for platform, driver in (("douyin", dy), ("xhs", xhs)):
            row = card(platform, "same")
            page = xhs.screen(row + row)
            app, trace = driver.session(b"", page)
            post, _ = next(app.cards(ET.fromstring(page)))
            self.assertFalse(app.search(None, keyword="x", screens=1, limit=2)["items"])
            self.assertEqual(app.phone.control.metrics["ambiguous_cards"], 1)
            self.assertEqual(len(trace.calls), 2)

    def test_legacy_comment_alias_never_merges_another_post(self):
        first = {"platform": "douyin", "post_ref": "v2-first", "id": "a", "legacy_id": "old"}
        alias = dict(first, id="old", text="same")
        other = dict(first, post_ref="v2-other", text="same")
        self.assertEqual(list(quality.unique_rows([first, alias, other])), [first, other])
        self.assertEqual(list(quality.unique_rows([alias, first, other])), [alias, other])

    def test_cross_version_delta_requires_unambiguous_identity(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        change = root / "sample.json"
        base = {"platform": "xhs", "author_name": "demo", "title": "sample"}
        old = dict(base, ref="v1")
        current = dict(base, ref="v2-one", legacy_ref="v1")
        change.write_text(json.dumps([{**old, "comments": [{"id": "c1", "text": "note"}]}]), "utf8")
        for items, matches in (([current], 1), ([current, dict(current, ref="v2-two")], 0)):
            data = {"items": items, "rows": []}
            result = quality.supplement(data, [change, change])
            self.assertEqual((result["added"], result["unmatched"]), (matches, 1 - matches))
            if matches:
                self.assertEqual(data["rows"][0]["post_ref"], "v2-one")
