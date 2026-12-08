"""The companies database: which employers exist, and which public job boards they run.

Steps, each a `jobradar companies ...` command, each safe to repeat:

  seed      employers already in our postings, plus data/companies.csv boards
  discover  board addresses in the Common Crawl URL index (boards.greenhouse.io/<slug>,
            <slug>.jobs.personio.de, ...): free, no site of the companies is touched
  guess     likely board slugs from the names of employers in our postings
  probe     read each new board once; 'active' if it has jobs in Europe

The daily run then reads every active board (connectors/ats.py).
"""

from __future__ import annotations

import json
import logging
import queue
import re
import socket
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Iterator

from jobradar.connectors import ats
from jobradar.connectors.pages import EUROPE
from jobradar.http import USER_AGENT
from jobradar.normalize import detect_country, normalize_company

log = logging.getLogger("jobradar.companies")

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"


# --- seed from our own postings ---------------------------------------------------

def upsert_company(conn: sqlite3.Connection, name: str, via: str, country: str | None = None,
                   postings: int | None = None) -> int | None:
    norm = normalize_company(name)
    if not norm:
        return None
    conn.execute(
        "INSERT INTO companies (name, norm_name, country, postings, discovered_via) "
        "VALUES (?,?,?,?,?) ON CONFLICT(norm_name) DO UPDATE SET "
        "country=COALESCE(excluded.country, country), "
        "postings=CASE WHEN ? IS NULL THEN postings ELSE excluded.postings END",
        (name, norm, country, postings or 0, via, postings))
    return conn.execute("SELECT id FROM companies WHERE norm_name=?", (norm,)).fetchone()[0]


def seed_from_postings(conn: sqlite3.Connection) -> int:
    """One company per normalized employer name in postings, with its most common
    spelling, its main country and its posting count. Returns companies touched."""
    groups: dict[str, dict] = {}
    for company, country, n in conn.execute(
            "SELECT company, country, COUNT(*) FROM postings GROUP BY company, country"):
        norm = normalize_company(company)
        if not norm:
            continue
        g = groups.setdefault(norm, {"names": Counter(), "countries": Counter()})
        g["names"][company] += n
        if country:
            g["countries"][country] += n
    for g in groups.values():
        name = g["names"].most_common(1)[0][0]
        country = g["countries"].most_common(1)[0][0] if g["countries"] else None
        upsert_company(conn, name, "postings", country, sum(g["names"].values()))
    conn.commit()
    return len(groups)


def add_board(conn: sqlite3.Connection, ats_name: str, slug: str, via: str,
              status: str = "candidate") -> bool:
    cur = conn.execute("INSERT OR IGNORE INTO company_boards (ats, slug, status, discovered_via) "
                       "VALUES (?,?,?,?)", (ats_name, slug, status, via))
    return cur.rowcount > 0


def import_csv(conn: sqlite3.Connection, path: Path) -> int:
    """The hand-made board list, recorded as active (the daily run reads it anyway)."""
    if not path.is_file():
        return 0
    n = sum(add_board(conn, a, b, "csv", "active") for b, a in ats.load_boards(path))
    conn.commit()
    return n


# --- discover boards in the Common Crawl URL index ---------------------------------

CC_INDEXES = "https://index.commoncrawl.org/collinfo.json"
CC_PAUSE = 2.0          # seconds between index requests; the index is shared and often busy

