"""Match postings to one person's profile and rank them.

Labels come from the classifications table. For each posting and field the best
available method wins (human > llm > model > rule), so when LLM or model labels
arrive matching uses them with no change here.

Hard filters (a posting is left out): country, role family, a required language
the person doesn't speak, a native speaker they aren't, a working arrangement they don't accept. Unknown or
missing labels never filter a posting out. Everything else only moves a posting
up or down; see score().
"""

from __future__ import annotations

import re
import sqlite3
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

METHOD_PRIORITY = ("human", "llm", "model", "rule")   # first wins
PROFILE_PATH = Path("profile.toml")            # old place of your own profile
OWN_PROFILE = "me"                               # profiles/me.toml, the new place


def own_profile_path(profiles_dir: Path = Path("profiles")) -> Path:
    """Your own profile: profiles/me.toml, or profile.toml if that is all there is."""
    new = profiles_dir / f"{OWN_PROFILE}.toml"
    return PROFILE_PATH if PROFILE_PATH.exists() and not new.exists() else new


@dataclass(frozen=True)
class Profile:
    countries: tuple[str, ...] = ()
    role_families: tuple[str, ...] = ()
    languages: tuple[str, ...] = ("en",)
    # Languages you speak natively. Postings that demand a native speaker of
    # something else are left out.
    native_languages: tuple[str, ...] = ()
    remote: tuple[str, ...] = ("onsite", "hybrid", "remote")
    industries: tuple[str, ...] = ()
    seniority: tuple[str, ...] = ()
    years_experience: int | None = None
    needs_visa: bool = False
    keywords: tuple[str, ...] = ()        # words or phrases they want postings to mention
    skills: tuple[str, ...] = ()          # skills and tools they have (excel, sap, forklift)
    specialties: tuple[str, ...] = ()      # "software_it/backend": adds search terms, never filters
    sub_industries: tuple[str, ...] = ()   # "finance_insurance/bank": same
    traits: tuple[str, ...] = ()
    top_n: int = 5
    max_age_days: int = 3                  # no longer used by digests (kept so old files load)

    @property
    def all_keywords(self) -> tuple[str, ...]:
        """Typed keywords and skills, plus the search terms of the specific roles and industries."""
        from jobradar.specialties import terms
        out: dict[str, str] = {}      # "BDR" typed and "bdr" from a pick count once
        for k in self.keywords + self.skills + tuple(terms(self.specialties + self.sub_industries)):
            out.setdefault(k.lower(), k)
        return tuple(out.values())

    @classmethod
    def load(cls, path: Path = PROFILE_PATH) -> "Profile":
        if not path.is_file():
            raise FileNotFoundError(
                f"{path} not found. Copy profile.example.toml to {path} and edit it.")
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        known = cls.__dataclass_fields__
        unknown = set(data) - set(known)
        if unknown:
            raise ValueError(f"{path}: unknown setting(s) {', '.join(sorted(unknown))}")
        kw = {}
        for k, v in data.items():
            if isinstance(v, list):
                v = tuple(str(x).upper() if k == "countries" else str(x).lower() for x in v)
            if k == "role_families":         # a value that was split means all its parts
                from jobradar.labels import LEGACY_ROLE_FAMILIES
                v = tuple(dict.fromkeys(p for x in v for p in LEGACY_ROLE_FAMILIES.get(x, (x,))))
            kw[k] = v
        return cls(**kw)

    def save(self, path: Path) -> None:
        """Write every setting back as TOML (comments in a hand-edited file are lost)."""
        import dataclasses
        import json as _json

        def val(v):
            if isinstance(v, bool):
                return "true" if v else "false"
            if isinstance(v, int):
                return str(v)
            if isinstance(v, (tuple, list)):
                return "[" + ", ".join(val(x) for x in v) + "]"
            return _json.dumps(str(v), ensure_ascii=False)
        lines = ["# Profile (written by JobRadar; same format as profile.example.toml)."]
        for f in dataclasses.fields(self):
            v = getattr(self, f.name)
            if v is not None:
                lines.append(f"{f.name} = {val(v)}")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(path)


