"""Hand-labelled test set: sampling, a terminal labelling flow, and the file format.

The labels measure how wrong the rules and the LLM are, so they must come from a
person, and nobody tunes rules or prompts against them. Two files in data/labels/:

- sample.csv  the postings to label, in a random order, with the weight each one
              carries (so metrics can be re-weighted to the real mix of postings).
- labels.csv  one row per labelled posting, appended as you go. Only keys and
              labels are stored; posting text stays in the local database.

See data/labels/GUIDE.md for what each label means.
"""

from __future__ import annotations

import csv
import os
import random
import re
import shutil
import sqlite3
import textwrap
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from jobradar.store import decompress

# --- highlighting ---------------------------------------------------------------
# Broad word lists, kept separate from the rules in jobradar.rules.
_COLORS = {"blue": "\033[1;37;44m", "yellow": "\033[1;30;43m", "red": "\033[1;37;41m", "green": "\033[1;30;42m"}
_RESET = "\033[0m"
_HIGHLIGHTS = [
    ("blue", re.compile(
        r"\b(visa\w*|visum|visado|visto di lavoro|sponsor\w*|relocat\w*|reloca\w*|"
        r"right to work|work permit\w*|work authori[sz]ation|arbeitserlaubnis|"
        r"arbeitsgenehmigung|aufenthalt\w*|blue card|blaue karte|carta blu|tarjeta azul|"
        r"carte bleue|permesso di soggiorno|permesso di lavoro|permis de travail|"
        r"titre de s[ée]jour|autorisation de travail|permiso de trabajo|permiso de residencia|"
        r"umzug\w*|d[ée]m[ée]nagement|trasferiment\w*|alloggio|logement|alojamiento|reubicaci\w*|ressortissant\w*|\w*comunitari\w*|traslado|mudanza|eu[- ]citizen\w*|"
        r"staatsangeh[öo]rig\w*|staatsb[üu]rger\w*|nationalit[ée]|cittadinanza|nacionalidad)\b",
        re.I)),
    ("yellow", re.compile(
        r"#LI-[\w-]+|\b(hybrid\w*|hybride|ibrid[oa]|h[íi]brid[oa]|remote\w*|remoto|"
        r"da remoto|office|b[üu]ro|bureau|ufficio|oficina|on-?site|in-?office|vor ort|"
        r"in[- ]person|hq|headquarter\w*|in presenza|sede|lavoro agile|telelavoro|"
        r"sur site|locaux|si[èe]ge|"
        r"home-?office|homeoffice|mobil\w* arbeit\w*|t[ée]l[ée]travail|smart working|"
        r"teletrabajo|presencial|pr[ée]sentiel|in sede|work from \w+)\b", re.I)),
    ("red", _RED := re.compile(
        r"\b(english|englisch\w*|anglais|inglese|ingl[ée]s|german|deutsch\w*|allemand|"
        r"tedesco|alem[áa]n|french|franz[öo]sisch\w*|fran[çc]ais|francese|franc[ée]s|"
        r"italian|italienisch\w*|italien|italiano|spanish|spanisch\w*|espagnol|spagnolo|"
        r"espa[ñn]ol|castellano|dutch|niederl[äa]ndisch\w*|portuguese|portugiesisch\w*|"
        r"polish|polnisch\w*|russian|russisch\w*|ukrainian|\w*sprach\w*|language\w*|"
        r"langue\w*|lingu\w*|madrelingua|fluen\w*|courant\w*|natif|native|nativo|nivel (?:alto|avanzado)|idiom\w*|bilingu\w*|multilingu\w*|[ABC][12])\b"
        r"|\b(EN|DE|FR|ES|IT|NL|PT|PL)\b", re.I)),
    ("green", re.compile(
        r"\b(junior|senior|sr|jr|lead|principal|staff|head of|director|chief|intern\w*|"
        r"praktik\w*|werkstudent\w*|working student|trainee|stage|stagiaire|apprenti\w*|"
        r"ausbildung|entry[- ]level|graduate|mid[- ]level|experienced|manager|teamleit\w*|"
        r"leiter\w*|\d+\s*\+?\s*(years?|yrs|jahre?n?|ans|anni|a[ñn]os)|"
        r"exp[ée]rience\w*|exp[ée]riment[ée]\w*|confirm[ée]\w*|d[ée]butant\w*|alternan\w*|"
        r"chef de|bac ?\+ ?\d|jeune dipl[ôo]m[ée]\w*|experiencia|expert[oa]s?|jefe de|"
        r"pr[áa]cticas|becari[oa]s?|reci[ée]n titulad\w*|"
        r"esperienza|espert[oaie]|responsabile|tirocin\w*|stagista|apprendist\w*|neolaureat\w*)\b", re.I)),
]


