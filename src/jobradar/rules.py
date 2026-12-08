"""Rules classifier v0: cheap regex/keyword labels for every posting.

A baseline, not the final word. Known weak spots (from the probes): immigration
support needs context ("we sponsor a Deutschlandticket"), and role family needs
more than title keywords ("Projektleiter" is usually construction). An LLM labeller
is scored against the same hand labels, so we can see where rules
are good enough and save the LLM calls there.

Each function takes title and description and returns one label value, using
the same values as the hand-labelling flow (jobradar.labels.FIELDS).
"""

from __future__ import annotations

import re
import sqlite3

from jobradar.geo import detect_language
from jobradar.store import decompress

RULES_VERSION = "rules-v12"


def _rx(*parts: str) -> re.Pattern:
    return re.compile("|".join(parts), re.IGNORECASE)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?;:])\s+|\n+|•|·", text) if s.strip()]


# --- immigration support ----------------------------------------------------------

_IMM_NO = _rx(
    r"right to (live and )?work in",
    r"(eligible|eligibility|authori[sz]ed|permission|entitled) to work in",
    r"\bno (visa )?sponsorship", r"(unable|not able|cannot|can't|can ?not|do not|don't|won't|will not)"
    r" (to )?(offer |provide |support )?(visa )?sponsor",
    r"without (the need for |requiring |requirement for )?(visa )?sponsorship",
    r"sponsorship (is )?not (available|offered|provided|possible)",
    r"(valid|existing|current) (work|working) (permit|visa|authori[sz]ation)",
    r"(eu|eea|uk) (citizenship|passport|national)",
    r"\b(uk|eu|us|german|french|italian|spanish)\b,? (or |and )?(eu |us )?(or )?(work permit|work visa)",
    r"(require|need) (you )?to (have|hold) an? .{0,15}work permit",
    r"arbeitserlaubnis (für|in) (deutschland|der eu)", r"gültige arbeitserlaubnis",
    r"(keine|nicht) .{0,30}visum", r"(eu|eu-)?staatsbürgerschaft",
    r"autorisation de travail (valide|en france|dans l)", r"permis de travail valide",
    r"permesso di soggiorno valido", r"permiso de trabajo (válido|vigente|en vigor)",
    # Passport or citizenship demands, common in teaching ads.
    r"(eu|eea|european|uk|british) passport", r"passport holders? (only|from the (eu|uk))",
    r"(eu|eea|european|uk) citizens? (only|required)", r"only (eu|eea|european|uk) (citizens|candidates|applicants|nationals)",
    r"(must|need to|should) (be|hold|have) (an? )?(eu|eea|european|uk|british) (citizen|national|passport)",
    r"pasaporte (europeo|comunitario|de la (ue|unión europea))", r"nacionalidad (europea|comunitaria|española)",
    r"(cittadinanza|passaporto) (europe[ao]|comunitari[ao]|ue|italiana)",
    r"(nationalité|passeport) (européen(ne)?|française|de l.union européenne)",
    r"right to work and live in", r"unable to (process|sponsor|support) (visa|work permit)",
    r"papeles en regla", r"documentaci[óo]n en (regla|vigor)", r"permiso de trabajo (activo|en regla)",
)
_IMM_YES = _rx(
    r"(visa|work permit|blue card|blaue karte) (sponsorship|support|assistance|help)"
    r"(?! (is )?not)",
    r"sponsor(ship)?( of| for)? (your |a |the )?(work )?(visa|work permit|blue card)",
    r"(we|can|will) sponsor (visas|work permits)",
    r"relocation (package|support|assistance|bonus|allowance|budget|help|costs|stipend)(?! (is |will )?(not|n.t)\b)", r"relocation\?\s*yes",
    r"(help|support|assist)(ance)? (with|for) (your )?(relocation|relocating|moving|visa)",
    r"relocation (is )?(available|offered|provided|supported)",
    r"umzugs(kosten|unterstützung|hilfe|pauschale|paket)", r"relocation-?(unterstützung|paket)",
    r"unterstützung (bei|beim) (umzug|visum|der visum|relocation|der relocation)",
    r"visum.{0,20}unterstütz", r"aide (à|a) la (relocalisation|mobilité|réinstallation)",
    r"(prise en charge|aide) (du|au) déménagement", r"aide au visa",
    r"pacchetto (di )?(relocation|trasferimento)", r"supporto (per il|al) (trasferimento|visto)",
    r"ayuda (con|para|en) (la )?(reubicación|el traslado|la mudanza|el visado)",
    r"paquete de (reubicación|relocation)",
    r"gesti[óo]n del visado", r"(visado|visto) (y|e) (traslado|trasferimento|reubicación)",
    r"settling[- ]in (allowance|support|bonus)",
)


_IMM_NO_LC, _IMM_YES_LC = re.compile(_IMM_NO.pattern), re.compile(_IMM_YES.pattern)


def immigration_support(title: str, text: str) -> str:
    """'no' beats 'yes' (matches the labelling guide): relocation help is no use
    to someone who must already hold the right to work."""
    low = text.lower()            # case-insensitive matching is slow in re; lower once
    if _IMM_NO_LC.search(low):
        return "no"
    if _IMM_YES_LC.search(low):
        return "yes"
    return "not_mentioned"


# --- native speaker required -------------------------------------------------------

_NATIVE = _rx(
    r"(?<!near[- ])(?<!near )\bnative(?![- ]level)(?! or near)(?:[- ]speaking| speakers?| level)?",
    r"mother tongue", r"first language", r"muttersprachl\w*", r"muttersprache", r"langue maternelle",
    r"locuteur natif|locutrice native|\bnatif\b|\bnative\b", r"madrelingua",
    r"hablante nativ[oa]|\bnativ[oa]s?\b|lengua materna",
)
_NATIVE_NOT_REQUIRED = _rx(
    r"near[- ]native", r"native[- ]level", r"native or (near|fluent)", r"or (equivalent|fluent)",
    r"native-like", r"not (be |need to be )?(a )?native", r"non[- ]native",
)


def native_required(title: str, text: str) -> str:
    """Languages the posting asks applicants to be native speakers of, or 'none'.
    'Near-native', 'native-level' and 'native preferred' don't count: those are
    about fluency, or optional. Language teaching ads often demand this, and it
    rules out everyone who isn't one."""
    found: set[str] = set()
    for sentence in re.split(r"(?<=[.!?;\n])", title + "\n" + text):
        if not _NATIVE.search(sentence) or _NATIVE_NOT_REQUIRED.search(sentence) \
                or _OPTIONAL.search(sentence):
            continue
        for m in _NATIVE.finditer(sentence):
            window = sentence[max(0, m.start() - 40):m.end() + 40]
            found |= _langs_in(window) - {"scandinavian"}
    return ",".join(sorted(found)) or "none"


