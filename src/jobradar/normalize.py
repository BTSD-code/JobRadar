"""Normalization before dedupe.

The dedupe key is a hash of normalized company, title and city. Normalizing
first matters: "Sr. Marketing Manager (m/w/d)" at "Foo GmbH" in "München"
and "Senior Marketing Manager" at "Foo" in "Munich" must collide.
"""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata

# Gender / inclusivity tags common in German, French and Spanish titles.
_GENDER_TAG = re.compile(
    r"[\(\[]\s*(?:m|w|d|f|x|h|gn|mwd|all genders?|alle geschlechter|any gender|"
    r"[mwfdxh]\s*[/|,]\s*[mwfdxh](?:\s*[/|,]\s*[mwfdxh])?)\s*[\)\]]",
    re.I,
)
_TITLE_ABBREV = [
    (re.compile(r"\bsr\b\.?", re.I), "senior"),
    (re.compile(r"\bjr\b\.?", re.I), "junior"),
    (re.compile(r"\bmgr\b\.?", re.I), "manager"),
    (re.compile(r"\beng\b\.?", re.I), "engineer"),
    (re.compile(r"\bdev\b\.?", re.I), "developer"),
]
_COMPANY_SUFFIX = re.compile(
    r"\b(?:gmbh(?:\s*&\s*co\.?\s*kg)?|ag|se|kg|kgaa|mbh|ug|ltd|limited|plc|llp|inc|corp|"
    r"llc|b\.?\s*v|n\.?\s*v|s\.?\s*a\.?\s*s|s\.?\s*a|s\.?\s*l\.?\s*u?|s\.?\s*r\.?\s*l|"
    r"s\.?\s*p\.?\s*a|sarl|sas|group|holding)\b\.?",
    re.I,
)

# City spellings -> one canonical English name.
CITY_ALIASES = {
    "münchen": "munich", "muenchen": "munich", "köln": "cologne", "koeln": "cologne",
    "nürnberg": "nuremberg", "nuernberg": "nuremberg", "frankfurt am main": "frankfurt",
    "milano": "milan", "roma": "rome", "torino": "turin", "firenze": "florence",
    "napoli": "naples", "genova": "genoa", "venezia": "venice",
    "sevilla": "seville", "zaragoza": "saragossa", "a coruña": "a coruna",
    "zürich": "zurich", "wien": "vienna", "lisboa": "lisbon", "praha": "prague",
}

