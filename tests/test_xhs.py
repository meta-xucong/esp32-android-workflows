"""Synthetic XML for list, detail and public profile extraction."""

import unittest
from unittest.mock import Mock

from phoneflow.adapters import xhs_ui as ui
from phoneflow.adapters.xhs_live import Xiaohongshu
from phoneflow.device.android import Android
from phoneflow.device.commands import Control, Scripted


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