@dataclass
class Match:
    posting_id: int
    title: str
    company: str
    location: str | None
    country: str | None
    url: str
    first_seen: str
    labels: dict[str, str]
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    snippet: str = ""
    also_in: list[str] = field(default_factory=list)
    also_ids: list[int] = field(default_factory=list)     # marked sent with this one
    facts: dict[str, str] = field(default_factory=dict)   # salary etc. from the ad's header


def _split(value: str | None) -> set[str]:
    if not value or value in ("none", "unknown"):
        return set()
    return {v.strip() for v in value.split(",") if v.strip()}


def best_labels(conn: sqlite3.Connection, posting_ids: list[int]) -> dict[int, dict[str, str]]:
    """posting_id -> {field: value}, taking the highest-priority method per field."""
    rank = {m: i for i, m in enumerate(METHOD_PRIORITY)}
    out: dict[int, dict[str, tuple[int, str]]] = {}
    for start in range(0, len(posting_ids), 900):          # SQLite variable limit
        chunk = posting_ids[start:start + 900]
        for pid, fld, value, method in conn.execute(
                "SELECT posting_id, field, value, method FROM classifications "
                f"WHERE posting_id IN ({','.join('?' * len(chunk))})", chunk):
            r = rank.get(method, len(rank))
            cur = out.setdefault(pid, {}).get(fld)
            if cur is None or r < cur[0]:
                out[pid][fld] = (r, value)
    result = {pid: {f: v for f, (_, v) in fields.items()} for pid, fields in out.items()}
    for labels in result.values():          # store.upsert writes remote='yes' for source flags
        if labels.get("remote") == "yes":
            labels["remote"] = "remote"
    return result


LIVE_DAYS = 3     # a posting not seen in any fetch for this long counts as taken down


def candidates(conn: sqlite3.Connection, profile: Profile, max_age_days: int | None = None,
               exclude: set[int] | frozenset = frozenset()) -> list[Match]:
    """Postings with their labels, before any filtering.

    For digests (max_age_days None) that is every posting still listed: seen in a
    fetch within LIVE_DAYS, however long ago it first appeared. With what was
    already sent excluded, a quiet day draws on older unsent matches instead of
    sending nothing. max_age_days counts only postings first seen in that window
    (used for the 7- and 30-day counts)."""
    if max_age_days is None:
        where, params = "last_seen >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?)", \
            [f"-{LIVE_DAYS} days"]
    else:
        where, params = "first_seen >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?)", \
            [f"-{int(max_age_days)} days"]
    rows = conn.execute(
        "SELECT id, title, company, location, country, url, first_seen FROM postings "
        f"WHERE {where}", params).fetchall()
    rows = [r for r in rows if r[0] not in exclude]
    labels = best_labels(conn, [r[0] for r in rows])
    return [Match(r[0], r[1], r[2], r[3], r[4], r[5], r[6], labels.get(r[0], {}))
            for r in rows]


# --- filters ----------------------------------------------------------------------

# What "every country" means: the European countries covered. Company boards
# also list jobs elsewhere (Tokyo, New York...), which nobody asked for.
SUPPORTED_COUNTRIES = ("IT", "DE", "GB", "ES", "FR",
                       "PT", "NL", "BE", "AT", "CH", "IE", "PL", "CZ", "SK", "HU", "RO", "BG",
                       "GR", "CY", "MT", "HR", "SI", "RS", "SE", "DK", "FI", "NO", "EE", "LV",
                       "LT", "LU")


def _country_ok(p: Profile, m: Match) -> bool:
    return (m.country or "") in (p.countries or SUPPORTED_COUNTRIES)


LEVELS = ("intern", "junior", "mid", "senior", "lead", "exec")


def level_gap(p: Profile, sen: str | None) -> int | None:
    """Posting level minus the nearest level you picked (+ = above you), or None."""
    if not p.seniority or sen not in LEVELS:
        return None
    gaps = [LEVELS.index(sen) - LEVELS.index(x) for x in p.seniority if x in LEVELS]
    return min(gaps, key=lambda d: (abs(d), d < 0)) if gaps else None


