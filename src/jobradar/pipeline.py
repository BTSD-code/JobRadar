"""The daily run: every connector, normalized, deduplicated and stored."""

from __future__ import annotations

import logging
import queue
import sqlite3
import threading
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from jobradar.config import Settings
from jobradar.connectors import Connector
from jobradar.connectors.arbeitnow import Arbeitnow
from jobradar.connectors.eslbase import ESLbase
from jobradar.connectors.successfactors import SuccessFactors
from jobradar.connectors.ats import ATS_NAMES, CompanyBoards
from jobradar.connectors.reed import Reed
from jobradar.connectors import sitemaps
from jobradar.connectors.bundesagentur import Bundesagentur
from jobradar.connectors.eslcafe import ESLCafe
from jobradar.connectors.eures import Eures
from jobradar.connectors.infojobs import InfoJobs
from jobradar.connectors.jobsie import JobsIE
from jobradar.connectors.teflcom import TeflCom
from jobradar.models import RawPosting
from jobradar.store import upsert

log = logging.getLogger("jobradar.pipeline")

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"


def default_connectors(settings: Settings, companies_csv: Path = Path("data/companies.csv")
                       ) -> list[Connector]:
    connectors: list[Connector] = []
    # data/companies.csv plus the active boards in the database, one thread per system
    connectors += [CompanyBoards(companies_csv, ats=a) for a in ATS_NAMES]
    if settings.reed_api_key:
        connectors.append(Reed(settings.reed_api_key))
    else:
        log.info("REED_API_KEY not set; skipping Reed")
    connectors.append(Arbeitnow())
    connectors.append(SuccessFactors())
    connectors.append(ESLbase())
    # Added 2026-11-30: teaching, hospitality, EU-wide. Each runs in its own thread.
    connectors += [TeflCom(), ESLCafe(), Bundesagentur(), Eures(), InfoJobs(), JobsIE()]
    connectors += [cls() for cls in sitemaps.ALL]
    return connectors


_DONE = object()


def _drain(c: Connector, out: "queue.Queue") -> None:
    """Worker thread: fetch one source, hand each posting to the writer thread."""
    try:
        for posting in c.fetch():
            out.put((c, posting))
        out.put((c, _DONE))
    except Exception as exc:  # one source failing must not stop the others
        log.error("source %s failed: %r", c.name, exc, exc_info=exc)
        out.put((c, exc))


def run(conn: sqlite3.Connection, connectors: Iterable[Connector] = ()) -> int:
    """Fetch every source at once (each its own thread, each its own host, each with
    its own pauses), so slow page-by-page sources don't add up; this thread does all
    the database writes."""
    run_id = conn.execute("INSERT INTO runs DEFAULT VALUES").lastrowid
    conn.commit()
    log.info("run %s started", run_id)
    connectors = list(connectors)
    counts: dict[str, Counter[str]] = {c.name: Counter() for c in connectors}
    out: queue.Queue = queue.Queue(maxsize=2000)
    for c in connectors:
        if hasattr(c, "bind"):          # connectors that skip pages they already stored
            c.bind(conn)
        threading.Thread(target=_drain, args=(c, out), daemon=True,
                         name=f"fetch-{c.name}").start()
    failures, pending = 0, len(connectors)
    while pending:
        c, item = out.get()
        if isinstance(item, RawPosting):
            counts[c.name][upsert(conn, item)] += 1
            # Commit each posting: an open write would lock the database for
            # other commands run meanwhile.
            conn.commit()
            continue
        pending -= 1
        error = repr(item) if isinstance(item, Exception) else None
        failures += error is not None
        if hasattr(c, "save"):          # e.g. pages fetched and dropped, not to fetch again
            c.save(conn)
        sub_errors = getattr(c, "errors", None)
        if sub_errors and not error:
            error = f"{len(sub_errors)} sub-feeds failed: " + "; ".join(sub_errors[:5])
        n = counts[c.name]
        conn.execute(
            "INSERT INTO source_runs (run_id, source, fetched, new_postings, error) "
            "VALUES (?,?,?,?,?)", (run_id, c.name, sum(n.values()), n["new"], error))
        conn.commit()
        log.info("%s: fetched %d, new %d, merged into existing %d, already seen %d%s",
                 c.name, sum(n.values()), n["new"], n["merged"], n["seen"],
                 f", error: {error}" if error else "")
    status = "failed" if failures else "ok"
    conn.execute(f"UPDATE runs SET status=?, finished_at={NOW} WHERE id=?", (status, run_id))
    conn.commit()
    log.info("run %s finished: %s", run_id, status)
    return run_id


def last_slot(now: datetime, at: str = "03:00") -> datetime:
    """The most recent daily scrape time at or before `now` (both in local time)."""
    hh, mm = (int(x) for x in at.split(":"))
    slot = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return slot if now >= slot else slot - timedelta(days=1)


def scrape_due(conn: sqlite3.Connection, now: datetime | None = None, at: str = "03:00") -> bool:
    """True if no run has started since the last daily slot. So a scheduler that was
    off at 03:00 catches up as soon as it starts, and never runs twice for one slot."""
    now = now or datetime.now().astimezone()
    row = conn.execute("SELECT MAX(started_at) FROM runs").fetchone()
    if not row or not row[0]:
        return True
    last = datetime.fromisoformat(row[0].replace("Z", "+00:00"))
    return last < last_slot(now, at)