# City -> country, for the five target countries plus common leaks.
CITY_COUNTRY = {
    # Germany
    **{c: "DE" for c in [
        "berlin", "munich", "hamburg", "frankfurt", "cologne", "düsseldorf", "duesseldorf",
        "stuttgart", "leipzig", "dresden", "hanover", "hannover", "nuremberg", "bonn",
        "bremen", "essen", "dortmund", "mannheim", "karlsruhe", "heidelberg", "potsdam",
        "bochum", "duisburg", "wuppertal", "bielefeld", "münster", "muenster", "augsburg",
        "wiesbaden", "mainz", "darmstadt", "ulm", "magdeburg", "kiel", "lübeck", "luebeck",
        "rostock", "erfurt", "jena", "halle", "kassel", "braunschweig", "freiburg",
        "regensburg", "ingolstadt", "würzburg", "wuerzburg", "neuss", "krefeld", "aachen",
        "chemnitz", "saarbrücken", "saarbruecken", "osnabrück", "osnabrueck", "oldenburg",
        "paderborn", "gelsenkirchen", "mönchengladbach", "moenchengladbach", "oberhausen",
        "heilbronn", "pforzheim", "göttingen", "goettingen", "wolfsburg", "erlangen",
        "fürth", "fuerth", "trier", "koblenz", "siegen", "hagen", "witten", "hamm",
        "leverkusen", "solingen", "offenbach", "memmingen", "kempten", "rosenheim",
        "landshut", "passau", "bamberg", "bayreuth", "konstanz", "reutlingen", "tübingen",
        "tuebingen", "esslingen", "ludwigsburg", "sindelfingen", "böblingen", "boeblingen",
        "gräfelfing", "garching", "unterföhring", "eschborn", "walldorf", "herzogenaurach"]},
    # UK
    **{c: "GB" for c in [
        "london", "manchester", "edinburgh", "glasgow", "birmingham", "bristol", "leeds",
        "cambridge", "oxford", "liverpool", "belfast", "cardiff", "reading", "brighton",
        "sheffield", "newcastle", "nottingham", "leicester", "coventry", "southampton",
        "portsmouth", "aberdeen", "dundee", "york", "milton keynes", "slough", "swindon",
        "norwich", "exeter", "plymouth", "derby", "stoke on trent", "bath", "guildford",
        "watford", "luton", "peterborough", "ipswich", "chelmsford", "basingstoke"]},
    # Italy
    **{c: "IT" for c in [
        "milan", "rome", "turin", "florence", "bologna", "naples", "genoa", "venice",
        "padova", "padua", "verona", "bergamo", "brescia", "lucca", "pisa", "trieste", "bari",
        "palermo", "catania", "modena", "parma", "reggio emilia", "monza", "como", "vicenza",
        "treviso", "trento", "bolzano", "udine", "ancona", "perugia", "cagliari", "livorno"]},
    # Spain
    **{c: "ES" for c in [
        "madrid", "barcelona", "valencia", "seville", "malaga", "málaga", "bilbao",
        "saragossa", "palma", "alicante", "granada", "a coruna", "vigo", "murcia",
        "valladolid", "gijón", "gijon", "oviedo", "san sebastián", "san sebastian",
        "pamplona", "santander", "córdoba", "cordoba", "las palmas", "tenerife", "girona"]},
    # France
    **{c: "FR" for c in [
        "paris", "lyon", "marseille", "toulouse", "bordeaux", "nantes", "lille", "nice",
        "strasbourg", "montpellier", "rennes", "grenoble", "sophia antipolis", "vitrolles",
        "aix en provence", "toulon", "dijon", "angers", "reims", "le havre", "clermont ferrand",
        "tours", "limoges", "amiens", "metz", "nancy", "rouen", "caen", "orléans", "orleans",
        "brest", "annecy", "saint étienne", "saint etienne", "versailles", "la défense",
        "la defense", "boulogne billancourt", "nanterre", "gières", "gieres"]},
    # Leaks seen in the probe
    **{c: "CH" for c in ["zurich", "zug", "geneva", "basel", "bern", "lausanne", "lucerne",
                         "luzern", "lugano", "brugg", "winterthur", "st gallen", "baar"]},
    **{c: "NL" for c in ["rotterdam", "the hague", "den haag", "utrecht", "eindhoven",
                         "leiden", "woerden", "delft", "haarlem", "groningen"]},
    "vienna": "AT", "graz": "AT", "linz": "AT", "salzburg": "AT", "brussels": "BE",
    "antwerp": "BE", "luxembourg": "LU", "sofia": "BG", "tunis": "TN", "tokyo": "JP",
    "singapore": "SG", "sydney": "AU", "melbourne": "AU", "toronto": "CA", "mexico city": "MX",
    "buenos aires": "AR", "sao paulo": "BR", "são paulo": "BR", "bogotá": "CO", "bogota": "CO",
    "bangalore": "IN", "bengaluru": "IN", "hyderabad": "IN", "dubai": "AE", "manila": "PH",
    "dublin": "IE", "amsterdam": "NL", "lisbon": "PT", "new york": "US",
    "san francisco": "US", "warsaw": "PL", "prague": "CZ",
}