# --- languages required -------------------------------------------------------------

_LANG_WORDS = {
    "en": r"english|englisch|anglais|inglese|inglés|ingles|inglês|anglès",
    "de": r"german|deutsch|allemand|tedesco|alemán|aleman|alemão",
    "fr": r"french|französisch|franzosisch|français|francais|francese|francés|frances|francês|francès",
    "it": r"italian|italienisch|italien|italiano",
    "es": r"spanish|spanisch|espagnol|spagnolo|español|espanol|castellano|espanhol|castellà",
    "nl": r"dutch|niederländisch|néerlandais|olandese|neerlandés",
    "pt": r"portuguese|portugiesisch|portugais|portoghese|portugués|português",
    "ca": r"catalan|katalanisch|catalano|catalán|català",
    "pl": r"polish|polnisch|polonais|polacco|polaco",
    "ru": r"russian|russisch|russe|russo|ruso",
    "da": r"danish|dänisch|danois|danese|danés",
    "sv": r"swedish|schwedisch|suédois|svedese|sueco",
    "no": r"norwegian|norwegisch|norvégien|norvegese|noruego",
    "fi": r"finnish|finnisch|finnois|finlandese|finlandés",
    "uk": r"ukrainian|ukrainisch|ukrainien|ucraino|ucraniano",
    "cs": r"czech|tschechisch|tchèque|ceco|checo",
    "sk": r"slovak|slowakisch|slovaque|slovacco|eslovaco",
    "hu": r"hungarian|ungarisch|hongrois|ungherese|húngaro",
    "ro": r"romanian|rumänisch|roumain|rumeno|rumano",
    "bg": r"bulgarian|bulgarisch|bulgare|bulgaro|búlgaro",
    "hr": r"croatian|kroatisch|croate|croato|croata",
    "sr": r"serbian|serbisch|serbe|serbo|serbio",
    "sl": r"slovenian|slovene|slowenisch|slovène|sloveno",
    "el": r"\bgreek|griechisch|grec\b|greco|griego",
    "tr": r"turkish|türkisch|turc\b|turco",
    "lt": r"lithuanian|litauisch|lituanien|lituano",
    "lv": r"latvian|lettisch|letton|lettone|letón",
    "et": r"estonian|estnisch|estonien|estone|estonio",
    "ar": r"arabic|arabisch|arabe|arabo|árabe",
    "he": r"hebrew|hebräisch|hébreu|ebraico|hebreo",
    "zh": r"chinese|mandarin|cantonese|chinesisch|chinois|cinese|chino",
    "ja": r"japanese|japanisch|japonais|giapponese|japonés",
    "ko": r"korean|koreanisch|coréen|coreano",
    "hi": r"hindi",
    # Any one of Danish, Swedish or Norwegian; the matcher treats it that way.
    "scandinavian": r"scandinavian|skandinavisch|scandinave|scandinavo|escandinavo|nordic language",
}
_LANG_ANY = re.compile("|".join(f"(?P<{k}>{v})" for k, v in _LANG_WORDS.items()), re.IGNORECASE)


def _trie_regex(words: list[str]) -> str:
    """One regex for many literal words, as a prefix tree (far faster in Python's
    re than a flat alternation of ~170 words, which is tried at every position)."""
    trie: dict = {}
    for w in words:
        node = trie
        for ch in w:
            node = node.setdefault(ch, {})
        node[""] = True

    def build(node: dict) -> str:
        alts = [re.escape(ch) + build(child) for ch, child in sorted(node.items()) if ch]
        end = "" in node
        if not alts:
            return ""
        body = alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"
        return f"(?:{body})?" if end else body
    return build(trie)


# Same words as _LANG_WORDS, matched on lower-cased text: literal words go through
# the prefix tree (longest match wins), the few with \b go through _LANG_EDGE.
_LANG_OF: dict[str, str] = {}
_LANG_EDGE_PARTS: list[tuple[str, str]] = []
for _code, _pattern in _LANG_WORDS.items():
    for _alt in _pattern.split("|"):
        if re.fullmatch(r"[^\\()\[\]?*+.]+", _alt):
            _LANG_OF.setdefault(_alt, _code)
        else:
            _LANG_EDGE_PARTS.append((_code, _alt))
_LANG_TRIE = re.compile(_trie_regex(list(_LANG_OF)))
_LANG_EDGE = re.compile("|".join(f"(?P<g{i}>{alt})" for i, (_, alt) in enumerate(_LANG_EDGE_PARTS)))


def _langs_in(text: str) -> set[str]:
    """Language codes named in text (same result as _LANG_ANY, much faster)."""
    low = text.lower()
    found = {_LANG_OF[m.group()] for m in _LANG_TRIE.finditer(low)}
    found |= {_LANG_EDGE_PARTS[int(m.lastgroup[1:])][0] for m in _LANG_EDGE.finditer(low)}
    return found
_REQUIRED = _rx(
    r"fluen|proficien|excellent|very good|strong|native|mother tongue|business[- ]level",
    r"professional|working knowledge|good command|written and (spoken|verbal)|required",
    r"essential|mandatory|must|\b(b2|c1|c2)\b|speaker|speaking|-speaking",
    r"fließend|fliessend|verhandlungssicher|sehr gute|gute .{0,10}kenntnisse|kenntnisse|"
    r"muttersprach|setzen .{0,40}voraus|erforderlich|zwingend",
    r"courant|bilingue|maîtrise|maitrise|parfaite|exigé|indispensable|natif|langue maternelle",
    r"fluente|ottim|madrelingua|richiesto|richiesta|indispensabile|padronanza",
    r"fluido|nativo|imprescindible|requerido|dominio|excelente|alto nivel|bilingüe",
    r"nivel (alto|medio|intermedio|avanzado)|(alto|intermedio|avanzado)\b|avanzad[oa]|\b(a2|b1)\b",
    r"conoscenza|livello|buona|parlat[ao]|conhecimentos?|obrigat|fluênc|avançad|nível|nivell",
    r"\bidiomas?\s*[:.–-]|\blingue?\s*:",
)
_OPTIONAL = _rx(
    r"nice to have|a plus|an advantage|is a bonus|desirable|preferred|beneficial|bonus point",
    r"von vorteil|wünschenswert|ein plus|idealerweise|wäre schön",
    r"un plus|un atout|souhaité|appréciée?",
    r"un vantaggio|preferibile|gradit[ao]|costituisce titolo",
    r"valorable|se valorar[áa]|se valora\b|valoraremos|deseable|un plus|no es obligatori",
    r"valoriza|preferenzial|preferibil",
)
_NOT_NEEDED = _rx(
    r"no (\w+ )?(language skills|german|french|italian|spanish) (are |is )?(required|needed|necessary)",
    r"(german|french|italian|spanish) (is )?not (required|needed|necessary)",
    r"(keine|nicht) (\w+ )?deutschkenntnisse", r"deutschkenntnisse (sind )?nicht erforderlich",
)
_NON_ENGLISH = {"de", "fr", "it", "es", "nl", "pt", "ru"}
# Gender tags that only German or French job titles carry, for postings whose text
# is too short to tell the language (Bundesagentur lists give little more than a title).
_TITLE_LANG = (
    ("de", re.compile(r"\((?:m|w|d|x)\s*/\s*(?:m|w|d|x)\s*/\s*(?:m|w|d|x)\)|\w(?::|\*|/)in\b"
                      r"|\b(?:mitarbeiter|gesucht|vollzeit|teilzeit)\b", re.I)),
    ("fr", re.compile(r"\((?:h\s*/\s*f|f\s*/\s*h)\)", re.I)),
)


