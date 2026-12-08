"""Job boards whose sitemap lists every live job page, each page carrying a JobPosting
JSON-LD block. All probed on 2026-11-30 (robots.txt allows the sitemap
and the job pages on every site here). See pages.py for how a run works: the
sitemap re-sights stored jobs, only new pages are fetched, a capped number a day.

Terms, as found:
- Turijobs: terms of use forbid reproducing or distributing site content without
  authorisation; nothing on automated access. robots.txt disallows sorted/paged list
  pages, which we don't touch.
- Gi Group Italy: no terms page found.
- Randstad Italy: no legal/terms page linked from job pages; not found.
- Cerca Lavoro in Hotel (Federalberghi Riccione): no terms page; robots allows all.
We store text only to classify and match, and show our own summary line and the
link to the original, as for every source.
"""

from __future__ import annotations

import html as htmllib
import json
import re
import time
from typing import Iterable

from jobradar.connectors.pages import Listed, PageSource, id_from_url, sitemap_urls
from jobradar.http import get_text
from jobradar.models import RawPosting
from jobradar.normalize import html_to_text


class SitemapSource(PageSource):
    """Configure with class attributes:
    sitemaps     sitemap URLs (an index is followed into its children)
    child        regex a child sitemap URL must match to be followed (index only)
    job_url      regex a job page URL must match
    id_pattern   regex for the id inside the URL (last match wins)
    sort_by_id   ids only go up, so sort new pages by id (else by lastmod)
    keywords     if set, only URLs whose path contains one of these words
    exclude      ...and none of these
    country      ISO-2 for sites that cover one country and leave it out of the JSON-LD
    """

    sitemaps: tuple[str, ...] = ()
    child = r"."
    job_url = r"."
    id_pattern = r"(\d{4,})"
    sort_by_id = False
    keywords: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    country: str | None = None
    sitemap_fetch = None     # set to fetch sitemaps differently from job pages

    def _sitemap(self, url: str, depth: int = 0) -> list[tuple[str, str]]:
        urls, children = sitemap_urls((self.sitemap_fetch or self.fetch_text)(url))
        for child in children:
            if depth < 2 and re.search(self.child, child):
                time.sleep(self.pause)
                urls += self._sitemap(child, depth + 1)
        return urls

    def wanted(self, url: str) -> bool:
        if not re.search(self.job_url, url):
            return False
        if not self.keywords:
            return True
        path = url.split("://", 1)[-1].lower()
        return any(k in path for k in self.keywords) and not any(x in path for x in self.exclude)

    def listing(self) -> Iterable[Listed]:
        seen: set[str] = set()
        for sm in self.sitemaps:
            for url, lastmod in self._sitemap(sm):
                if not self.wanted(url):
                    continue
                sid = id_from_url(url, self.id_pattern)
                if sid in seen:
                    continue
                seen.add(sid)
                key = sid.zfill(12) if self.sort_by_id else lastmod
                yield Listed(url=url, source_id=sid, lastmod=key, country=self.country)


class Turijobs(SitemapSource):
    """Hospitality jobs, mostly Spain and Portugal (~2,500 live). Older offer pages
    carry JobPosting JSON-LD; new ones (checked 2026-11-30) only a breadcrumb, but
    every page has the offer in __NEXT_DATA__ (props.pageProps.offerData.offerDetail)."""
    name = "turijobs"
    sitemaps = ("https://www.turijobs.com/es-es/sitemap/active-offers.xml",)
    job_url = r"/oferta-trabajo/"
    sort_by_id = True

    def __init__(self, max_new: int = 400, pause: float = 3.0, **kw):
        super().__init__(max_new=max_new, pause=pause, **kw)

    def to_posting(self, page: str, item: Listed) -> RawPosting | None:
        return super().to_posting(page, item) or turijobs_next_data(page, item, self.name)


