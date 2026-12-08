"""Score a classifier (rules now, the LLM later) against the hand labels.

Scores are weighted back to the real mix of postings: each labelled posting
stands for cell_population / (labelled postings in its cell) postings, where a
cell is (country, has an immigration hint). In a sample capped per company, it
stands for company_population / (labelled postings from that company in its cell)
instead. See jobradar.labels.build_sample.
Intervals are 90% bootstrap intervals; with ~100 labels they are wide, so read
them before reading the point estimate.
"""

from __future__ import annotations

import inspect
import random
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable

from jobradar.labels import FIELDS, LEGACY_ROLE_FAMILIES, read_csv
from jobradar.geo import detect_language
from jobradar.store import decompress

Predictor = Callable[[str, str], dict[str, str]]


def load_examples(conn: sqlite3.Connection, sample_path: Path, labels_path: Path) -> list[dict]:
    sample = {r["dedupe_key"]: r for r in read_csv(sample_path)}
    labelled = [r for r in read_csv(labels_path)
                if not r.get("skipped") and r["dedupe_key"] in sample]
    per_cell = Counter((sample[r["dedupe_key"]]["country"], sample[r["dedupe_key"]]["hint"])
                       for r in labelled)
    per_company = Counter((sample[r["dedupe_key"]]["country"], sample[r["dedupe_key"]]["hint"],
                           sample[r["dedupe_key"]].get("company")) for r in labelled)

    def weight(s: dict) -> float:
        if s.get("company_population"):      # capped per company: weight each company back up
            return int(s["company_population"]) / per_company[(s["country"], s["hint"],
                                                               s["company"])]
        return int(s["cell_population"]) / per_cell[(s["country"], s["hint"])]
    examples = []
    for r in labelled:
        s = sample[r["dedupe_key"]]
        row = conn.execute("SELECT title, description, company, country, (SELECT source FROM "
                           "posting_sources s WHERE s.posting_id=postings.id ORDER BY s.rowid "
                           "LIMIT 1) FROM postings WHERE dedupe_key=?",
                           (r["dedupe_key"],)).fetchone()
        if row is None:
            continue
        text = decompress(row[1])
        truth = {f.name: "" if (f.name == "role_family" and r.get(f.name) in
                                LEGACY_ROLE_FAMILIES) else (r.get(f.name) or "")
                 for f in FIELDS}
        # A posting that names no language requires the language it is written in
        # (labellers were told '-' is fine for that case).
        if truth.get("languages_required") == "none":
            posting_lang = detect_language(text or row[0])
            if posting_lang and posting_lang != "en":
                truth["languages_required"] = posting_lang
        examples.append({
            "key": r["dedupe_key"], "title": row[0], "text": text, "company": row[2] or "",
            "country": row[3] or "", "source": row[4] or "",
            # A role value from before a split counts as unanswered until label-fix.
            "truth": truth,
            "weight": weight(s),
        })
    return examples


def _weighted(rows: list[tuple[float, bool]]) -> float | None:
    total = sum(w for w, _ in rows)
    return sum(w for w, ok in rows if ok) / total if total else None


def _interval(rows: list[tuple[float, bool]], rng: random.Random, n_boot: int = 1000):
    if not rows:
        return None, None
    stats = sorted(s for s in (_weighted(rng.choices(rows, k=len(rows))) for _ in range(n_boot))
                   if s is not None)
    return stats[int(0.05 * len(stats))], stats[int(0.95 * len(stats)) - 1]


def _same(field: str, value: str) -> str:
    """Values that mean the same thing for scoring: 'no experience needed' (0)
    and 'no years stated' both mean nothing is asked for."""
    if field == "min_years" and value == "0":
        return "none"
    # Convention since 2026-11-30: an ad that mentions neither remote nor hybrid work
    # is on-site. Older labels said "unknown" for those.
    if field == "remote" and value == "unknown":
        return "onsite"
    return value


def score(examples: list[dict], predict: Predictor, seed: int = 0) -> dict:
    """Per field: accuracy, and per value: precision and recall (all weighted)."""
    rng = random.Random(seed)
    params = inspect.signature(predict).parameters
    extra = [k for k in ("company", "country", "source") if k in params]
    preds = [predict(e["title"], e["text"], **{k: e.get(k, "") for k in extra}) for e in examples]
    examples = [{**e, "truth": {k: _same(k, v) for k, v in e["truth"].items()}} for e in examples]
    preds = [{k: _same(k, v) for k, v in p.items()} for p in preds]
    # An English posting requires English whether or not the label says so (the guide's
    # '-' means "English only"): add it on both sides before comparing.
    for e, p in zip(examples, preds):
        if detect_language(e["text"] or e["title"]) == "en":
            for d in (e["truth"], p):
                v = d.get("languages_required")
                if v and v not in ("any",):
                    langs = (set(v.split(",")) - {"none"}) | {"en"}
                    d["languages_required"] = ",".join(sorted(langs))
    report: dict = {}
    for f in FIELDS:
        field = f.name
        # Rows labelled before a field existed have no value for it: leave them out.
        pairs = [(e["weight"], e["truth"].get(field) or "", p[field])
                 for e, p in zip(examples, preds)]
        pairs = [x for x in pairs if x[1]]
        acc_rows = [(w, t == p) for w, t, p in pairs]
        lo, hi = _interval(acc_rows, rng)
        per_value = {}
        if f.multi:
            values = sorted({v for _, t, p in pairs for v in (t + "," + p).split(",")} - {"none", ""})
            def has(s, v): return v in s.split(",")
        else:
            values = sorted({t for _, t, _ in pairs} | {p for _, _, p in pairs})
            def has(s, v): return s == v
        for v in values:
            prec_rows = [(w, has(t, v)) for w, t, p in pairs if has(p, v)]
            rec_rows = [(w, has(p, v)) for w, t, p in pairs if has(t, v)]
            per_value[v] = {
                "precision": _weighted(prec_rows), "precision_ci": _interval(prec_rows, rng),
                "n_pred": len(prec_rows),
                "recall": _weighted(rec_rows), "recall_ci": _interval(rec_rows, rng),
                "n_true": len(rec_rows),
            }
        report[field] = {"accuracy": _weighted(acc_rows), "accuracy_ci": (lo, hi),
                         "n": len(pairs), "values": per_value,
                         "errors": Counter((t, p) for _, t, p in pairs if t != p).most_common(5)}
    return report


def _pct(x) -> str:
    return "  -  " if x is None else f"{100 * x:4.0f}%"


def format_report(report: dict) -> str:
    lines = []
    for field, r in report.items():
        lo, hi = r["accuracy_ci"]
        lines.append(f"\n{field}: accuracy {_pct(r['accuracy'])} "
                     f"(90% CI {_pct(lo)}-{_pct(hi)}, n={r['n']})")
        lines.append(f"  {'value':<26}{'precision':>10}{'n':>5}{'recall':>10}{'n':>5}")
        for v, s in r["values"].items():
            lines.append(f"  {v:<26}{_pct(s['precision']):>10}{s['n_pred']:>5}"
                         f"{_pct(s['recall']):>10}{s['n_true']:>5}")
        if r["errors"]:
            lines.append("  most common errors (truth -> predicted): " +
                         ", ".join(f"{t}->{p} x{n}" for (t, p), n in r["errors"]))
    return "\n".join(lines)
