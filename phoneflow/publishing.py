"""One local request authorizes one specific side effect, independently of reads."""

import json
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID


class TargetUnavailable(Exception):
    """The requested recipient, post or reply could not be addressed."""


COMMENT_ADDRESS_FIELDS = ("id", "text", "platform", "post_ref", "commenter_name", "commenter_ref",
                          "thread_ref", "depth", "parent_id", "reply_to", "screen", "read_scope")


def comment_address(row):
    return {key: row[key] for key in COMMENT_ADDRESS_FIELDS if key in row}


def comment_addressable(row, target):
    """A readable/draftable public comment is not necessarily a reply target."""
    if (not isinstance(row, dict) or not isinstance(target, dict)
            or not isinstance(target.get("ref"), str) or not target["ref"]
            or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("id", "text"))
            or row.get("read_scope") is not None
            or ("platform" in row and row["platform"] != target.get("platform"))
            or ("post_ref" in row and row["post_ref"] != target["ref"])
            or ("screen" in row and (type(row["screen"]) is not int or row["screen"] < 1))):
        return False
    depth = row.get("depth")
    if depth is None:
        return "depth" not in row  # legacy exact row, not a fabricated null depth
    if type(depth) is not int or depth not in (0, 1):
        return False
    thread = row.get("thread_ref")
    if not isinstance(thread, str) or not thread:
        return False
    return thread == row["id"] if depth == 0 else thread != row["id"]


@dataclass(frozen=True)
class Permit:
    request_id: str
    action: str
    args: dict
    reply: bool = False
    scope: str | None = None

    @classmethod
    def load(cls, path):
        spec = json.loads(path.read_text(encoding="utf-8-sig"))
        return cls(str(UUID(spec["id"])), spec["action"], spec["args"], scope=spec.get("scope"))

    @property
    def fingerprint(self):
        data = json.dumps([self.request_id, self.action, self.args], sort_keys=True)
        return sha256(data.encode()).hexdigest()

    def allows(self, action, args):
        return self.action == action and self.args == args


def unique(points):
    options = list(points)
    if len(options) != 1:
        raise TargetUnavailable
    return options[0]
