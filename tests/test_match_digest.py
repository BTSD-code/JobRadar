from pathlib import Path

import pytest

from jobradar import digest, match
from jobradar.db import connect, init_db
from jobradar.match import Profile


def db(tmp_path: Path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    return conn


def add(conn, title, country="DE", age_days=0, method="rule", company=None, gone_days=0, **labels):
    pid = conn.execute(
        "INSERT INTO postings (dedupe_key, company, title, location, country, url, first_seen, "
        "last_seen) VALUES (?,?,?,?,?,?, strftime('%Y-%m-%dT%H:%M:%fZ','now',?), "
        "strftime('%Y-%m-%dT%H:%M:%fZ','now',?))",
        (title, company or f"Acme {title}", title, "Berlin", country, f"https://x/{title}",
         f"-{age_days} days", f"-{gone_days} days"),
    ).lastrowid
    base = {"role_family": "data_analytics", "languages_required": "en", "remote": "hybrid",
            "industry": "other", "seniority": "unknown", "min_years": "none",
            "immigration_support": "not_mentioned", "languages_bonus": "none"}
    base.update(labels)
    for f, v in base.items():
        conn.execute("INSERT INTO classifications (posting_id, field, value, method) "
                     "VALUES (?,?,?,?)", (pid, f, v, method))
    conn.commit()
    return pid


P = Profile(countries=("DE", "IT"), role_families=("data_analytics",), languages=("en", "it"),
            industries=("finance_insurance",), seniority=("mid", "senior"),
            years_experience=4, needs_visa=True, top_n=5, max_age_days=3)


def test_filters(tmp_path):
    conn = db(tmp_path)
    add(conn, "ok")
    add(conn, "wrong role", role_family="healthcare_care")
    add(conn, "wrong country", country="FR")
    add(conn, "needs german", languages_required="de,en")
    add(conn, "any language", languages_required="any")
    add(conn, "remote unknown", remote="unknown")
    add(conn, "taken down", age_days=20, gone_days=5)      # not seen in recent fetches
    add(conn, "old but listed", age_days=20)                # still listed: counts
    titles = {m.title for m in match.top_matches(conn, P, n=50)}
    assert titles == {"ok", "any language", "remote unknown", "old but listed"}
    onsite_only = Profile(role_families=("data_analytics",), remote=("onsite",))
    add(conn, "multi", remote="hybrid,onsite")
    assert {m.title for m in match.top_matches(conn, onsite_only, n=50)} == {
        "multi", "remote unknown"}


def test_us_only_when_added_by_hand(tmp_path):
    from dataclasses import replace
    conn = db(tmp_path)
    add(conn, "berlin")
    add(conn, "new york", country="US")
    anywhere = Profile(role_families=("data_analytics",))
    assert {m.title for m in match.top_matches(conn, anywhere, n=50)} == {"berlin"}
    with_us = replace(anywhere, countries=("DE", "US"))
    assert {m.title for m in match.top_matches(conn, with_us, n=50)} == {"berlin", "new york"}


def test_score_order(tmp_path):
    conn = db(tmp_path)
    add(conn, "plain")
    add(conn, "bank", industry="finance_insurance")
    add(conn, "visa", immigration_support="yes")
    add(conn, "no visa", immigration_support="no")
    add(conn, "italian plus", languages_bonus="it")
    add(conn, "junior", seniority="junior")
    add(conn, "10 years", min_years="10")
    order = [m.title for m in match.top_matches(conn, P, n=50)]
    assert order[:3] == ["visa", "bank", "italian plus"]
    assert order[-1] == "no visa"
    assert order.index("plain") < order.index("junior") < order.index("10 years")


def test_visa_neutral_when_not_needed(tmp_path):
    conn = db(tmp_path)
    add(conn, "no visa", immigration_support="no")
    p = Profile(role_families=("data_analytics",), needs_visa=False)
    [m] = match.top_matches(conn, p)
    assert m.score == 0


def test_better_labels_win(tmp_path):
    conn = db(tmp_path)
    pid = add(conn, "x", role_family="other")
    conn.execute("INSERT INTO classifications (posting_id, field, value, method) "
                 "VALUES (?, 'role_family', 'data_analytics', 'llm')", (pid,))
    assert [m.title for m in match.top_matches(conn, P)] == ["x"]
    conn.execute("INSERT INTO classifications (posting_id, field, value, method) "
                 "VALUES (?, 'role_family', 'other', 'human')", (pid,))
    assert match.top_matches(conn, P) == []


def test_sent_postings_not_repeated(tmp_path):
    conn = db(tmp_path)
    a, b = add(conn, "a"), add(conn, "b")
    assert [m.posting_id for m in match.top_matches(conn, P, exclude={a})] == [b]


def test_counts(tmp_path):
    conn = db(tmp_path)
    add(conn, "ok")
    add(conn, "old fr", country="FR", age_days=10)
    add(conn, "nurse", role_family="healthcare_care")
    rows = dict((name, (a, b)) for name, a, b in match.filter_counts(conn, P))
    assert rows["all postings"] == (2, 3)
    assert rows["+ country"] == (2, 2)
    assert rows["+ role family"] == (1, 1)


def test_profile_file(tmp_path):
    f = tmp_path / "profile.toml"
    f.write_text('countries = ["it", "de"]\nrole_families = ["Data_Analytics"]\nneeds_visa = true\n')
    p = Profile.load(f)
    assert p.countries == ("IT", "DE") and p.role_families == ("data_analytics",) and p.needs_visa
    f.write_text("colour = 1\n")
    with pytest.raises(ValueError):
        Profile.load(f)
    # the shipped example must load
    Profile.load(Path(__file__).parent.parent / "profile.example.toml")


def test_snippet():
    text = ("Acme is a leading bank with 5000 people.\nWe value diversity.\n"
            "Your tasks\n- Build dashboards in Power BI for the risk team\n- Talk to traders\n")
    assert match.make_snippet(text).startswith("Build dashboards in Power BI")
    assert match.make_snippet("Wir suchen dich.\nIhre Aufgaben:\nDaten analysieren") == \
        "Daten analysieren"
    long = "word " * 200
    s = match.make_snippet(long)
    assert s.endswith("…") and len(s) <= match.SNIPPET_CHARS + 1
    assert match.make_snippet("Short posting.") == "Short posting."


def test_keywords(tmp_path):
    from jobradar.store import compress
    conn = db(tmp_path)
    add(conn, "Data Analyst")
    q = add(conn, "Quant Analyst")
    d = add(conn, "BI Analyst")
    conn.execute("UPDATE postings SET description=? WHERE id=?", (compress("We use Python daily"), d))
    conn.execute("UPDATE postings SET description=? WHERE id=?",
                 (compress("python sql risk trading quant"), q))
    p = Profile(role_families=("data_analytics",), keywords=("quant", "python", "sql", "risk",
                                                             "trading", "r"))
    ms = match.top_matches(conn, p)
    assert [m.title for m in ms] == ["Quant Analyst", "BI Analyst", "Data Analyst"]
    assert ms[0].score == match.WEIGHTS["keyword_cap"]   # 30 + 10*4, capped at 60
    assert ms[1].score == 10 and ms[1].reasons[0] == "keywords:python"
    assert ms[2].score == 0                            # "r" doesn't match inside words


def test_seniority_nudges_and_supported_countries(tmp_path):
    conn = db(tmp_path)
    for lvl in ("intern", "junior", "mid", "senior", "lead", "unknown"):
        add(conn, lvl, seniority=lvl)
    add(conn, "tokyo", country="JP")
    p = Profile(role_families=("data_analytics",), seniority=("junior",))
    got = {m.title: m.score for m in match.top_matches(conn, p, n=50)}
    assert set(got) == {"intern", "junior", "mid", "senior", "lead", "unknown"}   # no filter
    assert got["junior"] == 10 and got["mid"] == 0 and got["unknown"] == 0
    assert got["intern"] == -10 and got["senior"] == -100 and got["lead"] == -100


def test_weights_are_whole_points(tmp_path):
    conn = db(tmp_path)
    add(conn, "bank", industry="finance_insurance", seniority="mid")
    [m] = match.top_matches(conn, P)
    assert m.score == 30 and isinstance(m.score, int)


def test_traits_small_nudge(tmp_path):
    from jobradar.store import compress
    conn = db(tmp_path)
    a = add(conn, "a")
    conn.execute("UPDATE postings SET description=? WHERE id=?",
                 (compress("We want careful, patient, kind, calm, tidy and punctual people"), a))
    p = Profile(role_families=("data_analytics",),
                traits=("careful", "patient", "kind", "calm", "tidy", "punctual"))
    [m] = match.top_matches(conn, p)
    assert m.score == match.WEIGHTS["trait_cap"] == 5


def test_split_role_family(tmp_path):
    from jobradar import rules
    assert rules.role_family("English Teacher for Kids", "") == "education"
    assert rules.role_family("Senior Researcher, Human Rights and AI", "") == "research"
    f = tmp_path / "p.toml"
    f.write_text('role_families = ["education_research"]\n')
    assert Profile.load(f).role_families == ("education", "research")
    conn = db(tmp_path)
    add(conn, "old label", role_family="education_research")
    add(conn, "teacher", role_family="education")
    p = Profile(role_families=("education",))
    assert {m.title for m in match.top_matches(conn, p, n=9)} == {"old label", "teacher"}


def test_per_missing_year_and_visa_no(tmp_path):
    conn = db(tmp_path)
    for y in ("4", "5", "6"):
        add(conn, f"y{y}", min_years=y)
    add(conn, "no visa", immigration_support="no")
    got = {m.title: m.score for m in match.top_matches(conn, P, n=9)}
    assert got["y4"] == 0 and got["y5"] == -20 and got["y6"] == -40     # P has 4 years
    assert got["no visa"] == -400


def test_agency_header_becomes_facts_and_snippet_ends_a_sentence():
    from jobradar.match import make_snippet, split_header
    t = ("Position: Exhibition Stand / 3d Designer Location: Bristol Salary: 25-45k Ref: 225-4790 "
         "Our client is currently looking for a 3d designer to join the studio team. " * 1
         + "The company designs exhibition stands for a variety of clients. " * 8)
    facts, rest = split_header(t)
    assert facts == {"salary": "25-45k"} and rest.startswith("Our client")
    snip = make_snippet(rest)
    assert snip.endswith(".") and 400 <= len(snip) <= 560
    assert split_header("Role: We hire. Great team.")[0] == {}        # a heading, not a header
    assert split_header("We need Salary: none")[0] == {}               # not at the start


def test_own_profile_moves_to_profiles_folder(tmp_path, monkeypatch):
    from jobradar import match
    monkeypatch.chdir(tmp_path)
    (tmp_path / "profiles").mkdir()
    assert match.own_profile_path() == Path("profiles/me.toml")
    Path("profile.toml").write_text("")
    assert match.own_profile_path() == Path("profile.toml")          # old place still works
    Path("profiles/me.toml").write_text("")
    assert match.own_profile_path() == Path("profiles/me.toml")      # new place wins
    assert match.user_key(Path("profiles/me.toml")) == match.user_key(Path("profile.toml")) == "me"


def test_one_per_company_per_day_next_one_tomorrow(tmp_path):
    conn = db(tmp_path)
    a = add(conn, "Analyst", company="Lendable")
    b = add(conn, "Strategy Analyst", company="Lendable", age_days=1)
    c = add(conn, "Data Analyst", company="Other")
    first = digest.pick(conn, P, 5, set())
    assert {m.posting_id for m in first} == {a, c}
    assert [m.posting_id for m in digest.pick(conn, P, 5, {a, c})] == [b]


def test_rerank_pool_two_per_company_digest_one(tmp_path, monkeypatch):
    from jobradar import rerank
    conn = db(tmp_path)
    a = add(conn, "Analyst", company="Lendable")
    b = add(conn, "Strategy Analyst", company="Lendable")
    add(conn, "Graduate Analyst", company="Lendable", age_days=2)   # oldest: left out
    c = add(conn, "Data Analyst", company="Other")
    seen = {}

    def fake(p, pool, texts, key):
        seen["pool"] = [m.posting_id for m in pool]
        return sorted(pool, key=lambda m: m.posting_id != b)   # LLM prefers b
    monkeypatch.setattr(rerank, "rerank", fake)
    out = digest.pick(conn, P, 5, set(), rerank_key="k")
    assert len(seen["pool"]) == 3 and c in seen["pool"]
    assert [m.posting_id for m in out] == [b, c]


def test_native_speaker_filter():
    from jobradar.match import Match, _native_ok
    m = Match(1, "English teacher", "Academy", "Madrid", "ES", "https://x", "",
              {"native_required": "en"})
    assert not _native_ok(Profile(), m)
    assert _native_ok(Profile(native_languages=("en", "ru")), m)
    m.labels["native_required"] = "none"
    assert _native_ok(Profile(), m)


def test_picked_specialty_terms_are_not_called_your_keywords(tmp_path):
    """Search terms from roles/industries picked in settings were shown as "your
    keywords" to someone who typed none."""
    from jobradar import names
    from jobradar.store import compress
    conn = db(tmp_path)
    d = add(conn, "Business Development Representative")
    conn.execute("UPDATE postings SET description=? WHERE id=?",
                 (compress("Join as a BDR. We fund growth."), d))
    p = Profile(specialties=("sales_bizdev/bizdev",), sub_industries=("finance_insurance/asset",))
    m = match.top_matches(conn, p)[0]
    assert not any(r.startswith("keywords:") for r in m.reasons)
    pick = next(r for r in m.reasons if r.startswith("picks:"))
    assert names.reason(pick) == ("matches your choice of Business development "
                                       "(business development, bdr); "
                                       "Asset management / funds (fund)")
    p = Profile(keywords=("BDR",), specialties=("sales_bizdev/bizdev",))
    m = match.top_matches(conn, p)[0]
    assert "keywords:BDR" in m.reasons and "picks:roles:sales_bizdev/bizdev=business development" in m.reasons


def test_skills_and_keywords_show_apart(tmp_path):
    from jobradar import names
    from jobradar.store import compress
    conn = db(tmp_path)
    d = add(conn, "Marketing Manager")
    conn.execute("UPDATE postings SET description=? WHERE id=?",
                 (compress("Fashion marketing role. Excel a plus."), d))
    p = Profile(keywords=("fashion marketing",), skills=("Excel",))
    m = match.top_matches(conn, p)[0]
    assert m.reasons[:2] == ["keywords:fashion marketing", "skills:Excel"]
    assert names.reason("skills:Excel") == "your skills: Excel"


def test_phrase_words_apart_get_a_smaller_boost(tmp_path):
    from jobradar.store import compress
    conn = db(tmp_path)
    together = add(conn, "Fashion Marketing Lead")
    apart = add(conn, "Marketing Manager")
    neither = add(conn, "Sales Manager")
    for pid, desc in ((apart, "A FASHION house."), (neither, "Fashion house.")):
        conn.execute("UPDATE postings SET description=? WHERE id=?", (compress(desc), pid))
    p = Profile(keywords=("fashion marketing",))
    by = {m.posting_id: m for m in match.top_matches(conn, p)}
    assert by[together].score == match.WEIGHTS["keyword_title"]
    assert by[apart].score == match.WEIGHTS["keyword_words"]
    assert "keywords:fashion + marketing" in by[apart].reasons
    assert by[neither].score == 0
    # search terms of picked specialties don't get the "apart" boost
    p = Profile(specialties=("sales_bizdev/bizdev",))
    assert {m.posting_id: m for m in match.top_matches(conn, p)}[neither].score == 0


def test_digest_render_and_mark_sent(tmp_path):
    conn = db(tmp_path)
    a = add(conn, "Credit Risk Analyst", "GB", company="Acme")
    P = match.Profile(countries=("GB",), role_families=("data_analytics",))
    ms = digest.pick(conn, P, 5, digest.sent_ids(conn, "me"))
    assert [m.posting_id for m in ms] == [a]
    text = digest.render(ms)
    assert "Credit Risk Analyst" in text and "Acme" in text and "1 new" in text
    assert "## 1. [Credit Risk Analyst]" in digest.render(ms, markdown=True)
    digest.record_sent(conn, "me", ms)
    assert digest.pick(conn, P, 5, digest.sent_ids(conn, "me")) == []
    assert "nothing new" in digest.render([])
