from jobradar.normalize import (dedupe_key, detect_country, normalize_city,
                                 normalize_company, normalize_title)


def test_title_gender_tags_and_abbreviations():
    assert normalize_title("Sr. Marketing Manager (m/w/d)") == "senior marketing manager"
    assert normalize_title("Senior Marketing Manager (f/m/x)") == "senior marketing manager"
    assert normalize_title("Head of Finance (all genders)") == "head of finance"
    assert normalize_title("Projektleiter (w/m/d)") == "projektleiter"


def test_company_suffixes():
    assert normalize_company("Hello Lemon GmbH") == "hello lemon"
    assert normalize_company("homify GmbH & Co. KG") == "homify"
    assert normalize_company("Deerns Groep B.V.") == "deerns groep"
    assert normalize_company("Foo S.p.A.") == "foo"


def test_city_aliases():
    assert normalize_city("München") == "munich"
    assert normalize_city("Munich, Germany") == "munich"
    assert normalize_city("Milano, Italia") == "milan"
    assert normalize_city("Remote - Berlin") == "berlin"


def test_cross_source_variants_collide():
    a = dedupe_key("Foo GmbH", "Sr. Marketing Manager (m/w/d)", "München")
    b = dedupe_key("Foo", "Senior Marketing Manager", "Munich, Germany")
    assert a == b
    assert a != dedupe_key("Foo", "Senior Marketing Manager", "Berlin")


def test_country_detection():
    assert detect_country("London, England, United Kingdom") == "GB"
    assert detect_country("Milano") == "IT"
    assert detect_country("Altendorf, Schwyz, Schweiz") == "CH"
    assert detect_country("Zug") == "CH"
    assert detect_country("New York, NY, United States") == "US"
    assert detect_country("Somewhere", hint="es") == "ES"
    assert detect_country("Somewhere", hint="UK") == "GB"
    assert detect_country("Nowhereville") is None


def test_country_detection_messy_locations():
    assert detect_country("London Office - Hybrid") == "GB"
    assert detect_country("Munich - Berlin") == "DE"
    assert detect_country("Stuttgart Schockenriedstr. 17") == "DE"
    assert detect_country("Den Haag, Zuid-Holland, Nederland") == "NL"
    assert detect_country("Germany - Remote") == "DE"
    assert detect_country("New York, NY") == "US"
    assert detect_country("Remote job") is None


def test_gazetteer_and_language_tiebreak():
    from jobradar.geo import city_country, detect_language
    assert detect_country("Magdeburg") == "DE"
    assert detect_country("Bochum") == "DE"
    assert city_country("London") == "GB"  # beats London, Ontario on size
    de = "Wir suchen dich und bieten eine Stelle mit flexiblen Arbeitszeiten für unsere Kunden bei uns"
    en = "You will join our team and work with the best people for your career and this role"
    assert detect_language(de) == "de" and detect_language(en) == "en"
    assert detect_language("Hola") is None
    # "Valencia" is both a Spanish city and a Venezuelan one; Spanish text keeps it in ES.
    assert city_country("Valencia", "es") == "ES"


def test_hyphenated_place_names_stay_whole():
    assert normalize_city("Saint-Denis") == "saint denis"
    assert detect_country("Saint-Rémy-de-Provence") == "FR"
    assert normalize_city("UK - London") == "london"


def test_double_escaped_entities():
    from jobradar.normalize import html_to_text, unescape_all
    assert html_to_text("one of the world&amp;#x27;s leading") == "one of the world's leading"
    assert unescape_all("R&amp;amp;D") == "R&D"
