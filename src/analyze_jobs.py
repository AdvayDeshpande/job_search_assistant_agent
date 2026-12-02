"""
Analyse stored jobs against your résumé and rank them.

Usage (from the project root, venv active):
    python -m src.analyze_jobs --keyword engineer --limit 3   # analyse up to 3 matching 'new' jobs
    python -m src.analyze_jobs --job lever:<job-id>             # analyse one specific job
    python -m src.analyze_jobs --ranking                        # show ranking, no LLM calls

A keyword pre-filter runs BEFORE the LLM: it is free and fast, and it keeps
you from paying to analyse 98 jobs when only a handful are relevant.
Jobs that already have an analysis are skipped unless you pass --reanalyze.
"""

from __future__ import annotations

import argparse

from src.analysis import analyze_job_fit
from src.db import get_job, get_latest_analysis, list_jobs, ranked_jobs, save_analysis
from src.llm import LLMError
from src.profile import load_resume


def pick_jobs(keyword: str | None, limit: int, reanalyze: bool) -> list[dict]:
    """Select 'new' jobs whose title contains the keyword (case-insensitive)."""
    selected = []
    for row in list_jobs(status="new", limit=10_000):
        if keyword and keyword.lower() not in row["title"].lower():
            continue
        if not reanalyze and get_latest_analysis(row["source"], row["id"]):
            continue
        selected.append(row)
        if len(selected) >= limit:
            break
    return selected


def print_ranking(limit: int = 20) -> None:
    rows = ranked_jobs(limit)
    if not rows:
        print("No analysed jobs yet.")
        return
    print(f"\n{'score':>5}  {'rec':<6} {'status':<11} job")
    for r in rows:
        print(f"{r['score']:>5.0f}  {r['recommendation']:<6} {r['status']:<11} "
              f"{r['title']} @ {r['company']} ({r['location']})  [{r['source']}:{r['id']}]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyse job fit with an LLM.")
    parser.add_argument("--keyword", help="only analyse jobs whose title contains this")
    parser.add_argument("--limit", type=int, default=3, help="max jobs to analyse (default 3)")
    parser.add_argument("--job", help="analyse one job, format source:id")
    parser.add_argument("--reanalyze", action="store_true", help="re-run even if analysed before")
    parser.add_argument("--ranking", action="store_true", help="only print the ranking")
    args = parser.parse_args()

    if args.ranking:
        print_ranking()
        return

    if args.job:
        source, _, job_id = args.job.partition(":")
        row = get_job(source, job_id)
        if row is None:
            print(f"Job {args.job!r} not found in the database.")
            return
        rows = [row]
    else:
        rows = pick_jobs(args.keyword, args.limit, args.reanalyze)
        if not rows:
            print("No matching unanalysed 'new' jobs. Try another --keyword or --reanalyze.")
            return

    resume = load_resume()
    for i, row in enumerate(rows, 1):
        job = row["job"]
        print(f"\n=== [{i}/{len(rows)}] {job.title} @ {job.company} ({job.location}) ===")
        try:
            analysis = analyze_job_fit(job, resume)
        except LLMError as exc:
            print(f"  Skipped: {exc}")
            continue
        save_analysis(analysis.to_dict())
        print(analysis)
        if analysis.unverified_claims:
            print(f"  -> {len(analysis.unverified_claims)} claim(s) rejected by the evidence check.")

    print_ranking()


if __name__ == "__main__":
    main()