# When the text is too short to tell: an English job title, else the country's language
# (only for countries with one main working language).
_ENGLISH_TITLE = re.compile(
    r"\b(position|manager|engineer|developer|student|officer|assistant|specialist|director"
    r"|head of|intern|internship|consultant|analyst|scientist|researcher|postdoc|phd|worker"
    r"|supervisor|executive|representative|technician|operator|driver|cleaner|attendant)\b", re.I)
_COUNTRY_LANGUAGE = {"DE": "de", "AT": "de", "IT": "it", "ES": "es", "FR": "fr", "PT": "pt",
                     "NL": "nl", "PL": "pl", "GB": "en", "IE": "en", "MT": "en",
                     "US": "en", "CZ": "cs", "SK": "sk", "HU": "hu", "RO": "ro", "BG": "bg",
                     "GR": "el", "HR": "hr", "SI": "sl", "RS": "sr", "SE": "sv", "DK": "da",
                     "FI": "fi", "NO": "no", "EE": "et", "LV": "lv", "LT": "lt"}


def posting_language(title: str, text: str, country: str = "") -> str | None:
    """The language the posting is written in, if it can be told."""
    lang = detect_language(text or title) or detect_language(title + "\n" + text)
    if lang:
        return lang
    for code, rx in _TITLE_LANG:
        if rx.search(title):
            return code
    if not country:
        return None
    if _ENGLISH_TITLE.search(title):
        return "en"
    return _COUNTRY_LANGUAGE.get(country.upper())


def languages_required(title: str, text: str, country: str = "") -> str:
    """Languages a candidate must speak. The language the posting is written in always
    counts, English too (a Spanish posting that names no language still needs
    Spanish), unless the posting says that language isn't needed."""
    found: set[str] = set()
    for sentence in [title, *_sentences(text)]:
        langs = _langs_in(sentence)
        if not langs:
            continue
        if _OPTIONAL.search(sentence) and not re.search(r"\band\b|\bund\b", sentence, re.I):
            continue
        if _REQUIRED.search(sentence) or sentence is title:
            found |= langs
    posting_lang = posting_language(title, text, country)
    if posting_lang and (posting_lang == "en" or not _NOT_NEEDED.search(text)):
        found.add(posting_lang)
    return ",".join(sorted(found)) or "none"


def languages_bonus(title: str, text: str) -> str:
    """Languages named in a 'nice to have' sentence, minus the required ones."""
    found: set[str] = set()
    for sentence in _sentences(text):
        if _OPTIONAL.search(sentence):
            found |= _langs_in(sentence)
    required = set(languages_required(title, text).split(","))
    return ",".join(sorted(found - required)) or "none"


# --- remote -----------------------------------------------------------------------

_REMOTE_FULL = _rx(
    r"fully remote|100 ?% remote|remote[- ]first|remote only|work from anywhere|remote-?position",
    r"\(remote\)|- remote\b|remote,? (uk|germany|europe|emea|spain|france|italy)\b",
    r"vollständig remote|100 ?% (remote|homeoffice|home-office|mobil)|komplett (remote|im homeoffice)",
    r"télétravail (complet|total|à 100|100)|full remote|full[- ]remote",
    r"100 ?% (da remoto|smart working)|completamente da remoto|teletrabajo (100|total|completo)",
    r"100 ?% remoto|en remoto",
    r"work(ing)? remotely from anywhere|from anywhere in the|teach from anywhere|^remote\b",
)
_HYBRID = _rx(
    # "hybrid" as a way of working, not hybrid cars, clouds or games
    r"(hybrid|hybride|ibrido|híbrido|hibrido)(?![- ]?(cloud|environment|infrastructure|casual|"
    r"vehicle|car|electric|& electric|and electric|engine|app|solution|architecture|system|"
    r"model of care|work of art)|s\b|os\b|as\b|/el)",
    r"\d (days?|tage?n?|jours?|giorni|días) (a week |per week |pro woche |par semaine )"
    r"(in|im|at|from|au|en|in ufficio|presencial)",
    r"\d (days?|tage?n?|jours?|giorni|días) (in|at) (the|our) office",
    r"office (\d|one|two|three|four) days? (a|per) week",
    r"(\d|one|two|three|four) days? (a|per) week (in|at|from) (the|our|your)",
    r"(flexibility|option|freedom) to work from home|work from home (\d|one|two|three|days|up to)",
    r"remote working arrangements?|travail à distance|à distance, dès lors",
    r"homeoffice|home office|home-office|mobiles arbeiten|mobile working|remote work(ing)? (option|possible|days)",
    r"télétravail|smart working|teletrabajo",
)
# "You choose": several arrangements on offer.
_CHOICE = _rx(
    r"work from home, from (our|the) office",
    r"(remote|from home|home office)[ ,]+(or|and|o|oder|ou)[ ,]+(in[- ]office|on[- ]?site|office[- ]based|hybrid|from (our|the) office)",
    r"(in[- ]office|on[- ]?site|office[- ]based|hybrid)[ ,]+(or|o|oder|ou)[ ,]+(remote|fully remote|from home)",
    r"choose (where|how) (you|to) work|work (from )?wherever you (want|like|work best)",
    r"remote, hybrid,? or (in[- ]office|on[- ]?site|office)",
)
# Structured field some sources print (InfoJobs): "Teletrabajo: Presencial".
_TELETRABAJO = re.compile(r"Teletrabajo: (Presencial|Híbrido|Solo teletrabajo)")
_ONSITE = _rx(
    r"on[- ]?site|in[- ]office|office[- ]based|vor ort|präsenz|sur site|présentiel",
    r"in sede|presenza|presencial",
)


def remote_explicit(title: str, text: str) -> str:
    """What the posting itself says, or 'unknown' when it says nothing."""
    field = _TELETRABAJO.search(text)
    if field:
        return {"Presencial": "onsite", "Híbrido": "hybrid", "Solo teletrabajo": "remote"}[field.group(1)]
    head = title + "\n" + text
    if _CHOICE.search(head):
        return "hybrid,onsite,remote"
    if _REMOTE_FULL.search(head):
        return "remote"
    if _HYBRID.search(head):
        return "hybrid"
    if _ONSITE.search(head):
        return "onsite"
    return "unknown"


