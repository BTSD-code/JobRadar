"""EURES, the EU's job mobility portal (European Commission): vacancies from every
EU/EEA public employment service, ~1.9M live (DE, FR, NL, BE lead; Italy and
Portugal thin).

The portal's own search calls a public JSON API (no key, no session): POST
/eures/api/jv-searchengine/public/jv-search/search. Probed 2026-11-30.
"Last day" alone returns ~300k ads (it counts edits), so we take the most recent
`pages` x 50 per country each run, and count each as still listed for `keep_days`
(see ListSource). Before that, all EURES-flagged ads (employer open to hiring from
other EU countries; ~3k a day) in every country. Otherwise Germany is skipped: its ads come from the Bundesagentur, which we
read directly. europa.eu's robots.txt asks for Crawl-delay: 10, which we keep.

Terms (EURES legal notice, checked 2026-11-30): "Re-use is authorised, provided that
ELA is acknowledged as the source of the material." We link to the ad on EURES
(the jv-details URL opens the ad in a browser).
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Callable, Iterator

from jobradar.connectors.pages import ListSource
from jobradar.http import post_json
from jobradar.models import RawPosting
from jobradar.normalize import html_to_text

SEARCH = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"
JOB_URL = "https://europa.eu/eures/portal/jv-se/jv-details/{}?lang=en"
COUNTRIES = ("fr", "nl", "be", "at", "se", "cz", "es", "ch", "pl", "fi", "no", "it", "pt",
             "ie", "dk", "lu", "sk", "si", "hr", "hu", "ro", "bg", "gr", "cy", "mt", "ee",
             "lv", "lt")


def search_body(country: str, page: int, size: int = 50, flagged: bool = False) -> dict:
    return {"resultsPerPage": size, "page": page, "sortSearch": "MOST_RECENT", "keywords": [],
            "publicationPeriod": "LAST_DAY", "occupationUris": [], "skillUris": [],
            "requiredExperienceCodes": [], "positionScheduleCodes": [], "sectorCodes": [],
            "educationAndQualificationLevelCodes": [], "positionOfferingCodes": [],
            "locationCodes": [country] if country else [],
            "euresFlagCodes": ["WITH"] if flagged else [], "otherBenefitsCodes": [],
            "requiredLanguages": [], "minNumberPost": None, "sessionId": "jobradar"}


def _iso(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None


def parse(data: dict, country: str = "") -> Iterator[RawPosting]:
    for jv in data.get("jvs") or []:
        if not jv.get("id"):
            continue
        title, desc = jv.get("title") or "", jv.get("description") or ""
        if not (title and desc):
            for tr in (jv.get("translations") or {}).values():
                title, desc = title or tr.get("title", ""), desc or tr.get("description", "")
        places = jv.get("locationMap") or {}
        codes = [c for c in places if c]
        cc = country.upper() if country.upper() in codes else (codes[0] if codes else None)
        extra = []
        if jv.get("positionScheduleCodes"):
            extra.append("Schedule: " + ", ".join(jv["positionScheduleCodes"]))
        if jv.get("positionOfferingCode"):
            extra.append("Contract: " + jv["positionOfferingCode"])
        if jv.get("euresFlag"):
            extra.append("EURES: employer open to recruiting from other EU countries")
        if len(codes) > 1:
            extra.append("Countries: " + ", ".join(codes))
        yield RawPosting(
            source="eures", source_id=jv["id"],
            company=((jv.get("employer") or {}).get("name") or "").strip(),
            title=title.strip(), url=JOB_URL.format(jv["id"]), location="",
            country_hint=cc, posted_at=_iso(jv.get("creationDate")),
            # search results carry the full ad text (same length as the detail API),
            # sometimes with HTML links in it
            description="\n".join([html_to_text(desc).strip()] + extra).strip(),
        )


class Eures(ListSource):
    name = "eures"
    keep_days = 14

    def __init__(self, countries=COUNTRIES, pages: int = 4, flagged_pages: int = 20,
                 pause: float = 10.0, post: Callable = post_json):
        super().__init__()
        self.countries, self.pages, self.pause, self.post = countries, pages, pause, post
        self.flagged_pages = flagged_pages

    def _query(self, cc: str, pages: int, flagged: bool) -> Iterator[RawPosting]:
        for page in range(1, pages + 1):
            time.sleep(self.pause)
            try:
                data = self.post(SEARCH, search_body(cc, page, flagged=flagged))
            except Exception as exc:
                self.errors.append(f"{cc or 'flagged'} p{page}: {exc}")
                return
            rows = list(parse(data, cc))
            yield from rows
            if len(rows) < 50:
                return

    def items(self) -> Iterator[RawPosting]:
        # First, every country (Germany too): ads whose employer ticked "open to
        # recruiting from other EU countries" (EURES flag; ~3k a day, ~1% of ads).
        yield from self._query("", self.flagged_pages, flagged=True)
        for cc in self.countries:
            yield from self._query(cc, self.pages, flagged=False)
