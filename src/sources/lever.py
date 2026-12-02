"""
Lever job board adapter.

Many companies host their careers page on Lever (jobs.lever.co/<company>).
Lever exposes a free, public JSON API for those postings - no API key needed:

    https://api.lever.co/v0/postings/<company>?mode=json

This module downloads those postings and converts ("normalizes") each one
into our common `Job` dataclass.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import requests

from src.models import Job

LEVER_API_URL = "https://api.lever.co/v0/postings/{company}"
REQUEST_TIMEOUT_SECONDS = 15  # Never wait forever on a network call.


def _ms_to_iso_date(timestamp_ms: Any) -> str | None:
    """Convert Lever's 'createdAt' (milliseconds since 1970) to 'YYYY-MM-DD'."""
    if not isinstance(timestamp_ms, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _normalize_posting(posting: dict[str, Any], company: str) -> Job:
    """Turn one raw Lever posting (a dict) into a `Job`."""
    # Lever nests location/team info under "categories". Use .get() with
    # defaults everywhere so a missing field never crashes the program.
    categories = posting.get("categories") or {}

    # Lever offers a plain-text description; fall back to an empty string.
    description = posting.get("descriptionPlain") or posting.get("description") or ""
    # Extra sections (responsibilities, requirements...) live in "lists".
    for section in posting.get("lists") or []:
        heading = section.get("text", "")
        # "content" is HTML (<li>...</li>); we keep it simple and append as-is.
        content = section.get("content", "")
        description += f"\n\n{heading}\n{content}"
    if posting.get("additionalPlain"):
        description += "\n\n" + posting["additionalPlain"]

    return Job(
        id=str(posting.get("id", "")),
        title=posting.get("text", "Untitled position"),
        company=company,
        location=categories.get("location") or "Unknown",
        description=description.strip(),
        url=posting.get("hostedUrl") or posting.get("applyUrl") or "",
        source="lever",
        posted_at=_ms_to_iso_date(posting.get("createdAt")),
        raw=posting,  # Keep the original payload for debugging.
    )


def fetch_jobs(company: str) -> list[Job]:
    """
    Fetch all public job postings for `company` from Lever.

    `company` is the slug in the careers URL, e.g. for
    https://jobs.lever.co/lever  the slug is "lever".

    Returns a list of `Job` objects, or an empty list if anything goes wrong
    (the error is printed so you can see what happened).
    """
    company = company.strip().lower()
    if not company:
        print("[lever] No company slug given.")
        return []

    url = LEVER_API_URL.format(company=company)

    try:
        response = requests.get(url, params={"mode": "json"}, timeout=REQUEST_TIMEOUT_SECONDS)
        # raise_for_status() turns 4xx/5xx responses into an HTTPError exception.
        response.raise_for_status()
        postings = response.json()
    except requests.exceptions.HTTPError:
        if response.status_code == 404:
            print(f"[lever] Company '{company}' not found on Lever (HTTP 404). Check the slug.")
        else:
            print(f"[lever] HTTP error {response.status_code} for '{company}'.")
        return []
    except requests.exceptions.Timeout:
        print(f"[lever] Request timed out after {REQUEST_TIMEOUT_SECONDS}s.")
        return []
    except requests.exceptions.RequestException as exc:
        # Covers DNS failures, no internet, connection refused, etc.
        print(f"[lever] Network error: {exc}")
        return []
    except ValueError:
        # response.json() raises ValueError if the body is not valid JSON.
        print("[lever] Response was not valid JSON.")
        return []

    if not isinstance(postings, list):
        print(f"[lever] Unexpected response format: {type(postings).__name__}")
        return []

    jobs: list[Job] = []
    for posting in postings:
        try:
            jobs.append(_normalize_posting(posting, company))
        except Exception as exc:  # One bad posting shouldn't drop all the others.
            print(f"[lever] Skipped a malformed posting: {exc}")
    return jobs


# This block only runs when you execute the file directly:
#     python -m src.sources.lever
# It does NOT run when another module imports fetch_jobs.
if __name__ == "__main__":
    import sys

    # Optional: pass a company slug on the command line, e.g.
    #     python -m src.sources.lever palantir
    # Default is "spotify" (it has many public postings). The slug "lever" works
    # too, but Lever's own board sometimes has zero open roles.
    demo_company = sys.argv[1] if len(sys.argv) > 1 else "spotify"
    print(f"Fetching jobs for '{demo_company}' from Lever...\n")
    results = fetch_jobs(demo_company)
    print(f"Found {len(results)} job(s). Showing up to 3:\n")
    for job in results[:3]:
        print(job)
        print("-" * 60)
