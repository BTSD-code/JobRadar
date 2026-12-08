"""English display names for label codes, and the one-line "why" a posting ranks where it does.

Label values are codes (jobradar.labels); match reasons are codes too
("industry:finance_insurance", "years:6") and are only turned into words here.
"""

from __future__ import annotations

ROLES = {
    'software_it': 'Software / IT',
    'data_analytics': 'Data / analytics',
    'engineering': 'Engineering (mechanical, electrical, civil…)',
    'construction_trades': 'Construction / skilled trades',
    'manufacturing_production': 'Manufacturing / production',
    'logistics_transport': 'Logistics / transport / drivers',
    'sales_bizdev': 'Sales / business development',
    'marketing_comms': 'Marketing / communications',
    'finance_accounting': 'Finance / accounting',
    'hr_admin': 'HR / administration / office',
    'legal_compliance': 'Legal / compliance',
    'product_design': 'Product / design / UX',
    'management_exec': 'Management / executive / projects',
    'healthcare_care': 'Healthcare / care / pharmacy',
    'hospitality_retail': 'Hotels / restaurants / shops',
    'education': 'Teaching / training / childcare',
    'research': 'Research / science',
    'customer_support': 'Customer support / call centre',
    'other': 'Other',
}
INDUSTRY_NAMES = {
    'tech_software': 'Tech / software',
    'finance_insurance': 'Banking / finance / insurance',
    'professional_services': 'Consulting / legal / audit / recruiting',
    'healthcare_pharma': 'Healthcare / pharma',
    'manufacturing_industrial': 'Manufacturing / industry',
    'automotive_mobility': 'Cars / mobility',
    'energy_utilities': 'Energy / utilities',
    'construction_realestate': 'Construction / real estate',
    'retail_consumer': 'Retail / consumer goods / e-commerce',
    'hospitality_travel_food': 'Hotels / travel / food',
    'logistics_transport': 'Logistics / transport',
    'media_marketing': 'Media / advertising / games',
    'education_research': 'Education / research',
    'public_nonprofit': 'Public sector / non-profit',
    'other': 'Other',
}
SENIORITY = {
    'intern': 'Intern / trainee',
    'junior': 'Junior',
    'mid': 'Mid-level',
    'senior': 'Senior',
    'lead': 'Team lead / manager',
    'exec': 'Director / head / C-level',
}
REMOTE = {
    'onsite': 'Office / on-site',
    'hybrid': 'Hybrid',
    'remote': 'Fully remote',
}
COUNTRIES = {
    'IT': 'Italy',
    'DE': 'Germany',
    'GB': 'United Kingdom',
    'ES': 'Spain',
    'FR': 'France',
    'PT': 'Portugal',
    'NL': 'Netherlands',
    'BE': 'Belgium',
    'AT': 'Austria',
    'CH': 'Switzerland',
    'IE': 'Ireland',
    'PL': 'Poland',
    'CZ': 'Czechia',
    'SK': 'Slovakia',
    'HU': 'Hungary',
    'RO': 'Romania',
    'BG': 'Bulgaria',
    'GR': 'Greece',
    'CY': 'Cyprus',
    'MT': 'Malta',
    'HR': 'Croatia',
    'SI': 'Slovenia',
    'RS': 'Serbia',
    'SE': 'Sweden',
    'DK': 'Denmark',
    'FI': 'Finland',
    'NO': 'Norway',
    'EE': 'Estonia',
    'LV': 'Latvia',
    'LT': 'Lithuania',
    'LU': 'Luxembourg',
}
LANGUAGES = {
    'en': 'English',
    'ru': 'Russian',
    'de': 'German',
    'fr': 'French',
    'it': 'Italian',
    'es': 'Spanish',
    'uk': 'Ukrainian',
    'pl': 'Polish',
    'pt': 'Portuguese',
    'nl': 'Dutch',
    'scandinavian': 'a Scandinavian language',
    'da': 'Danish',
    'sv': 'Swedish',
    'no': 'Norwegian',
    'fi': 'Finnish',
    'cs': 'Czech',
    'hu': 'Hungarian',
    'ro': 'Romanian',
    'el': 'Greek',
    'tr': 'Turkish',
    'zh': 'Chinese',
    'ja': 'Japanese',
    'ar': 'Arabic',
}
WORDS = {
    'open': 'Open posting',
    'also': 'also in',
    'why': 'Why',
    'visa_yes': 'visa or relocation help',
    'visa_no': 'must already have the right to work',
    'no_lang': 'no language stated',
    'industry': 'industry',
    'bonus_lang': 'you speak {x} (a plus)',
    'level': 'level fits: {x}',
    'level_off': 'level one step below yours: {x}',
    'level_far': 'level well off yours: {x}',
    'years': 'asks {x}+ years',
    'keywords': 'your keywords: {x}',
    'skills': 'your skills: {x}',
    'picks': 'matches your choice of {x}',
    'traits': 'your traits: {x}',
    'llm': 'AI fit {x}/10',
    'salary': 'Salary',
    'contract': 'Contract',
    'hours': 'Hours',
    'about': 'About the role',
}


def word(key: str, **kw) -> str:
    return WORDS[key].format(**kw)


def name(kind: str, code: str | None) -> str:
    """Display name of a label value; the code itself if unknown."""
    table = {"role": ROLES, "industry": INDUSTRY_NAMES, "level": SENIORITY, "remote": REMOTE,
             "country": COUNTRIES, "lang": LANGUAGES}[kind]
    text = table.get(code or "")
    if not text:
        return (code or "").upper() if kind in ("country", "lang") else (code or "")
    return text


def names(kind: str, codes: str | None) -> list[str]:
    return [name(kind, c) for c in (codes or "").split(",")
            if c and c not in ("none", "unknown", "any")]


def reason(code: str) -> str:
    key, _, arg = code.partition(":")
    if key == "industry":
        return f"{word('industry')}: {name('industry', arg)}"
    if key == "bonus_lang":
        return word(key, x=", ".join(names("lang", arg)))
    if key in ("level", "level_off", "level_far"):
        return word(key, x=name("level", arg))
    if key == "picks":                     # specific roles/industries picked, and the words found
        from jobradar import specialties
        out = []
        for pick in arg.split(","):
            where, _, rest = pick.partition(":")
            code, _, found = rest.partition("=")
            label = specialties.name(specialties.TREES.get(where, {}), code)
            out.append(f"{label} ({found.replace('|', ', ')})")
        return word(key, x="; ".join(out))
    if key in ("years", "keywords", "skills", "traits", "llm"):
        return word(key, x=arg.replace(",", ", "))
    if key in ("visa_yes", "visa_no"):
        return word(key)
    if key == "note":                       # the LLM's one-line reason
        return arg
    return code