def _role_ok(p: Profile, m: Match) -> bool:
    if not p.role_families:
        return True
    role = m.labels.get("role_family")
    from jobradar.labels import LEGACY_ROLE_FAMILIES
    return role in p.role_families or \
        bool(set(LEGACY_ROLE_FAMILIES.get(role, ())) & set(p.role_families))


def _languages_ok(p: Profile, m: Match) -> bool:
    required = _split(m.labels.get("languages_required")) - {"any"}
    if "scandinavian" in required:       # any one of Danish, Swedish, Norwegian will do
        required.discard("scandinavian")
        if not {"da", "sv", "no"} & set(p.languages):
            return False
    return required <= set(p.languages)


def _native_ok(p: Profile, m: Match) -> bool:
    """A posting asking for a native speaker of X (or Y) needs you to be one."""
    wanted = _split(m.labels.get("native_required")) - {"none", "unknown"}
    return not wanted or bool(wanted & set(p.native_languages))


def _remote_ok(p: Profile, m: Match) -> bool:
    offered = _split(m.labels.get("remote"))
    return not offered or bool(offered & set(p.remote))


FILTERS = [("country", _country_ok), ("role family", _role_ok),
           ("required languages", _languages_ok), ("native speaker", _native_ok),
           ("working arrangement", _remote_ok)]


def passes(p: Profile, m: Match) -> bool:
    return all(ok(p, m) for _, ok in FILTERS)


# --- score ------------------------------------------------------------------------

# All score weights in one place, in whole points (x10 scale, so small tweaks
# don't need decimals). Positive moves a posting up, negative down.
WEIGHTS = {
    "industry_match": 20,          # employer industry is one you picked
    "bonus_language": 10,          # you speak a language the posting calls a plus
    # Level only nudges (titles shift between employers, so years of experience
    # decide). Never filters.
    "seniority_match": 10,         # level is one you picked
    "seniority_one_up": 0,         # one level above what you picked
    "seniority_one_down": -10,     # one level below
    "seniority_far": -100,         # two or more levels away, either way
    "per_missing_year": -20,       # each year the posting asks beyond your years
    "visa_yes": 30,                # needs_visa only: sponsorship / relocation offered
    "visa_no": -400,               # needs_visa only: must already have right to work
    "keyword_title": 30,           # each keyword in the title
    "keyword_text": 10,            # each keyword only in the description
    "keyword_words": 5,            # your multi-word keyword/skill: all its words found, apart
    "keyword_cap": 60,             # most the keywords can add in total
    "trait": 1,                    # each personality word found anywhere in the posting
    "trait_cap": 5,                # most the traits can add in total
}

def score(p: Profile, m: Match) -> int:
    """Higher is better. Fills m.reasons with reason codes (words: jobradar.names)."""
    s, why = 0, []
    lab = m.labels
    if p.industries and lab.get("industry") in p.industries:
        s += WEIGHTS["industry_match"]
        why.append(f"industry:{lab['industry']}")
    bonus = _split(lab.get("languages_bonus"))
    spoken_bonus = bonus & set(p.languages)
    if "any" in bonus:      # "any other language is a plus"
        spoken_bonus |= set(p.languages) - _split(lab.get("languages_required"))
    if spoken_bonus:
        s += WEIGHTS["bonus_language"]
        why.append("bonus_lang:" + ",".join(sorted(spoken_bonus)))
    sen = lab.get("seniority")
    gap = level_gap(p, sen)
    if gap == 0:
        s += WEIGHTS["seniority_match"]
        why.append(f"level:{sen}")
    elif gap == 1:
        s += WEIGHTS["seniority_one_up"]
    elif gap == -1:
        s += WEIGHTS["seniority_one_down"]
        why.append(f"level_off:{sen}")
    elif gap is not None:
        s += WEIGHTS["seniority_far"]
        why.append(f"level_far:{sen}")
    years = lab.get("min_years")
    if p.years_experience is not None and years and years.isdigit() \
            and int(years) > p.years_experience:
        s += WEIGHTS["per_missing_year"] * (int(years) - p.years_experience)
        why.append(f"years:{years}")
    if p.needs_visa:
        imm = lab.get("immigration_support")
        if imm == "yes":
            s += WEIGHTS["visa_yes"]
            why.append("visa_yes")
        elif imm == "no":
            s += WEIGHTS["visa_no"]
            why.append("visa_no")
    m.score, m.reasons = s, why
    return s


