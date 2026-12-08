"""Public job-board feeds of company hiring systems: Greenhouse, Lever, Ashby,
Workable, Recruitee, Personio, SmartRecruiters.

Boards come from data/companies.csv and from the companies table (boards that
`jobradar companies probe` found with jobs in Europe). One request per board per
run, except SmartRecruiters (100 postings a page, plus one call per new description).
"""

from __future__ import annotations

import csv
import logging
import sqlite3
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from jobradar.connectors.pages import EUROPE
from jobradar.http import get_json, get_text
from jobradar.models import RawPosting
from jobradar.normalize import detect_country, html_to_text

log = logging.getLogger("jobradar.connectors.ats")


def load_boards(path: Path) -> list[tuple[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return [(row["board"], row["ats"]) for row in csv.DictReader(f)]


def parse_greenhouse(board: str, data: dict) -> Iterator[RawPosting]:
    for j in data.get("jobs", []):
        yield RawPosting(
            source=f"greenhouse:{board}", source_id=str(j["id"]), company=board,
            title=j.get("title", ""), url=j.get("absolute_url", ""),
            location=(j.get("location") or {}).get("name", ""),
            posted_at=j.get("first_published") or j.get("updated_at"),
            description=html_to_text(j.get("content", "")),
        )


def parse_lever(board: str, data: list) -> Iterator[RawPosting]:
    for j in data:
        cats = j.get("categories") or {}
        created = j.get("createdAt")
        posted = (datetime.fromtimestamp(created / 1000, tz=timezone.utc).isoformat()
                  if isinstance(created, (int, float)) else None)
        parts = [j.get("descriptionPlain", "")]
        parts += [html_to_text(l.get("content", "")) for l in j.get("lists", [])]
        parts.append(j.get("additionalPlain") or "")
        workplace = (j.get("workplaceType") or "").lower()
        yield RawPosting(
            source=f"lever:{board}", source_id=str(j["id"]), company=board,
            title=j.get("text", ""), url=j.get("hostedUrl", ""),
            location=cats.get("location") or "", country_hint=j.get("country"),
            posted_at=posted, description="\n".join(p for p in parts if p),
            remote=True if workplace == "remote" else None,
        )


def parse_ashby(board: str, data: dict) -> Iterator[RawPosting]:
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        yield RawPosting(
            source=f"ashby:{board}", source_id=str(j.get("id") or j.get("jobUrl")),
            company=board, title=j.get("title", ""), url=j.get("jobUrl", ""),
            location=j.get("location", ""), country_hint=addr.get("addressCountry"),
            posted_at=j.get("publishedAt"), description=j.get("descriptionPlain", ""),
            remote=j.get("isRemote"),
        )


def _first(*values) -> str:
    return next((str(v) for v in values if v), "")


def parse_workable(board: str, data: dict) -> Iterator[RawPosting]:
    company = data.get("name") or board
    for j in data.get("jobs", []):
        locs = j.get("locations") or [{}]
        loc = next((l for l in locs if not l.get("hidden")), locs[0]) or {}
        city, country = _first(loc.get("city"), j.get("city")), \
            _first(loc.get("countryCode"), loc.get("country"), j.get("country"))
        code = j.get("shortcode") or j.get("code") or j.get("url")
        yield RawPosting(
            source=f"workable:{board}", source_id=str(code), company=company,
            title=j.get("title", ""), url=_first(j.get("url"), j.get("shortlink"),
                                                 f"https://apply.workable.com/{board}/j/{code}/"),
            location=", ".join(x for x in (city, _first(loc.get("region"), j.get("state")),
                                           _first(loc.get("country"), j.get("country"))) if x),
            country_hint=country if len(country) == 2 else None,
            posted_at=j.get("published_on") or j.get("created_at"),
            description=html_to_text(j.get("description") or ""),
            remote=True if j.get("telecommuting") else None,
        )


def parse_recruitee(board: str, data: dict) -> Iterator[RawPosting]:
    for j in data.get("offers", []):
        if j.get("status") not in (None, "published"):
            continue
        parts = [html_to_text(j.get("description") or ""), html_to_text(j.get("requirements") or "")]
        yield RawPosting(
            source=f"recruitee:{board}", source_id=str(j.get("id") or j.get("slug")),
            company=j.get("company_name") or board, title=j.get("title", ""),
            url=j.get("careers_url") or f"https://{board}.recruitee.com/o/{j.get('slug', '')}",
            location=j.get("location") or ", ".join(
                x for x in (j.get("city"), j.get("country")) if x),
            country_hint=(j.get("country_code") or None),
            posted_at=j.get("published_at") or j.get("created_at"),
            description="\n".join(p for p in parts if p),
            remote=True if j.get("remote") else None,
        )


def parse_personio(board: str, xml_text: str, host: str = "jobs.personio.de"
                   ) -> Iterator[RawPosting]:
    """Personio's public XML feed: <workzag-jobs><position>... The feed names offices
    (cities), not countries."""
    root = ET.fromstring(xml_text)
    for pos in root.iter("position"):
        get = lambda tag: (pos.findtext(tag) or "").strip()   # noqa: E731
        pid = get("id")
        if not pid:
            continue
        descs = []
        for d in pos.iter("jobDescription"):
            name, value = (d.findtext("name") or "").strip(), html_to_text(d.findtext("value") or "")
            if value:
                descs.append(f"{name}\n{value}" if name else value)
        offices = [get("office")] + [(o.text or "").strip()
                                     for o in pos.iter("additionalOffice")]
        yield RawPosting(
            source=f"personio:{board}", source_id=pid,
            company=get("subcompany") or board, title=get("name"),
            url=f"https://{board}.{host}/job/{pid}",
            location=" / ".join(o for o in offices if o),
            posted_at=get("createdAt") or None, description="\n\n".join(descs),
        )


def _sr_location(loc: dict) -> str:
    return loc.get("fullLocation") or ", ".join(
        x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)


def parse_smartrecruiters_list(board: str, items: list[dict]) -> Iterator[RawPosting]:
    """SmartRecruiters list entries (no description; see smartrecruiters_detail)."""
    for j in items:
        loc = j.get("location") or {}
        yield RawPosting(
            source=f"smartrecruiters:{board}", source_id=str(j["id"]),
            company=(j.get("company") or {}).get("name") or board, title=j.get("name", ""),
            url=f"https://jobs.smartrecruiters.com/{board}/{j['id']}",
            location=_sr_location(loc), country_hint=(loc.get("country") or None),
            posted_at=j.get("releasedDate"), remote=True if loc.get("remote") else None,
        )


def smartrecruiters_detail(p: RawPosting, data: dict) -> RawPosting:
    sections = ((data.get("jobAd") or {}).get("sections") or {})
    parts = []
    for key in ("jobDescription", "qualifications", "additionalInformation"):
        sec = sections.get(key) or {}
        text = html_to_text(sec.get("text") or "")
        if text:
            parts.append(f"{sec.get('title') or ''}\n{text}".strip())
    p.description = "\n\n".join(parts)
    p.url = data.get("postingUrl") or p.url
    return p


URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{board}?mode=json",
    "lever_eu": "https://api.eu.lever.co/v0/postings/{board}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{board}",
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{board}?details=true",
    "recruitee": "https://{board}.recruitee.com/api/offers/",
    "personio": "https://{board}.jobs.personio.de/xml",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{board}/postings"
                       "?limit=100&offset={offset}",
}
# Lighter URLs for a one-off check of a board (no descriptions).
PROBE_URLS = {**URLS,
              "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
              "workable": "https://apply.workable.com/api/v1/widget/accounts/{board}"}
SR_DETAIL = "https://api.smartrecruiters.com/v1/companies/{board}/postings/{id}"
PARSERS: dict[str, Callable] = {
    "greenhouse": parse_greenhouse, "lever": parse_lever, "lever_eu": parse_lever,
    "ashby": parse_ashby, "workable": parse_workable, "recruitee": parse_recruitee,
}
ATS_NAMES = (*PARSERS, "personio", "smartrecruiters")


def fetch_board(ats: str, board: str, fetch_json=get_json, fetch_text=get_text, *,
                probe: bool = False, max_pages: int = 60) -> list[RawPosting]:
    """Every posting on one board. SmartRecruiters lists 100 per page; its
    descriptions need one more call each (see CompanyBoards)."""
    urls = PROBE_URLS if probe else URLS
    if ats == "personio":
        return list(parse_personio(board, fetch_text(urls[ats].format(board=board))))
    if ats == "smartrecruiters":
        out: list[RawPosting] = []
        for page in range(max_pages):
            data = fetch_json(urls[ats].format(board=board, offset=page * 100))
            items = data.get("content") or []
            out += parse_smartrecruiters_list(board, items)
            if len(items) < 100 or len(out) >= (data.get("totalFound") or 0):
                break
        return out
    return list(PARSERS[ats](board, fetch_json(urls[ats].format(board=board))))


def in_europe(p: RawPosting) -> str | None:
    """The posting's country if it is in Europe (as the matcher sees it), else None."""
    country = detect_country(p.location, p.country_hint)
    return country if country in EUROPE else None


# US jobs are collected but not shown: the matcher only offers
# match.SUPPORTED_COUNTRIES. Kept for a later opt-in (e.g. visa-sponsoring US jobs).
KEEP = EUROPE | {"US"}


def wanted(p: RawPosting) -> bool:
    """Keep postings in the covered countries, the US, or with no recognisable country;
    jobs elsewhere (Asia, Latin America...) nobody can match are dropped."""
    country = detect_country(p.location, p.country_hint)
    return country is None or country in KEEP


class CompanyBoards:
    """Boards from data/companies.csv plus boards the companies table marks active.
    One connector per hiring system (`ats`), so each host is read in its own thread."""

    # New SmartRecruiters descriptions fetched per run (one call each, 0.5 s apart):
    # ~25 minutes a day at most. A big backlog fills over several days, a few per board
    # each day so no board waits behind another.
    SR_DETAILS_PER_BOARD = 100
    SR_DETAILS_PER_RUN = 3000
    PAUSE = {"workable": 3.0}       # Workable refuses fast callers (429)

    def __init__(self, companies_csv: Path | None, pause: float = 0.5, fetch_json=get_json,
                 fetch_text=get_text, ats: str | None = None):
        self.ats = ats
        self.name = f"company_boards:{ats}" if ats else "company_boards"
        boards = load_boards(companies_csv) if companies_csv and companies_csv.is_file() else []
        self.boards = [b for b in boards if ats is None or b[1] == ats]
        self.pause = self.PAUSE.get(ats or "", pause) if pause else pause
        self.sr_details = 0
        self.fetch_json = fetch_json
        self.fetch_text = fetch_text
        self.errors: list[str] = []
        self.known: set[tuple[str, str]] = set()

    def bind(self, conn: sqlite3.Connection) -> None:
        listed = set(self.boards)
        try:
            rows = conn.execute("SELECT slug, ats FROM company_boards WHERE status='active' "
                                "AND (? IS NULL OR ats=?) ORDER BY ats, slug",
                                (self.ats, self.ats)).fetchall()
        except sqlite3.OperationalError:          # database from before the companies table
            rows = []
        self.boards += [(r[0], r[1]) for r in rows if (r[0], r[1]) not in listed]
        self.known = {(r[0], r[1]) for r in conn.execute(
            "SELECT source, source_id FROM posting_sources WHERE source LIKE 'smartrecruiters:%'")}

    def _smartrecruiters(self, board: str) -> Iterator[RawPosting]:
        details = 0
        for p in fetch_board("smartrecruiters", board, self.fetch_json, self.fetch_text):
            if not in_europe(p):
                continue
            if (p.source, p.source_id) not in self.known:
                if details >= self.SR_DETAILS_PER_BOARD or \
                        self.sr_details >= self.SR_DETAILS_PER_RUN:
                    continue                      # the rest tomorrow
                try:
                    smartrecruiters_detail(p, self.fetch_json(
                        SR_DETAIL.format(board=board, id=p.source_id)))
                except Exception as exc:          # keep the posting without a description
                    log.info("smartrecruiters %s/%s detail failed: %s", board, p.source_id, exc)
                details += 1
                self.sr_details += 1
                time.sleep(self.pause)
            yield p

    def fetch(self) -> Iterator[RawPosting]:
        for board, ats in self.boards:
            try:
                if ats == "smartrecruiters":
                    yield from self._smartrecruiters(board)
                else:
                    yield from filter(wanted, fetch_board(ats, board, self.fetch_json,
                                                          self.fetch_text))
            except Exception as exc:  # one dead board must not stop the rest
                self.errors.append(f"{ats}:{board}: {exc}")
                log.warning("board %s:%s failed: %s", ats, board, exc)
            time.sleep(self.pause)
