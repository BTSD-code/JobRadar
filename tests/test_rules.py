from pathlib import Path

from jobradar import evaluate, labels, rules
from jobradar.db import connect, init_db
from jobradar.models import RawPosting
from jobradar.store import upsert

GERMAN = ("Wir suchen dich für unser Team. Du bist mit uns und wir sind für dich da, "
          "die Arbeit bei uns ist eine sinnvolle Aufgabe mit Kollegen. ")


def test_immigration_traps():
    imm = rules.immigration_support
    assert imm("", "We sponsor your Deutschlandticket and gym.") == "not_mentioned"
    assert imm("", "Open to all candidates without requiring visa sponsorship.") == "no"
    assert imm("", "We are unable to offer visa sponsorship for this role.") == "no"
    assert imm("", "Relocation package and visa sponsorship provided.") == "yes"
    assert imm("", "Relocation assistance will not be provided for this role.") == "not_mentioned"
    assert imm("", "Relocation support offered, but you must have the right to work in the UK.") == "no"
    assert imm("", "Unterstützung beim Umzug und Visum.") == "yes"
    assert imm("", "You must have a UK work permit.") == "no"


def test_languages():
    lang = rules.languages_required
    assert lang("", "Fluent English and German required.") == "de,en"
    assert lang("", "Excellent English. French is a plus.") == "en"
    assert lang("", GERMAN * 3) == "de"                       # implied by posting language
    assert lang("", GERMAN * 3 + "Sehr gute Englischkenntnisse.") == "de,en"
    assert lang("Customer Success (Italian speaking)", "We are growing.") == "it"
    assert lang("", "Build data pipelines.") == "none"
    bonus = rules.languages_bonus
    assert bonus("", "Excellent English. Spanish speaking, desirable but not essential.") == "es"
    assert lang("", "Excellent English. Spanish speaking, desirable but not essential.") == "en"
    assert bonus("", "Fluent German required.") == "none"
    assert rules.min_years("", "At least 2 years in a customer-facing role.") == "2"
    assert rules.min_years("", "No experience needed.") == "none"


def test_remote_and_seniority():
    assert rules.remote("Engineer (Remote)", "") == "remote"
    assert rules.remote("", "Hybrid, 3 days in the office.") == "hybrid"
    assert rules.remote("", "Télétravail complet possible.") == "remote"
    assert rules.remote("", "Work on site in Milan.") == "onsite"
    assert rules.remote("", "Nothing said.") == "onsite"
    assert rules.remote_explicit("", "Nothing said.") == "unknown"
    assert rules.seniority("Werkstudent Marketing (m/w/d)", "") == "intern"
    assert rules.seniority("Head of Product", "") == "exec"
    assert rules.seniority("Senior Data Scientist", "") == "senior"
    assert rules.seniority("Data Scientist", "At least 3 years of experience.") == "mid"
    assert rules.seniority("Data Scientist", "") == "unknown"


def test_role_family():
    rf = rules.role_family
    assert rf("Projektleiter (m/w/d)", "Projekte im Hochbau, Baustelle, TGA") == "construction_trades"
    assert rf("Project Manager", "Run software delivery projects.") == "management_exec"
    assert rf("Senior Software Engineer", "") == "software_it"
    assert rf("Quantitative Researcher", "") == "data_analytics"
    assert rf("Key Account Manager", "") == "sales_bizdev"
    assert rf("Werkstudent Grafikdesign", "") == "product_design"


def test_industry():
    ind = rules.industry
    assert ind("Data Scientist", "We are a digital bank. Our lending and payments products, "
                                 "built on our cloud platform.") == "finance_insurance"
    assert ind("Engineer", "Wir sind ein Energie-Unternehmen: Solar, Wärmepumpe, Batterie.") \
        == "energy_utilities"
    assert ind("Clerk", "Join us.") == "other"