def highlight(text: str) -> str:
    """Wrap matches in terminal colours. Earlier lists win where matches overlap."""
    spans: list[tuple[int, int, str]] = []
    for color, rx in _HIGHLIGHTS:
        for m in rx.finditer(text):
            if m.group(0) in ("IT", "it") and rx is _RED:
                continue          # "IT" is far more often the department
            if rx is _RED and len(m.group(0)) == 2 and m.group(0).islower():
                continue          # lower-case "de", "es", "it" are ordinary words
            if not any(a < m.end() and m.start() < b for a, b, _ in spans):
                spans.append((m.start(), m.end(), color))
    out, pos = [], 0
    for a, b, color in sorted(spans):
        out += [text[pos:a], _COLORS[color], text[a:b], _RESET]
        pos = b
    return "".join(out) + text[pos:]


def highlights_on(order: int) -> bool:
    return True

TARGET_COUNTRIES = ("DE", "GB", "FR", "IT", "ES")

# Broad words around visas, relocation and right to work, in the five languages.
# Used ONLY to oversample, so the rare "yes"/"no" immigration cases show up often
# enough to measure; the label itself is always the person's judgement.
IMMIGRATION_HINT = re.compile(
    r"visa|visum|visado|sponsor|relocat|reloca|umzug|right to work|work permit"
    r"|arbeitserlaubnis|aufenthalt|blue card|blaue karte|permesso di soggiorno"
    r"|permis de travail|titre de s[ée]jour|permiso de trabajo|trasferimento"
    r"|d[ée]m[ée]nagement|traslado|reubicaci",
    re.IGNORECASE,
)
HINT_SHARE = 0.3          # at least this share of each country's sample has a hint

SAMPLE_PATH = Path("data/labels/sample.csv")
LABELS_PATH = Path("data/labels/labels.csv")
SAMPLE_COLUMNS = ["order", "dedupe_key", "country", "hint", "cell_population",
                  "company", "company_population"]


LANGUAGE_NAMES = {
    "en": "English", "de": "German", "fr": "French", "it": "Italian", "es": "Spanish",
    "nl": "Dutch", "pt": "Portuguese", "pl": "Polish", "ru": "Russian", "uk": "Ukrainian",
}
# What people actually type -> ISO 639-1. Any other two-letter code is accepted as is.
LANGUAGE_ALIASES = {
    "eng": "en", "english": "en", "ge": "de", "ger": "de", "german": "de", "deutsch": "de",
    "fre": "fr", "fra": "fr", "french": "fr", "ita": "it", "italian": "it",
    "sp": "es", "spa": "es", "spanish": "es", "dutch": "nl", "por": "pt",
    "portuguese": "pt", "polish": "pl", "rus": "ru", "russian": "ru", "ukrainian": "uk",
}
LANGUAGE_HELP = "  ".join(f"{k}={v}" for k, v in LANGUAGE_NAMES.items())


@dataclass(frozen=True)
class Field:
    name: str
    question: str
    choices: dict[str, str]          # what you type -> stored value
    kind: str = "single"             # single | multi (several choices) | langs | years

    @property
    def multi(self) -> bool:
        return self.kind in ("multi", "langs")

    def parse(self, answer: str) -> str | None:
        answer = answer.strip().lower()
        if self.kind == "years":
            if answer == "-":
                return "none"
            return str(int(answer)) if answer.isdigit() and int(answer) <= 30 else None
        if self.kind == "single":
            return self.choices.get(answer)
        parts = [p.strip() for p in re.split(r"[,\s]+", answer) if p.strip()]
        if parts == ["-"]:
            return "none"
        if parts == ["*"]:      # all: every language / every working arrangement
            return "any" if self.kind == "langs" else \
                ",".join(sorted(v for v in self.choices.values() if v != "unknown"))
        if self.kind == "langs":
            codes = [LANGUAGE_ALIASES.get(p, p) for p in parts]
            ok = codes and all(re.fullmatch(r"[a-z]{2}", c) for c in codes)
        else:
            codes = [self.choices.get(p) for p in parts]
            ok = codes and all(codes)
        return ",".join(sorted(set(codes))) if ok else None


