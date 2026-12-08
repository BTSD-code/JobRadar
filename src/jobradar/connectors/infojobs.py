"""InfoJobs (infojobs.net): Spain's biggest job board, ~58k live, ~5,700 new a day.

The official API needs OAuth app credentials, so we don't use it. The public list
page /ofertas-trabajo (allowed by robots.txt) embeds its results as JSON
(window.__INITIAL_PROPS__), with the full description, so we never open job pages
(those sit behind a DataDome bot check, and /ver-oferta, /*-i.xhtml are disallowed
anyway). We read the newest offers from the last 24 hours, `max_pages` x ~22, one
page every 8 s, and count each as listed for `keep_days`. Links drop the
?applicationOrigin= part (robots-disallowed). Probed 2026-11-30.

Terms: not checked yet (the legal page is on the DataDome side). If the list pages
start returning a bot check we stop for the day and the error shows in source_runs.
"""

from __future__ import annotations

import time
from typing import Callable, Iterator

from jobradar.connectors.pages import ListSource, embedded_json, find_lists
from jobradar.http import get_text
from jobradar.models import RawPosting
from jobradar.normalize import html_to_text

LIST = ("https://www.infojobs.net/ofertas-trabajo?sinceDate=_24_HOURS"
        "&sortBy=PUBLICATION_DATE&page={n}")
MARKER = "window.__INITIAL_PROPS__"


def _s(v) -> str:
    if isinstance(v, dict):
        v = v.get("value") or v.get("name") or v.get("label") or ""
    return str(v or "").strip()


def _salary(o: dict) -> str:
    s = o.get("salary") or {}
    rng = s.get("range") or {}
    if not (rng.get("min") or rng.get("max")):
        return ""
    return (f"Salario: {rng.get('min') or ''}-{rng.get('max') or ''} "
            f"{_s(s.get('currency'))} {_s(s.get('period'))}").strip()


def parse(page: str) -> list[RawPosting]:
    data = embedded_json(page, MARKER)
    if data is None:
        raise ValueError("no results JSON on the page (bot check?)")
    lists = find_lists(data, {"code", "title"})
    offers = max(lists, key=len) if lists else []
    out = []
    for o in offers:
        link = (o.get("link") or "").split("?", 1)[0]
        if link.startswith("//"):
            link = "https:" + link
        if not link:
            continue
        extra = [x for x in (
            f"Contrato: {_s(o.get('contractType'))}" if o.get("contractType") else "",
            f"Jornada: {_s(o.get('workday'))}" if o.get("workday") else "",
            f"Teletrabajo: {_s(o.get('teleworking'))}" if o.get("teleworking") else "",
            _salary(o)) if x]
        tele = _s(o.get("teleworking")).lower()
        out.append(RawPosting(
            source="infojobs", source_id=str(o["code"]),
            company=_s(o.get("companyName")) or _s(o.get("author")),
            title=_s(o.get("title")), url=link, location=_s(o.get("city")),
            country_hint="ES", posted_at=_s(o.get("publishedAt")) or None,
            description="\n".join([html_to_text(_s(o.get("description")))] + extra).strip(),
            # seen 2026-11-30: "Presencial", "Híbrido" (remote-only ones say "teletrabajo")
            remote=True if ("teletrabajo" in tele or "remoto" in tele)
            and "presencial" not in tele and "brido" not in tele else None,
        ))
    return out


class InfoJobs(ListSource):
    name = "infojobs"
    keep_days = 14

    def __init__(self, max_pages: int = 60, pause: float = 8.0,
                 fetch_text: Callable = get_text):
        super().__init__()
        self.max_pages, self.pause, self.fetch_text = max_pages, pause, fetch_text

    def items(self) -> Iterator[RawPosting]:
        for n in range(1, self.max_pages + 1):
            if n > 1:
                time.sleep(self.pause)
            try:
                rows = parse(self.fetch_text(LIST.format(n=n)))
            except Exception as exc:
                self.errors.append(f"page {n}: {exc}")
                return
            if not rows:
                return
            fresh = [r for r in rows if r.source_id not in self.known]
            yield from rows
            if n > 3 and not fresh:          # caught up with yesterday's run
                return