def _has_word(word: str, text: str) -> bool:
    return bool(re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text, re.I))


def trait_score(p: Profile, m: Match, text: str) -> int:
    """Personality words ("careful", "patient"): a small nudge, never more than
    WEIGHTS trait_cap, because nearly every posting uses some of them."""
    hits = [t for t in p.traits if _has_word(t, m.title) or _has_word(t, text)]
    add = min(WEIGHTS["trait_cap"], WEIGHTS["trait"] * len(hits))
    if add:
        m.score += add
        m.reasons.append("traits:" + ",".join(hits))
    return add


def keyword_score(p: Profile, m: Match, text: str) -> int:
    """Your keywords: WEIGHTS keyword_title for each found in the title,
    keyword_text for each found only in the description, keyword_words for a typed
    phrase whose words are all there but not side by side ("fashion marketing" in a
    marketing job at a fashion brand). Capped at keyword_cap; ignores case.
    Never filters a posting out."""
    kws = p.all_keywords
    if not kws:
        return 0
    def has(w, s):
        return re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", s, re.I)
    own = {k.lower() for k in p.keywords + p.skills}
    in_title, in_text, apart = [], [], []
    for kw in kws:
        if has(kw, m.title):
            in_title.append(kw)
        elif has(kw, text):
            in_text.append(kw)
        elif kw.lower() in own and len(kw.split()) > 1 \
                and all(has(w, m.title) or has(w, text) for w in kw.split()):
            apart.append(kw)
    add = min(WEIGHTS["keyword_cap"],
              WEIGHTS["keyword_title"] * len(in_title) + WEIGHTS["keyword_text"] * len(in_text)
              + WEIGHTS["keyword_words"] * len(apart))
    if add:
        m.score += add
        found = in_title + in_text
        shown = {k: " + ".join(k.split()) for k in apart}    # "fashion + marketing"
        typed = {k.lower() for k in p.keywords}
        skills = {k.lower() for k in p.skills} - typed
        from jobradar.specialties import terms
        picks = []                    # "roles:sales/bizdev=business development|bdr"
        for tree, codes in (("roles", p.specialties), ("industries", p.sub_industries)):
            for code in codes:
                hit = [t for t in terms([code]) if t in found
                       and t.lower() not in typed | skills]
                if hit:
                    picks.append(f"{tree}:{code}=" + "|".join(hit))
        mine = [k for k in found if k.lower() in typed] + \
            [shown[k] for k in apart if k.lower() in typed]
        have = [k for k in found if k.lower() in skills] + \
            [shown[k] for k in apart if k.lower() in skills]
        if picks:
            m.reasons.insert(0, "picks:" + ",".join(picks))
        if have:
            m.reasons.insert(0, "skills:" + ",".join(have))
        if mine:                      # only what the person typed is "your keywords"
            m.reasons.insert(0, "keywords:" + ",".join(mine))
    return add


def top_matches(conn: sqlite3.Connection, profile: Profile, n: int | None = None,
                exclude: set[int] | frozenset = frozenset(),
                per_company: int | None = 1) -> list[Match]:
    """Unsent recent postings that pass the filters, best score first, newest first on ties.
    At most per_company postings from one company (None = no cap); the others stay
    unsent, so the next one from that company can come on a later day."""
    ms = [m for m in candidates(conn, profile, exclude=exclude) if passes(profile, m)]
    texts = descriptions(conn, [m.posting_id for m in ms]) \
        if (profile.all_keywords or profile.traits) else {}
    for m in ms:
        score(profile, m)
        keyword_score(profile, m, texts.get(m.posting_id, ""))
        trait_score(profile, m, texts.get(m.posting_id, ""))
    ms.sort(key=lambda m: m.first_seen, reverse=True)
    ms.sort(key=lambda m: m.score, reverse=True)       # stable: newest first within a score
    top = cap_per_company(collapse_duplicates(ms), per_company)
    top = top[:profile.top_n if n is None else n]
    attach_snippets(conn, top)
    return top