# (ats, index query, regex whose group 1 is the board slug)
SLUG = r"([A-Za-z0-9][A-Za-z0-9_.-]{0,80})"
PATTERNS: list[tuple[str, str, str]] = [
    ("greenhouse", "boards.greenhouse.io/*", rf"^https?://boards\.greenhouse\.io/{SLUG}"),
    ("greenhouse", "job-boards.greenhouse.io/*", rf"^https?://job-boards\.greenhouse\.io/{SLUG}"),
    ("greenhouse", "job-boards.eu.greenhouse.io/*",
     rf"^https?://job-boards\.eu\.greenhouse\.io/{SLUG}"),
    ("lever", "jobs.lever.co/*", rf"^https?://jobs\.lever\.co/{SLUG}"),
    ("lever_eu", "jobs.eu.lever.co/*", rf"^https?://jobs\.eu\.lever\.co/{SLUG}"),
    ("ashby", "jobs.ashbyhq.com/*", rf"^https?://jobs\.ashbyhq\.com/{SLUG}"),
    ("workable", "apply.workable.com/*", rf"^https?://apply\.workable\.com/{SLUG}"),
    ("smartrecruiters", "jobs.smartrecruiters.com/*",
     rf"^https?://jobs\.smartrecruiters\.com/{SLUG}"),
    ("smartrecruiters", "careers.smartrecruiters.com/*",
     rf"^https?://careers\.smartrecruiters\.com/{SLUG}"),
    ("personio", "*.jobs.personio.de", r"^https?://([a-z0-9][a-z0-9-]*)\.jobs\.personio\.de"),
    ("personio", "*.jobs.personio.com", r"^https?://([a-z0-9][a-z0-9-]*)\.jobs\.personio\.com"),
    ("recruitee", "*.recruitee.com", r"^https?://([a-z0-9][a-z0-9-]*)\.recruitee\.com"),
]
# Path segments and subdomains that are the system's own pages, not a company.
NOT_SLUGS = {
    "embed", "api", "j", "v1", "v0", "jobs", "job", "static", "assets", "favicon.ico",
    "robots.txt", "sitemap.xml", "www", "app", "careers", "blog", "help", "support", "status",
    "docs", "partners", "login", "signup", "oneclick-ui", "sr-jobs", "widget", "cdn", "mail",
    "en", "de", "fr", "es", "it", "nl", "pt", "search", "privacy", "terms", "candidates",
}
CASE_SENSITIVE = {"smartrecruiters"}     # its slugs keep their case in links; API ignores it


def slug_from_url(regex: re.Pattern, url: str, ats_name: str) -> str | None:
    m = regex.match(url)
    if not m:
        return None
    slug = m.group(1).rstrip(".")
    slug = slug if ats_name in CASE_SENSITIVE else slug.lower()
    if slug.lower() in NOT_SLUGS or len(slug) < 2:
        return None
    return slug


def _cc_get(url: str, opener=urllib.request.urlopen, tries: int = 5) -> str:
    """One index request; the index answers 503 when busy, so wait longer each time."""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with opener(req, timeout=120) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:                 # "No Captures found"
                return ""
            if exc.code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        wait = 30 * (attempt + 1)
        log.warning("Common Crawl index busy; waiting %ss", wait)
        time.sleep(wait)
    return ""


def latest_crawls(n: int, get: Callable[[str], str] = _cc_get) -> list[str]:
    return [c["id"] for c in json.loads(get(CC_INDEXES))[:n]]


def cc_urls(crawl: str, query: str, get: Callable[[str], str] = _cc_get,
            pause: float = CC_PAUSE, max_pages: int | None = None) -> Iterator[str]:
    """Every captured URL matching the query in one crawl, page by page."""
    base = (f"https://index.commoncrawl.org/{crawl}-index?url={urllib.parse.quote(query, safe='*')}"
            "&output=json&fl=url")
    head = get(base + "&showNumPages=true")
    pages = json.loads(head)["pages"] if head.strip() else 0
    for page in range(min(pages, max_pages or pages)):
        time.sleep(pause)
        for line in get(f"{base}&page={page}").splitlines():
            try:
                yield json.loads(line)["url"]
            except (ValueError, KeyError):
                continue


