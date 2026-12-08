"""Shared base for sources that list job URLs (sitemap, feed, list page) and put the
details on each job page as JobPosting JSON-LD.

Every run: list the current job URLs; yield a bare sighting for each one already
stored (keeps it live, no page fetch); fetch pages only for new ones, newest
first, at most `max_new` per run with a pause between requests. Pages we fetched
and dropped (outside Europe, no job data) go to `skipped_pages` and aren't fetched
again. So a big site is read in full once, spread over several days, then costs a
few dozen requests a day.
"""

from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator

from jobradar.connectors.jsonld import posting_from_page
from jobradar.http import get_text
from jobradar.models import RawPosting
from jobradar.normalize import detect_country

log = logging.getLogger("jobradar.pages")

# Europe as the matcher sees it (match.SUPPORTED_COUNTRIES) plus close
# neighbours some boards file separately. Kept here to avoid importing match.
EUROPE = frozenset(
    "IT DE GB ES FR PT NL BE AT CH IE PL CZ SK HU RO BG GR CY MT HR SI RS SE DK FI NO EE LV "
    "LT LU IS LI MC AD SM".split())


@dataclass
class Listed:
    url: str
    source_id: str
    lastmod: str = ""          # ISO date or datetime, if the listing gives one
    title: str = ""
    company: str = ""
    country: str | None = None  # when the listing already says where


