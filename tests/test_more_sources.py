import json

from jobradar.connectors import bundesagentur, eslcafe, eures, infojobs, jobsie, jsonld, sitemaps, teflcom
from jobradar.connectors.pages import embedded_json
from jobradar.db import connect, init_db
from jobradar.store import upsert

LD = """<script type="application/ld+json">{"@type":"JobPosting","title":"%s",
"description":"<p>Teach</p>","datePosted":"%s","hiringOrganization":{"name":"Acme"},
"jobLocation":{"address":{"addressLocality":"%s","addressCountry":"%s"}}}</script>"""


def test_iso_date_day_first():
    assert jsonld.iso_date("27-11-2026") == "2026-11-27"
    assert jsonld.iso_date("07/07/2026") == "2026-07-07"
    assert jsonld.iso_date("2026-11-26T18:17:08+0000") == "2026-11-26T18:17:08+0000"
    assert jsonld.iso_date("") is None


def test_jsonld_tolerates_raw_newlines():
    page = LD.replace("<p>Teach</p>", "line one\nline two") % ("T", "2026-11-30", "Madrid", "ES")
    assert "line two" in jsonld.posting_from_page(page, source="s", source_id="1", url="u").description


# --- tefl.com ------------------------------------------------------------------------
LIST1 = """<p>Showing 1-10 of total 12 (Page 1 of 2)</p>
<a href="jobpage.html?jobId=222419&amp;countryId=106">A</a>
<a href="jobpage.html?jobId=222419&amp;countryId=106">A again</a>
<a href="/job-seeker/jobpage.html?jobId=222394&amp;countryId=196">B</a>"""
LIST2 = """<p>(Page 2 of 2)</p><a href="jobpage.html?jobId=222001&amp;countryId=223">C</a>"""


class FakeSession:
    calls = []

    def text(self, url, data=None):
        FakeSession.calls.append((url, data))
        return LIST1 if data else LIST2


def test_teflcom_search_pages_and_job_pages():
    pages = {"222419": LD % ("Teacher", "2026-11-30", "Tropea", "Italy"),
             "222394": LD % ("Tutor", "2026-11-29", "Seoul", "South Korea"),
             "222001": "<html></html>"}
    c = teflcom.TeflCom(regions=("r:1",), session_factory=FakeSession, pause=0,
                        fetch_text=lambda u: pages[u.split("jobId=")[1].split("&")[0]])
    got = list(c.fetch())
    assert [(p.source_id, p.location) for p in got] == [("222419", "Tropea, Italy")]
    assert FakeSession.calls[0][1]["country"] == "r:1" and "pageNo=2" in FakeSession.calls[1][0]
    assert got[0].url == "https://www.tefl.com/job-seeker/jobpage.html?jobId=222419&countryId=106"
    assert c.stats["dropped"] == 2           # Seoul, and a page with no job data


# --- sitemap sources ----------------------------------------------------------------
TURI = """<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.turijobs.com/es-es/oferta-trabajo/region-de-darmstadt/commis-de-rang-melia/359855</loc>
<lastmod>2026-11-26T04:10:24+00:00</lastmod></url>
<url><loc>https://www.turijobs.com/es-es/oferta-trabajo/madrid/camarero/363559</loc>
<lastmod>2026-11-20T04:10:24+00:00</lastmod></url></urlset>"""


def test_turijobs_newest_id_first(tmp_path):
    fetched = []

    def fake(url):
        if url.endswith(".xml"):
            return TURI
        fetched.append(url)
        return LD % ("Camarero", "2026-11-20", "Madrid", "ES")
    c = sitemaps.Turijobs(pause=0, fetch_text=fake)
    rows = list(c.fetch())
    assert fetched[0].endswith("363559") and len(rows) == 2 and rows[0].country_hint == "ES"


def test_randstad_it_uuid_ids():
    c = sitemaps.RandstadIT(pause=0)
    url = "https://www.randstad.it/offerte-lavoro/barista_milano_1f2e3d4c-aaaa-bbbb-cccc-0123456789ab/"
    assert c.wanted(url) and not c.wanted("https://www.randstad.it/offerte-lavoro/milano/")
    from jobradar.connectors.pages import id_from_url
    assert id_from_url(url, c.id_pattern) == "1f2e3d4c-aaaa-bbbb-cccc-0123456789ab"


def test_cercolavoro_list_pages():
    page1 = '<a href="/jobs/9892_cameriera_ai_piani_cesenatico">x</a><a href="/jobs/9890_cuoco">y</a>'
    pages = {1: page1, 2: page1, 3: ""}
    c = sitemaps.CercoLavoroInHotel(pause=0, fetch_text=lambda u: pages[int(u.rsplit("=", 1)[1])])
    items = list(c.listing())
    assert [i.source_id for i in items] == ["9892", "9890"] and items[0].country == "IT"
    assert items[0].url == "https://www.cercolavoroinhotel.it/jobs/9892_cameriera_ai_piani_cesenatico"


