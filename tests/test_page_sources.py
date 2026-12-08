from jobradar.connectors import jsonld, pages
from jobradar.db import connect, init_db
from jobradar.store import upsert

JOB = """<html><head>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"BreadcrumbList"}</script>
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"JobPosting",
"title":"Camarero/a","description":"&lt;p&gt;Servicio de sala.&lt;/p&gt;","datePosted":"2026-11-29",
"employmentType":["FULL_TIME","TEMPORARY"],
"hiringOrganization":{"@type":"Organization","name":"Hotel Sol"},
"jobLocation":[{"@type":"Place","address":{"@type":"PostalAddress","addressLocality":"Málaga",
"addressCountry":"ESP"}}]}]}</script></head></html>"""

FAR = JOB.replace("Málaga", "Seoul").replace('"ESP"', '{"@type":"Country","name":"South Korea"}')


def test_jsonld_graph_iso3_and_html_description():
    job = jsonld.find_job_posting(JOB)
    p = jsonld.posting_from_job(job, source="s", source_id="1", url="u")
    assert (p.title, p.company, p.location, p.country_hint) == (
        "Camarero/a", "Hotel Sol", "Málaga", "ES")
    assert p.description.startswith("Servicio de sala.") and "FULL_TIME, TEMPORARY" in p.description
    assert jsonld.posting_from_page("<html>no data</html>", source="s", source_id="1",
                                    url="u") is None


def test_jsonld_country_name_goes_into_location():
    p = jsonld.posting_from_page(FAR, source="s", source_id="1", url="u")
    assert p.country_hint is None and p.location == "Seoul, South Korea"


SITEMAP_INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<sitemap><loc>https://ex.com/sitemap-jobs-1.xml</loc></sitemap></sitemapindex>"""
SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://ex.com/job/camarero-1111</loc><lastmod>2026-11-29</lastmod></url>
<url><loc>https://ex.com/job/teacher-2222</loc><lastmod>2026-11-30</lastmod></url>
<url><loc>https://ex.com/job/old-3333</loc><lastmod>2026-11-01</lastmod></url>
</urlset>"""


def test_sitemap_parsing():
    assert pages.sitemap_urls(SITEMAP_INDEX) == ([], ["https://ex.com/sitemap-jobs-1.xml"])
    urls, kids = pages.sitemap_urls(SITEMAP)
    assert urls[0] == ("https://ex.com/job/camarero-1111", "2026-11-29") and not kids
    assert pages.id_from_url("https://ex.com/job/camarero-1111/") == "1111"
    assert pages.id_from_url("https://ex.com/job/camarero") == "camarero"


class Demo(pages.PageSource):
    name = "demo"

    def listing(self):
        urls, _ = pages.sitemap_urls(SITEMAP)
        return [pages.Listed(u, pages.id_from_url(u), lm) for u, lm in urls]


def test_page_source_newest_first_cap_skip_and_resight(tmp_path):
    fetched = []

    def fake(url):
        fetched.append(url)
        return {"1111": JOB, "2222": FAR}.get(pages.id_from_url(url), "<html></html>")
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    c = Demo(max_new=2, pause=0, fetch_text=fake)
    c.bind(conn)
    got = [upsert(conn, p) for p in c.fetch()]
    c.save(conn)
    # newest first: 2222 (Seoul, dropped), 1111 (kept); 3333 left for the next run
    assert got == ["new"] and fetched[0].endswith("2222") and c.stats["left_for_later"] == 1
    conn.commit()
    c = Demo(max_new=2, pause=0, fetch_text=fake)
    c.bind(conn)
    got = [upsert(conn, p) for p in c.fetch()]
    c.save(conn)
    assert got == ["seen"]                       # 1111 re-sighted without a fetch
    assert fetched[-1].endswith("3333") and len(fetched) == 3   # 3333: no data -> skipped
    c = Demo(max_new=2, pause=0, fetch_text=fake)
    c.bind(conn)
    list(c.fetch())
    assert len(fetched) == 3                     # nothing fetched again
