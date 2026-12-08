# Hand-labelling guide

These labels are the answer key that the rules and an LLM labeller are
scored against. Label what the posting says, not what you guess the classifier
will say. Nobody writes rules or prompts while looking at `labels.csv`.

## How to run

```bash
uv run jobradar label-sample      # once: picks 300 postings into data/labels/sample.csv
uv run jobradar label             # label; q quits, run again to resume
```

Each posting prints in full, then asks eight questions. Type the short code and
Enter. `undo` goes back to the previous posting, `s` skips one, `q` saves and quits.
The order is random, so stopping early still gives a fair sample: 100 is enough
to score the rules, 150 to 300 makes the LLM error estimate tighter.
Commit `data/labels/` when you stop (it holds only keys and labels, no posting text).

Highlights: visa, work-permit and relocation words in blue, working arrangement in yellow, languages in red, seniority in green.
`NO_COLOR=1` turns them off.

Press Enter alone on any question to skip it, when you can't tell or it doesn't
matter for that posting. Skipped answers are left out of scoring.

## The labels

**Immigration support** (`y` / `n` / `m`)
- `y` yes: the employer offers visa sponsorship, a work permit, or relocation help
  (relocation package, moving costs, help with the move).
- `n` no: the posting requires an existing right to work in the country, EU or UK,
  or says it can't sponsor. If it says both (relocation help, but must already have
  the right to work), choose `n`.
- `m` not mentioned: neither. Perks that only share a word ("Deutschlandticket",
  "we sponsor your gym") are `m`.

**Languages required** (codes or names, comma-separated, e.g. `de,en` or `german, english`.
Codes: en English, de German, fr French, it Italian, es Spanish, nl Dutch, pt Portuguese,
pl Polish, ru Russian, uk Ukrainian; `sp`, `ger` and similar shortcuts also work)
- Languages the candidate must speak: stated as required, fluent, or "very good".
  Leave out "nice to have" or "a plus".
- If the posting is written in a language other than English, count that language
  unless the posting says it isn't needed (a German posting that only asks for
  "sehr gute Englischkenntnisse" → `de,en`).
- `-` means none stated and the posting is in English.

**Bonus languages** (same codes): languages named as "nice to have", "desirable",
"a plus", "von Vorteil". `-` for none, `*` if any other language counts as a plus. A language goes in one list only:
required wins.

**Remote** (`o` on-site, `h` hybrid, `r` fully remote, `u` unknown)
- If the employer lets you choose, give every option, comma-separated (`o,h,r`), or `*` for all three.
- Fully remote within one country still counts as `r`.
- No mention of remote or hybrid work means on-site (`o`). Keep `u` for postings that are genuinely unclear.

**Seniority** (`i` intern/trainee/apprentice, `j` junior, `m` mid, `s` senior,
`l` lead/manager of people, `e` director/head/C-level, `u` unknown)
- Use the title first, then years of experience (0–2 junior, 3–5 mid, 5+ senior).
- No experience needed means `j`, unless it is explicitly an internship, traineeship or apprenticeship (`i`).
- `u` only when neither title nor experience gives a hint.

**Minimum years of experience** (a number; `-` if not stated)
- The lowest number the posting asks for ("2+ years", "2–4 years" → 2), in any field.

**Role family** (two-letter code; the list prints with the question)
- `sw` software & IT, `da` data & analytics (incl. quant), `en` engineering (non-software),
  `co` construction & trades (incl. construction project managers), `mf` manufacturing &
  production, `lo` logistics, transport & warehouse, `sa` sales & business development,
  `mk` marketing & communications, `fi` finance & accounting, `hr` HR & admin,
  `le` legal & compliance, `pd` product & design, `mg` general management & executive,
  `he` healthcare & care, `ho` hospitality, retail & food, `ed` education (teaching, training,
  childcare), `rs` research & science (researchers, scientists, PhD/postdoc, professors),
  `cs` customer support, `ot` other.
- Pick what the person does all day, not the company's industry: a software engineer
  at a bank is `sw`.

Add a note when a posting is a borderline call; those notes help define the rules.

**Employer's industry** (two-letter code; the list prints with the question)
- What the company sells, not what the job is: a software engineer at a bank is
  role `sw`, industry `fi`.
- Fintechs and insurtechs (app-first banks, payment and insurance apps such as Monzo,
  Wise, Qonto) are `te`; traditional banks and insurers are `fi`.
- For a recruitment agency posting, use the client's industry if the posting names
  it; otherwise `pr` (professional services).

## Why the sample looks the way it does

Each of the five countries gets an equal share, so Italian and Spanish postings
are not drowned out by the UK and German ones. Within each country at least 30% of
postings mention visas, relocation or right to work somewhere in the text, because
otherwise only a handful of `y`/`n` cases would turn up and the error on the field
that matters most couldn't be measured. Each row records how many postings its
group stood for, so scores are re-weighted back to the real mix.