COUNTRY_WORDS = {
    "germany": "DE", "deutschland": "DE", "united kingdom": "GB", "england": "GB",
    "scotland": "GB", "wales": "GB", "uk": "GB", "great britain": "GB",
    "italy": "IT", "italia": "IT", "spain": "ES", "españa": "ES", "espana": "ES",
    "france": "FR", "switzerland": "CH", "schweiz": "CH", "suisse": "CH",
    "austria": "AT", "österreich": "AT", "ireland": "IE", "netherlands": "NL",
    "portugal": "PT", "poland": "PL", "united states": "US", "usa": "US",
    "nederland": "NL", "the netherlands": "NL", "belgium": "BE", "belgique": "BE",
    "luxembourg": "LU", "bulgaria": "BG", "romania": "RO", "czech republic": "CZ",
    "czechia": "CZ", "sweden": "SE", "denmark": "DK", "norway": "NO", "finland": "FI",
    "greece": "GR", "hungary": "HU", "croatia": "HR", "serbia": "RS", "turkey": "TR",
    "estonia": "EE", "latvia": "LV", "lithuania": "LT", "canada": "CA", "india": "IN",
    "japan": "JP", "australia": "AU", "singapore": "SG", "brazil": "BR", "mexico": "MX",
    "argentina": "AR", "colombia": "CO", "philippines": "PH", "united arab emirates": "AE",
    "israel": "IL", "egypt": "EG", "south africa": "ZA", "vietnam": "VN", "tunisia": "TN",
    "uae": "AE", "us": "US", "frankreich": "FR", "spanien": "ES", "italien": "IT",
}
# Words in location strings that are not place names.
_LOC_NOISE = re.compile(
    r"\b(remote|hybrid|on-?site|homeoffice|home office|office|hq|headquarters|job|"
    r"anywhere in|based|area|metropolitan|greater)\b")
ISO2_ALIASES = {"UK": "GB"}


def _clean(text: str) -> str:
    text = html.unescape(text or "")
    text = unicodedata.normalize("NFKC", text).lower()
    return text


def _squash(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def normalize_title(title: str) -> str:
    t = _GENDER_TAG.sub(" ", _clean(title))
    for pattern, repl in _TITLE_ABBREV:
        t = pattern.sub(repl, t)
    return _squash(t)


def normalize_company(company: str) -> str:
    c = _COMPANY_SUFFIX.sub(" ", _clean(company))
    return _squash(c)


def normalize_city(location: str) -> str:
    """First place name in the location string, canonicalized. '' if none."""
    loc = _clean(location)
    loc = _LOC_NOISE.sub(" ", loc)
    parts = [_squash(x) for x in re.split(r"[,;/|()–]|\s-\s| or | and ", loc)]
    first = next((x for x in parts if x and x not in COUNTRY_WORDS), "")
    return CITY_ALIASES.get(first, first)


def detect_country(location: str, hint: str | None = None,
                   language: str | None = None) -> str | None:
    """Hint, then country words, then the curated city table, then the gazetteer."""
    if hint:
        h = hint.strip().upper()
        h = ISO2_ALIASES.get(h, h)
        if len(h) == 2:
            return h
        hint_word = COUNTRY_WORDS.get(hint.strip().lower())
        if hint_word:
            return hint_word
    loc = _LOC_NOISE.sub(" ", _clean(location))
    parts = [_squash(x) for x in re.split(r"[,;/|()–]|\s-\s", loc)]
    # Fallback candidates: single words and word pairs ("Stuttgart Schockenriedstr. 17").
    for part in list(parts):
        words = part.split()
        parts += words + [" ".join(words[i:i + 2]) for i in range(len(words) - 1)]
    for word in parts:
        if word in COUNTRY_WORDS:
            return COUNTRY_WORDS[word]
    for part in parts:
        city = CITY_ALIASES.get(part, part)
        if city in CITY_COUNTRY:
            return CITY_COUNTRY[city]
    from jobradar.geo import city_country  # lazy: loads the gazetteer on first use
    for part in parts:
        if part:
            found = city_country(part, language)
            if found:
                return found
    return None


def dedupe_key(company: str, title: str, location: str) -> str:
    raw = "|".join([normalize_company(company), normalize_title(title), normalize_city(location)])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def unescape_all(text: str) -> str:
    """Undo HTML entities, also when a source escaped them twice ("&amp;#x27;")."""
    for _ in range(3):
        new = html.unescape(text)
        if new == text:
            break
        text = new
    return text


def html_to_text(markup: str) -> str:
    markup = markup or ""
    if "&lt;" in markup:  # Greenhouse sends entity-escaped HTML
        markup = html.unescape(markup)
    text = re.sub(r"<(br|/p|/li|/h\d)\s*/?>", "\n", markup, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape_all(text)
    return re.sub(r"[ \t]+", " ", text).strip()
