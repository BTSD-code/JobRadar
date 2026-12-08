"""A daily digest for one profile: the top matches, each with a short reason and
an excerpt, as plain text or Markdown. Postings shown are remembered per profile
(digest_sent), so tomorrow's digest only has new ones.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from jobradar import match, names


def pick(conn: sqlite3.Connection, profile: match.Profile, n: int | None, exclude: set[int],
         rerank_key: str | None = None) -> list[match.Match]:
    """Top postings for a profile, one per company; with a rerank key, the LLM orders
    the top 20 first (up to 2 per company there, so it can pick the better one)."""
    n = profile.top_n if n is None else n
    if not rerank_key:
        return match.top_matches(conn, profile, n, exclude=exclude)
    from jobradar import rerank
    pool = match.top_matches(conn, profile, max(n, rerank.POOL), exclude=exclude,
                             per_company=2)
    texts = match.descriptions(conn, [m.posting_id for m in pool])
    return match.cap_per_company(rerank.rerank(profile, pool, texts, rerank_key), 1)[:n]


def sent_ids(conn: sqlite3.Connection, user: str) -> set[int]:
    return {r[0] for r in conn.execute("SELECT posting_id FROM digest_sent WHERE user=?", (user,))}


def record_sent(conn: sqlite3.Connection, user: str, ms: list[match.Match]) -> None:
    ids = [pid for m in ms for pid in [m.posting_id, *m.also_ids]]
    conn.executemany("INSERT OR IGNORE INTO digest_sent (user, posting_id) VALUES (?, ?)",
                     [(user, pid) for pid in ids])
    conn.commit()


def render(ms: list[match.Match], markdown: bool = False, day: date | None = None) -> str:
    day = day or date.today()
    if not ms:
        return f"Job digest for {day:%d %b %Y}: nothing new today."
    out = [f"{'# ' if markdown else ''}Job digest for {day:%d %b %Y}: {len(ms)} new"]
    for i, m in enumerate(ms, 1):
        country = names.name("country", m.country)
        place = ", ".join(dict.fromkeys(x for x in (m.location, country) if x))
        if m.also_in:
            place += f" ({names.word('also')} {'; '.join(m.also_in)})"
        why = "; ".join(names.reason(r) for r in m.reasons)
        facts = " · ".join(f"{names.word(k)}: {v}" for k, v in m.facts.items())
        if markdown:
            out.append(f"\n## {i}. [{m.title}]({m.url})\n**{m.company}**, {place}")
            out += [f"\n_{names.word('why')}: {why}_"] if why else []
            out += [f"\n{facts}"] if facts else []
            out += [f"\n> {m.snippet}"] if m.snippet else []
        else:
            out.append(f"\n{i:>2}. [{m.score:+d}] {m.title} | {m.company} | {place}")
            out += [f"    {names.word('why')}: {why}"] if why else []
            out += [f"    {facts}"] if facts else []
            out += [f"    {m.snippet}"] if m.snippet else []
            out.append(f"    {m.url}")
    return "\n".join(out)
