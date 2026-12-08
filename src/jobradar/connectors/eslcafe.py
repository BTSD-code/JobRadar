"""Dave's ESL Cafe (eslcafe.com): English-teaching job boards. The International
board has ~120 ads, nearly all in Asia, the Middle East or online; ~5 in Europe.

The site's front-end reads a public JSON list (no key): /api/list/PostAJobList
(2 requests a day for the whole board). The list has no location, but most titles
end in "City, Country", so we drop ads whose title names a country outside Europe
without opening them, and open the rest (/postajob-detail/<slug>, server-rendered,
no JSON-LD). robots.txt allows everything; terms have no clause on automated
access. Probed 2026-11-30.
"""

from __future__ import annotations

import html as htmllib
import re
import time
from typing import Callable, Iterable
from urllib.parse import urlencode

from jobradar.connectors.pages import EUROPE, Listed, PageSource
from jobradar.http import get_json
from jobradar.models import RawPosting
from jobradar.normalize import COUNTRY_WORDS, detect_country, html_to_text

API = "https://www.eslcafe.com/api/list/PostAJobList?"
DETAIL = "https://www.eslcafe.com/postajob-detail/{}"


# Places these boards are full of; COUNTRY_WORDS only knows a few non-European ones.
_ELSEWHERE = re.compile(r"\b(" + "|".join("""taiwan china japan korea thailand vietnam indonesia
malaysia cambodia philippines filipino myanmar mongolia kazakhstan uzbekistan kyrgyzstan
saudi uae dubai abu\\s+dhabi qatar kuwait oman bahrain egypt iraq kurdistan somalia somaliland
peru mexico m[eé]xico colombia chile brazil guatemala ecuador honduras costa\\s+rica usa
morocco hong\\s+kong singapore india nepal laos jakarta shanghai beijing shenzhen chengdu
zhengzhou guangzhou tokyo seoul bangkok hanoi saigon ho\\s+chi\\s+minh taipei cairo lima cusco
riyadh dhahran astana kuala\\s+lumpur yangon asia koreans""".split()) + r")\b", re.I)


def title_country(title: str) -> str | None:
    """Where the title says the job is: a European country word ("- Budapest, Hungary"
    -> 'HU'), 'XX' when it names a place outside Europe ("Taipei, Taiwan"), else None.
    Only whole country words count: the city gazetteer misreads titles ("Reading
    Teachers" -> Reading, GB)."""
    low = title.lower()
    elsewhere = bool(_ELSEWHERE.search(title))
    for word, code in sorted(COUNTRY_WORDS.items(), key=lambda kv: -len(kv[0])):
        if code in EUROPE and re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", low):
            return None if elsewhere else code   # "Japan, Korea, ... Prague": let the page say
    return "XX" if elsewhere else None


def page_text(page: str) -> tuple[str, str, str]:
    """(title, location, description) from a detail page. The ad sits in
    <div class="job-details">: an <h1>, then <div class="author-desc"> whose first line
    is "City, Country" (then "Posted by", "Contact"), then the ad text, which ends
    where the banner/sponsored-links blocks start."""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S | re.I)
    title = html_to_text(m.group(1)) if m else ""
    body = page[m.end():] if m else page
    location = ""
    a = re.search(r'<div[^>]*class="author-desc"[^>]*>(.*?)</div>', body, re.S | re.I)
    if a:
        location = htmllib.unescape(html_to_text(re.split(r"<br", a.group(1), maxsplit=1, flags=re.I)[0])).strip()
        body = body[a.end():]
    end = re.search(r'<div[^>]*class="(?:clear cmn-add-view|sponsor-bar|sponsor-links)"'
                    r'|SPONSORED LINKS', body)
    if end:
        body = body[:end.start()]
    body = re.sub(r"<(script|style|nav|header|footer)\b.*?</\1>", " ", body, flags=re.S | re.I)
    text = htmllib.unescape(html_to_text(body)).replace("[email\xa0protected]", "[email]")
    return title, location, text.strip()[:8000]


class ESLCafe(PageSource):
    name = "eslcafe"
    default_company = "Language school"

    def __init__(self, boards=("international",), fetch_json: Callable = get_json,
                 max_new: int = 30, pause: float = 4.0, **kw):
        super().__init__(max_new=max_new, pause=pause, **kw)
        self.boards, self.fetch_json = boards, fetch_json

    def listing(self) -> Iterable[Listed]:
        for board in self.boards:
            for page in range(1, 6):
                q = {"jobBoardSlug": board, "page": page, "size": 100, "name": "",
                     "sortColumn": "SortOrder", "sortType": "asc", "jobType": 1}
                data = self.fetch_json(API + urlencode(q))
                for r in data.get("data") or []:
                    if not r.get("slug"):
                        continue
                    yield Listed(url=DETAIL.format(r["slug"]), source_id=r["slug"],
                                 lastmod=r.get("statusStartDate") or "",
                                 title=r.get("jobTitle") or "", company=r.get("company") or "",
                                 country=title_country(r.get("jobTitle") or ""))
                paging = data.get("paging") or {}
                if page >= (paging.get("lastPage") or 1):
                    break
                time.sleep(self.pause)

    def to_posting(self, page: str, item: Listed) -> RawPosting | None:
        title, location, text = page_text(page)
        if not text:
            return None
        place = location or (item.title.rsplit(" - ", 1)[-1] if " - " in item.title else "")
        country = detect_country(location) if location else None
        country = country or item.country or _first_country(text)
        return RawPosting(source=self.name, source_id=item.source_id,
                          company=item.company or self.default_company,
                          title=item.title or title, url=item.url, location=place,
                          country_hint=country, posted_at=item.lastmod[:10] or None,
                          description=text)


def _first_country(text: str) -> str | None:
    """Country from a "Location: ..." line near the top of the ad, if any (free-text
    lines are too noisy for the gazetteer: "No experience" read as Norway)."""
    for line in text.splitlines()[:20]:
        m = re.match(r"\s*(?:location|place of work|city)\s*:\s*(.{2,80})$", line, re.I)
        if m:
            return detect_country(m.group(1))
    return None
