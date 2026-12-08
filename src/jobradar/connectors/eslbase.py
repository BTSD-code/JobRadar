"""ESLbase (eslbase.com): English-teaching jobs at language academies.

The site's RSS feed lists current jobs per country (title, link, employer); each
job page carries a JSON-LD JobPosting with the full description. robots.txt only
disallows /wp-admin/. Terms: short extracts with credit are fine; content may not
be republished. We store the text to classify and match, show only our own
summary line and the link to the original, as for every source. A few pages a
day, with pauses.
"""

from __future__ import annotations

import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from typing import Iterator

from jobradar.http import get_text
from jobradar.models import RawPosting
from jobradar.normalize import html_to_text

log = logging.getLogger("jobradar.eslbase")

FEED = "https://www.eslbase.com/?feed=job_feed&job_categories={country}"
# The feed's country categories (slug -> ISO code). A slug the site doesn't have
# just returns an empty feed. Europe-wide since 2026-11-30.
COUNTRIES = {
    "spain": "ES", "italy": "IT", "france": "FR", "germany": "DE", "portugal": "PT",
    "netherlands": "NL", "belgium": "BE", "austria": "AT", "switzerland": "CH",
    "poland": "PL", "czech-republic": "CZ", "slovakia": "SK", "hungary": "HU",
    "romania": "RO", "bulgaria": "BG", "greece": "GR", "cyprus": "CY", "malta": "MT",
    "croatia": "HR", "slovenia": "SI", "serbia": "RS", "ireland": "IE",
    "united-kingdom": "GB", "uk": "GB", "sweden": "SE", "denmark": "DK", "finland": "FI",
    "norway": "NO", "estonia": "EE", "latvia": "LV", "lithuania": "LT", "luxembourg": "LU",
}
DC = "{http://purl.org/dc/elements/1.1/}"


def parse_feed(xml: str) -> list[dict]:
    out = []
    for item in ET.fromstring(xml).iter("item"):
        def text(tag: str) -> str:
            el = item.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""
        out.append({"title": text("title"), "url": text("link"),
                    "company": text(f"{DC}creator"), "posted_at": text("pubDate")})
    return [r for r in out if r["url"]]


def parse_job_page(html: str) -> dict:
    """The JobPosting JSON-LD on a job page (empty dict if none)."""
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for d in data if isinstance(data, list) else data.get("@graph", [data]):
            if isinstance(d, dict) and d.get("@type") == "JobPosting":
                return d
    return {}


def _place(job: dict) -> str:
    loc = job.get("jobLocation") or {}
    loc = loc[0] if isinstance(loc, list) and loc else loc
    addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
    if isinstance(addr, str):
        return addr
    return addr.get("addressLocality") or addr.get("addressRegion") or ""


class ESLbase:
    name = "eslbase"

    def __init__(self, countries=COUNTRIES, pause: float = 3.0, fetch_text=get_text):
        self.countries, self.pause, self.fetch_text = countries, pause, fetch_text
        self.errors: list[str] = []
        self.known: set[str] = set()
        self.per_country: dict[str, int] = {}

    def bind(self, conn) -> None:
        """Job pages already stored aren't fetched again: the feed entry alone
        marks them as still listed."""
        self.known = {r[0] for r in conn.execute(
            "SELECT source_id FROM posting_sources WHERE source=?", (self.name,))}

    def fetch(self) -> Iterator[RawPosting]:
        for slug, code in self.countries.items():
            try:
                rows = parse_feed(self.fetch_text(FEED.format(country=slug)))
            except Exception as exc:
                self.errors.append(f"feed {slug}: {exc}")
                log.warning("feed %s failed: %s", slug, exc)
                continue
            self.per_country[code] = self.per_country.get(code, 0) + len(rows)
            if rows:
                log.info("eslbase %s: %d jobs in feed", slug, len(rows))
            for r in rows:
                source_id = r["url"].rstrip("/").rsplit("/", 1)[-1]
                if source_id in self.known:
                    yield RawPosting(source="eslbase", source_id=source_id,
                                     company=r["company"] or "Language academy",
                                     title=r["title"], url=r["url"], country_hint=code)
                    continue
                time.sleep(self.pause)
                try:
                    job = parse_job_page(self.fetch_text(r["url"]))
                except Exception as exc:
                    self.errors.append(f"{r['url']}: {exc}")
                    continue
                self.known.add(source_id)     # listed under two countries: fetch once
                org = job.get("hiringOrganization") or {}
                company = (org.get("name") if isinstance(org, dict) else "") or r["company"]
                yield RawPosting(
                    source="eslbase", source_id=source_id,
                    company=company or "Language academy", title=job.get("title") or r["title"],
                    url=r["url"], location=_place(job), country_hint=code,
                    posted_at=job.get("datePosted"),
                    description=html_to_text(job.get("description") or ""),
                )