def discover(conn: sqlite3.Connection, crawls: Iterable[str], only: set[str] | None = None,
             get: Callable[[str], str] = _cc_get, pause: float = CC_PAUSE,
             max_pages: int | None = None) -> Counter:
    """Add every board slug found in the given crawls as a candidate. Returns new
    candidates per system."""
    new: Counter = Counter()
    for crawl in crawls:
        for ats_name, query, pattern in PATTERNS:
            if only and ats_name not in only:
                continue
            regex = re.compile(pattern)
            slugs = {s for u in cc_urls(crawl, query, get, pause, max_pages)
                     if (s := slug_from_url(regex, u, ats_name))}
            added = sum(add_board(conn, ats_name, s, "commoncrawl") for s in slugs)
            conn.commit()
            new[ats_name] += added
            log.debug("%s %s: %d slugs, %d new", crawl, query, len(slugs), added)
            print(f"{crawl} {query}: {len(slugs)} boards, {added} new")
    return new


# --- guess board slugs from employer names -----------------------------------------

GUESS_ATS = ("personio", "recruitee", "workable", "smartrecruiters", "greenhouse", "lever",
             "ashby")


def slug_guesses(name: str) -> list[str]:
    """'Foo Bar GmbH' -> ['foobar', 'foo-bar']; '' for names with no Latin letters."""
    norm = normalize_company(name)
    ascii_ = unicodedata.normalize("NFKD", norm).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_.lower())
    if not words or len("".join(words)) < 3:
        return []
    out = ["".join(words)]
    if len(words) > 1:
        out.append("-".join(words))
    return out


def guess(conn: sqlite3.Connection, min_postings: int = 3,
          systems: Iterable[str] = GUESS_ATS) -> int:
    """Candidates for employers with at least min_postings postings and no board yet."""
    systems = list(systems)
    n = 0
    for (name,) in conn.execute(
            "SELECT name FROM companies c WHERE postings >= ? AND NOT EXISTS "
            "(SELECT 1 FROM company_boards b WHERE b.company_id = c.id AND b.status='active') "
            "ORDER BY postings DESC", (min_postings,)).fetchall():
        for slug in slug_guesses(name):
            n += sum(add_board(conn, a, slug, "guess") for a in systems)
    conn.commit()
    return n


# --- probe: read each board once ----------------------------------------------------

class Dead(Exception):
    """The board doesn't exist (404, unknown subdomain, not a job feed)."""


PROBE_PAUSE = {"workable": 6.0}          # Workable rate-limits hard; others 1 request/s
MAX_REFUSALS = 5          # a system that answers 429 this many times in a row: stop for today
DEFAULT_PAUSE = 1.0


def _probe_get(url: str, as_json: bool, opener=urllib.request.urlopen):
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json" if as_json else "application/xml"})
            with opener(req, timeout=30) as resp:
                body = resp.read().decode(resp.headers.get_content_charset() or "utf-8",
                                          errors="replace")
            return json.loads(body) if as_json else body
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                raise Dead(str(exc.code)) from exc
            if exc.code == 429 and attempt == 0:
                time.sleep(60)
                continue
            raise
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, socket.gaierror):     # unknown subdomain
                raise Dead("no such host") from exc
            raise
        except json.JSONDecodeError as exc:
            raise Dead("not a job feed") from exc


def probe_fetchers(opener=urllib.request.urlopen):
    return (lambda url, **_: _probe_get(url, True, opener),
            lambda url, **_: _probe_get(url, False, opener))


@dataclass
class ProbeResult:
    ats: str
    slug: str
    status: str
    name: str | None = None
    total: int | None = None
    europe: int | None = None
    countries: str | None = None
    error: str | None = None


UNPLACED_SHARE = 0.25      # share of unplaceable jobs that makes a board worth reading