def remote(title: str, text: str) -> str:
    """A posting that mentions neither remote nor hybrid work is on-site
    (that is how employers write in-person jobs)."""
    found = remote_explicit(title, text)
    return "onsite" if found == "unknown" else found


# --- seniority ----------------------------------------------------------------------

_SEN_TITLE = [
    ("intern", _rx(r"\bintern(ship)?\b", r"praktik", r"werkstudent", r"working student",
                   r"\bstage\b", r"stagiaire", r"alternan", r"apprenti", r"ausbildung",
                   r"azubi", r"tirocin", r"becari", r"prácticas|practicas", r"trainee")),
    ("exec", _rx(r"\bhead of\b", r"\bdirector\b", r"directeur|directrice|direttore|director[a]?\b",
                 r"\bvp\b|vice president", r"\bchief\b", r"\bc[teofm]o\b", r"geschäftsführ",
                 r"leiter(in)? (der|des) ", r"bereichsleit|abteilungsleit")),
    ("lead", _rx(r"\blead\b", r"\bprincipal\b", r"\bstaff\b", r"team ?lead", r"teamleit",
                 r"engineering manager", r"people manager", r"responsable", r"chef d'équipe",
                 r"capo ", r"jefe de equipo", r"\bsupervisor\b",
                 r"\w(leiter|leiterin|leiter:in|leiter\*in)\b", r"vorarbeiter", r"encargad[oa]",
                 r"\bjef[ea]\b", r"coordinador", r"responsabile",
                 r"(sales|area|hotel|store|restaurant|branch|regional|shop|team|customer service) "
                 r"manager", r"manager (de|of) ")),
    ("senior", _rx(r"\bsenior\b", r"\bsr\.?\b", r"experienced", r"\bexpert\b", r"\(senior\)")),
    ("junior", _rx(r"\bjunior\b", r"\bjr\.?\b", r"entry[- ]level", r"graduate", r"berufseinsteiger",
                   r"einsteiger", r"débutant", r"neolaureat",
                   r"\b(shop|sales|store|customer|kitchen|teaching|language) assistants?\b",
                   r"ayudante", r"auxiliar", r"aiuto ", r"\bcommis\b")),
    ("mid", _rx(r"mid[- ]level", r"\bintermediate\b", r"\bmedior\b")),
]
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "ten": 10, "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
    "seis": 6, "diez": 10, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "dieci": 10,
    "ein": 1, "einem": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "zehn": 10,
    "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "dix": 10, "um": 1, "dois": 2, "três": 3,
}
_YEARS = re.compile(
    r"(?<![\d\w])(\d{1,2}|" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)) + r")"
    r"\s*(?:\+|(?:-|–|a|to|bis|à|e|y|o|or|oder)\s*\d{1,2})?\s*(?:\+\s*)?[- ]?"
    r"(?:years?|yrs|jahre?n?|ans?\b|ann[oi]|años?|anos?)"
    r"(?!\s*(?:old|of age|de edad|d.âge|di età|alt\b|olds))",
    re.IGNORECASE)
# A number of years counts only near a word about experience: "over 50 years", "aged
# 18" and "for students aged 11 to 17 years" are about the company or the pupils.
_EXPERIENCE = re.compile(
    r"experien|expérien|erfahrung|exp[:.]|esperienz|experiên|track record|in a similar|"
    r"\brole\b|ruolo|puesto|position|similar|simil|ähnlich|worked|working in|background|"
    r"praxis|berufspraxis|track",
    re.IGNORECASE)


_NO_EXPERIENCE = _rx(
    r"no (prior |previous )?experience (is )?(required|needed|necessary)",
    r"keine (berufs)?erfahrung (erforderlich|notwendig|nötig)", r"sans exp[ée]rience",
    r"senza esperienza", r"sin experiencia",
    r"experiencia:? no (se )?(requiere|requerida|necesaria)", r"no se requiere experiencia",
    r"no (es )?necesari[ao] experiencia", r"nessuna esperienza", r"esperienza non (necessaria|richiesta)",
    r"sem experiência", r"aucune expérience", r"ohne (berufs)?erfahrung", r"keine vorkenntnisse",
    r"no experience (is )?(necessary|needed)",
)

_AGE_BEFORE = re.compile(r"(mayor(es)? de|aged?|ages|età|edad|alter von|âgé(e)?s? de|maggiore di)\s*$",
                         re.IGNORECASE)


def _years(text: str) -> list[int]:
    found = []
    for m in _YEARS.finditer(text):
        a = m.group(1)
        if not _EXPERIENCE.search(text[max(0, m.start() - 100):m.end() + 100]) \
                or _AGE_BEFORE.search(text[max(0, m.start() - 20):m.start()]):
            continue
        found.append(int(a) if a.isdigit() else _NUMBER_WORDS[a.lower()])
    return [y for y in found if 0 < y <= 20]


def seniority(title: str, text: str) -> str:
    for label, pattern in _SEN_TITLE:
        if pattern.search(title):
            return label
    years = _years(text)
    if years:
        y = min(years)
        return "junior" if y <= 2 else "mid" if y <= 4 else "senior"
    if _NO_EXPERIENCE.search(text):
        return "junior"           # no experience needed = junior, unless the title says intern
    return "unknown"


def min_years(title: str, text: str) -> str:
    years = _years(text)
    return str(min(years)) if years else "none"


# --- role family -------------------------------------------------------------------

_CONSTRUCTION_CONTEXT = _rx(r"\bbau", r"hochbau|tiefbau|tga\b|gebäude|baustelle|construction site",
                            r"chantier|cantiere|obra\b|bâtiment|edilizia")

