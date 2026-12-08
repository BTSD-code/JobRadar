"""Company career sites on SAP SuccessFactors (big hotel chains: Meliá, NH/Minor).

Each site publishes every open job in one Google-Base-style RSS file at
/sitemal.xml (title, full description, link, id, location like "Madrid, ES").
robots.txt allows it (only /services/ is disallowed), so one request per site
per day gets everything. There's no terms page with a scraping clause; we keep
the link to the original posting, as for every source.
"""

from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from typing import Iterator

from jobradar.http import get_text
from jobradar.models import RawPosting
from jobradar.normalize import html_to_text

log = logging.getLogger("jobradar.successfactors")

G = "{http://base.google.com/ns/1.0}"

# (host, company name to show)
SITES = [
    ("careers.melia.com", "Meliá Hotels International"),
    ("euamcareers.minorhotels.com", "Minor Hotels (NH)"),
]


def _location(raw: str) -> tuple[str, str | None]:
    """'Palma de Mallorca, ES' or 'Madrid, ES Spain' -> ('Palma de Mallorca', 'ES')."""
    city, _, rest = (raw or "").partition(",")
    m = re.match(r"\s*([A-Z]{2})\b", rest)
    return city.strip(), (m.group(1) if m else None)


_TITLE_PLACE = re.compile(r"\s*\([^()]*,\s*[A-Z]{2}\b[^()]*\)\s*$")


def clean_title(title: str) -> str:
    """The feeds append the place: 'Cocinero/a (Santa Cruz de Tenerife, ES)' -> 'Cocinero/a'."""
    return _TITLE_PLACE.sub("", title or "").strip() or (title or "")


def parse(host: str, company: str, xml: str) -> Iterator[RawPosting]:
    root = ET.fromstring(xml)
    for item in root.iter("item"):
        def text(tag: str) -> str:
            el = item.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""
        city, country = _location(text(f"{G}location"))
        url = text("link")
        sid = text(f"{G}id") or text("guid") or url
        if not url or not sid:
            continue
        yield RawPosting(
            source=f"successfactors:{host}", source_id=sid, company=company,
            title=clean_title(text("title")), url=url, location=city, country_hint=country,
            description=html_to_text(text("description")),
        )


class SuccessFactors:
    name = "successfactors"

    def __init__(self, sites=SITES, pause: float = 5.0, fetch_text=get_text):
        self.sites, self.pause, self.fetch_text = sites, pause, fetch_text
        self.errors: list[str] = []

    def fetch(self) -> Iterator[RawPosting]:
        for host, company in self.sites:
            try:
                yield from parse(host, company, self.fetch_text(f"https://{host}/sitemal.xml"))
            except Exception as exc:          # one dead site must not stop the rest
                self.errors.append(f"{host}: {exc}")
                log.warning("site %s failed: %s", host, exc)
            time.sleep(self.pause)