def test_classify_all_and_score(tmp_path: Path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    for i, (title, desc) in enumerate([
        ("Senior Software Engineer", "Fluent English. Hybrid. Visa sponsorship available."),
        ("Junior Accountant", "Fluent English. On-site. Right to work in the UK required."),
        ("Data Analyst", "Fluent English. Python and SQL."),
    ]):
        upsert(conn, RawPosting(source="t", source_id=str(i), company=f"C{i}", title=title,
                                url=f"https://x/{i}", location="London", country_hint="GB",
                                description=desc, remote=(i >= 1)))
    assert rules.classify_all(conn) == 3
    assert rules.classify_all(conn) == 0                      # only new postings
    got = dict(conn.execute("SELECT p.title, c.value FROM classifications c JOIN postings p "
                            "ON p.id=c.posting_id WHERE field='remote'").fetchall())
    # The source flag fills in only where the text names no arrangement.
    assert got == {"Senior Software Engineer": "hybrid", "Junior Accountant": "onsite",
                   "Data Analyst": "remote"}

    keys = [r[0] for r in conn.execute("SELECT dedupe_key FROM postings ORDER BY id")]
    sample, out = tmp_path / "s.csv", tmp_path / "l.csv"
    labels.write_csv(sample, labels.SAMPLE_COLUMNS, [
        {"order": 1, "dedupe_key": keys[0], "country": "GB", "hint": 1, "cell_population": 10},
        {"order": 2, "dedupe_key": keys[1], "country": "GB", "hint": 0, "cell_population": 90},
    ])
    truth = {"languages_required": "en", "remote": "hybrid", "role_family": "software_it",
             "seniority": "senior"}
    labels.append_label(out, {"dedupe_key": keys[0], "immigration_support": "yes", **truth})
    labels.append_label(out, {"dedupe_key": keys[1], "immigration_support": "yes", **truth})
    examples = evaluate.load_examples(conn, sample, out)
    report = evaluate.score(examples, rules.classify)
    imm = report["immigration_support"]
    assert abs(imm["accuracy"] - 0.10) < 1e-9                 # weighted 10 vs 90
    assert imm["values"]["yes"]["recall"] == 0.10 and imm["values"]["yes"]["n_true"] == 2
    assert report["languages_required"]["accuracy"] == 1.0
    assert "immigration_support" in evaluate.format_report(report)


def test_classify_all_redoes_older_rule_versions(tmp_path):
    from jobradar import rules
    from jobradar.db import connect, init_db
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    pid = conn.execute("INSERT INTO postings (dedupe_key, company, title, url) "
                       "VALUES ('k', 'Bank AG', 'Data Analyst', 'u')").lastrowid
    conn.execute("INSERT INTO classifications (posting_id, field, value, method, prompt_version) "
                 "VALUES (?, 'role_family', 'other', 'rule', 'rules-v1')", (pid,))
    assert rules.classify_all(conn) == 1
    assert rules.classify_all(conn) == 0
    fields = {r[0] for r in conn.execute(
        "SELECT field FROM classifications WHERE posting_id=? AND prompt_version=?",
        (pid, rules.RULES_VERSION))}
    assert "industry" in fields and "role_family" in fields


def test_nordic_languages_in_title():
    from jobradar import rules, match
    assert rules.languages_required("Management Graduate Program (Danish speaker)", "We hire.") \
        == "da"
    assert "scandinavian" in rules.languages_required("Sales rep (Scandinavian speaker)", "")
    p = match.Profile(languages=("en", "no"))
    m = match.Match(1, "t", "c", None, None, "u", "", {"languages_required": "en,scandinavian"})
    assert match._languages_ok(p, m)
    assert not match._languages_ok(match.Profile(languages=("en",)), m)


def test_scoring_equivalences(tmp_path):
    from jobradar import evaluate
    ex = [{"key": "k", "title": "t", "text": "", "weight": 1.0,
           "truth": {"min_years": "0", "languages_required": "ru"}}]
    rep = evaluate.score(ex, lambda t, x: {f.name: ("none" if f.name == "min_years" else "ru")
                                           for f in labels.FIELDS})
    assert rep["min_years"]["accuracy"] == 1.0
    assert rep["languages_required"]["accuracy"] == 1.0


def test_native_speaker_and_passport():
    assert rules.native_required("", "Native English speaker required.") == "en"
    assert rules.native_required("", "Madrelingua inglese.") == "en"
    assert rules.native_required("", "Near-native English.") == "none"
    assert rules.native_required("", "Native English speaker preferred.") == "none"
    assert rules.native_required("", "Fluent English, native-level.") == "none"
    assert rules.immigration_support("", "You must hold an EU passport.") == "no"
    assert rules.immigration_support("", "Se requiere pasaporte europeo.") == "no"
    assert "native_required" in rules.classify("Teacher", "Native English speaker required.")


def test_spanish_is_not_read_as_dutch():
    from jobradar.geo import detect_language
    es = ("Buscamos un administrativo para nuestra oficina de Madrid. Contrato indefinido en "
          "jornada completa. Se requiere experiencia en gestión de facturas y atención a clientes.")
    assert detect_language(es) == "es"
    assert rules.languages_required("Administrativo/a", es) == "es"


def test_short_german_posting_takes_language_from_title():
    assert rules.languages_required("Lagermitarbeiter (m/w/d)", "Beruf: Lagerhelfer\nEintritt ab: 2026-12-01") == "de"


def test_years_in_other_languages_and_not_ages():
    assert rules.min_years("", "Experiencia mínima de 1 año en recepción") == "1"
    assert rules.min_years("", "esperienza da 3 a 5 anni") == "3"
    assert rules.min_years("", "at least a two-year teaching experience") == "2"
    assert rules.min_years("", "Students are aged 11 to 17 years old. Some experience helps.") == "none"
    assert rules.min_years("", "For over 50 years we have run English courses.") == "none"


def test_front_line_and_trade_titles():
    assert rules.role_family("Shop Assistant", "") == "hospitality_retail"
    assert rules.role_family("Recepcionista de hotel", "") == "hospitality_retail"
    assert rules.role_family("English Language Assistant", "") == "education"
    assert rules.role_family("Carretillero/a", "") == "logistics_transport"
    assert rules.role_family("Electricista obra", "") == "construction_trades"
    assert rules.role_family("Academic Programme Manager", "") == "education"
    assert rules.role_family("Quality Controller", "") != "finance_accounting"


def test_spanish_right_to_work():
    assert rules.immigration_support("", "Imprescindible papeles en regla.") == "no"


def test_years_in_french():
    assert rules.min_years("", "Vous justifiez d’une expérience d'au moins 4 ans en cabinet.") == "4"


def test_posting_language_always_counts_as_required():
    es = ("Combinarás la formación con actividad comercial, participando activamente en la "
          "comercialización de productos y servicios del mundo asegurador y financiero. "
          "Gestionarás tu propia cartera de clientes.")
    assert rules.languages_required("Agente Comercial", es) == "es"
    en = ("We are hiring a product engineer to join our team. You will build our platform "
          "with the best tools for our users and work with the team that runs it.")
    assert rules.languages_required("Product Engineer", en) == "en"
    assert rules.classify("Product Engineer", en)["languages_required"] == "en"


def test_short_posting_falls_back_to_country_language():
    assert rules.languages_required("Cameriere/a ai piani", "Employment type: stagionale", "IT") == "it"
    assert rules.languages_required("Sachbearbeiter Kundenservice", "Beruf: Sachbearbeiter", "DE") == "de"
    assert rules.languages_required("PhD student (m/f/d)", "Beruf: Doktorand", "DE") == "en"
    assert rules.classify("Camarero/a", "Jornada: completa", country="ES")["languages_required"] == "es"
    assert rules.languages_required("Lagerarbetare", "Heltid", "SE") == "sv"


def test_spanish_posting_is_filtered_for_a_non_spanish_speaker():
    from jobradar import match
    p = match.Profile(languages=("en", "it"))
    m = match.Match(posting_id=1, title="Agente Comercial", company="", location=None,
                    country="ES", url="", first_seen="", labels={"languages_required": "es"})
    assert not match._languages_ok(p, m)
    m.labels["languages_required"] = "en"
    assert match._languages_ok(p, m)


def test_industry_from_employer_and_source():
    ad = "Join our marketing team. We love digital media, campaigns and brand."
    assert rules.industry("Receptionist", ad, "Meliá Hotels International") == "hospitality_travel_food"
    assert rules.industry("Engineer", ad, "deliveroo") == "hospitality_travel_food"
    assert rules.industry("Teacher", ad, "Colegio X", "tefl.com") == "education_research"
    assert rules.classify("Engineer", ad, "Monzo", source="greenhouse:monzo")["industry"] \
        == "tech_software"


def test_old_unknown_remote_labels_score_as_onsite():
    from jobradar import evaluate
    assert evaluate._same("remote", "unknown") == "onsite"


def test_role_family_falls_back_to_specialty_words():
    assert rules.role_family("Accounts Payable Specialist", "") == "finance_accounting"
    assert rules.role_family("Managing Editor", "") == "marketing_comms"
    assert rules.role_family("Security Officer", "") == "other"        # ambiguous word alone
    assert rules.role_family("Anaplan Model Builder", "") == "other"


def test_v12_remote_choice_and_teletrabajo():
    assert rules.remote_explicit("Dev", "You can work from home, from our office, or both.") == "hybrid,onsite,remote"
    assert rules.remote_explicit("Dev", "Teletrabajo: Híbrido\nMore text") == "hybrid"
    assert rules.remote_explicit("Teacher", "Teach from anywhere in the world.") == "remote"


def test_v12_role_family_extra_titles():
    assert rules.role_family("Kommissionierer (m/w/d)", "") == "logistics_transport"
    assert rules.role_family("Reinigungskraft (m/w/d)", "") == "hospitality_retail"
    assert rules.role_family("Erzieher (m/w/d)", "") == "education"
    assert rules.role_family("Niederlassungsleiter (m/w/d)", "") == "management_exec"


def test_v12_agency_and_retail_industry():
    assert rules.industry("Operaio Montaggio Mobili", "Randstad cerca operai.", "Randstad", "randstad.it") \
        == "manufacturing_industrial"
    assert rules.industry("Fachkaufmann Personal (m/w/d)", "Wir suchen.", "WEISS Personalmanagement GmbH",
                          "bundesagentur") == "professional_services"
    assert rules.industry("Shop Assistant", "Work in our shop.", "Zammit Ltd", "eures") == "retail_consumer"