def _company(m: Match) -> str:
    return re.sub(r"\W+", " ", m.company).strip().lower()


def cap_per_company(ms: list[Match], cap: int | None) -> list[Match]:
    """Keep the first `cap` postings of each company, in order."""
    if cap is None:
        return ms
    count: dict[str, int] = {}
    out = []
    for m in ms:
        c = _company(m)
        if count.get(c, 0) < cap:
            count[c] = count.get(c, 0) + 1
            out.append(m)
    return out


def _same_job(m: Match) -> tuple[str, str]:
    return (re.sub(r"\W+", " ", m.company).strip().lower(),
            re.sub(r"\W+", " ", m.title).strip().lower())


def collapse_duplicates(ms: list[Match]) -> list[Match]:
    """One entry per company + title: the same job posted in London and Berlin
    shows once, with the other places listed, and all copies count as sent."""
    seen: dict[tuple[str, str], Match] = {}
    out = []
    for m in ms:
        key = _same_job(m)
        if key in seen:
            first = seen[key]
            place = ", ".join(x for x in (m.location, m.country) if x)
            if place and place not in first.also_in:
                first.also_in.append(place)
            first.also_ids.append(m.posting_id)
            continue
        seen[key] = m
        out.append(m)
    return out


# Headings that open the "what you'll do" part of a posting, in the six languages.
_ROLE_HEADING = re.compile(
    r"^\W*(your (role|tasks|responsibilities|mission|impact|day)|what you('ll| will) (do|be doing)"
    r"|the role|about the (role|job|position)|role overview|job description|responsibilities"
    r"|key responsibilities|(ihre|deine|deine zuk.nftigen|ihre zuk.nftigen) aufgaben|aufgaben"
    r"|das erwartet dich|vos missions|missions|votre r[ôo]le|le poste|cosa farai"
    r"|responsabilit[àa]|attivit[àa]|tus funciones|funciones|tu rol|responsabilidades"
    r")\b", re.I)
SNIPPET_CHARS = 400        # aim; the sentence in progress may run on to SNIPPET_MAX
SNIPPET_MAX = 560

# "Position: … Location: … Salary: … Ref: …" headers that agencies (Reed) put first.
# Kept: salary, contract, hours. Dropped: title and place (shown above), reference codes.
_HEADER_KEYS = {
    "salary": "salary", "salary range": "salary", "pay": "salary", "rate": "salary",
    "gehalt": "salary", "salaire": "salary", "salario": "salary", "retribuzione": "salary",
    "job type": "contract", "contract": "contract", "contract type": "contract",
    "employment type": "contract", "duration": "contract",
    "hours": "hours", "working hours": "hours",
    "position": None, "job title": None, "title": None, "role": None, "location": None,
    "ref": None, "reference": None, "job ref": None, "job reference": None, "ref no": None,
    "start date": None, "closing date": None, "sector": None, "industry": None,
}
_HEADER_LABEL = re.compile(
    r"(?<![\w])(" + "|".join(sorted((re.escape(k) for k in _HEADER_KEYS), key=len, reverse=True))
    + r")\s*:\s*", re.I)


