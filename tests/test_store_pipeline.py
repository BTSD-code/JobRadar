from pathlib import Path

from jobradar.connectors.arbeitnow import parse as parse_arbeitnow
from jobradar.connectors.ats import CompanyBoards, parse_ashby, parse_greenhouse, parse_lever
from jobradar.connectors.reed import parse as parse_reed
from jobradar.db import connect, init_db
from jobradar.models import RawPosting
from jobradar.pipeline import run
from jobradar.store import decompress, upsert


def db(tmp_path: Path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    return conn


def P(source, sid, company="Foo GmbH", title="Sr. Marketing Manager (m/w/d)", loc="München"):
    return RawPosting(source=source, source_id=sid, company=company, title=title,
                      url=f"https://x/{source}/{sid}", location=loc, description="Wir suchen")


def test_upsert_new_seen_merged(tmp_path):
    conn = db(tmp_path)
    assert upsert(conn, P("arbeitnow", "1")) == "new"
    assert upsert(conn, P("arbeitnow", "1")) == "seen"
    assert upsert(conn, P("reed", "9", company="Foo", title="Senior Marketing Manager",
                          loc="Munich")) == "merged"
    assert conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM posting_sources").fetchone()[0] == 2
    row = conn.execute("SELECT country, description FROM postings").fetchone()
    assert row[0] == "DE" and decompress(row[1]) == "Wir suchen"


class FakeConnector:
    def __init__(self, name, postings, fail=False):
        self.name, self.postings, self.fail = name, postings, fail

    def fetch(self):
        yield from self.postings
        if self.fail:
            raise RuntimeError("boom")


def test_run_is_idempotent_and_isolates_failures(tmp_path):
    conn = db(tmp_path)
    good = FakeConnector("good", [P("good", "1"), P("good", "2", title="CFO")])
    bad = FakeConnector("bad", [P("bad", "1", title="3D Artist")], fail=True)
    run(conn, [bad, good])
    r2 = run(conn, [good])
    assert conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 3
    rows = {r[0]: (r[1], r[2], r[3]) for r in conn.execute(
        "SELECT source, fetched, new_postings, error FROM source_runs WHERE run_id=1")}
    assert rows["good"][:2] == (2, 2) and rows["bad"][2] and "boom" in rows["bad"][2]
    assert conn.execute("SELECT status FROM runs WHERE id=1").fetchone()[0] == "failed"
    assert conn.execute("SELECT new_postings FROM source_runs WHERE run_id=?",
                        (r2,)).fetchone()[0] == 0


def test_parsers():
    gh = list(parse_greenhouse("acme", {"jobs": [{"id": 1, "title": "PM", "absolute_url": "u",
        "location": {"name": "Madrid"}, "content": "&lt;p&gt;Hola&lt;/p&gt;", "updated_at": "2026-11-20"}]}))
    assert gh[0].source == "greenhouse:acme" and gh[0].description == "Hola"
    lv = list(parse_lever("acme", [{"id": "a", "text": "Marketing", "hostedUrl": "u",
        "categories": {"location": "Milan"}, "country": "IT", "createdAt": 1764000000000,
        "descriptionPlain": "Ciao", "lists": [{"content": "<li>x</li>"}], "workplaceType": "remote"}]))
    assert lv[0].country_hint == "IT" and lv[0].remote and lv[0].posted_at.startswith("2025")
    ab = list(parse_ashby("acme", {"jobs": [
        {"id": "z", "title": "Designer", "jobUrl": "u", "location": "Paris",
         "address": {"postalAddress": {"addressCountry": "France"}}, "isListed": True},
        {"id": "hidden", "title": "x", "jobUrl": "u2", "isListed": False}]}))
    assert len(ab) == 1 and ab[0].country_hint == "France"
    an = list(parse_arbeitnow({"data": [{"slug": "s", "company_name": "C", "title": "T",
        "url": "u", "location": "Berlin", "created_at": 1764000000, "description": "<b>d</b>",
        "remote": False}]}))
    assert an[0].description == "d"
    rd = list(parse_reed({"results": [{"jobId": 5, "employerName": "E", "jobTitle": "CFO",
        "jobUrl": "u", "locationName": "London", "date": "20/11/2026", "jobDescription": "x"}]}))
    assert rd[0].country_hint == "GB" and rd[0].source_id == "5"


def test_company_boards_survives_a_dead_board(tmp_path):
    csv = tmp_path / "c.csv"
    csv.write_text("board,ats,open_postings_2026_11_25\nok,greenhouse,1\ndead,lever,1\n")

    def fake(url, **_):
        if "dead" in url:
            raise RuntimeError("404")
        return {"jobs": [{"id": 1, "title": "PM", "absolute_url": "u", "location": {"name": "Rome"}}]}

    c = CompanyBoards(csv, pause=0, fetch_json=fake)
    got = list(c.fetch())
    assert len(got) == 1 and len(c.errors) == 1


def test_daily_scrape_due_once_per_slot_and_catches_up(tmp_path):
    from datetime import datetime, timezone
    from jobradar.pipeline import scrape_due
    conn = db(tmp_path)
    utc = timezone.utc
    assert scrape_due(conn, datetime(2026, 11, 30, 4, 0, tzinfo=utc))       # never ran
    conn.execute("INSERT INTO runs (started_at) VALUES ('2026-11-30T03:01:00.000Z')")
    assert not scrape_due(conn, datetime(2026, 11, 30, 12, 0, tzinfo=utc))  # done today
    assert not scrape_due(conn, datetime(2026, 12, 1, 2, 59, tzinfo=utc))   # before the slot
    assert scrape_due(conn, datetime(2026, 12, 1, 3, 0, tzinfo=utc))       # next slot
    assert scrape_due(conn, datetime(2026, 12, 3, 10, 0, tzinfo=utc))       # scheduler was off: catch up
    conn.execute("INSERT INTO runs (started_at) VALUES ('2026-12-03T10:00:00.000Z')")
    assert not scrape_due(conn, datetime(2026, 12, 3, 10, 1, tzinfo=utc))
    assert not scrape_due(conn, datetime(2026, 12, 4, 2, 0, tzinfo=utc))
