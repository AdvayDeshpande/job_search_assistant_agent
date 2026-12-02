"""
Data models for the job-search assistant.

Every job source (Lever, manual entry, and later others) returns jobs in the
SAME shape: the `Job` dataclass below. This is called a "common schema".
Because the rest of the app only ever sees `Job` objects, it never needs to
know where a job came from or what the original API response looked like.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Job:
    """A single job posting, normalized from any source."""

    id: str                        # Unique ID within its source (e.g. Lever's posting ID)
    title: str                     # Job title, e.g. "Junior Python Developer"
    company: str                   # Company name, e.g. "lever"
    location: str                  # e.g. "Berlin", "Remote"
    description: str               # Plain-text job description
    url: str                       # Link to the original posting
    source: str                    # Where it came from: "lever", "manual", ...
    posted_at: Optional[str] = None  # ISO date string ("2026-11-29") if known, else None
    # `field(default_factory=dict)` gives each Job its OWN empty dict.
    # Writing `raw: dict = {}` would share one dict between all Jobs (a classic Python bug).
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def __str__(self) -> str:
        """Human-friendly multi-line representation, used by print(job)."""
        # Show only the first 200 characters of the description to keep output short.
        short_desc = self.description.strip().replace("\n", " ")
        if len(short_desc) > 200:
            short_desc = short_desc[:200].rstrip() + "..."

        return (
            f"{self.title} @ {self.company}\n"
            f"  Location : {self.location}\n"
            f"  Source   : {self.source}\n"
            f"  Posted   : {self.posted_at or 'unknown'}\n"
            f"  URL      : {self.url}\n"
            f"  ID       : {self.id}\n"
            f"  Summary  : {short_desc or '(no description)'}"
        )
