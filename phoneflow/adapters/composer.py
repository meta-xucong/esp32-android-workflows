"""Compose a single explicitly addressed comment or reply. No default destination."""

import re

from ..device.text_input import prepare_text, write_in_editor
from ..device.views import centre, label, size
from ..publishing import TargetUnavailable, unique, comment_addressable
from ..runner import Action


def title_matches(title, visible):
    # Verify the entire saved card caption, not just its first twelve chars.
    # A visible title shorter than this evidence cannot authorize a mutation.
    def normalized(value):
        return re.sub(r"\s+", "", value or "").rstrip(".…")
    expected, actual = normalized(title), normalized(visible)
    return bool(expected and actual and actual.startswith(expected))


def editors(tree, package):
    return (node for node in tree.iter("node") if node.get("package") == package
            and node.get("class", "").endswith("EditText") and node.get("focused") == "true")


def reply_target(rows, ref):
    row, name, button = unique(
        (row, name, button) for row, name, button in rows
        if row["id"] == ref["id"] and row["text"] == ref["text"]
    )
    if not name or button is None:
        raise TargetUnavailable
    return centre(button), name


def send_button(tree, package, editor):
    width, _ = size(tree)
    return unique(n for n in tree.iter("node")
                  if n.get("package") == package and label(n) == "发送"
                  and centre(n)[0] > .65 * width
                  and n.get("class", "").endswith(("TextView", "Button"))
                  and abs(centre(n)[1] - centre(editor)[1]) < width * .45)


def send_point(tree, package, text):
    editor = unique(editors(tree, package))
    button = send_button(tree, package, editor)
    if editor.get("text") != text or button.get("enabled") != "true":
        raise TargetUnavailable
    return centre(button)


def open_editor(phone, package, hints, point, *, reply=False, name=None):
    """Open one addressed editor. This function neither types nor returns a submit action."""
    phone.tap(*point)
    phone.pause(.8)
    form = phone.layout()
    editor = unique(editors(form, package))
    hint = label(editor)
    if reply:
        if not name or re.fullmatch(r"回复\s*@?" + re.escape(name) + r"\s*[:：]?", hint) is None:
            raise TargetUnavailable
    elif hints is None:
        # Some apps randomize the hint but disable Send until the editor has text.
        if hint.startswith("回复") or send_button(form, package, editor).get("enabled") != "false":
            raise TargetUnavailable
    elif hint not in hints:
        raise TargetUnavailable
    return editor


class Composer:
    def __init__(self, app, platform, package, hints):
        self.app, self.platform, self.package = app, platform, package
        self.phone, self.hints = app.phone, hints

    def registry(self):
        return {
            self.platform + ".comment": Action(self.comment, device=True, publish=True),
            self.platform + ".reply": Action(self.reply, device=True, publish=True),
        }

    def comment(self, ctx, *, target, text):
        return self.prepare(target, text, None)

    def reply(self, ctx, *, target, text, comment_ref):
        if not comment_addressable(comment_ref, target):
            raise TargetUnavailable
        return self.prepare(target, text, comment_ref)

    def prepare(self, target, text, reply):
        if not isinstance(target, dict) or target.get("platform") != self.platform or not all(
            target.get(k) for k in ("ref", "author_name", "title", "keyword", "search_screens")
        ):
            raise TargetUnavailable
        write = prepare_text(self.phone, self.package, text)
        self.app.address_post(target)
        point, name = self.app.comment_entry(target, reply)
        field = open_editor(self.phone, self.package, self.hints, point, reply=reply is not None, name=name)
        write_in_editor(self.phone, write, field)
        self.phone.pause(.42)
        send_point(self.phone.layout(), self.package, text)
        def dispatch():
            self.phone.require_focus(self.package)
            # A delayed permit or human screen change must not send the old
            # coordinate into a different editor.
            self.phone.tap(*send_point(self.phone.layout(),self.package,text))
        return dispatch
