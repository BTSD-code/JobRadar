from jobradar.connectors import eslbase, successfactors

SITEMAL = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:g="http://base.google.com/ns/1.0"><channel>
<item><title>EXECUTIVE CHEF - MELIA CALA GALDANA 5*</title>
<description>&lt;p&gt;Lead our kitchen. &lt;b&gt;Spanish&lt;/b&gt; required.&lt;/p&gt;</description>
<link>https://careers.melia.com/job/Menorca-EXECUTIVE-CHEF/1434003433/</link>
<guid>https://careers.melia.com/job/Menorca-EXECUTIVE-CHEF/1434003433/</guid>
<g:id>1434003433</g:id><g:location>Menorca, ES</g:location></item>
<item><title>Front Office Agent Trainee (Rome, IT Italy)</title><description>Rome hotel</description>
<link>https://euamcareers.minorhotels.com/job/Rome-Front-Office/1/</link>
<g:id>1</g:id><g:location>Rome, IT Italy</g:location></item>
</channel></rss>"""


def test_successfactors_parses_feed():
    rows = list(successfactors.parse("careers.melia.com", "Meliá", SITEMAL))
    assert [(r.title, r.location, r.country_hint, r.source_id) for r in rows] == [
        ("EXECUTIVE CHEF - MELIA CALA GALDANA 5*", "Menorca", "ES", "1434003433"),
        ("Front Office Agent Trainee", "Rome", "IT", "1")]
    assert "Lead our kitchen." in rows[0].description and "<p>" not in rows[0].description
    assert rows[0].source == "successfactors:careers.melia.com" and rows[0].company == "Meliá"


def test_successfactors_one_dead_site_does_not_stop_the_rest():
    def fake(url):
        if "bad" in url:
            raise OSError("down")
        return SITEMAL
    c = successfactors.SuccessFactors([("bad.example", "X"), ("careers.melia.com", "M")],
                                      pause=0, fetch_text=fake)
    assert len(list(c.fetch())) == 2 and c.errors


FEED = """<?xml version="1.0"?><rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><item><title>English academy teacher ASAP for GIJON</title>
<link>https://www.eslbase.com/job/english-academy-teacher-asap-for-gijon/</link>
<dc:creator>YES Your English School</dc:creator><pubDate>Mon, 30 Nov 2026 09:00:00 +0000</pubDate>
</item></channel></rss>"""

PAGE = """<html><head><script type="application/ld+json">{"@context":"https://schema.org",
"@type":"JobPosting","title":"English academy teacher","description":"<p>Teach kids. CELTA preferred.</p>",
"datePosted":"2026-11-30","hiringOrganization":{"@type":"Organization","name":"YES Your English School"},
"jobLocation":{"@type":"Place","address":{"@type":"PostalAddress","addressLocality":"Gijón"}}}
</script></head><body></body></html>"""


def test_eslbase_feed_then_job_page():
    c = eslbase.ESLbase({"spain": "ES"}, pause=0,
                        fetch_text=lambda url: FEED if "feed=" in url else PAGE)
    [r] = list(c.fetch())
    assert (r.title, r.company, r.location, r.country_hint) == (
        "English academy teacher", "YES Your English School", "Gijón", "ES")
    assert "CELTA preferred" in r.description and r.source_id == "english-academy-teacher-asap-for-gijon"


def test_successfactors_title_drops_place():
    assert successfactors.clean_title("Cocinero/a (Santa Cruz de Tenerife, ES)") == "Cocinero/a"
    assert successfactors.clean_title("Chef (m/f)") == "Chef (m/f)"


def test_eslbase_skips_stored_pages(tmp_path):
    from jobradar.db import connect, init_db
    from jobradar.store import upsert
    pages = []

    def fake(url):
        if "feed=" in url:
            return FEED
        pages.append(url)
        return PAGE
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    c = eslbase.ESLbase({"spain": "ES", "uk": "GB"}, pause=0, fetch_text=fake)
    c.bind(conn)
    assert [upsert(conn, p) for p in c.fetch()] == ["new", "seen"]
    assert len(pages) == 1                      # same job in two feeds: one page fetch
    c.bind(conn)
    assert [upsert(conn, p) for p in c.fetch()] == ["seen", "seen"] and len(pages) == 1