def split_header(text: str) -> tuple[dict[str, str], str]:
    """Pull a leading run of "Label: value" fields off a description.

    Only when the text starts with a known label, so ordinary prose is untouched.
    Returns ({"salary": "25-45k", ...}, rest of the text)."""
    head = text.lstrip()
    labels = []
    pos = 0
    while True:
        m = _HEADER_LABEL.match(head, pos) if not labels else _HEADER_LABEL.search(head, pos)
        if not m or (labels and m.start() - pos > 120):     # too far: prose, not a header
            break
        labels.append(m)
        pos = m.end()
    if len(labels) < 2:                 # one "Role:" is a heading, not a header block
        return {}, text
    facts: dict[str, str] = {}
    for k, m in enumerate(labels):
        end = labels[k + 1].start() if k + 1 < len(labels) else None
        if end is None:                 # last field ends at its line or its first sentence break
            nl = head.find("\n", m.end())
            stop = re.search(r"\s{2,}|(?<=[a-z0-9)])\s+(?=[A-Z][a-z]+ [a-z])", head[m.end():])
            cands = [x for x in (nl if nl >= 0 else None,
                                 m.end() + stop.start() if stop else None) if x is not None]
            end = min(cands) if cands else min(len(head), m.end() + 80)
        value = head[m.end():end].strip().strip("|·-,;").strip()
        key = _HEADER_KEYS[m.group(1).lower()]
        if key and value and key not in facts and len(value) <= 80:
            facts[key] = value
        last_end = end
    return facts, head[last_end:].lstrip(" \t|·-,;\n")


def make_snippet(text: str, limit: int = SNIPPET_CHARS, most: int = SNIPPET_MAX) -> str:
    """A taste of the job: the start of the role/tasks section if there is one,
    else the start of the posting. Ends at the end of a sentence when it can."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    start = 0
    for i, ln in enumerate(lines):
        if len(ln) < 80 and _ROLE_HEADING.search(ln):
            start = i + 1
            break
    body = " ".join(lines[start:]) or " ".join(lines)
    body = re.sub(r"\s+", " ", body).strip(" -•·*:")
    if len(body) <= limit:
        return body
    ends = [m.end() for m in re.finditer(r"[.!?…](?=\s|$)", body[:most + 1])]
    past = [e for e in ends if e >= limit]
    if past:                                  # finish the sentence in progress
        return body[:past[0]]
    before = [e for e in ends if e >= limit // 2]
    if before:                                # no end in reach: stop at the last one
        return body[:before[-1]]
    cut = body[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:-") + "…"


def descriptions(conn: sqlite3.Connection, posting_ids: list[int]) -> dict[int, str]:
    from jobradar.normalize import unescape_all
    from jobradar.store import decompress
    out = {}
    for start in range(0, len(posting_ids), 900):
        chunk = posting_ids[start:start + 900]
        for pid, blob in conn.execute(
                f"SELECT id, description FROM postings WHERE id IN ({','.join('?' * len(chunk))})",
                chunk):
            # unescape_all fixes postings stored before double-escaped entities were handled.
            out[pid] = unescape_all(decompress(blob)) if blob else ""
    return out


def attach_snippets(conn: sqlite3.Connection, ms: list[Match]) -> None:
    texts = descriptions(conn, [m.posting_id for m in ms])
    for m in ms:
        m.facts, text = split_header(texts.get(m.posting_id, ""))
        m.snippet = make_snippet(text) if text else ""


def filter_counts(conn: sqlite3.Connection, profile: Profile) -> list[tuple[str, int, int]]:
    """How many postings survive each filter in turn, over the last 7 and 30 days
    (sent or not). Lets the person see what a choice costs before making it."""
    rows = []
    pools = {d: candidates(conn, profile, max_age_days=d) for d in (7, 30)}
    rows.append(("all postings", len(pools[7]), len(pools[30])))
    for name, ok in FILTERS:
        for d in pools:
            pools[d] = [m for m in pools[d] if ok(profile, m)]
        rows.append((f"+ {name}", len(pools[7]), len(pools[30])))
    return rows


def user_key(profile_path: Path) -> str:
    """Who a profile's sent-list belongs to: 'me' for your own (profiles/me.toml or the old profile.toml), else the file
    name (profiles/anna.toml -> 'anna'), so each profile has its own history."""
    return OWN_PROFILE if profile_path.name == PROFILE_PATH.name else profile_path.stem


def profile_path_for(user: str, profiles_dir: Path = Path("profiles")) -> Path:
    return own_profile_path(profiles_dir) if user == OWN_PROFILE else profiles_dir / f"{user}.toml"
