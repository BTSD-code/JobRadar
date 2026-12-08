"""Bundesagentur für Arbeit (Germany's public employment service) job search API.

Public API with a fixed, published key (X-API-Key: jobboerse-jobsuche; documented
at github.com/bundesAPI/jobsuche-api), no sign-up. /pc/v4/jobs is gone; /pc/v6/jobs
works (probed 2026-11-30). ~22k new postings a day, ~1M live.

We page through jobs first published in the last day (100 per request, 2 s apart,
up to `max_pages`), and count each as still listed for `keep_days` (see ListSource).
The list has no description; we build a short one from the list fields. Fetching
each job's details (/pc/v4/jobdetails/<base64 refnr>) would be one request per job,
so not for now. Terms: open public-sector service; the key is published for public
use. We link to the posting on arbeitsagentur.de.
"""

from __future__ import annotations

import time
from typing import Callable, Iterator
from urllib.parse import quote, urlencode

from jobradar.connectors.pages import ListSource
from jobradar.http import get_json
from jobradar.models import RawPosting

URL = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs?"
HEADERS = {"X-API-Key": "jobboerse-jobsuche"}
JOB_URL = "https://www.arbeitsagentur.de/jobsuche/jobdetail/{}"

COUNTRY = {"DEUTSCHLAND": "DE", "ÖSTERREICH": "AT", "SCHWEIZ": "CH", "NIEDERLANDE": "NL",
           "FRANKREICH": "FR", "LUXEMBURG": "LU", "BELGIEN": "BE", "DÄNEMARK": "DK",
           "POLEN": "PL", "TSCHECHIEN": "CZ", "ITALIEN": "IT", "SPANIEN": "ES"}


def _description(j: dict) -> str:
    parts = []
    berufe = j.get("alleBerufe") or ([j["hauptberuf"]] if j.get("hauptberuf") else [])
    if berufe:
        parts.append("Beruf: " + ", ".join(berufe))
    if j.get("istGeringfuegigeBeschaeftigung"):
        parts.append("Minijob (geringfügige Beschäftigung)")
    start = (j.get("eintrittszeitraum") or {}).get("von")
    if start:
        parts.append(f"Eintritt ab: {start}")
    for key, label in (("vertragsdauer", "Vertragsdauer"), ("verguetungsangabe", "Vergütung")):
        v = j.get(key)
        if v and "KEINE_ANGABE" not in v:
            parts.append(f"{label}: {v.replace('_', ' ').lower()}")
    if j.get("arbeitszeitmodelle"):
        parts.append("Arbeitszeit: " + ", ".join(j["arbeitszeitmodelle"]))
    return "\n".join(parts)


def parse(data: dict) -> Iterator[RawPosting]:
    for j in data.get("ergebnisliste") or data.get("stellenangebote") or []:
        ref = j.get("referenznummer") or j.get("refnr")
        if not ref:
            continue
        loc = (j.get("stellenlokationen") or [{}])[0] if j.get("stellenlokationen") \
            else {"adresse": j.get("arbeitsort") or {}}
        addr = loc.get("adresse") or {}
        city = (addr.get("ort") or "").split(",")[0].strip()
        land = (addr.get("land") or "DEUTSCHLAND").upper()
        yield RawPosting(
            source="bundesagentur", source_id=ref,
            company=j.get("firma") or j.get("arbeitgeber") or "",
            title=j.get("stellenangebotsTitel") or j.get("titel") or j.get("hauptberuf") or "",
            url=j.get("externeUrl") or JOB_URL.format(quote(ref)),
            location=city, country_hint=COUNTRY.get(land),
            posted_at=j.get("datumErsteVeroeffentlichung") or j.get("aktuelleVeroeffentlichungsdatum"),
            description=_description(j),
        )


class Bundesagentur(ListSource):
    name = "bundesagentur"
    keep_days = 14

    def __init__(self, max_pages: int = 100, pause: float = 2.0, days: int = 1,
                 fetch_json: Callable = get_json):
        super().__init__()
        self.max_pages, self.pause, self.days, self.fetch_json = max_pages, pause, days, fetch_json

    def items(self) -> Iterator[RawPosting]:
        for page in range(1, self.max_pages + 1):
            q = {"angebotsart": 1, "veroeffentlichtseit": self.days, "size": 100, "page": page}
            try:
                data = self.fetch_json(URL + urlencode(q), headers=HEADERS)
            except Exception as exc:
                self.errors.append(f"page {page}: {exc}")
                return
            rows = list(parse(data))
            if not rows:
                return
            yield from rows
            time.sleep(self.pause)
