"""schema.org JobPosting JSON-LD: find it in a job page and turn it into a RawPosting.

Most job boards embed one on every job page (Google for Jobs needs it), so a
connector often only has to find the job URLs (feed, sitemap, list page) and
hand each page to `posting_from_page`.
"""

from __future__ import annotations

import html as htmllib
import json
import re

from jobradar.models import RawPosting
from jobradar.normalize import html_to_text

_LD = re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', re.S | re.I)

# addressCountry sometimes comes as ISO-3 or a name; detect_country handles names.
ISO3 = {
    "AUT": "AT", "BEL": "BE", "BGR": "BG", "CHE": "CH", "CYP": "CY", "CZE": "CZ", "DEU": "DE",
    "DNK": "DK", "ESP": "ES", "EST": "EE", "FIN": "FI", "FRA": "FR", "GBR": "GB", "GRC": "GR",
    "HRV": "HR", "HUN": "HU", "IRL": "IE", "ISL": "IS", "ITA": "IT", "LIE": "LI", "LTU": "LT",
    "LUX": "LU", "LVA": "LV", "MLT": "MT", "NLD": "NL", "NOR": "NO", "POL": "PL", "PRT": "PT",
    "ROU": "RO", "RUS": "RU", "SRB": "RS", "SVK": "SK", "SVN": "SI", "SWE": "SE",
}


def _is_job(d) -> bool:
    t = d.get("@type") if isinstance(d, dict) else None
    return t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t)


def _walk(data):
    if isinstance(data, list):
        for x in data:
            yield from _walk(x)
    elif isinstance(data, dict):
        yield data
        if "@graph" in data:
            yield from _walk(data["@graph"])


def find_job_posting(page: str) -> dict:
    """The first JobPosting JSON-LD object on a page (empty dict if none)."""
    for block in _LD.findall(page or ""):
        block = block.strip()
        try:
            data = json.loads(block)
        except ValueError:
            try:   # some sites leave raw newlines inside strings
                data = json.loads(block, strict=False)
            except ValueError:
                continue
        for d in _walk(data):
            if _is_job(d):
                return d
    return {}


_DMY = re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")


def iso_date(raw: str) -> str | None:
    """datePosted as ISO; some sites write 27-11-2026 or 07/07/2026 (day first)."""
    raw = (raw or "").strip()
    m = _DMY.match(raw)
    if m:
        d, mo, y = (int(x) for x in m.groups())
        return f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= mo <= 12 and 1 <= d <= 31 else None
    return raw or None


def _first(x):
    return x[0] if isinstance(x, list) and x else x


def _text(x) -> str:
    if isinstance(x, dict):
        x = x.get("name") or x.get("@value") or ""
    return htmllib.unescape(str(x or "")).strip()


def place(job: dict) -> tuple[str, str | None]:
    """(city or region, ISO-2 country or None) from jobLocation."""
    loc = _first(job.get("jobLocation")) or {}
    addr = loc.get("address") if isinstance(loc, dict) else None
    addr = _first(addr) or {}
    if isinstance(addr, str):
        return htmllib.unescape(addr).strip(), None
    city = _text(addr.get("addressLocality")) or _text(addr.get("addressRegion"))
    country = _text(addr.get("addressCountry")).upper()
    country = ISO3.get(country, country)
    if len(country) != 2:
        country = None                  # a name: let detect_country read it from location
        name = _text(addr.get("addressCountry"))
        if name and name.lower() not in city.lower():
            city = f"{city}, {name}" if city else name
    return city, country


def is_remote(job: dict) -> bool | None:
    t = job.get("jobLocationType")
    t = " ".join(t) if isinstance(t, list) else str(t or "")
    return True if "TELECOMMUTE" in t.upper() else None


def posting_from_job(job: dict, *, source: str, source_id: str, url: str,
                     company: str = "", title: str = "", country_hint: str | None = None,
                     location: str = "") -> RawPosting:
    org = _first(job.get("hiringOrganization")) or {}
    city, country = place(job)
    desc = html_to_text(_text(job.get("description")))
    extra = []
    for label, key in (("Employment type", "employmentType"),):
        v = job.get(key)
        if v:
            extra.append(f"{label}: {', '.join(v) if isinstance(v, list) else v}")
    if extra:
        desc = (desc + "\n" + "\n".join(extra)).strip()
    return RawPosting(
        source=source, source_id=source_id, company=_text(org) or company,
        title=_text(job.get("title")) or title, url=url,
        location=city or location, country_hint=country or country_hint,
        posted_at=iso_date(_text(job.get("datePosted"))), description=desc,
        remote=is_remote(job),
    )


def posting_from_page(page: str, **kw) -> RawPosting | None:
    job = find_job_posting(page)
    return posting_from_job(job, **kw) if job else None
