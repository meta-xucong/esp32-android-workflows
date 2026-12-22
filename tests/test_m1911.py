import json
import unittest

from phoneflow.assistant import sources


def note(n, parent=None, **values):
    return {"platform": "xhs", "post_ref": "p", "text": f"留言{n}", "id": n,
            "parent_id": parent, "commenter_ref": "private", **values}


def read(*rows):
    return list(sources.public_rows({"rows": rows}, "comment"))[-1]


class Discussion(unittest.TestCase):
    def test_context_in_chronological_order_without_other_comments_or_ids(self):
        result = read(note(0, text="开头"), note(9, 0), note(1, 0), note(0, platform="douyin"),
                      note(1, post_ref="other"), note(2, 1), note(3, 2))
        self.assertEqual(result["parent"], {"text": "留言2"})
        self.assertEqual(result["earlier"], [{"text": "开头"}, {"text": "留言1"}])
        self.assertNotIn("private", json.dumps(result["earlier"]))
        self.assertNotIn("context_issue", result)

    def test_conflicts_duplicates_and_cycles_never_redirect_to_another_author(self):
        for issue, rows in [
            ("ambiguous", [note(0), note(0, text="别人的话"), note(1, 0)]),
            ("cycle", [note(0, 1), note(1, 0)]),
            ("cycle", [note(0, 0)]),
            ("conflict", [note(0, thread_ref=0), note(1, 0, thread_ref=9)]),
            ("missing", [note(0, text="  "), note(1, 0)]),
            ("missing", [note(0), note(1, depth=1, thread_ref=0, reply_to="同名")]),
        ]:
            row = read(*rows)
            self.assertNotIn("parent", row)
            self.assertEqual(row["context_issue"], issue)

    def test_limit_and_missing_grandparent_leave_direct_link_intact(self):
        rows = [note(n, n - 1, text=str(n) * 400) for n in range(8)]
        deep = read(*rows)
        self.assertEqual(len(deep["earlier"]), 3)
        self.assertTrue(deep["earlier"][0]["truncated"])
        self.assertEqual(deep["parent"]["text"], "6" * 400)
        self.assertEqual(deep["context_issue"], "limit")
        partial = read(*rows[-2:])
        self.assertEqual(partial["context_issue"], "missing")
        self.assertEqual(partial["parent"], deep["parent"])

    def test_repeated_identical_data_is_not_ambiguous(self):
        self.assertEqual(read(note(0, likes=1), note(0, likes=3), note(1, 0))["parent"]["text"], "留言0")
        missing = read(note(0), note(0, commenter_ref="another"), note(1, 0))
        self.assertEqual(missing["context_issue"], "ambiguous")