# First match wins, so the more specific families come first.
_FAMILY_TITLE = [
    ("healthcare_care", _rx(r"nurse|pflege|krankenschwester|infirmi|infermier|enfermer",
                            r"\barzt|arzt\b|ärztin|doctor|physician|médecin|medico|médico|therap",
                            r"socio[- ]sanitari",
                            r"pharmac|apothek|carer|care assistant|altenpfleg|hebamme|dental|zahn|psycholog")),
    ("construction_trades", _rx(r"bauleit|bauingenieur|polier|maurer|elektriker|electrician",
                                r"plumber|sanitär|installateur|tischler|zimmerer|maler|dachdeck",
                                r"site manager|quantity surveyor|construction|chantier|carpenter",
                                r"welder|schweißer|anlagenmechaniker|monteur|montage|hvac|shk",
                                r"conducteur de travaux|geometra|capocantiere|encargado de obra",
                                r"electricista|elettricista|électricien|albañil|muratore|maçon|frigorista",
                                r"fontaner|idraulic|plasterer|foreman|ganger|vorarbeiter|\w*gleisbau",
                                r"straßenbau|tiefbau|hochbau|\bobra\b|cantiere",
                                r"arquitect[oa]\b(?!.{0,25}(software|cloud|datos|soluciones|sistemas))",
                                r"architetto\b(?!.{0,25}(software|cloud|dati|soluzioni))")),
    # Teaching and front-line hotel, restaurant and shop jobs, before the office
    # families below catch their "assistant", "manager" or "auditor".
    ("education", _rx(r"teacher|teaching|\bteach\b|lehrer|lehrkraft|enseignant|insegnant|maestr[ao]",
                      r"\btefl\b|\besl\b|\befl\b|language (assistant|mentor)|educator|erzieher",
                      r"kindergarten|nursery|academic|summer (school|camp)|language camp")),
    ("hospitality_retail", _rx(
        r"recepcionista|rececionista|receptionist|rezeption|réceptionn|portier|night auditor",
        r"front desk|reservations|housekeep|camarer|cameriere|kellner|serveur|waiter|waitress",
        r"cocin|cuoc|cozinh|\bcook\b|kitchen|küche|lavaplatos|lavapiatti|plongeur|pizz|barman",
        r"bartender|barista|dependient|commess|verkäufer|(shop|sales|store|customer) assistant",
        r"store (manager|associate)|cashier|cajer|kassier|cleaner|limpiador|pulizi|attendant",
        r"f&b|food (and|&) beverage|maître|maitre|sommelier|bagnino|lifeguard|animator[ei]|animatrice|animador",
        r"hairdress|haire?dresser|peluquer|friseur|parrucch|estetist|capo partita|chef de partie",
        r"sous[- ]chef|head chef|chef de cuisine|jefe de cocina|\bcommis\b|concierge|conserje",
        r"guest (experience|relations|service)|gastgeber|reparto ortofrutta|supermarket")),
    ("data_analytics", _rx(r"\bdata\b|daten|analyst|analytics|quant\b|quantitative",
                           r"machine learning|\bml\b|scientist|statistic|business intelligence|\bbi\b")),
    ("software_it", _rx(r"software|developer|entwickler|développeur|sviluppatore|desarrollador",
                        r"engineer.{0,20}(backend|frontend|full.?stack|platform|cloud|devops|sre)",
                        r"(backend|frontend|full.?stack|platform|cloud|devops|security|ios|android"
                        r"|mobile|ai|infrastructure|site reliability|qa|test) .{0,15}engineer",
                        r"\bit\b|informatik|fachinformatiker|sysadmin|administrator|devops|\bsre\b",
                        r"programmier|programmer|programmeur|programmator|programador|architect",
                        r"architekt|cyber|security engineer|network|java|python|salesforce|\bcrm\b",
                        r"\bsap\b|engineering manager|product engineer|java entwicklung",
                        r"solutions? engineer|sales engineer|technical support engineer")),
    ("product_design", _rx(r"product (manage|owner|lead|designer|operations)|produktmanag|photograph|"
                           r"product owner|\bux\b|\bui\b|designer|design|grafik|3d|artist")),
    ("customer_support", _rx(r"customer (support|service|care)|kundenservice|kundenbetreu|"
                             r"support specialist|help ?desk|service client|assistenza clienti|"
                             r"atención al cliente|call cent")),
    ("sales_bizdev", _rx(r"brand ambassador|promotor|promotora|captador|comercial|kundenberat|"
                         r"serviceberat|beauty consultant|area manager|autoventa|venditor|vendedor|"
                         r"sales|vertrieb|account (executive|manager)|business develop|"
                         r"commercial|commercia|key account|außendienst|verkauf|ventas|vendite|"
                         r"\bsdr\b|\bbdr\b|customer success|success manager|partnership|revenue")),
    ("marketing_comms", _rx(r"marketing|content|communication|kommunikation|\bpr\b|brand|"
                            r"social media|seo|copywriter|growth|redakt|journalist|writer")),
    ("finance_accounting", _rx(r"financ|accountant|accounting|buchhalt|bilanz|(?<!quality )controller|"
                               r"controlling|\btax\b|steuer|audit|comptab|contabil|contable|treasury|"
                               r"payroll|lohnbuchhalt|lohnabrechn|bookkeep|fiscal|vermögen|wealth|"
                               r"asset manag|invest|banking|bancari|sportello")),
    ("legal_compliance", _rx(r"legal|lawyer|counsel|jurist|rechtsanw|avocat|avvocat|abogad|"
                             r"compliance|paralegal|notar|policy")),
    ("hr_admin", _rx(r"\bhr\b|hrbp|human resources|personal(referent|sachbearbeit)|recruit|"
                     r"talent|compensation|people (partner|operations)|office (manager|coordinator)|"
                     r"assistant|assistenz|sekretär|secretary|receptionist|empfang|admin|"
                     r"sachbearbeit|administrativ|amministrativ|back ?office|segretari")),
    ("logistics_transport", _rx(r"logisti|warehouse|lager|driver|fahrer|kraftfahrer|supply chain|"
                                r"transport|spedition|disponent|forklift|stapler|courier|chauffeur|"
                                r"magazzin|almac|procurement|einkauf|purchas|buyer|customs|zoll|"
                                r"carretiller|\bmozo\b|descarga|repartidor|delivery (person|driver|rider)|"
                                r"autista|stock ?keeper|inventari|\bflota\b|cariste|livreur|magasinier|"
                                r"\bachats?\b|acheteu|approvisionn")),
    ("manufacturing_production", _rx(r"production|produktion|fertigung|maschinen|operator|"
                                     r"mechaniker|mechatron|quality (control|assurance|inspector)|"
                                     r"qualität|produzione|producción|\busine|assembl|cnc|technician|"
                                     r"techniker|operai[oa]|operari[oa]|manipulador|maquinista|macchinista|"
                                     r"conduttore|verificador|mecánic|meccanic|manutentor|mantenimiento|"
                                     r"manutenzione|confezionament|imbottigliament|schichtleit|"
                                     r"arbeitsvorbereit|beschicht|tornero|soldador|saldator|"
                                     r"op[ée]rateur|fabrication")),
    ("hospitality_retail", _rx(r"\bchef\b|\bcook|koch|köchin|kellner|waiter|barista|bartender|"
                               r"housekeep|hotel|restaurant|cuisin|cameriere|camarero|retail|"
                               r"store|filial|verkäufer|cashier|kassier|shop assistant")),
    ("education", _rx(r"teacher|teaching|lehrer|lehrkraft|lecturer|tutor|trainer|instructor|"
                      r"enseignant|formateur|insegnant|docente|maestr[ao]|profesor|educator|"
                      r"erzieher|kindergarten|nursery|nanny|teaching assistant")),
    ("research", _rx(r"research|forsch|wissenschaft|scientist|phd|postdoc|post-doc|doctorant|"
                     r"doktorand|scientific|professor|chercheur|ricercat|investigador")),
    ("engineering", _rx(r"engineer|ingenieur|ingénieur|ingegnere|ingeniero|konstrukteur|"
                        r"mechanical|electrical|elektrotechn|hardware|civil|chemical|process|"
                        r"verfahren|maschinenbau|planer|planung")),
    ("management_exec", _rx(r"\bceo\b|\bcoo\b|managing director|geschäftsführ|general manager|"
                            r"operations|betrieb|strategy|strateg|consult|berater|founder|"
                            r"chief of staff|project manag|projektleit|projektmanag|program")),
]


