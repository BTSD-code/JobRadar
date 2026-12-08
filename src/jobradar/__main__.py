"""Command line: `uv run jobradar <command>`."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

from jobradar.config import Settings
from jobradar.db import connect, init_db
from jobradar.logs import setup_logging
from jobradar import pipeline

log = logging.getLogger("jobradar.main")


def print_stats(conn) -> None:
    total = conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0]
    print(f"postings: {total}")
    for row in conn.execute(
        "SELECT COALESCE(country,'?') c, COUNT(*) n FROM postings GROUP BY c ORDER BY n DESC"
    ):
        print(f"  {row[0]:>3} {row[1]}")
    print("last run by source:")
    for row in conn.execute(
        "SELECT source, fetched, new_postings, error FROM source_runs "
        "WHERE run_id=(SELECT MAX(id) FROM runs) ORDER BY source"
    ):
        print(f"  {row[0]}: fetched {row[1]}, new {row[2]}" + (f", error: {row[3]}" if row[3] else ""))


def rerank_key(settings: Settings, force: bool = False) -> str | None:
    """The LLM key when rerank is switched on (JOBRADAR_RERANK=1, or --rerank once)."""
    on = settings.rerank or force
    if on and not settings.llm_api_key:
        print("LLM rerank is on but LLM_API_KEY is missing; using the hand-weighted order.")
    return settings.llm_api_key if on else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobradar")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="create the database if it doesn't exist")
    run_p = sub.add_parser("run", help="fetch every source, then label new postings")
    run_p.add_argument("--source", action="append",
                       help="only these sources, by connector name (e.g. arbeitnow, tefl.com)")
    sub.add_parser("stats", help="postings per source and country")
    sub.add_parser("refresh-countries", help="re-detect country for postings that have none")
    samp = sub.add_parser("label-sample", help="pick a stratified sample of postings to hand-label")
    samp.add_argument("-n", type=int, default=300)
    samp.add_argument("--force", action="store_true", help="replace an existing sample")
    samp.add_argument("--per-company", type=int, default=5,
                      help="at most this many postings per company per country (0 = no cap)")
    sub.add_parser("label", help="hand-label the sample in the terminal (resumable)")
    sub.add_parser("classify-rules", help="label new postings with the rules classifier")
    sub.add_parser("score-rules", help="score the rules against the hand labels")
    mt = sub.add_parser("match", help="your top matches for a profile")
    mt.add_argument("--counts", action="store_true",
                    help="how many postings each profile filter leaves, last 7 and 30 days")
    mt.add_argument("-n", type=int, default=None, help="how many to show (default: top_n)")
    mt.add_argument("--profile", type=Path, default=None,
                    help="profile file (default: profiles/me.toml)")
    mt.add_argument("--rerank", action="store_true",
                    help="let the LLM reorder the top 20 this once (needs LLM_API_KEY)")
    mt.add_argument("--markdown", action="store_true", help="print the digest as Markdown")
    mt.add_argument("--mark-sent", action="store_true",
                    help="remember these postings so the next digest only shows new ones")
    co = sub.add_parser("companies", help="the employers database and their job boards")
    cos = co.add_subparsers(dest="step", required=True)
    cos.add_parser("seed", help="employers from our postings, plus data/companies.csv")
    cd = cos.add_parser("discover", help="find job-board addresses in the Common Crawl index")
    cd.add_argument("--crawls", type=int, default=1, help="how many recent crawls (default 1)")
    cd.add_argument("--ats", action="append", help="only this system (repeatable)")
    cd.add_argument("--max-pages", type=int, default=None,
                    help="index pages per query (default all; ~15k URLs a page)")
    cg = cos.add_parser("guess", help="likely board names from employers in our postings")
    cg.add_argument("--min-postings", type=int, default=3)
    cg.add_argument("--ats", action="append", help="only this system (repeatable)")
    cp = cos.add_parser("probe", help="read each new board once; keep those with jobs in Europe")
    cp.add_argument("--ats", action="append", help="only this system (repeatable)")
    cp.add_argument("--limit", type=int, default=None, help="at most this many boards per system")
    cp.add_argument("--recheck-days", type=int, default=None,
                    help="also re-check boards last checked more than this many days ago")
    cp.add_argument("--status", choices=("active", "no_europe", "empty", "dead"), default=None,
                    help="re-check every board in this status (e.g. no_europe)")
    cos.add_parser("stats", help="companies and boards found so far")
    args = parser.parse_args(argv)

    settings = Settings.load()
    setup_logging(settings.log_dir)
    conn = connect(settings.db_path)
    try:
        init_db(conn)
        if args.command == "run":
            connectors = pipeline.default_connectors(settings)
            if args.source:
                connectors = [c for c in connectors if c.name in args.source
                              or c.name.split(":")[0] in args.source]
            pipeline.run(conn, connectors)
            from jobradar import rules
            print(f"rules: classified {rules.classify_all(conn)} new postings")
        elif args.command == "match":
            from jobradar import digest, match
            path = args.profile or match.own_profile_path()
            profile = match.Profile.load(path)
            if args.counts:
                print(f"{'filter':<24}{'7 days':>8}{'30 days':>9}")
                for name, n7, n30 in match.filter_counts(conn, profile):
                    print(f"{name:<24}{n7:>8}{n30:>9}")
                return 0
            user = match.user_key(path)
            ms = digest.pick(conn, profile, args.n, digest.sent_ids(conn, user),
                             rerank_key(settings, args.rerank))
            print(digest.render(ms, markdown=args.markdown))
            if args.mark_sent:
                digest.record_sent(conn, user, ms)
        elif args.command == "companies":
            from jobradar import companies as co
            only = set(args.ats) if getattr(args, "ats", None) else None
            if only and only - set(co.ats.ATS_NAMES):
                print(f"unknown system: {', '.join(sorted(only - set(co.ats.ATS_NAMES)))}; "
                      f"choose from {', '.join(co.ats.ATS_NAMES)}")
                return 1
            if args.step == "seed":
                n = co.seed_from_postings(conn)
                b = co.import_csv(conn, Path("data/companies.csv"))
                print(f"{n} employers from postings; {b} boards from data/companies.csv")
            elif args.step == "discover":
                new = co.discover(conn, co.latest_crawls(args.crawls), only,
                                  max_pages=args.max_pages)
                print(f"{sum(new.values())} new candidate boards. "
                      "Next: uv run jobradar companies probe")
            elif args.step == "guess":
                n = co.guess(conn, args.min_postings, only or co.GUESS_ATS)
                print(f"{n} new candidate boards. Next: uv run jobradar companies probe")
            elif args.step == "probe":
                counts = co.probe(conn, only, args.limit, args.recheck_days,
                                  status=args.status)
                print("checked: " + (", ".join(f"{k} {v}" for k, v in counts.items())
                                     or "nothing to check"))
            print(co.stats(conn))
        elif args.command == "stats":
            print_stats(conn)
        elif args.command == "refresh-countries":
            from jobradar.store import refresh_countries
            print(f"placed {refresh_countries(conn)} postings")
        elif args.command == "label-sample":
            from jobradar import labels
            if labels.read_csv(labels.SAMPLE_PATH) and not args.force:
                print(f"{labels.SAMPLE_PATH} exists; labels refer to it. Use --force to replace it.")
                return 1
            rows = labels.build_sample(conn, args.n, countries=labels.TARGET_COUNTRIES,
                                       per_company=args.per_company or None)
            if not rows:
                print("No postings with a description yet. Run `uv run jobradar run` first.")
                return 1
            labels.write_csv(labels.SAMPLE_PATH, labels.SAMPLE_COLUMNS, rows)
            print(f"wrote {len(rows)} postings to {labels.SAMPLE_PATH}")
        elif args.command == "label":
            from jobradar import labels
            labels.label_loop(conn, labels.SAMPLE_PATH, labels.LABELS_PATH)
        elif args.command == "classify-rules":
            from jobradar import rules
            print(f"classified {rules.classify_all(conn)} postings")
        elif args.command == "score-rules":
            from jobradar import evaluate, labels, rules
            examples = evaluate.load_examples(conn, labels.SAMPLE_PATH, labels.LABELS_PATH)
            if not examples:
                print(f"no labels in {labels.LABELS_PATH} yet")
                return 1
            print(f"{rules.RULES_VERSION} on {len(examples)} hand-labelled postings")
            print(evaluate.format_report(evaluate.score(examples, rules.classify)))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
