"""Public research capabilities. No publication authority or device imports."""

from collections.abc import Callable
from dataclasses import dataclass

from .adapters import douyin, xhs


@dataclass(frozen=True)
class Source:
    label: str
    workflow: str
    search: Callable
    draft: bool = False


SOURCES = {
    "douyin": Source("抖音", "douyin.yaml", douyin.search, draft=True),
    "xhs": Source("小红书", "xhs.yaml", xhs.search, draft=True),
}


def label(name):
    return SOURCES[name].label if name in SOURCES else name