ROLE_FAMILIES = {
    "sw": "software_it", "da": "data_analytics", "en": "engineering",
    "co": "construction_trades", "mf": "manufacturing_production",
    "lo": "logistics_transport", "sa": "sales_bizdev", "mk": "marketing_comms",
    "fi": "finance_accounting", "hr": "hr_admin", "le": "legal_compliance",
    "pd": "product_design", "mg": "management_exec", "he": "healthcare_care",
    "ho": "hospitality_retail", "ed": "education", "rs": "research", "cs": "customer_support",
    "ot": "other",
}

# Role values that were split later: old value -> the values it became. Old labels
# still import and load; `jobradar label-fix` re-asks them.
LEGACY_ROLE_FAMILIES = {"education_research": ("education", "research")}

# The employer's industry (what the company sells), not the job: a software
# engineer at a bank is role software_it, industry finance.
INDUSTRIES = {
    "te": "tech_software", "fi": "finance_insurance", "pr": "professional_services",
    "he": "healthcare_pharma", "mf": "manufacturing_industrial", "au": "automotive_mobility",
    "en": "energy_utilities", "co": "construction_realestate", "re": "retail_consumer",
    "ho": "hospitality_travel_food", "lo": "logistics_transport", "me": "media_marketing",
    "ed": "education_research", "pu": "public_nonprofit", "ot": "other",
}

FIELDS = [
    Field("immigration_support",
          "Immigration support?  y=yes (visa/relocation help)  n=no (must already have "
          "right to work / no sponsorship)  m=not mentioned",
          {"y": "yes", "n": "no", "m": "not_mentioned"}),
    Field("languages_required",
          f"Languages REQUIRED? comma-separated codes or names ({LANGUAGE_HELP}). "
          "'-' if none stated and the posting is in English",
          {}, kind="langs"),
    Field("languages_bonus",
          "Languages that are a PLUS (nice to have / desirable)? same codes, '-' for none, "
          "'*' if any other language is a plus",
          {}, kind="langs"),
    Field("remote",
          "Remote? one or more, comma-separated if the employer lets you choose "
          "(o,h,r; * = all three):  o=on-site  h=hybrid  r=fully remote  u=unknown",
          {"o": "onsite", "h": "hybrid", "r": "remote", "u": "unknown"}, kind="multi"),
    Field("seniority",
          "Seniority?  i=intern/trainee  j=junior  m=mid  s=senior  l=lead/manager  "
          "e=director/exec  u=unknown",
          {"i": "intern", "j": "junior", "m": "mid", "s": "senior", "l": "lead",
           "e": "exec", "u": "unknown"}),
    Field("min_years",
          "Minimum years of experience required? a number, '-' if not stated",
          {}, kind="years"),
    Field("role_family",
          "Role family? " + "  ".join(f"{k}={v}" for k, v in ROLE_FAMILIES.items()),
          ROLE_FAMILIES),
    Field("industry",
          "Employer's industry? " + "  ".join(f"{k}={v}" for k, v in INDUSTRIES.items()),
          INDUSTRIES),
]
LABEL_COLUMNS = ["dedupe_key", "skipped", *(f.name for f in FIELDS), "note", "highlighted",
                 "labelled_at", "labeller"]


# --- sampling -----------------------------------------------------------------

def _candidates(conn: sqlite3.Connection, countries=TARGET_COUNTRIES):
    for key, country, company, title, desc in conn.execute(
        "SELECT dedupe_key, country, company, title, description FROM postings "
        "WHERE description IS NOT NULL AND country IN (%s)" % ",".join("?" * len(countries)),
        tuple(countries),
    ):
        yield (key, country, bool(IMMIGRATION_HINT.search(title + " " + decompress(desc))),
               company.strip().lower())


