"""Arbeitnow's free job-board API (Germany, UK, France). No key.

Terms: link back to Arbeitnow on our platform. The feed holds about a week;
we page until we reach postings older than `max_age_days` or `max_pages`.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Iterator

from jobradar.http import get_json
from jobradar.models import RawPosting
from jobradar.normalize import html_to_text

URL = "https://www.arbeitnow.com/api/job-board-api?page={page}"


def parse(data: dict) -> Iterator[RawPosting]:
    for r in data.get("data", []):
        created = r.get("created_at")
        yield RawPosting(
            source="arbeitnow", source_id=r["slug"], company=r.get("company_name", ""),
            title=r.get("title", ""), url=r.get("url", ""), location=r.get("location", ""),
            posted_at=(datetime.fromtimestamp(created, tz=timezone.utc).isoformat()
                       if isinstance(created, (int, float)) else None),
            description=html_to_text(r.get("description", "")), remote=r.get("remote"),
        )


class Arbeitnow:
    name = "arbeitnow"

    def __init__(self, max_pages: int = 60, max_age_days: int = 8, pause: float = 1.5,
                 fetch_json=get_json):
        self.max_pages, self.max_age_days, self.pause = max_pages, max_age_days, pause
        self.fetch_json = fetch_json

    def fetch(self) -> Iterator[RawPosting]:
        cutoff = datetime.now(timezone.utc).timestamp() - self.max_age_days * 86400
        for page in range(1, self.max_pages + 1):
            data = self.fetch_json(URL.format(page=page))
            rows = data.get("data", [])
            if not rows:
                return
            yield from parse(data)
            if min(r.get("created_at", 0) for r in rows) < cutoff:
                return
            time.sleep(self.pause)
