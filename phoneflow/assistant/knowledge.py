"""Optional M20 boundary. No import, indexing, retrieval service or implicit trust."""

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Query:
    question: str
    scope: str
    at: str


@dataclass(frozen=True)
class Fact:
    value: str
    source: str
    version: str
    conditions: str
    valid_until: str | None = None


@dataclass(frozen=True)
class Answer:
    status: Literal["unavailable", "missing", "conflict", "expired", "confirmed"]
    facts: tuple[Fact, ...] = ()


class Provider(Protocol):
    def lookup(self, query: Query) -> Answer: ...


class Disconnected:
    def lookup(self, query: Query) -> Answer:
        return Answer("unavailable")