def build_sample(conn: sqlite3.Connection, n: int = 300, seed: int = 20261125,
                 countries: tuple[str, ...] = TARGET_COUNTRIES, per_company: int | None = None,
                 keep: tuple[str, ...] = ()) -> list[dict]:
    """Stratified sample: equal share per country (so Italian and Spanish postings
    aren't drowned out), and within a country at least HINT_SHARE with an
    immigration hint. Each row records its cell's population for re-weighting.

    per_company caps postings per company per country, so one big employer's
    near-identical postings don't eat the labelling budget; each row then records
    its company's population in the cell, and scoring weights it back up.
    keep: postings already labelled, kept first (they count toward quotas and caps)."""
    cells: dict[tuple[str, bool], list[str]] = defaultdict(list)
    company: dict[str, str] = {}
    for key, country, hint, comp in _candidates(conn, countries):
        cells[(country, hint)].append(key)
        company[key] = comp
    rng = random.Random(seed)
    countries = [c for c in countries if cells[(c, False)] or cells[(c, True)]]
    if not countries:
        return []
    kept = set(keep)
    picked: list[dict] = []
    per_country = n // len(countries)
    for country in countries:
        with_hint, without = sorted(cells[(country, True)]), sorted(cells[(country, False)])
        total = len(with_hint) + len(without)
        quota = min(per_country, total)
        k_hint = min(len(with_hint), max(round(quota * HINT_SHARE),
                                         round(quota * len(with_hint) / total)))
        k_plain = min(len(without), quota - k_hint)
        k_hint = min(len(with_hint), quota - k_plain)   # top up if few plain postings
        taken: Counter[str] = Counter()                 # per company, this country
        for keys, k, hint in ((with_hint, k_hint, True), (without, k_plain, False)):
            pop = Counter(company[x] for x in keys)
            chosen = [x for x in keys if x in kept][:k]
            taken.update(company[x] for x in chosen)
            if per_company is None:
                rest = [x for x in keys if x not in kept]
                chosen += rng.sample(rest, k - len(chosen))
            else:
                for x in rng.sample(keys, len(keys)):
                    if len(chosen) >= k:
                        break
                    if x not in kept and taken[company[x]] < per_company:
                        chosen.append(x)
                        taken[company[x]] += 1
            for key in chosen:
                picked.append({"dedupe_key": key, "country": country, "hint": int(hint),
                               "cell_population": len(keys), "company": company[key],
                               "company_population": pop[company[key]],
                               "_kept": key in kept})
    first = [r for r in picked if r["_kept"]]
    rest = [r for r in picked if not r["_kept"]]
    rng.shuffle(rest)
    picked = first + rest
    for i, row in enumerate(picked, 1):
        row["order"] = i
        del row["_kept"]
    return picked


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append_label(path: Path, row: dict) -> None:
    if path.is_file():
        with path.open(newline="", encoding="utf-8") as f:
            header = next(csv.reader(f), [])
        if header != LABEL_COLUMNS:          # fields were added: rewrite with the new header
            write_csv(path, LABEL_COLUMNS, read_csv(path))
    new = not path.is_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LABEL_COLUMNS)
        if new:
            w.writeheader()
        w.writerow(row)


def drop_last_label(path: Path) -> str | None:
    rows = read_csv(path)
    if not rows:
        return None
    write_csv(path, LABEL_COLUMNS, rows[:-1])
    return rows[-1]["dedupe_key"]


# --- labelling flow -------------------------------------------------------------

class Quit(Exception):
    pass


class Undo(Exception):
    pass


def _ask(field: Field, ask=input) -> str:
    while True:
        answer = ask(f"{field.question}\n> ").strip().lower()
        if answer == "q":
            raise Quit
        if answer == "undo":
            raise Undo
        if answer == "":
            return ""             # Enter alone: skip this question (left out of scoring)
        value = field.parse(answer)
        if value:
            return value
        print("  ? not understood, try again (q quits, undo goes back to the previous posting)")


