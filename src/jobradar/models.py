"""The common shape every connector returns."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RawPosting:
    source: str              # e.g. "greenhouse:celonis", "reed", "arbeitnow"
    source_id: str           # the source's own id; unique within the source
    company: str
    title: str
    url: str
    location: str = ""
    country_hint: str | None = None   # ISO-2 from structured data, when the source gives one
    posted_at: str | None = None      # ISO 8601
    description: str = ""             # plain text
    remote: bool | None = None
