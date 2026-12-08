# JobRadar

A daily pipeline that collects European job postings from about 20 sources,
de-duplicates them, labels each one with a rules classifier (language requirements,
remote/hybrid/on-site, seniority, years of experience, visa support, role family,
industry), and ranks them against a personal profile to produce a short daily digest.

Pure Python standard library plus one dependency (`geonamescache`), SQLite for storage,
and about 120 offline tests. Built to run unattended on a laptop every morning.

> Snapshot of a personal project that is still evolving. Delivery (chat bot, email) is
> left out; this repository is the collection, classification and matching core.

## What it does

```
sources (20+) ──► normalise + de-duplicate ──► SQLite ──► rules classifier ──► match + rank ──► digest
                    (company, title, city)                 (8 labels/posting)    (hard filters,
                                                                                  weighted score,
                                                                                  optional LLM rerank)
```

- **Collection.** Each source is a small connector that yields `RawPosting` objects. All
  sources run in parallel threads (one per host, each with its own polite pauses) and a
  single writer thread does every database write, so slow page-by-page sources don't add
  up. A broken source shows up as a drop to zero in `source_runs` instead of stopping the run.
- **De-duplication.** Postings are keyed on normalised company + title + city, so the same
  job seen on a company board, an aggregator and a public employment service is stored once,
  with every sighting recorded.
- **Location.** Free-text locations ("Remote - Berlin", "Milano (MI)", "Greater London")
  are resolved to a country with a city gazetteer (towns over 5,000 people), using the
  posting's language to break ties between same-named cities.
- **Classification.** Regex/keyword rules in six languages (EN, DE, FR, IT, ES, PT) label
  each posting. They are scored against a hand-labelled sample with per-field
  precision/recall (`jobradar score-rules`), so every rule change is measured, not guessed.
- **Matching.** A TOML profile sets hard filters (countries, role family, languages you
  speak, working arrangement) and soft preferences (industry, seniority, years of
  experience, keywords, skills). Unknown labels never filter a posting out. The score is
  a transparent sum of hand-set weights, and each result says why it ranked where it did.
- **Optional LLM rerank.** With `JOBRADAR_RERANK=1`, the top 20 are sent to any
  OpenAI-compatible chat model, which scores fit from 1 to 100 with a one-line reason.
  Only job preferences are sent, never anything that identifies the person, and any
  failure falls back to the hand-weighted order.
- **Employer discovery.** `jobradar companies discover` searches the Common Crawl URL
  index for public job boards on Greenhouse, Lever, Ashby, Workable, Recruitee, Personio
  and SmartRecruiters, then `probe` reads each once and keeps those with jobs in Europe.
  No company site is touched during discovery.

## Sources

| Kind | Sources |
|---|---|
| Company hiring boards (ATS APIs) | Greenhouse, Lever (US + EU), Ashby, Workable, Recruitee, Personio, SmartRecruiters, SAP SuccessFactors career sites |
| Public employment services | EURES (EU-wide), Bundesagentur für Arbeit (DE) |
| Job boards and aggregators | Reed (UK, API key), Arbeitnow, InfoJobs (ES), jobs.ie, Turijobs (ES) |
| Agencies | Randstad Italy, Gi Group Italy |
| Teaching | ESLbase, tefl.com, Dave's ESL Cafe |
| Hospitality | Cerca Lavoro in Hotel (IT) |

Every connector's docstring records what was checked before it was enabled: robots.txt,
the site's terms, rate limits and how the source is paged. Requests identify themselves
with their own User-Agent, page-by-page sources are capped per day and paused between
requests, and only text needed for classification is stored. The digest links to the
original posting; it never republishes it.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env                     # optional: REED_API_KEY, LLM settings
uv run jobradar companies seed           # load the starter list of company boards
uv run jobradar run                      # fetch every source, then label new postings
uv run jobradar stats                    # postings per country and per source

mkdir -p profiles && cp profile.example.toml profiles/me.toml   # then edit it
uv run jobradar match --counts           # how many postings each filter leaves (7 / 30 days)
uv run jobradar match                    # today's top matches, with the reason for each
uv run jobradar match --markdown --mark-sent   # as Markdown, and don't repeat them tomorrow
```

Run only some sources with `uv run jobradar run --source eures --source arbeitnow`.

Example (a real run on one source, Arbeitnow, with a German sales-engineering profile):

```
filter                    7 days  30 days
all postings                4983     4983
+ country                   1822     1822
+ role family                631      631
+ required languages          65       65
...
 1. [+40] Enterprise Solutions Engineer - DACH | Dash0 | Berlin, Germany
    Why: your keywords: solutions engineer, pre-sales
    Design and architect observability solutions leveraging OpenTelemetry, Kubernetes, ...
    https://www.arbeitnow.com/jobs/companies/dash0/enterprise-solutions-engineer-dach-berlin-451911
```

## Measuring the classifier

```bash
uv run jobradar label-sample        # stratified random sample of 300 postings
uv run jobradar label               # label them in the terminal (resumable)
uv run jobradar score-rules         # per-field accuracy of the rules against your labels
```

The sample oversamples rare cases (postings that mention visas or relocation) and stores
a weight per posting, so metrics can be re-weighted to the real mix. See
[data/labels/GUIDE.md](data/labels/GUIDE.md) for what each label means.

## Layout

```
src/jobradar/
  connectors/     one module per source, plus shared ATS, sitemap and JSON-LD helpers
  pipeline.py     parallel fetch, single writer, per-source run stats
  normalize.py    text cleanup, company/title normalisation, dedupe keys, country detection
  geo.py          city gazetteer and stopword language detection
  store.py        upsert with de-duplication; compressed descriptions
  rules.py        the rules classifier
  labels.py       hand-labelling flow and label definitions
  evaluate.py     scores any labeller against the hand labels
  match.py        profile, hard filters, weighted score, snippets
  rerank.py       optional LLM rerank
  digest.py       renders the digest and remembers what was shown
  companies.py    employer and job-board discovery (Common Crawl)
tests/            offline tests; no network needed
```

## Tests

```bash
uv run pytest
```

## Status

Working and used daily. Next steps: a learned ranker (logistic regression or gradient
boosting) trained on thumbs-up/down feedback to replace the hand weights, and more
local-language sources.
