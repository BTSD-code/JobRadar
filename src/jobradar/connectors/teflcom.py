"""tefl.com: English-teaching jobs (~100 live, about half in Europe; Spain, Italy, UK lead).

No feed or API. The site's job search is a form post that keeps results in a
session cookie, then shows 10 per page at /job-seeker/?pageNo=N. We search the
Europe and East/Central Europe regions (about 5 + 1 pages a day), re-sight every
listed job from there, and fetch only new job pages; each carries a JobPosting
JSON-LD (country as a name, e.g. "Italy"). Probed 2026-11-30.

Terms (/about-us/terms-and-conditions.html): no clause on scraping or automated
access; the only reuse limit is on their newsletter (C3.2). No robots.txt (404).
We link to the original posting, as for every source.
"""

from __future__ import annotations

import re
import time
from typing import Callable, Iterator
from urllib.parse import urljoin

from jobradar.connectors.pages import Listed, PageSource
from jobradar.http import Session

BASE = "https://www.tefl.com/"
SEARCH = "https://www.tefl.com/TEFL_WORKER/?action=search_jobs"
RESULTS = "https://www.tefl.com/job-seeker/?pageNo={n}"
REGIONS = ("r:1", "r:2")          # Europe, East/Central Europe
MAX_PAGES = 12

_LINK = re.compile(r'href="([^"]*jobpage\.html\?jobId=(\d+)[^"]*)"', re.I)
_PAGES = re.compile(r"Page\s+[\d.]+\s+of\s+(\d+)", re.I)   # "(Page 1.0 of 5)"


def job_links(page: str, base: str) -> list[tuple[str, str]]:
    """(absolute url, jobId) for each job link on a list page, in page order."""
    seen, out = set(), []
    for href, jid in _LINK.findall(page):
        if jid not in seen:
            seen.add(jid)
            out.append((urljoin(base, href.replace("&amp;", "&")), jid))
    return out


def page_count(page: str) -> int:
    m = _PAGES.search(page)
    return int(m.group(1)) if m else 1


def search_form(region: str) -> dict[str, str]:
    return {"keywords": "", "country": region, "jobPostedPeriod": "", "category": "",
            "orgCategory": "", "job_search_action": "GO", "jobsearch_short_action": ""}


class TeflCom(PageSource):
    name = "tefl.com"
    default_company = "Language school"

    def __init__(self, regions=REGIONS, session_factory: Callable[[], Session] = Session,
                 max_new: int = 60, pause: float = 4.0, **kw):
        super().__init__(max_new=max_new, pause=pause, **kw)
        self.regions, self.session_factory = regions, session_factory

    def _region(self, region: str) -> Iterator[Listed]:
        s = self.session_factory()
        first = s.text(SEARCH, search_form(region))
        pages = [first]
        for n in range(2, min(page_count(first), MAX_PAGES) + 1):
            time.sleep(self.pause)
            pages.append(s.text(RESULTS.format(n=n)))
        for i, page in enumerate(pages):
            for url, jid in job_links(page, RESULTS.format(n=i + 1)):
                # jobIds only go up, so they sort as "newest first"
                yield Listed(url=url, source_id=jid, lastmod=jid.zfill(10))

    def listing(self) -> list[Listed]:
        out: list[Listed] = []
        for region in self.regions:
            try:
                out += list(self._region(region))
            except Exception as exc:
                self.errors.append(f"search {region}: {exc}")
            time.sleep(self.pause)
        if not out:                       # search broke: the homepage lists ~60 recent jobs
            home = self.fetch_text(BASE)
            out = [Listed(u, j, j.zfill(10)) for u, j in job_links(home, BASE)]
        return out