# --- Bundesagentur ---------------------------------------------------------------------
BA = {"ergebnisliste": [{"stellenangebotsTitel": "Aushelfen oder Teil Zeit",
      "eintrittszeitraum": {"von": "2026-11-30"}, "verguetungsangabe": "KEINE_ANGABEN",
      "istGeringfuegigeBeschaeftigung": True,
      "stellenlokationen": [{"adresse": {"plz": "85049", "ort": "Ingolstadt, Donau",
                                         "region": "BAYERN", "land": "DEUTSCHLAND"}}],
      "datumErsteVeroeffentlichung": "2026-11-30", "hauptberuf": "Helfer/in - Gastgewerbe",
      "firma": "Toyako GmbH", "referenznummer": "10001-1004090530-S",
      "alleBerufe": ["Helfer/in - Gastgewerbe"]}], "maxErgebnisse": 1}


def test_bundesagentur_parse_and_paging():
    calls = []

    def fake(url, headers=None):
        calls.append((url, headers))
        return BA if url.endswith("page=1") else {"ergebnisliste": []}
    c = bundesagentur.Bundesagentur(pause=0, fetch_json=fake)
    [p] = list(c.fetch())
    assert (p.title, p.company, p.location, p.country_hint) == (
        "Aushelfen oder Teil Zeit", "Toyako GmbH", "Ingolstadt", "DE")
    assert "Helfer/in - Gastgewerbe" in p.description and "Minijob" in p.description
    assert "KEINE" not in p.description
    assert p.url.endswith("/jobdetail/10001-1004090530-S")
    assert calls[0][1] == {"X-API-Key": "jobboerse-jobsuche"} and "/pc/v6/jobs" in calls[0][0]
    assert len(calls) == 2


