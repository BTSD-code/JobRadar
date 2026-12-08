import json
import re

from jobradar import companies as co
from jobradar.connectors import ats
from jobradar.db import connect, init_db
from jobradar.models import RawPosting
from jobradar.store import upsert


def db(tmp_path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    return conn


def P(sid, company, loc, source="reed"):
    return RawPosting(source=source, source_id=sid, company=company, title=f"Job {sid}",
                      url=f"https://x/{sid}", location=loc)


def test_seed_groups_spellings_and_counts(tmp_path):
    conn = db(tmp_path)
    for i, (c, loc) in enumerate([("Foo GmbH", "Berlin"), ("Foo", "Munich"), ("Foo GmbH", "Paris"),
                                  ("Bar Ltd", "London")]):
        upsert(conn, P(str(i), c, loc))
    assert co.seed_from_postings(conn) == 2
    rows = {r["norm_name"]: r for r in conn.execute("SELECT * FROM companies")}
    assert rows["foo"]["name"] == "Foo GmbH" and rows["foo"]["postings"] == 3
    assert rows["foo"]["country"] == "DE" and rows["bar"]["country"] == "GB"
    co.seed_from_postings(conn)                      # repeatable
    assert conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 2


def test_slug_from_url_skips_system_pages():
    rx = {}
    for a, _, p in co.PATTERNS:
        rx.setdefault(a, re.compile(p))      # first pattern per system
    gh = re.compile(co.PATTERNS[0][2])
    assert co.slug_from_url(gh, "https://boards.greenhouse.io/Celonis/jobs/123", "greenhouse") \
        == "celonis"
    assert co.slug_from_url(gh, "https://boards.greenhouse.io/embed/job_board?for=x",
                            "greenhouse") is None
    sr = next(re.compile(p) for a, _, p in co.PATTERNS if a == "smartrecruiters")
    assert co.slug_from_url(sr, "https://jobs.smartrecruiters.com/BoschGroup/7440-x",
                            "smartrecruiters") == "BoschGroup"
    pe = rx["personio"]
    assert co.slug_from_url(pe, "https://acme-gmbh.jobs.personio.de/job/1?language=de",
                            "personio") == "acme-gmbh"
    assert co.slug_from_url(rx["recruitee"], "https://www.recruitee.com/", "recruitee") is None


def test_discover_reads_index_pages_and_adds_candidates(tmp_path):
    conn = db(tmp_path)
    calls = []

    def fake_get(url):
        calls.append(url)
        if "showNumPages" in url:
            return json.dumps({"pages": 2 if "lever" in url else 0})
        page = int(url.rsplit("page=", 1)[1])
        urls = [f"https://jobs.lever.co/acme/{page}", "https://jobs.lever.co/beta",
                "https://jobs.lever.co/embed/x"]
        return "\n".join(json.dumps({"url": u}) for u in urls) + "\nnot json\n"

    new = co.discover(conn, ["CC-MAIN-2026-40"], only={"lever"}, get=fake_get, pause=0)
    assert new["lever"] == 2
    assert {r[0] for r in conn.execute("SELECT slug FROM company_boards")} == {"acme", "beta"}
    assert all("jobs.lever.co/*" in u or "jobs.lever.co%2F*" in u for u in calls)
    assert co.discover(conn, ["CC-MAIN-2026-40"], only={"lever"}, get=fake_get,
                       pause=0)["lever"] == 0


def test_slug_guesses():
    assert co.slug_guesses("Foo Bar GmbH") == ["foobar", "foo-bar"]
    assert co.slug_guesses("Société Générale S.A.") == ["societegenerale", "societe-generale"]
    assert co.slug_guesses("株式会社") == [] and co.slug_guesses("AB") == []


def test_guess_skips_small_employers(tmp_path):
    conn = db(tmp_path)
    co.upsert_company(conn, "Big Co", "postings", "DE", 10)
    co.upsert_company(conn, "Tiny", "postings", "DE", 1)
    assert co.guess(conn, 3, ["personio", "lever"]) == 4
    assert {r[0] for r in conn.execute("SELECT DISTINCT slug FROM company_boards")} == \
        {"bigco", "big-co"}


GH = {"jobs": [{"id": 1, "title": "PM", "absolute_url": "u", "location": {"name": "Milan"}},
               {"id": 2, "title": "SWE", "absolute_url": "u", "location": {"name": "Austin, TX"}},
               {"id": 3, "title": "SWE", "absolute_url": "u", "location": {"name": "Berlin"}}]}


def test_probe_sets_status_and_links_company(tmp_path):
    conn = db(tmp_path)
    for slug in ("eu", "us", "none", "gone"):
        co.add_board(conn, "greenhouse", slug, "commoncrawl")
    co.add_board(conn, "personio", "acme", "guess")

    def fake_json(url, **_):
        if "/gone/" in url:
            raise co.Dead("404")
        if "/none/" in url:
            return {"jobs": []}
        if "/us/" in url:
            return {"jobs": GH["jobs"][1:2]}
        return GH

    def fake_text(url, **_):
        return PERSONIO

    counts = co.probe(conn, fetchers=(fake_json, fake_text), pauses={"greenhouse": 0,
                                                                     "personio": 0})
    assert counts == {"active": 2, "no_europe": 1, "empty": 1, "dead": 1}
    st = {r["slug"]: r for r in conn.execute("SELECT * FROM company_boards")}
    assert st["eu"]["countries"] in ("IT:1 DE:1 US:1", "DE:1 IT:1 US:1") and st["eu"]["jobs_total"] == 3
    assert st["acme"]["name"] == "Acme GmbH" and st["acme"]["company_id"]
    assert conn.execute("SELECT discovered_via FROM companies WHERE norm_name='acme'"
                        ).fetchone()[0] == "guess"
    # nothing left to check, until a recheck is asked for
    assert co.probe(conn, fetchers=(fake_json, fake_text)) == {}
    assert "greenhouse" in co.stats(conn)


def test_probe_keeps_candidate_on_transient_error(tmp_path):
    conn = db(tmp_path)
    co.add_board(conn, "lever", "flaky", "commoncrawl")

    def boom(url, **_):
        raise TimeoutError("slow")

    co.probe(conn, fetchers=(boom, boom), pauses={"lever": 0})
    row = conn.execute("SELECT status, error, checked_at FROM company_boards").fetchone()
    assert row[0] == "candidate" and "slow" in row[1] and row[2]


PERSONIO = """<?xml version="1.0" encoding="UTF-8"?>
<workzag-jobs><position><id>42</id><subcompany>Acme GmbH</subcompany><office>München</office>
<additionalOffices><office>Wien</office></additionalOffices><name>Buchhalter (m/w/d)</name>
<jobDescriptions><jobDescription><name>Deine Aufgaben</name>
<value><![CDATA[<p>Buchhaltung</p>]]></value></jobDescription></jobDescriptions>
<createdAt>2026-11-20T10:00:00+00:00</createdAt></position></workzag-jobs>"""


def test_new_ats_parsers():
    pe = list(ats.parse_personio("acme", PERSONIO))
    assert (pe[0].company, pe[0].title, pe[0].url) == (
        "Acme GmbH", "Buchhalter (m/w/d)", "https://acme.jobs.personio.de/job/42")
    assert "Buchhaltung" in pe[0].description and pe[0].location.startswith("München")
    wk = list(ats.parse_workable("acme", {"name": "Acme", "jobs": [
        {"title": "Chef", "shortcode": "AB12", "url": "https://apply.workable.com/acme/j/AB12/",
         "city": "Lisbon", "country": "Portugal", "telecommuting": False,
         "locations": [{"city": "Lisbon", "countryCode": "PT", "country": "Portugal"}],
         "published_on": "2026-11-28", "description": "<p>Cook</p>"}]}))
    assert (wk[0].company, wk[0].country_hint, wk[0].description) == ("Acme", "PT", "Cook")
    rc = list(ats.parse_recruitee("acme", {"offers": [
        {"id": 7, "title": "Barista", "slug": "barista", "careers_url": "https://acme.recruitee.com/o/barista",
         "city": "Utrecht", "country_code": "NL", "location": "Utrecht, Netherlands",
         "description": "<p>Coffee</p>", "requirements": "<p>Smile</p>", "status": "published",
         "company_name": "Acme BV", "published_at": "2026-11-27"}]}))
    assert rc[0].country_hint == "NL" and rc[0].description == "Coffee\nSmile"
    sr = list(ats.parse_smartrecruiters_list("BoschGroup", [
        {"id": "744", "name": "Addetto", "company": {"name": "Bosch Group"},
         "location": {"city": "Bari", "country": "it", "fullLocation": "Bari, Italy"},
         "releasedDate": "2026-11-30T10:00:00Z"}]))
    assert sr[0].country_hint == "it" and sr[0].company == "Bosch Group"
    ats.smartrecruiters_detail(sr[0], {"postingUrl": "https://jobs.smartrecruiters.com/x",
                                       "jobAd": {"sections": {"jobDescription": {
                                           "title": "Mansioni", "text": "<p>Montaggio</p>"}}}})
    assert sr[0].description == "Mansioni\nMontaggio" and sr[0].url.endswith("/x")


def test_company_boards_reads_active_db_boards_and_drops_far_jobs(tmp_path):
    conn = db(tmp_path)
    co.add_board(conn, "greenhouse", "eu", "commoncrawl", "active")
    co.add_board(conn, "greenhouse", "skip", "commoncrawl", "no_europe")
    co.add_board(conn, "lever", "other", "commoncrawl", "active")
    seen = []

    def fake(url, **_):
        seen.append(url)
        return GH

    c = ats.CompanyBoards(None, pause=0, fetch_json=fake, ats="greenhouse")
    c.bind(conn)
    got = list(c.fetch())
    assert c.name == "company_boards:greenhouse" and len(seen) == 1 and "/eu/" in seen[0]
    assert sorted(p.location for p in got) == ["Austin, TX", "Berlin", "Milan"]   # US kept


def test_smartrecruiters_details_only_for_new_european_postings(tmp_path):
    conn = db(tmp_path)
    co.add_board(conn, "smartrecruiters", "acme", "commoncrawl", "active")
    upsert(conn, RawPosting(source="smartrecruiters:acme", source_id="old", company="Acme",
                            title="Old", url="u", location="Rome, Italy"))
    detail_calls = []

    def fake(url, **_):
        if "/postings/" in url:
            detail_calls.append(url)
            return {"jobAd": {"sections": {"jobDescription": {"text": "d"}}}}
        items = [{"id": i, "name": i, "location": {"city": c, "country": cc}}
                 for i, c, cc in (("old", "Rome", "it"), ("new", "Lyon", "fr"),
                                  ("far", "Austin", "us"))]
        return {"totalFound": 3, "content": items}

    c = ats.CompanyBoards(None, pause=0, fetch_json=fake, ats="smartrecruiters")
    c.bind(conn)
    got = {p.source_id: p for p in c.fetch()}
    assert set(got) == {"old", "new"} and len(detail_calls) == 1
    assert got["new"].description == "d"


def test_probe_checks_csv_boards_too(tmp_path):
    conn = db(tmp_path)
    csv = tmp_path / "c.csv"
    csv.write_text("board,ats,open_postings_2026_11_25\nacme,greenhouse,1\n")
    co.import_csv(conn, csv)
    assert "1 boards not checked yet" in co.stats(conn)
    co.probe(conn, fetchers=(lambda url, **_: GH, None), pauses={"greenhouse": 0})
    row = conn.execute("SELECT status, jobs_europe, company_id FROM company_boards").fetchone()
    assert row[0] == "active" and row[1] == 2 and row[2]
    assert "1 have a job board" in co.stats(conn)


def test_unplaced_jobs_make_a_board_active_and_status_recheck(tmp_path):
    conn = db(tmp_path)
    co.add_board(conn, "greenhouse", "remote", "commoncrawl", "no_europe")
    jobs = {"jobs": [{"id": i, "title": "x", "absolute_url": "u", "location": {"name": loc}}
                     for i, loc in enumerate(["Remote", "EMEA", "Austin, TX"])]}
    co.probe(conn, fetchers=(lambda url, **_: jobs, None), pauses={"greenhouse": 0},
             status="no_europe")
    row = conn.execute("SELECT status, jobs_europe, countries FROM company_boards").fetchone()
    assert tuple(row) == ("active", 0, "US:1 ?:2")
    assert "plus 2 jobs" in co.stats(conn)
    one = {"jobs": jobs["jobs"][:1] + [jobs["jobs"][2]] * 5}       # 1 of 6 unplaced: too few
    assert co.probe_one("greenhouse", "x", lambda url, **_: one, None).status == "no_europe"


def test_us_jobs_are_kept_and_counted_but_not_europe(tmp_path):
    conn = db(tmp_path)
    co.add_board(conn, "greenhouse", "us", "commoncrawl")
    jobs = {"jobs": [{"id": i, "title": "x", "absolute_url": "u", "location": {"name": loc}}
                     for i, loc in enumerate(["Austin, TX", "Boston, MA", "Bangalore, India"])]}
    co.probe(conn, fetchers=(lambda url, **_: jobs, None), pauses={"greenhouse": 0})
    row = conn.execute("SELECT status, jobs_europe, countries FROM company_boards").fetchone()
    assert tuple(row) == ("no_europe", 0, "US:2")
    assert "US jobs (collected, not shown): 2 on 1 boards" in co.stats(conn)
    kept = [ats.wanted(p) for p in ats.parse_greenhouse("us", jobs)]
    assert kept == [True, True, False]


def test_probe_stops_a_system_that_keeps_refusing(tmp_path):
    import urllib.error
    conn = db(tmp_path)
    for i in range(8):
        co.add_board(conn, "workable", f"w{i}", "commoncrawl")

    def refuse(url, **_):
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", None, None)

    co.probe(conn, fetchers=(refuse, refuse), pauses={"workable": 0})
    checked = conn.execute("SELECT COUNT(*) FROM company_boards WHERE checked_at IS NOT NULL"
                           ).fetchone()[0]
    assert checked == co.MAX_REFUSALS


def test_smartrecruiters_details_capped_per_run(tmp_path):
    conn = db(tmp_path)
    for b in ("a", "b"):
        co.add_board(conn, "smartrecruiters", b, "commoncrawl", "active")
    calls = []

    def fake(url, **_):
        if "/postings/" in url:
            calls.append(url)
            return {}
        return {"totalFound": 3, "content": [{"id": f"{i}", "name": "x",
                "location": {"city": "Lyon", "country": "fr"}} for i in range(3)]}

    c = ats.CompanyBoards(None, pause=0, fetch_json=fake, ats="smartrecruiters")
    c.SR_DETAILS_PER_RUN = 4
    c.bind(conn)
    assert len(list(c.fetch())) == 4 and len(calls) == 4