def role_family(title: str, text: str) -> str:
    t = title
    if re.search(r"projektleit|projektmanag|project manager|bauleit|chef de projet|"
                 r"jefe de proyecto|capo progetto", t, re.I) and \
            len(_CONSTRUCTION_CONTEXT.findall(text[:4000])) >= 2:
        return "construction_trades"
    for family, pattern in _FAMILY_TITLE:
        if pattern.search(t):
            return family
    for family, pattern in _FAMILY_TITLE_EXTRA:
        if pattern.search(t):
            return family
    return _family_from_specialties(t)


# Titles the main keywords missed in the 2026-12-02 tuning batch (LLM labels of
# unlabelled European postings), kept to general job words. Checked in order.
_FAMILY_TITLE_EXTRA = [
    ("legal_compliance", _rx(r"anwält|anwalt\b")),
    ("hr_admin", _rx(r"nóminas|\bnomin[ae]|amministrazione del personale|people experience",
                     r"t[ée]cnic[oa]/?a? laboral|asesor/?a? laboral")),
    ("finance_accounting", _rx(r"\bclaims\b|cobros|reporting r[ée]glementaire|regulatory reporting")),
    ("software_it", _rx(r"informatica\b|analista funcional")),
    ("education", _rx(r"\byouth\b|jugend|sozialarbeit|social worker|p[äa]dagog|director of studies",
                      r"activity leader|training manager|\beduca")),
    ("healthcare_care", _rx(r"logop[äa]d|laboratoriumsassist|\bmtla\b|tierarzt|veterin",
                            r"ayuda a domicilio|day services|support staff|autism")),
    ("construction_trades", _rx(r"asphalt|multi[- ]trade|trade operative|lärmschutz|verkehrswegebau",
                                r"elektrohelfer|tiefbau|gleisbau|reti idriche")),
    ("logistics_transport", _rx(r"kommissionier|preparador|pedidos|\bpicking\b|log[íi]stic|logistik",
                                r"reciclaje|planning coordinator")),
    ("manufacturing_production", _rx(r"laborant|verniciat|lackierer|operador(es)? de planta",
                                     r"electromec|mescol|linea automatica|carico e scarico",
                                     r"product builder|quality associate|preventivista")),
    ("hospitality_retail", _rx(r"reinigung|cleaner|cleaning|limpieza|pulizi|nettoyage|boulang",
                               r"bäcker|panader|[ée]quipier|banquet|stewarding|\bbares\b|reponedor",
                               r"punto vendita|event coordinator|hospitality")),
    ("sales_bizdev", _rx(r"account management|bezirksleiter|makler|versicherungskaufm",
                         r"versicherungsfachm")),
    ("customer_support", _rx(r"complaints|client advisor|kundenservice|servicemitarbeiter")),
    ("marketing_comms", _rx(r"event manager|e-?commerce|\bprint\b|marca\b")),
    ("management_exec", _rx(r"(fachdienst|niederlassungs|bereichs|abteilungs)?leiter\b|leiterin\b")),
]


# Words from the specific-role menus (specialties.py) that name a different
# kind of job depending on context; they never decide a title on their own.
_AMBIGUOUS_TERMS = {
    "security", "mobile", "game", "cloud", "operator", "supervisor", "analyst", "personal",
    "performance", "content", "brand", "events", "strategy", "energy", "wind", "solar", "lean",
    "travel", "fiscal", "fiscale", "lab", "laboratory", "interior", "fashion", "textile", "3d",
    "motion", "ui", "sem", "press", "coo", "investment", "banking", "portfolio", "scientist",
    "sql", "hotel", "reception", "tax", "platform engineer", "requirements", "inspector",
    "assembly", "shipping", "customs", "fleet", "buyer", "planner", "regulatory", "privacy",
    "builder",
}


def _specialty_patterns() -> list[tuple[str, int, re.Pattern]]:
    from jobradar.specialties import SUBROLES
    out = []
    for family, subs in SUBROLES.items():
        for _, (_, terms) in subs.items():
            for term in terms.split("|"):
                if term and term not in _AMBIGUOUS_TERMS:
                    out.append((family, len(term),
                                re.compile(r"(?<![\w])" + term + r"(?![\w])", re.I)))
    return out


_SPECIALTY_TITLE: list[tuple[str, int, re.Pattern]] = []


def _family_from_specialties(title: str) -> str:
    """Fallback for titles the family keywords miss: the specific-role search
    words (one vocabulary for the profile menus and the classifier). The longest matching
    word wins, so "data engineer" beats "engineer"-like shorter hits."""
    if not _SPECIALTY_TITLE:
        _SPECIALTY_TITLE.extend(_specialty_patterns())
    best, best_len = "other", 0
    for family, n, rx in _SPECIALTY_TITLE:
        if n > best_len and rx.search(title):
            best, best_len = family, n
    return best


# --- employer industry --------------------------------------------------------------

