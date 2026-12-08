"""Reed (UK). Free key, HTTP Basic auth with the key as username.

Reed has no date filter, so we search a list of keywords and take the first
pages of each. Keywords come from the profiles we serve.
"""

from __future__ import annotations

import base64
import time
import urllib.parse
from typing import Iterator

from jobradar.http import get_json
from jobradar.models import RawPosting

URL = "https://www.reed.co.uk/api/1.0/search?"
DEFAULT_KEYWORDS = ["marketing", "project manager", "finance director", "cfo", "3d designer",
                    "visa sponsorship"]


def parse(data: dict) -> Iterator[RawPosting]:
    for r in data.get("results", []):
        yield RawPosting(
            source="reed", source_id=str(r["jobId"]), company=r.get("employerName", ""),
            title=r.get("jobTitle", ""), url=r.get("jobUrl", ""),
            location=r.get("locationName", ""), country_hint="GB",
            posted_at=r.get("date"), description=r.get("jobDescription", ""),
        )


class Reed:
    name = "reed"

    def __init__(self, api_key: str, keywords: list[str] | None = None, pages: int = 3,
                 pause: float = 1.0, fetch_json=get_json):
        token = base64.b64encode(f"{api_key}:".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}"}
        self.keywords = keywords or DEFAULT_KEYWORDS
        self.pages, self.pause, self.fetch_json = pages, pause, fetch_json

    def fetch(self) -> Iterator[RawPosting]:
        for kw in self.keywords:
            for page in range(self.pages):
                q = urllib.parse.urlencode({"keywords": kw, "resultsToTake": 100,
                                            "resultsToSkip": page * 100})
                data = self.fetch_json(URL + q, headers=self.headers)
                results = data.get("results", [])
                yield from parse(data)
                time.sleep(self.pause)
                if len(results) < 100:
                    break
