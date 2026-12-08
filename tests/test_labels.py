from collections import Counter
from pathlib import Path

from jobradar import labels
from jobradar.db import connect, init_db
from jobradar.models import RawPosting
from jobradar.store import upsert


def db_with_postings(tmp_path: Path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    cities = {"DE": "Berlin", "GB": "London", "IT": "Milano", "FR": "Paris", "ES": "Madrid"}
    i = 0
    for cc, city in cities.items():
        for j in range(40):
            i += 1
            desc = "We offer visa sponsorship." if j < 4 else "A plain job."
            upsert(conn, RawPosting(source="t", source_id=str(i), company=f"C{i}",
                                    title=f"Job {i}", url=f"https://x/{i}", location=city,
                                    country_hint=cc, description=desc))
    upsert(conn, RawPosting(source="t", source_id="us", company="U", title="Job",
                            url="https://x/us", location="Austin", country_hint="US",
                            description="visa"))
    conn.commit()
    return conn


def test_sample_is_stratified_and_reproducible(tmp_path):
    conn = db_with_postings(tmp_path)
    rows = labels.build_sample(conn, n=50)
    assert rows == labels.build_sample(conn, n=50)
    assert Counter(r["country"] for r in rows) == {c: 10 for c in labels.TARGET_COUNTRIES}
    # 4 of 40 per country have a hint (10%), but the sample takes at least 30%... capped at 4
    assert all(sum(r["hint"] for r in rows if r["country"] == c) == 3
               for c in labels.TARGET_COUNTRIES)
    hinted = next(r for r in rows if r["hint"])
    assert hinted["cell_population"] == 4
    assert sorted(r["order"] for r in rows) == list(range(1, 51))


def test_label_loop_saves_skips_undoes_and_resumes(tmp_path):
    conn = db_with_postings(tmp_path)
    sample, out = tmp_path / "sample.csv", tmp_path / "labels.csv"
    labels.write_csv(sample, labels.SAMPLE_COLUMNS, labels.build_sample(conn, n=10))
    answers = iter([
        "", "x", "y", "de, EN", "-", "h", "u", "s", "-", "sw", "", "",   # posting 1 ("x" is rejected)
        "s", "dup",                                             # posting 2 skipped
        "undo",                                                  # undo the skip
        "", "m", "-", "sp", "o,h", "j", "2", "da", "fi", "first job",  # posting 2 labelled
        "q",
    ])
    labels.label_loop(conn, sample, out, ask=lambda _: next(answers))
    rows = labels.read_csv(out)
    assert len(rows) == 2
    assert rows[0]["immigration_support"] == "yes"
    assert rows[0]["languages_required"] == "de,en"
    assert rows[0]["industry"] == ""                         # skipped with Enter
    assert rows[1]["languages_required"] == "none"
    assert rows[1]["languages_bonus"] == "es" and rows[1]["remote"] == "hybrid,onsite"
    assert rows[1]["industry"] == "finance_insurance"
    assert rows[1]["min_years"] == "2" and rows[0]["min_years"] == "none"
    assert rows[1]["role_family"] == "data_analytics" and rows[1]["note"] == "first job"
    # resume: the next run starts at posting 3
    answers = iter(["q"])
    labels.label_loop(conn, sample, out, ask=lambda _: next(answers))
    assert len(labels.read_csv(out)) == 2


def test_old_labels_file_gets_new_columns(tmp_path):
    out = tmp_path / "labels.csv"
    out.write_text("dedupe_key,skipped,immigration_support,languages_required,remote,"
                   "seniority,role_family,note,labelled_at\nk1,,yes,de,hybrid,senior,"
                   "software_it,,2026-11-26T12:00:00Z\n", encoding="utf-8")
    labels.append_label(out, {"dedupe_key": "k2", "languages_bonus": "es"})
    rows = labels.read_csv(out)
    assert rows[0]["role_family"] == "software_it" and rows[0]["languages_bonus"] == ""
    assert rows[1]["languages_bonus"] == "es"


def test_star_means_all():
    remote = next(f for f in labels.FIELDS if f.name == "remote")
    bonus = next(f for f in labels.FIELDS if f.name == "languages_bonus")
    assert remote.parse("*") == "hybrid,onsite,remote"
    assert bonus.parse("*") == "any"


def test_highlight():
    out = labels.highlight("Hybrid role. Fluent German (C1) required. Senior, 5+ years. IT team.")
    assert "\033[" in out and out.count(labels._RESET) == 6          # "Fluent" too
    assert labels.highlight("de la empresa").count(labels._RESET) == 0
    assert [labels.highlights_on(i) for i in (4, 5, 6)] == [True, True, True]


def test_highlight_immigration_words():
    out = labels.highlight("Eine gültige Arbeitserlaubnis ist erforderlich.")
    assert labels._COLORS["blue"] + "Arbeitserlaubnis" in out


def test_label_fix_reasks_only_split_values(tmp_path, monkeypatch):
    from jobradar import labels
    from jobradar.db import connect, init_db
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    for k in ("a", "b"):
        conn.execute("INSERT INTO postings (dedupe_key, company, title, url) VALUES (?,?,?,?)",
                     (k, "C", "T", "u"))
    path = tmp_path / "labels.csv"
    labels.write_csv(path, labels.LABEL_COLUMNS, [
        {"dedupe_key": "a", "role_family": "education_research"},
        {"dedupe_key": "b", "role_family": "software_it"}])
    answers = iter(["ed"])
    assert labels.label_fix(conn, path, ask=lambda _: next(answers)) == 1
    rows = labels.read_csv(path)
    assert [r["role_family"] for r in rows] == ["education", "software_it"]


def test_sample_caps_per_company_and_keeps_labelled(tmp_path):
    from jobradar import evaluate
    conn = db_with_postings(tmp_path)
    for i in range(30):                      # one big Spanish employer
        upsert(conn, RawPosting(source="t", source_id=f"big{i}", company="BigCo",
                                title=f"Role {i}", url=f"https://x/big{i}", location="Madrid",
                                country_hint="ES", description="Wir suchen"))
    conn.commit()
    plain = labels.build_sample(conn, n=50, countries=("ES",))
    assert sum(r["company"] == "bigco" for r in plain) > 5
    keep = tuple(r["dedupe_key"] for r in plain if r["company"] == "bigco")[:7]
    rows = labels.build_sample(conn, n=50, countries=("ES",), per_company=2, keep=keep)
    assert {r["dedupe_key"] for r in rows[:7]} == set(keep)          # kept, first
    assert sum(r["company"] == "bigco" for r in rows) == 7           # no new BigCo beyond them
    assert all(c <= 2 for comp, c in Counter(r["company"] for r in rows[7:]).items()
               if comp != "bigco")
    big = next(r for r in rows if r["company"] == "bigco")
    assert big["company_population"] == 30
    # scoring weights each company back to its share of the cell
    sample, labs = tmp_path / "s.csv", tmp_path / "l.csv"
    labels.write_csv(sample, labels.SAMPLE_COLUMNS, rows)
    for r in rows:
        labels.append_label(labs, {c: "" for c in labels.LABEL_COLUMNS} | {"dedupe_key": r["dedupe_key"]})
    ex = {e["key"]: e["weight"] for e in evaluate.load_examples(conn, sample, labs)}
    assert ex[big["dedupe_key"]] == 30 / 7
