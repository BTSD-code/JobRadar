"""Jobs.ie: Irish job board (StepStone group), ~3,100 live, Ireland only.

List pages sorted by publication date (/jobs?page=N&sort=2; robots.txt disallows
"&page=" but not "?page=", and disallows the RSS feed) embed their results as JSON
(window.__PRELOADED_STATE__["app-unifiedResultlist"]); each job page carries a
JobPosting JSON-LD with the full description. We read list pages until one holds
nothing new, fetch only new job pages, and count a stored job as listed for
`keep_days`. Probed 2026-11-30.

Terms (/about/terms-and-conditions) 4.8.3: no using or removing content "for any
purposes deemed to be in competition with our business activities (as determined
by us at our sole discretion)". No bot clause, no penalty stated.
"""

from __future__ import annotations

import time
from typing import Iterable
from urllib.parse import urljoin

from jobradar.connectors.pages import Listed, PageSource, embedded_json, find_lists

BASE = "https://www.jobs.ie"
FIRST = BASE + "/jobs?sort=2"
LIST = BASE + "/jobs?page={n}&sort=2"     # the site's own template; see JobsIE.max_pages
MARKER = 'window.__PRELOADED_STATE__["app-unifiedResultlist"]'


def list_items(page: str) -> list[dict]:
    data = embedded_json(page, MARKER)
    if data is None:
        raise ValueError("no results JSON on the list page")
    lists = find_lists(data, {"id", "title", "url"})
    return max(lists, key=len) if lists else []


class JobsIE(PageSource):
    name = "jobs.ie"
    keep_days = 21

    # Live test 2026-11-30: /jobs and /jobs?sort=2 load, but every page >= 2 (also the
    # site's own "next" link) stalls and the server resets the HTTP/2 stream for our
    # client, so by default we read only the newest 25, several times a day if needed.
    def __init__(self, max_pages: int = 1, max_new: int = 300, pause: float = 4.0, **kw):
        super().__init__(max_new=max_new, pause=pause, **kw)
        self.max_pages = max_pages

    def listing(self) -> Iterable[Listed]:
        for n in range(1, self.max_pages + 1):
            if n > 1:
                time.sleep(self.pause)
            try:
                items = list_items(self.fetch_text(FIRST if n == 1 else LIST.format(n=n)))
            except Exception as exc:
                if n == 1:
                    raise
                self.errors.append(f"list page {n}: {exc}")
                return
            if not items:
                return
            fresh = 0
            for it in items:
                sid = str(it["id"])
                fresh += sid not in self.known and sid not in self.skipped
                yield Listed(url=urljoin(BASE, it["url"]), source_id=sid,
                             lastmod=str(it.get("datePosted") or ""),
                             title=it.get("title") or "", company=it.get("companyName") or "",
                             country="IE")
            if n > 1 and not fresh:
                return