def test_list_source_keeps_recent_postings_live(tmp_path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    c = bundesagentur.Bundesagentur(pause=0, fetch_json=lambda u, headers=None:
                                    BA if u.endswith("page=1") else {"ergebnisliste": []})
    c.bind(conn)
    assert [upsert(conn, p) for p in c.fetch()] == ["new"]
    c = bundesagentur.Bundesagentur(pause=0, fetch_json=lambda u, headers=None: {})
    c.bind(conn)
    assert [upsert(conn, p) for p in c.fetch()] == ["seen"]   # not listed today, still live


# --- EURES -----------------------------------------------------------------------------
EU = {"numberRecords": 1, "jvs": [{"title": "Elektryk przemysłowy (k/m)",
      "description": "Zakres obowiązków: montaż", "id": "MTQ5NDkyMTEgMTI",
      "creationDate": 1796049000644, "locationMap": {"ES": ["ES61"]}, "euresFlag": True,
      "positionScheduleCodes": ["parttime"], "positionOfferingCode": "temporary",
      "employer": {"name": "EPCIDO SP. Z O.O."}}]}


def test_eures_parse_and_request():
    bodies = []

    def fake(url, body):
        bodies.append(body)
        return EU
    [p] = list(eures.Eures(countries=("es",), pause=0, post=fake).fetch())   # same ad twice: once
    assert (p.company, p.country_hint, p.source_id) == ("EPCIDO SP. Z O.O.", "ES", "MTQ5NDkyMTEgMTI")
    assert p.posted_at.startswith("2026-") and "other EU countries" in p.description
    # flagged ads across all countries first, then per country; a short page stops each
    assert [(b["locationCodes"], b["euresFlagCodes"]) for b in bodies] == [
        ([], ["WITH"]), (["es"], [])]


# --- InfoJobs --------------------------------------------------------------------------
def _ij_page(offers):
    props = json.dumps({"offers": {"items": offers, "totalElements": len(offers)}})
    return ("<script>window.__INITIAL_PROPS__ = JSON.parse(" + json.dumps(props) + ");</script>")


def test_infojobs_reads_embedded_json():
    o = {"code": "abc123", "title": "Camarero/a", "description": "Buscamos <b>camarero</b>",
         "city": "Madrid", "link": "//www.infojobs.net/madrid/camarero/of-iabc123?applicationOrigin=x",
         "contractType": "Indefinido", "teleworking": "Solo presencial",
         "publishedAt": "2026-11-30T10:00:00Z", "companyName": "Bar Pepe",
         "salary": {"range": {"min": 1300, "max": 1500}, "period": "Bruto/mes", "currency": "€"}}
    [p] = infojobs.parse(_ij_page([o]))
    assert p.url == "https://www.infojobs.net/madrid/camarero/of-iabc123"
    assert (p.company, p.location, p.country_hint) == ("Bar Pepe", "Madrid", "ES")
    assert "1300-1500" in p.description and p.remote is None
    o["teleworking"] = "Solo teletrabajo"
    assert infojobs.parse(_ij_page([o]))[0].remote is True
    assert embedded_json('x = JSON.parse("{\\x22a\\x22: 1}")', "x") == {"a": 1}


def test_infojobs_bot_check_is_an_error():
    c = infojobs.InfoJobs(pause=0, fetch_text=lambda u: "<html>captcha</html>")
    assert list(c.fetch()) == [] and "bot check" in c.errors[0]


# --- jobs.ie ----------------------------------------------------------------------------
def test_jobsie_list_items():
    state = {"searchResults": {"items": [{"id": 101, "title": "Chef", "url": "/job/chef-101",
                                          "companyName": "Pub", "datePosted": "2026-11-30T10:00"}]}}
    page = ('<script>window.__PRELOADED_STATE__["app-unifiedResultlist"] = '
            + json.dumps(state) + ';</script>')
    assert jobsie.list_items(page)[0]["id"] == 101
    c = jobsie.JobsIE(pause=0, fetch_text=lambda u: page if "/jobs?" in u else
                      LD % ("Chef", "2026-11-30", "Dublin", "IE"))
    [p] = list(c.fetch())
    assert p.source_id == "101" and p.url == "https://www.jobs.ie/job/chef-101"


# --- ESL Cafe ---------------------------------------------------------------------------
def test_eslcafe_drops_asia_from_title_and_reads_detail():
    data = {"paging": {"page": 1, "lastPage": 1}, "data": [
        {"jobTitle": "English Teaching positions - Taipei, Taiwan", "company": "KOJEN",
         "slug": "kojen", "statusStartDate": "2026-11-30T06:14:02"},
        {"jobTitle": "EFL teacher - Budapest, Hungary", "company": "Lingua",
         "slug": "lingua-bp", "statusStartDate": "2026-11-29T06:14:02"}]}
    detail = "<html><nav>menu</nav><h1>EFL teacher</h1><div>Teach adults in Budapest.</div></html>"
    fetched = []

    def page(u):
        fetched.append(u)
        return detail
    c = eslcafe.ESLCafe(pause=0, fetch_json=lambda u: data, fetch_text=page)
    [p] = list(c.fetch())
    assert p.country_hint == "HU" and "Teach adults" in p.description and "menu" not in p.description
    assert fetched == ["https://www.eslcafe.com/postajob-detail/lingua-bp"]


# --- fixes from the live smoke test (2026-11-30) ------------------------------------------
def test_teflcom_page_count_reads_decimal_page_numbers():
    assert teflcom.page_count("Showing <span>1.0-10.0</span> of total 45 (Page 1.0 of 5)") == 5


def test_eslcafe_detail_location_and_ad_text_only():
    detail = ('<div class="job-details"><h1><i></i> <span>EFL teachers</span></h1>'
              '<div class="author-desc">Almer&#237;a, Spain <br /><strong>Posted by:</strong> X'
              '<br /></div><p>Teach young learners.</p></div>'
              '<div class="clear cmn-add-view"><a>banner</a></div>'
              '<div class="sponsor-bar"><h3>SPONSORED LINKS</h3>ads</div>')
    title, loc, text = eslcafe.page_text(detail)
    assert title == "EFL teachers" and loc == "Almería, Spain"
    assert text == "Teach young learners."


def test_eslcafe_title_country_ignores_city_lookalikes():
    assert eslcafe.title_country("Online ESL Reading Teachers Needed") is None
    assert eslcafe.title_country("teacher - Taiwan") == "XX"
    assert eslcafe.title_country("Math Teachers near Budapest, Hungary") == "HU"


def test_turijobs_falls_back_to_next_data():
    import json
    offer = {"title": "Cozinheiro (m/f)", "description": "<p>Cozinha &amp; sala</p>",
             "publicationDate": "2026-11-30T18:21:25.7", "location": {"cityName": "Lisboa",
             "countryISO": "PT"}, "company": {"brandName": "Bensaude Hotels"},
             "features": {"3": {"label": "Indefinido"}}, "salary": {"salaryVisible": False}}
    page = ('<script type="application/ld+json">{"@type":"BreadcrumbList"}</script>'
            '<script id="__NEXT_DATA__" type="application/json">'
            + json.dumps({"props": {"pageProps": {"offerData": {"offerDetail": offer}}}})
            + "</script>")
    item = sitemaps.Listed(url="https://www.turijobs.com/x/363559", source_id="363559")
    p = sitemaps.Turijobs().to_posting(page, item)
    assert (p.title, p.company, p.location, p.country_hint) == (
        "Cozinheiro (m/f)", "Bensaude Hotels", "Lisboa", "PT")
    assert p.posted_at.startswith("2026-11-30") and "Cozinha & sala" in p.description


def test_eures_strips_html_from_description():
    data = {"jvs": [{"id": "X1", "title": "Seller", "description":
                     'Site: <a href="https://k.se" target="_blank">https://k.se</a> sell TVs',
                     "locationMap": {"ES": [None]}, "creationDate": 1796047920264}]}
    [p] = list(eures.parse(data, "es"))
    assert "<a" not in p.description and "https://k.se" in p.description


def test_eslcafe_mixed_world_title_is_left_to_the_page():
    assert eslcafe.title_country("Paid Positions in Japan, Korea, Prague (Czech Republic)") is None