def probe_one(ats_name: str, slug: str, fetch_json, fetch_text) -> ProbeResult:
    try:
        postings = ats.fetch_board(ats_name, slug, fetch_json, fetch_text, probe=True,
                                   max_pages=5)
    except (Dead, ET.ParseError) as exc:
        return ProbeResult(ats_name, slug, "dead", error=str(exc) or type(exc).__name__)
    except Exception as exc:                 # timeouts, 5xx, 429 twice: try again later
        return ProbeResult(ats_name, slug, "candidate", error=repr(exc)[:300])
    placed = [detect_country(p.location, p.country_hint) for p in postings]
    countries = Counter(c for c in placed if c in EUROPE)
    unplaced = sum(c is None for c in placed)
    names = Counter(p.company for p in postings if p.company and p.company != slug)
    # Jobs we can't place ("Remote", "EMEA", blank) may well be in Europe, and the daily
    # run keeps them, so a board where they are a real share counts as active too.
    maybe_europe = unplaced >= max(1, UNPLACED_SHARE * len(postings))
    status = "empty" if not postings else "active" if countries or maybe_europe \
        else "no_europe"
    us = sum(c == "US" for c in placed)
    parts = [f"{c}:{n}" for c, n in countries.most_common()] + \
        ([f"US:{us}"] if us else []) + ([f"?:{unplaced}"] if unplaced else [])
    return ProbeResult(ats_name, slug, status,
                       name=names.most_common(1)[0][0] if names else None,
                       total=len(postings), europe=sum(countries.values()),
                       countries=" ".join(parts) or None)


def save_probe(conn: sqlite3.Connection, r: ProbeResult) -> None:
    company_id = None
    if r.status == "active":
        via = conn.execute("SELECT discovered_via FROM company_boards WHERE ats=? AND slug=?",
                           (r.ats, r.slug)).fetchone()
        top = next((c.split(":")[0] for c in (r.countries or "").split()
                    if not c.startswith("?")), None)
        company_id = upsert_company(conn, r.name or r.slug, via[0] if via else "probe", top)
    conn.execute(
        f"UPDATE company_boards SET status=?, name=COALESCE(?, name), jobs_total=?, "
        f"jobs_europe=?, countries=?, error=?, checked_at={NOW}, "
        f"company_id=COALESCE(?, company_id) WHERE ats=? AND slug=?",
        (r.status, r.name, r.total, r.europe, r.countries, r.error, company_id, r.ats, r.slug))
    conn.commit()