# Scored on the whole posting (company blurbs usually say what the company does).
_INDUSTRY_WORDS = {
    "finance_insurance": r"\bbank|banking|fintech|insur|versicher|assurance|asset manag|payments?\b"
                         r"|lending|credit|trading|investment|fund\b|crypto|neobank|wealth",
    "healthcare_pharma": r"health|pharma|biotech|medical|medizin|clinic|klinik|hospital|patient"
                         r"|krankenhaus|pflege|santé|sanità|salud|life science",
    "automotive_mobility": r"automotive|vehicle|fahrzeug|\bcar\b|cars\b|mobility|automobil|e-?bike",
    "energy_utilities": r"energy|energie|énergie|renewable|solar|photovolt|wind ?(farm|power|energy)"
                        r"|battery|batterie|grid|utility|utilities|heat pump|wärmepumpe|stadtwerk",
    "construction_realestate": r"construction|\bbau(unternehmen|gewerbe|branche|projekt)|hochbau|tiefbau"
                               r"|real estate|immobilien|property|proptech|architect",
    "retail_consumer": r"retail|e-?commerce|online shop|fashion|consumer goods|einzelhandel|grocery"
                       r"|supermarket|lebensmittel|brand(s)? (we|you) love",
    "hospitality_travel_food": r"hotel|restaurant|hospitality|travel|tourism|reisen|gastronom|airline"
                               r"|food delivery|catering",
    "logistics_transport": r"logistic|shipping|freight|spedition|supply chain|warehous|parcel|delivery network",
    "manufacturing_industrial": r"manufactur|industrial|industrie|maschinenbau|factory|werk\b|produktion"
                                r"|semiconductor|chemical|aerospace|defen[cs]e|robotic",
    "media_marketing": r"\bmedia\b|agency|agentur|advertising|publishing|verlag|entertainment|gaming"
                       r"|music|streaming|broadcast",
    "education_research": r"universit|education|edtech|school|schule|research institute|forschungs",
    "public_nonprofit": r"non-?profit|ngo\b|charity|government|public sector|öffentlich|ministry|behörde",
    "professional_services": r"consult|beratung|law firm|kanzlei|audit|accounting firm|wirtschaftsprüf"
                             r"|recruit|staffing|personaldienst|outsourc",
    "tech_software": r"\bsaas\b|software|platform|\bai\b|cloud|app\b|tech company|start-?up|developer tools"
                     r"|cybersecurity|data platform",
}
_INDUSTRY_WORDS_EU = {
    "finance_insurance": r"\bbanca\b|\bbanco\b|bancari|seguros|assicura|aseguradora|versicherung",
    "healthcare_pharma": r"sanitari[oa]|farmac|ospedal|hospitalier|clínica|krankenhaus",
    "construction_realestate": r"construcci[óo]n|costruzion|edilizia|\bobras?\b|inmobiliari|"
                               r"immobiliar|bâtiment|bauunternehmen|gleisbau|tiefbau|hochbau",
    "retail_consumer": r"supermercad|supermarch|gdo\b|grande distribuzione|tienda|negozio|"
                       r"cosmétic|cosmetic|\bmoda\b",
    "hospitality_travel_food": r"hostel|hostelería|restauraci[óo]n|ristorant|restaurante|albergo|"
                               r"hôtellerie|gastronomie|turismo|tourisme|ristorazione|cocina|cucina",
    "logistics_transport": r"logístic|logistic|almacén|magazzin|transporte|trasporti|entrepôt",
    "manufacturing_industrial": r"fábrica|fabbrica|producci[óo]n|produzione|stabilimento|"
                                r"industria|industrial|\busine|metalmeccanic|fertigung",
    "education_research": r"escuela|scuola|école|language school|academia de idiomas|accademia",
    "public_nonprofit": r"\bong\b|ayuntamiento|comune di|landkreis|gemeinde|verwaltung|e\.\s?v\.",
    "professional_services": r"\bett\b|empresa de trabajo temporal|agenzia per il lavoro|zeitarbeit|"
                             r"personalvermittlung|asesor[íi]a|gestor[íi]a|despacho|\bcabinet d",
}
_INDUSTRY_RX = {k: re.compile(v + ("|" + _INDUSTRY_WORDS_EU[k] if k in _INDUSTRY_WORDS_EU else ""))
                for k, v in _INDUSTRY_WORDS.items()}   # on lower-cased text
_BENEFIT_NOISE = re.compile(
    r"(private |supplementary |medical |dental )?(health|medical|life|dental) (insurance|cover|plan)"
    r"|krankenversicherung|seguro m[ée]dico|assicurazione sanitaria|mutuelle|cycle to work"
    r"|employee assistance|wellbeing|wellness")
# The employer's name says a lot when the text is short (agencies, hotels, builders).
_COMPANY_INDUSTRY = [
    ("professional_services", re.compile(
        r"randstad|adecco|manpower|gi group|tempton|\bett\b|recruit|staffing|personal(dienst|service)"
        r"|zeitarbeit|consult|asesor|gestor[íi]a|abogad|despacho|kanzlei|steuerber|audit|selecci[óo]n",
        re.I)),
    ("hospitality_travel_food", re.compile(
        r"hotel|hostel|resort|restaurant|ristorante|restaurante|restauraci|trattoria|pizzeria"
        r"|catering|hospitality|sodexo", re.I)),
    ("construction_realestate", re.compile(
        r"\bbau|strabag|züblin|construcc|costruzion|construction|immobil|inmobil|real estate", re.I)),
    ("finance_insurance", re.compile(r"\bbank|\bbanca\b|banco|versicher|insurance|seguros|assicura", re.I)),
    ("education_research", re.compile(r"school|schule|escuela|scuola|academ|universit|language|english\b",
                                      re.I)),
]
# Known employers: industry is a fact about the employer, and keyword counts over
# the ad text get it wrong (a hotel ad that mentions marketing is not media). Keys
# are names lower-cased with only letters and digits kept (see _employer_key).
# Fintechs and insurtechs (app-first banks, payments, insurance) are tech, as in
# the hand labels and the industry menu (Fintech sits under Tech).
EMPLOYER_INDUSTRY = {
    # company hiring boards (data/companies.csv)
    "alan": "tech_software", "algolia": "tech_software", "ankorstore": "retail_consumer",
    "babbel": "education_research", "backmarket": "retail_consumer",
    "blablacar": "automotive_mobility", "cabify": "automotive_mobility",
    "celonis": "tech_software", "clark": "tech_software", "cleo": "tech_software",
    "contentful": "tech_software", "datadog": "tech_software", "dataiku": "tech_software",
    "deliveroo": "hospitality_travel_food", "docplanner": "healthcare_pharma",
    "doctolib": "healthcare_pharma", "dojo": "tech_software", "elevenlabs": "tech_software",
    "enpal": "energy_utilities", "facile": "tech_software", "farfetch": "retail_consumer",
    "feverup": "media_marketing", "flix": "automotive_mobility", "forto": "logistics_transport",
    "freenow": "automotive_mobility", "getyourguide": "hospitality_travel_food",
    "gocardless": "tech_software", "graphcore": "tech_software", "grover": "retail_consumer",
    "hellofresh": "retail_consumer", "helsing": "tech_software", "improbable": "tech_software",
    "isomorphiclabs": "healthcare_pharma", "jobandtalent": "professional_services",
    "kununu": "tech_software", "ledger": "tech_software", "lodgify": "tech_software",
    "malt": "tech_software", "marshmallow": "tech_software", "mirakl": "tech_software",
    "monzo": "tech_software", "multiverse": "education_research",
    "musixmatch": "media_marketing", "n26": "tech_software", "paddle": "tech_software",
    "pennylane": "tech_software", "qonto": "tech_software", "raisin": "tech_software",
    "satispay": "tech_software", "snyk": "tech_software", "solarisbank": "tech_software",
    "sorare": "media_marketing", "swile": "tech_software", "synthesia": "tech_software",
    "thefork": "hospitality_travel_food", "tide": "tech_software",
    "tractable": "tech_software", "truelayer": "tech_software", "typeform": "tech_software",
    "vestiairecollective": "retail_consumer", "wallapop": "retail_consumer",
    "wayve": "automotive_mobility", "wise": "tech_software",
    "zartis": "professional_services", "zenjob": "professional_services",
    # hotel chains and default names that sources give
    "meliahotelsinternational": "hospitality_travel_food",
    "minorhotelsnh": "hospitality_travel_food", "hotel": "hospitality_travel_food",
    "languageschool": "education_research", "languageacademy": "education_research",
}
# Sources that only list one kind of employer.
SOURCE_INDUSTRY = {
    "turijobs": "hospitality_travel_food", "cercolavoroinhotel": "hospitality_travel_food",
    "successfactors": "hospitality_travel_food", "eslbase": "education_research",
    "eslcafe": "education_research", "tefl.com": "education_research",
}