def turijobs_next_data(page: str, item: Listed, source: str = "turijobs") -> RawPosting | None:
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        return None
    try:
        o = json.loads(m.group(1))["props"]["pageProps"]["offerData"]["offerDetail"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(o, dict) or not o.get("title"):
        return None
    loc, comp = o.get("location") or {}, o.get("company") or {}
    feats = [f.get("label") for f in (o.get("features") or {}).values()
             if isinstance(f, dict) and f.get("label")]
    sal = o.get("salary") or {}
    extra = []
    if feats:
        extra.append("Características: " + ", ".join(feats))
    if sal.get("salaryVisible") and (sal.get("salaryMin") or sal.get("salaryMax")):
        extra.append(f"Salario: {sal.get('salaryMin') or ''}-{sal.get('salaryMax') or ''} "
                     f"{sal.get('salaryCurrencySymbol') or ''} {sal.get('salaryTypeLabel') or ''}".strip())
    desc = html_to_text(htmllib.unescape(o.get("description") or ""))
    return RawPosting(
        source=source, source_id=item.source_id,
        company=(comp.get("brandName") or comp.get("enterpriseName") or "").strip(),
        title=htmllib.unescape(o["title"]).strip(), url=item.url,
        location=loc.get("cityName") or loc.get("regionName") or "",
        country_hint=(loc.get("countryISO") or "").upper() or None,
        posted_at=(o.get("publicationDate") or "")[:19] or None,
        description="\n".join([desc] + extra).strip())


class GiGroupIT(SitemapSource):
    """Staffing agency, Italy (~4,400 live; mostly logistics and industry)."""
    name = "gigroup.it"
    default_company = "Gi Group"
    sitemaps = ("https://www.gigroup.it/offerte-sitemap.xml",)
    job_url = r"/offerte-lavoro-dettaglio/"
    sort_by_id = True
    country = "IT"

    def __init__(self, max_new: int = 250, pause: float = 3.0, **kw):
        super().__init__(max_new=max_new, pause=pause, **kw)


class RandstadIT(SitemapSource):
    """Staffing agency, Italy (~5–10k live, all sectors)."""
    name = "randstad.it"
    default_company = "Randstad"
    sitemaps = ("https://www.randstad.it/sitemap.xml",)
    child = r"jobdetails"
    job_url = r"/offerte-lavoro/[^/]+_[0-9a-f-]{20,}/?$"
    id_pattern = r"_([0-9a-f-]{20,})"
    country = "IT"

    def __init__(self, max_new: int = 300, pause: float = 3.0, **kw):
        super().__init__(max_new=max_new, pause=pause, **kw)


class CercoLavoroInHotel(PageSource):
    """Hotel jobs on the Riviera Romagnola, Italy (~100 live, mostly summer season).
    No sitemap: the notice board lists ~20 per page."""
    name = "cercolavoroinhotel"
    default_company = "Hotel"
    LIST = "https://www.cercolavoroinhotel.it/bacheca-annunci?page={n}"
    _LINK = re.compile(r'href="((?:https://www\.cercolavoroinhotel\.it)?/jobs/(\d+)_[^"]*)"')

    def __init__(self, max_pages: int = 10, max_new: int = 100, pause: float = 4.0, **kw):
        super().__init__(max_new=max_new, pause=pause, **kw)
        self.max_pages = max_pages

    def listing(self) -> Iterable[Listed]:
        seen: set[str] = set()
        for n in range(1, self.max_pages + 1):
            if n > 1:
                time.sleep(self.pause)
            found = [(u, i) for u, i in self._LINK.findall(self.fetch_text(self.LIST.format(n=n)))
                     if i not in seen]
            if not found:
                return
            for u, i in found:
                seen.add(i)
                if u.startswith("/"):
                    u = "https://www.cercolavoroinhotel.it" + u
                yield Listed(url=u, source_id=i, lastmod=i.zfill(8), country="IT")


ALL = (Turijobs, GiGroupIT, RandstadIT, CercoLavoroInHotel)
