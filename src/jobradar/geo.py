"""City gazetteer (GeoNames cities with population >= 5,000, CC-BY 4.0) and a
light language guesser, used to place postings whose location names only a city."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from functools import lru_cache

MIN_POPULATION = 5000

# Which countries a posting language points to (only used to break ties).
LANGUAGE_COUNTRIES = {
    "de": {"DE", "AT", "CH", "LU"}, "fr": {"FR", "BE", "CH", "LU"},
    "it": {"IT", "CH"}, "es": {"ES"}, "nl": {"NL", "BE"}, "pt": {"PT"},
    "en": {"GB", "IE", "US", "CA", "AU"}
}

# Frequent words per language. A word listed for two languages ("de", "en", "e",
# "con", "para") says nothing on its own and isn't counted: before 2026-11-30 the
# last list won, so Spanish text full of "de" and "en" was read as Dutch.
_STOPWORDS = {
    "en": "the and you with for our will are your this that have from team we is to of be "
          "on".split(),
    "de": "und die der wir sie mit für ihre unsere eine das bei auf sind dich ist zu den dem "
          "einen werden oder sowie von im auch nicht du".split(),
    "fr": "et les des vous nous pour une est dans avec sur votre sont le du au aux vos être "
          "qui de en".split(),
    "es": "y los las del para con una por nuestro tu tus como somos el que se al su puesto "
          "empresa experiencia ofrecemos buscamos nuestra trabajo más de en".split(),
    "it": "e il di per con una che sono nostro del della alla siamo gli nel dei delle lavoro "
          "esperienza azienda offriamo cerchiamo è ed anche nella degli".split(),
    "nl": "en de het van een wij je voor met onze bent zijn naar ook niet wordt jouw bij dat".split(),
    "pt": "e os das para com uma não nosso você são pelo em do dos ao seu sua oferecemos "
          "procuramos de".split(),
}
_STOP_LANGS: dict[str, set[str]] = {}
for _lang, _words in _STOPWORDS.items():
    for _w in _words:
        _STOP_LANGS.setdefault(_w, set()).add(_lang)
_STOP_INDEX = {w: next(iter(ls)) for w, ls in _STOP_LANGS.items() if len(ls) == 1}


def detect_language(text: str) -> str | None:
    """Most common stopword language in the first ~3,000 characters, if clear: at
    least 5 hits and 1.5 times the runner-up, or, in a short text, 3 hits and no
    other language at all."""
    words = re.findall(r"[a-zà-öø-ÿ]+", (text or "")[:3000].lower())
    counts = Counter(_STOP_INDEX[w] for w in words if w in _STOP_INDEX)
    if not counts:
        return None
    (lang, n), *rest = counts.most_common(2) + [(None, 0)]
    if n >= 5 and n >= 1.5 * rest[0][1]:
        return lang
    return lang if n >= 3 and rest[0][1] == 0 else None


def _key(name: str) -> str:
    name = unicodedata.normalize("NFKC", name).lower()
    return " ".join(re.sub(r"[^\w\s]", " ", name).split())


def _latin(name: str) -> bool:
    return all(ord(ch) < 0x250 for ch in name)


@lru_cache(maxsize=1)
def _index() -> dict[str, dict[str, int]]:
    """name -> {country: largest population with that name}."""
    import geonamescache

    idx: dict[str, dict[str, int]] = {}
    for city in geonamescache.GeonamesCache(min_city_population=MIN_POPULATION).get_cities().values():
        names = {city["name"], *(n for n in city.get("alternatenames", []) if _latin(n))}
        cc, pop = city["countrycode"], int(city["population"] or 0)
        for n in names:
            k = _key(n)
            if len(k) < 3:
                continue
            slot = idx.setdefault(k, {})
            if pop > slot.get(cc, -1):
                slot[cc] = pop
    return idx


def city_country(name: str, language: str | None = None) -> str | None:
    """Country of a city name. Ties go to the posting's language, then size."""
    cands = _index().get(_key(name))
    if not cands:
        return None
    if language and len(cands) > 1:
        preferred = {cc: p for cc, p in cands.items() if cc in LANGUAGE_COUNTRIES.get(language, ())}
        if preferred:
            cands = preferred
    return max(cands, key=cands.get)