def _employer_key(company: str) -> str:
    import unicodedata
    plain = unicodedata.normalize("NFKD", company).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", plain.lower())


# Last resort when neither text nor name says: the job usually says it.
_FAMILY_INDUSTRY = {"education": "education_research", "healthcare_care": "healthcare_pharma",
                    "construction_trades": "construction_realestate",
                    "hospitality_retail": "hospitality_travel_food",
                    "manufacturing_production": "manufacturing_industrial",
                    "logistics_transport": "logistics_transport",
                    "legal_compliance": "professional_services"}
# Shop and till work inside the hospitality_retail family is retail, not hospitality.
_RETAIL_TITLE = _rx(r"shop|cashier|kassier|verkäuf|sales assistant|customer assistant|store\b|cajer",
                    r"dependient|commess|vendeu|vendedor|reponedor|supermar|friseur|hairdress",
                    r"parrucch|peluquer|coiff|filiale|punto vendita|fruit|bakery counter")
# Staffing agencies and similar intermediaries. The work is in the client's industry
# when the role says so (a factory or warehouse job through Randstad), else the
# agency itself is the industry.
_AGENCY = re.compile(
    r"randstad|adecco|manpower|gi ?group|tempton|synergie|dekra arbeit|\bdis ag|brunel|\bhays\b"
    r"|\bcpl\b|\brpo\b|persona(l|lservice)?(management|dienst|hansa| gmbh| service| hr|vermittl)"
    r"|zeitarbeit|staffing|recruit|personaldienst|\bett\b|trabajo temporal|agenzia per il lavoro"
    r"|talentpool|working pride|selecci[óo]n", re.I)
_AGENCY_SOURCES = {"randstad.it", "gigroup.it"}


def industry(title: str, text: str, company: str = "", source: str = "") -> str:
    """Industry with the most keyword hits; tech needs a clear lead, because
    nearly every posting mentions software or a platform somewhere."""
    known = EMPLOYER_INDUSTRY.get(_employer_key(company)) if company else None
    if (company and _AGENCY.search(company)) or source.split(":")[0] in _AGENCY_SOURCES:
        family = role_family(title, text)
        return _FAMILY_INDUSTRY.get(family, known or "professional_services")
    if known:
        return known
    if source.split(":")[0] in SOURCE_INDUSTRY:
        return SOURCE_INDUSTRY[source.split(":")[0]]
    head = _BENEFIT_NOISE.sub(" ", text[:6000].lower())
    counts = {k: len(rx.findall(head)) for k, rx in _INDUSTRY_RX.items()}
    counts["tech_software"] = counts["tech_software"] // 2
    for k, rx in _COMPANY_INDUSTRY:
        if company and rx.search(company):
            counts[k] += 2
            break
    best = max(counts, key=counts.get)
    if counts[best] >= 2:
        return best
    family = role_family(title, text)
    if family == "hospitality_retail" and _RETAIL_TITLE.search(title):
        return "retail_consumer"
    if family == "hospitality_retail" and counts["retail_consumer"] > counts["hospitality_travel_food"]:
        return "retail_consumer"
    return _FAMILY_INDUSTRY.get(family, "other")


# --- run over the database ----------------------------------------------------------

CLASSIFIERS = {
    "immigration_support": immigration_support,
    "languages_required": languages_required,
    "languages_bonus": languages_bonus,
    "remote": remote,
    "seniority": seniority,
    "min_years": min_years,
    "role_family": role_family,
    "industry": industry,
    "native_required": native_required,
}


def classify(title: str, text: str, company: str = "", country: str = "",
             source: str = "") -> dict[str, str]:
    out = {field: fn(title, text) for field, fn in CLASSIFIERS.items()
           if field not in ("industry", "languages_required")}
    out["industry"] = industry(title, text, company, source)
    out["languages_required"] = languages_required(title, text, country)
    return {field: out[field] for field in CLASSIFIERS}


def classify_all(conn: sqlite3.Connection, only_new: bool = True) -> int:
    """Write rule labels to the classifications table (method='rule')."""
    # "New" = no labels from this rules version yet (industry is the newest field), so
    # postings labelled by an older version are redone after the rules change.
    where = ("WHERE id NOT IN (SELECT posting_id FROM classifications "
             "WHERE method='rule' AND field='industry' AND prompt_version=?)") if only_new else ""
    rows = conn.execute("SELECT id, title, description, company, country, (SELECT source FROM "
                        "posting_sources s WHERE s.posting_id=postings.id ORDER BY s.rowid LIMIT 1) "
                        f"FROM postings {where}",
                        (RULES_VERSION,) if only_new else ()).fetchall()
    # Postings the source itself flagged as remote (store.upsert writes remote='yes').
    # The posting text wins when it names an arrangement (sources' flags are loose,
    # e.g. Arbeitnow marks London office jobs remote); the flag only fills "unknown".
    flagged = {r[0] for r in conn.execute(
        "SELECT posting_id FROM classifications WHERE method='rule' AND field='remote' "
        "AND value IN ('yes', 'remote')")}
    for n, (pid, title, desc, company, country, source) in enumerate(rows, 1):
        if n % 200 == 0:          # short write locks, so other commands can run;
            conn.commit()         # an interrupted relabel also keeps what it did
        text = decompress(desc)
        labels = classify(title, text, company or "", country or "", source or "")
        if pid in flagged and remote_explicit(title, text) == "unknown":
            labels["remote"] = "remote"
        for field, value in labels.items():
            conn.execute(
                "INSERT OR REPLACE INTO classifications "
                "(posting_id, field, value, method, prompt_version) VALUES (?,?,?,'rule',?)",
                (pid, field, value, RULES_VERSION))
    conn.commit()
    return len(rows)
