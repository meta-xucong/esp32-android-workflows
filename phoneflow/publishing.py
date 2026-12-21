"""One local request authorizes one specific side effect, independently of reads."""

import json
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID


class TargetUnavailable(Exception):
    """The requested recipient, post or reply could not be addressed."""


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