def boards_to_probe(conn: sqlite3.Connection, only: set[str] | None, recheck_days: int | None,
                    limit: int | None, status: str | None = None) -> dict[str, list[str]]:
    """Unchecked candidates first; with recheck_days, also boards last checked longer
    ago than that (active ones may have stopped hiring in Europe, and the reverse).
    With status, every board in that status instead (e.g. no_europe after a rule change)."""
    if status:
        rows = conn.execute("SELECT ats, slug FROM company_boards WHERE status=? "
                            "ORDER BY ats, slug", (status,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT ats, slug FROM company_boards WHERE status != 'dead' "
            "AND (checked_at IS NULL OR (? IS NOT NULL AND checked_at < "
            "strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-' || ? || ' days'))) "
            "ORDER BY checked_at IS NOT NULL, checked_at, ats, slug",
            (recheck_days, recheck_days)).fetchall()
    by_ats: dict[str, list[str]] = {}
    for a, s in rows:
        if a in ats.ATS_NAMES and (not only or a in only):
            if limit is None or len(by_ats.get(a, [])) < limit:
                by_ats.setdefault(a, []).append(s)
    return by_ats


def probe(conn: sqlite3.Connection, only: set[str] | None = None, limit: int | None = None,
          recheck_days: int | None = None, fetchers=None,
          pauses: dict[str, float] | None = None, status: str | None = None) -> Counter:
    """Check boards, one thread per system (each its own host, each at most one
    request a second). `limit` is per system. Returns how many got each status."""
    fetch_json, fetch_text = fetchers or probe_fetchers()
    pauses = {**PROBE_PAUSE, **(pauses or {})}
    work = boards_to_probe(conn, only, recheck_days, limit, status)
    out: queue.Queue = queue.Queue(maxsize=1000)
    done = object()

    def worker(ats_name: str, slugs: list[str]) -> None:
        refusals = 0
        try:
            for slug in slugs:
                r = probe_one(ats_name, slug, fetch_json, fetch_text)
                out.put(r)
                refusals = refusals + 1 if r.error and "429" in r.error else 0
                if refusals >= MAX_REFUSALS:
                    print(f"  {ats_name} keeps refusing (429); stopped it. "
                          f"Try later: jh companies probe --ats {ats_name}")
                    break
                time.sleep(pauses.get(ats_name, DEFAULT_PAUSE))
        finally:
            out.put(done)

    for a, slugs in work.items():
        print(f"probing {len(slugs)} {a} boards")
        threading.Thread(target=worker, args=(a, slugs), daemon=True, name=f"probe-{a}").start()
    counts: Counter = Counter()
    pending, seen = len(work), 0
    while pending:
        r = out.get()
        if r is done:
            pending -= 1
            continue
        save_probe(conn, r)
        counts[r.status] += 1
        seen += 1
        if seen % 200 == 0:
            print(f"  {seen} checked: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return counts


# --- summary ------------------------------------------------------------------------

def stats(conn: sqlite3.Connection) -> str:
    lines = []
    total, with_board = conn.execute(
        "SELECT COUNT(*), SUM(EXISTS (SELECT 1 FROM company_boards b WHERE b.company_id=c.id "
        "AND b.status='active')) FROM companies c").fetchone()
    lines.append(f"Employers known: {total}, of which {with_board or 0} have a job board "
                 "we read daily")
    by_via = conn.execute("SELECT discovered_via, COUNT(*) FROM companies GROUP BY 1 "
                          "ORDER BY 2 DESC").fetchall()
    lines.append("  found via: " + ", ".join(f"{v} {n}" for v, n in by_via))
    unchecked = conn.execute("SELECT COUNT(*) FROM company_boards WHERE checked_at IS NULL"
                             ).fetchone()[0]
    lines.append("")
    lines.append("Job boards per hiring system. candidate = found, not checked yet; active = has "
                 "jobs in Europe (read daily);")
    lines.append("no_europe / empty = has jobs only elsewhere / none; dead = doesn't exist. "
                 "Jobs in Europe as of the last check.")
    if unchecked:
        lines.append(f"{unchecked} boards not checked yet: run `uv run jobradar companies probe`.")
    lines.append(f"{'system':<16}{'candidate':>10}{'active':>8}{'no_europe':>10}"
                 f"{'empty':>7}{'dead':>7}{'EU jobs':>9}")
    for (a,) in conn.execute("SELECT DISTINCT ats FROM company_boards ORDER BY ats"):
        c = dict(conn.execute("SELECT status, COUNT(*) FROM company_boards WHERE ats=? "
                              "GROUP BY status", (a,)).fetchall())
        eu = conn.execute("SELECT COALESCE(SUM(jobs_europe),0) FROM company_boards "
                          "WHERE ats=? AND status='active'", (a,)).fetchone()[0]
        lines.append(f"{a:<16}{c.get('candidate', 0):>10}{c.get('active', 0):>8}"
                     f"{c.get('no_europe', 0):>10}{c.get('empty', 0):>7}{c.get('dead', 0):>7}"
                     f"{eu:>9}")
    countries: Counter = Counter()
    for (cs,) in conn.execute("SELECT countries FROM company_boards WHERE status='active' "
                              "AND countries IS NOT NULL"):
        for part in cs.split():
            c, _, n = part.partition(":")
            countries[c] += int(n or 0)
    unplaced = countries.pop("?", 0)
    countries.pop("US", None)
    us_boards, us_jobs = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(CAST(substr(countries, instr(countries, 'US:') + 3) "
        "AS INTEGER)), 0) FROM company_boards WHERE instr(countries, 'US:') > 0").fetchone()
    if countries:
        lines.append("EU jobs on active boards by country: " + ", ".join(
            f"{c} {n}" for c, n in countries.most_common(15)))
    if unplaced:
        lines.append(f"plus {unplaced} jobs on active boards with no recognisable country "
                     "(Remote, EMEA, blank...)")
    if us_boards:
        lines.append(f"US jobs (collected, not shown): {us_jobs} on {us_boards} boards; the "
                     "daily run reads only the active ones")
    return "\n".join(lines)
