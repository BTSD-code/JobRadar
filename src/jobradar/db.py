"""SQLite schema and connection helpers.

Postings are stored once and shared across profiles. A posting can be seen on
several sources; posting_sources records each sighting. Classifications are
one row per (posting, field) so labels from rules, the LLM and hand-checks
can sit side by side and be compared.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1
BUSY_TIMEOUT = 60      # seconds to wait for another process's write before 'database is locked'

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY,
    started_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'ok', 'failed')),
    note        TEXT
);

-- One row per source per run, so a broken connector shows up as a drop to zero.
CREATE TABLE IF NOT EXISTS source_runs (
    run_id        INTEGER NOT NULL REFERENCES runs(id),
    source        TEXT NOT NULL,
    fetched       INTEGER NOT NULL DEFAULT 0,
    new_postings  INTEGER NOT NULL DEFAULT 0,
    error         TEXT,
    PRIMARY KEY (run_id, source)
);

CREATE TABLE IF NOT EXISTS postings (
    id           INTEGER PRIMARY KEY,
    dedupe_key   TEXT NOT NULL UNIQUE,   -- hash of normalized company, title, city
    company      TEXT NOT NULL,
    title        TEXT NOT NULL,
    location     TEXT,
    country      TEXT,                   -- ISO 3166-1 alpha-2, e.g. IT, DE, GB, ES, FR
    language     TEXT,                   -- detected posting language, ISO 639-1
    description  BLOB,                   -- zlib-compressed text; kept indefinitely by default
    url          TEXT NOT NULL,          -- earliest URL seen; we link, never republish
    posted_at    TEXT,
    first_seen   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_seen    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_postings_first_seen ON postings(first_seen);
CREATE INDEX IF NOT EXISTS idx_postings_country ON postings(country);

CREATE TABLE IF NOT EXISTS posting_sources (
    posting_id  INTEGER NOT NULL REFERENCES postings(id),
    source      TEXT NOT NULL,
    source_id   TEXT NOT NULL,           -- the source's own id or URL
    url         TEXT NOT NULL,
    first_seen  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (source, source_id)
);

-- field examples: role_family, seniority, languages_required, remote,
-- immigration_support (yes / no / not_mentioned), salary_min, scam_flag
CREATE TABLE IF NOT EXISTS classifications (
    posting_id      INTEGER NOT NULL REFERENCES postings(id),
    field           TEXT NOT NULL,
    value           TEXT NOT NULL,
    confidence      REAL,
    method          TEXT NOT NULL CHECK (method IN ('rule', 'llm', 'model', 'human')),
    model           TEXT,
    prompt_version  TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (posting_id, field, method)
);

-- Job pages a connector fetched and dropped (outside Europe, no job data), so the
-- next run doesn't fetch them again.
CREATE TABLE IF NOT EXISTS skipped_pages (
    source      TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    reason      TEXT,
    first_seen  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (source, source_id)
);

-- Postings already shown in a digest, so the same one never comes twice.
-- user is the profile's name ('me' for profiles/me.toml).
CREATE TABLE IF NOT EXISTS digest_sent (
    user        TEXT NOT NULL DEFAULT 'me',
    posting_id  INTEGER NOT NULL REFERENCES postings(id),
    sent_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (user, posting_id)
);

-- Employers we know of, from our own postings, the web-crawl index, Wikidata...
-- norm_name is normalize_company(name); one row per normalized name.
CREATE TABLE IF NOT EXISTS companies (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    norm_name       TEXT NOT NULL UNIQUE,
    country         TEXT,                -- where most of its postings are, if known
    website         TEXT,
    industry        TEXT,                -- free-text label from a source
    industry_code   TEXT,                -- NACE / SIC, from a registry (later)
    postings        INTEGER NOT NULL DEFAULT 0,   -- in our database, at last seed
    discovered_via  TEXT NOT NULL,       -- postings, commoncrawl, guess, wikidata
    first_seen      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Public job boards on hiring systems (Greenhouse, Lever, Personio...). 'active'
-- boards had jobs in Europe at their last check and are read by the daily run.
CREATE TABLE IF NOT EXISTS company_boards (
    ats             TEXT NOT NULL,
    slug            TEXT NOT NULL,
    company_id      INTEGER REFERENCES companies(id),
    name            TEXT,                -- the board's own company name, if it gives one
    status          TEXT NOT NULL DEFAULT 'candidate'
                    CHECK (status IN ('candidate', 'active', 'no_europe', 'empty', 'dead')),
    jobs_total      INTEGER,
    jobs_europe     INTEGER,
    countries       TEXT,                -- e.g. "DE:12 FR:3", at last check
    discovered_via  TEXT NOT NULL,
    first_seen      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    checked_at      TEXT,
    error           TEXT,
    PRIMARY KEY (ats, slug)
);
CREATE INDEX IF NOT EXISTS idx_company_boards_status ON company_boards(status);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT)   # wait for a running fetch to commit
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
