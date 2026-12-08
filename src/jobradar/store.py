"""Write normalized, deduplicated postings to SQLite."""

from __future__ import annotations

import sqlite3
import zlib

from jobradar.models import RawPosting
from jobradar.geo import detect_language
from jobradar.normalize import dedupe_key, detect_country


def compress(text: str) -> bytes:
    return zlib.compress(text.encode("utf-8"), 6)


def decompress(blob: bytes | None) -> str:
    return zlib.decompress(blob).decode("utf-8") if blob else ""


def upsert(conn: sqlite3.Connection, p: RawPosting) -> str:
    """Store one posting. Returns 'new', 'seen' (same source again) or 'merged'
    (a new source for a posting we already had)."""
    sighting = conn.execute(
        "SELECT posting_id FROM posting_sources WHERE source=? AND source_id=?",
        (p.source, p.source_id),
    ).fetchone()
    if sighting:
        conn.execute("UPDATE postings SET last_seen=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                     "WHERE id=?", (sighting[0],))
        return "seen"

    key = dedupe_key(p.company, p.title, p.location)
    row = conn.execute("SELECT id FROM postings WHERE dedupe_key=?", (key,)).fetchone()
    if row:
        posting_id, outcome = row[0], "merged"
        conn.execute("UPDATE postings SET last_seen=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                     "WHERE id=?", (posting_id,))
    else:
        language = detect_language(p.description or p.title)
        cur = conn.execute(
            "INSERT INTO postings (dedupe_key, company, title, location, country, language,"
            " description, url, posted_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (key, p.company, p.title, p.location,
             detect_country(p.location, p.country_hint, language), language,
             compress(p.description) if p.description else None, p.url, p.posted_at),
        )
        posting_id, outcome = cur.lastrowid, "new"
    conn.execute(
        "INSERT OR IGNORE INTO posting_sources (posting_id, source, source_id, url) "
        "VALUES (?,?,?,?)",
        (posting_id, p.source, p.source_id, p.url),
    )
    if p.remote:
        conn.execute(
            "INSERT OR IGNORE INTO classifications (posting_id, field, value, method) "
            "VALUES (?, 'remote', 'yes', 'rule')", (posting_id,))
    return outcome


def refresh_countries(conn: sqlite3.Connection) -> int:
    """Re-detect language and country for postings with no country yet
    (e.g. after the city tables improve). Returns how many got a country."""
    fixed = 0
    rows = conn.execute("SELECT id, title, location, description FROM postings "
                        "WHERE country IS NULL").fetchall()
    for pid, title, location, desc in rows:
        language = detect_language(decompress(desc) if desc else title)
        country = detect_country(location, None, language)
        conn.execute("UPDATE postings SET country=?, language=COALESCE(language, ?) WHERE id=?",
                     (country, language, pid))
        fixed += country is not None
    conn.commit()
    return fixed
