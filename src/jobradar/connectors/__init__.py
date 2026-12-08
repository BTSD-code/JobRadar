"""Connectors turn one source into RawPosting objects.

Each connector has a `name` and a `fetch()` generator. A connector must be
polite: identify itself, stay well under rate limits, and stop early when
it reaches postings it has already seen.
"""

from __future__ import annotations

from typing import Iterator, Protocol

from jobradar.models import RawPosting


class Connector(Protocol):
    name: str

    def fetch(self) -> Iterator[RawPosting]: ...