def sitemap_urls(xml: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(url, lastmod) pairs of a urlset, and child sitemap URLs of a sitemapindex."""
    root = ET.fromstring(xml.lstrip())
    urls, children = [], []
    for el in root:
        tag = el.tag.rsplit("}", 1)[-1]
        loc = lastmod = ""
        for c in el:
            t = c.tag.rsplit("}", 1)[-1]
            if t == "loc":
                loc = (c.text or "").strip()
            elif t == "lastmod":
                lastmod = (c.text or "").strip()
        if not loc:
            continue
        (children.append(loc) if tag == "sitemap" else urls.append((loc, lastmod)))
    return urls, children


class PageSource:
    """Subclass and set `name`, then implement `listing()`; override `to_posting`
    when a page has no JSON-LD."""

    name = "pages"
    default_company = ""
    keep_days = 0      # >0: the listing isn't complete (we stop paging early), so count a
                       # stored job as still listed for this many days after first seen

    def __init__(self, max_new: int = 150, pause: float = 4.0, europe_only: bool = True,
                 fetch_text: Callable[[str], str] = get_text):
        self.max_new, self.pause, self.europe_only = max_new, pause, europe_only
        self.fetch_text = fetch_text
        self.errors: list[str] = []
        self.known: set[str] = set()
        self.skipped: set[str] = set()
        self._new_skips: list[tuple[str, str]] = []
        self.recent: set[str] = set()
        self.stats = {"listed": 0, "fetched": 0, "kept": 0, "dropped": 0, "left_for_later": 0}

    # --- to implement ------------------------------------------------------------
    def listing(self) -> Iterable[Listed]:
        raise NotImplementedError

    def to_posting(self, page: str, item: Listed) -> RawPosting | None:
        return posting_from_page(page, source=self.name, source_id=item.source_id,
                                 url=item.url, company=item.company or self.default_company,
                                 title=item.title, country_hint=item.country)

    # --- shared ------------------------------------------------------------------
    def bind(self, conn) -> None:
        self.known = {r[0] for r in conn.execute(
            "SELECT source_id FROM posting_sources WHERE source=?", (self.name,))}
        self.skipped = {r[0] for r in conn.execute(
            "SELECT source_id FROM skipped_pages WHERE source=?", (self.name,))}
        self.recent = recent_ids(conn, self.name, self.keep_days) if self.keep_days else set()

    def _skip(self, sid: str, reason: str) -> None:
        self.skipped.add(sid)
        self.stats["dropped"] += 1
        self._new_skips.append((sid, reason))

    def save(self, conn) -> None:
        """Record dropped pages (called by the pipeline from its writer thread)."""
        conn.executemany("INSERT OR IGNORE INTO skipped_pages (source, source_id, reason)"
                         " VALUES (?,?,?)", [(self.name, s, r) for s, r in self._new_skips])
        self._new_skips = []

    def in_scope(self, p: RawPosting) -> bool:
        if not self.europe_only:
            return True
        c = detect_country(p.location, p.country_hint)
        return c in EUROPE

    def fetch(self) -> Iterator[RawPosting]:
        try:
            items = list(self.listing())
        except Exception as exc:
            self.errors.append(f"listing: {exc}")
            log.warning("%s listing failed: %s", self.name, exc)
            return
        self.stats["listed"] = len(items)
        listed = {it.source_id for it in items}
        for sid in self.recent - listed:
            yield RawPosting(source=self.name, source_id=sid, company="", title="", url="")
        new: dict[str, Listed] = {}
        for it in items:
            if it.source_id in self.known:
                yield RawPosting(source=self.name, source_id=it.source_id,
                                 company=it.company or self.default_company,
                                 title=it.title, url=it.url)
            elif it.source_id not in self.skipped:
                if self.europe_only and it.country and it.country not in EUROPE:
                    self._skip(it.source_id, f"country {it.country}")
                    continue
                new.setdefault(it.source_id, it)
        todo = sorted(new.values(), key=lambda i: i.lastmod, reverse=True)
        self.stats["left_for_later"] = max(0, len(todo) - self.max_new)
        for it in todo[:self.max_new]:
            time.sleep(self.pause)
            try:
                page = self.fetch_text(it.url)
            except Exception as exc:
                code = getattr(exc, "code", None)
                if code in (404, 410):          # taken down since the listing was built
                    self._skip(it.source_id, f"http {code}")
                else:
                    self.errors.append(f"{it.url}: {exc}")
                    if code in (403, 429):      # we're being pushed back: stop for today
                        log.warning("%s: %s on %s, stopping this run", self.name, code, it.url)
                        break
                continue
            self.stats["fetched"] += 1
            p = self.to_posting(page, it)
            if p is None:
                self._skip(it.source_id, "no job data")
                continue
            if not self.in_scope(p):
                self._skip(it.source_id, f"outside Europe: {p.location or p.country_hint}")
                continue
            self.known.add(it.source_id)
            self.stats["kept"] += 1
            yield p
        log.info("%s: %s", self.name, self.stats)


def id_from_url(url: str, pattern: str = r"(\d{4,})") -> str:
    """The last match of `pattern` in the URL path (default: the last long number),
    else the last path segment."""
    path = url.split("?", 1)[0].rstrip("/")
    found = re.findall(pattern, path)
    return found[-1] if found else path.rsplit("/", 1)[-1]


def recent_ids(conn, source: str, days: int) -> set[str]:
    """Ids of this source first seen in the last `days` days."""
    return {r[0] for r in conn.execute(
        "SELECT source_id FROM posting_sources WHERE source=? AND "
        "first_seen >= strftime('%Y-%m-%dT%H:%M:%fZ','now',?)", (source, f"-{int(days)} days"))}


class ListSource:
    """Base for API or list-page sources that give full postings in the listing but
    can't cheaply list everything still open every day (tens of thousands a day): we
    fetch only the newest, and count a posting as still listed for `keep_days` after
    we first saw it (job ads typically run 2-4 weeks), unless the listing shows it
    again. Subclasses set `name` and implement `items()`."""

    name = "list"
    keep_days = 14

    def __init__(self):
        self.errors: list[str] = []
        self.known: set[str] = set()
        self.recent: set[str] = set()

    def items(self) -> Iterator[RawPosting]:
        raise NotImplementedError

    def bind(self, conn) -> None:
        self.known = {r[0] for r in conn.execute(
            "SELECT source_id FROM posting_sources WHERE source=?", (self.name,))}
        self.recent = recent_ids(conn, self.name, self.keep_days)

    def fetch(self) -> Iterator[RawPosting]:
        seen: set[str] = set()
        try:
            for p in self.items():
                if p.source_id in seen:
                    continue
                seen.add(p.source_id)
                self.known.add(p.source_id)
                yield p
        finally:
            for sid in self.recent - seen:
                yield RawPosting(source=self.name, source_id=sid, company="", title="", url="")


def embedded_json(page: str, marker: str):
    """The JSON value assigned right after `marker` in a page's script, e.g.
    window.__PRELOADED_STATE__["app-unifiedResultlist"] = {...}; also handles
    = JSON.parse("...escaped...")."""
    import json
    i = page.find(marker)
    if i < 0:
        return None
    rest = page[i + len(marker):].lstrip(" =\t\n")
    dec = json.JSONDecoder(strict=False)
    if rest.startswith("JSON.parse("):
        inner = rest[len("JSON.parse("):].lstrip()
        inner = re.sub(r"\\x([0-9a-fA-F]{2})", r"\\u00\1", inner)   # JS-only escape
        text, _ = dec.raw_decode(inner)          # the string literal
        return json.loads(text, strict=False)
    value, _ = dec.raw_decode(rest)
    return value


def find_lists(data, keys: set[str]) -> list[list[dict]]:
    """Every list of dicts anywhere in `data` whose first item has all `keys`."""
    found = []
    if isinstance(data, dict):
        for v in data.values():
            found += find_lists(v, keys)
    elif isinstance(data, list):
        if data and isinstance(data[0], dict) and keys <= data[0].keys():
            found.append(data)
        for v in data:
            if isinstance(v, (dict, list)):
                found += find_lists(v, keys)
    return found
