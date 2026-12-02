"""
Fetch jobs from one or more Lever companies and store them in SQLite.

Usage (from the project root, venv active):
    python -m src.fetch_and_store spotify palantir
"""

from __future__ import annotations

import sys

from src.db import count_by_status, list_jobs, save_jobs
from src.sources.lever import fetch_jobs


def main(companies: list[str]) -> None:
    for company in companies:
        jobs = fetch_jobs(company)
        result = save_jobs(jobs)
        print(f"[{company}] fetched {len(jobs)} -> new: {result['new']}, updated: {result['updated']}")

    print(f"\nDatabase overview: {count_by_status()}")
    print("\nLatest 5 'new' jobs:")
    for row in list_jobs(status="new", limit=5):
        print(f"  - [{row['source']}:{row['id'][:8]}] {row['title']} @ {row['company']} ({row['location']})")


if __name__ == "__main__":
    main(sys.argv[1:] or ["spotify"])