def show(conn: sqlite3.Connection, key: str, position: str, colour: bool = False) -> bool:
    row = conn.execute(
        "SELECT company, title, location, country, url, description FROM postings "
        "WHERE dedupe_key=?", (key,)).fetchone()
    if row is None:
        return False
    width = min(shutil.get_terminal_size().columns, 100)
    text = decompress(row["description"])
    header = (f"[{position}]  {row['title']}  |  {row['company']}  |  {row['location']} "
              f"({row['country']})")
    print("\n\n" + ("#" * width + "\n") * 3 + "NEW POSTING".center(width, "#"))
    print(header + "\n(Enter alone on any question skips it)\n" + "-" * width)
    for para in text.splitlines():
        if para.strip():
            line = textwrap.fill(para.strip(), width)
            print(highlight(line) if colour else line)
    print("-" * width)
    print(f"[{position}]  {row['title']}  |  {row['company']}  |  {row['location']} "
          f"({row['country']})\n{row['url']}")
    print("-" * width)
    return True


def label_loop(conn: sqlite3.Connection, sample_path: Path, labels_path: Path,
               ask=input) -> int:
    """Walk the sample in order, skipping postings already labelled. Saves after
    every posting, so you can quit (q) any time and resume later."""
    sample = read_csv(sample_path)
    if not sample:
        print("The sample is empty. Run `uv run jobradar label-sample` first.")
        return 0
    done_count = 0
    while True:
        done = {r["dedupe_key"] for r in read_csv(labels_path)}
        todo = [r for r in sample if r["dedupe_key"] not in done]
        if not todo:
            print("All postings in the sample are labelled.")
            return done_count
        key = todo[0]["dedupe_key"]
        colour = highlights_on(int(todo[0].get("order") or 1)) and not os.environ.get("NO_COLOR")
        if not show(conn, key, f"{len(done) + 1}/{len(sample)}", colour):
            append_label(labels_path, {"dedupe_key": key, "skipped": "missing",
                                       "labelled_at": _now()})
            continue
        try:
            first = ask("Enter to label, s=skip (not a real job / can't tell), "
                        "undo=go back to the previous posting, q=quit\n> ").strip().lower()
            if first == "q":
                raise Quit
            if first == "undo":
                raise Undo
            if first == "s":
                append_label(labels_path, {"dedupe_key": key, "skipped": "yes",
                                           "note": ask("note (optional)> ").strip(),
                                           "labelled_at": _now()})
                continue
            row = {"dedupe_key": key, "skipped": ""}
            for field in FIELDS:
                row[field.name] = _ask(field, ask)
            row["note"] = ask("note (optional, Enter for none)> ").strip()
            row["highlighted"] = "yes" if colour else "no"
            row["labelled_at"] = _now()
            append_label(labels_path, row)
            done_count += 1
        except Undo:
            undone = drop_last_label(labels_path)
            print(f"  undone: {undone}" if undone else "  nothing to undo")
        except (Quit, EOFError, KeyboardInterrupt):
            print(f"\nSaved. {len(read_csv(labels_path))} of {len(sample)} labelled.")
            return done_count


def label_fix(conn: sqlite3.Connection, labels_path: Path, ask=input) -> int:
    """Re-ask role family only for labels that hold a value since split
    (education_research -> education or research). Saves after each one."""
    field = next(f for f in FIELDS if f.name == "role_family")
    fixed = 0
    while True:
        rows = read_csv(labels_path)
        todo = [i for i, r in enumerate(rows) if r.get("role_family") in LEGACY_ROLE_FAMILIES]
        if not todo:
            print(f"Nothing left to fix ({fixed} fixed).")
            return fixed
        i = todo[0]
        show(conn, rows[i]["dedupe_key"], f"fix {fixed + 1}/{fixed + len(todo)}")
        try:
            value = _ask(field, ask)
        except (Quit, Undo, EOFError, KeyboardInterrupt):
            print(f"\nSaved. {fixed} fixed, {len(todo)} left.")
            return fixed
        if not value:
            print("  (Enter alone keeps it for now; q to stop)")
            return fixed
        rows[i]["role_family"] = value
        write_csv(labels_path, LABEL_COLUMNS, rows)
        fixed += 1


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
