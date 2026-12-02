"""
Manual job entry.

LinkedIn, StepStone and Xing don't offer a free public API (and scraping them
breaks their terms of service). Instead, you copy the job details from the
page and pass them to `add_job_manually()`, which wraps them in the same
`Job` format the Lever adapter returns.
"""

from __future__ import annotations

import re

from src.models import Job


def _slugify(text: str) -> str:
    """
    Make a URL/ID-friendly string: lowercase, spaces -> hyphens.

    Example: "Acme GmbH Junior Dev (m/w/d)" -> "acme-gmbh-junior-dev-m-w-d"
    """
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)  # any run of non-alphanumerics -> one hyphen
    return text.strip("-")


def add_job_manually(
    title: str,
    company: str,
    url: str,
    description: str,
    location: str = "Remote/Unknown",
) -> Job:
    """
    Create a `Job` from details you pasted in by hand.

    Raises ValueError if title or company is empty, since those are needed
    to build the job's ID.
    """
    title = title.strip()
    company = company.strip()
    if not title or not company:
        raise ValueError("Both 'title' and 'company' are required.")

    return Job(
        id=_slugify(f"{company} {title}"),
        title=title,
        company=company,
        location=location.strip() or "Remote/Unknown",
        description=description.strip(),
        url=url.strip(),
        source="manual",
        posted_at=None,  # We usually don't know the exact posting date.
        raw={  # Store exactly what was entered, for debugging.
            "title": title,
            "company": company,
            "url": url,
            "description": description,
            "location": location,
        },
    )


# Runs only with:  python -m src.sources.manual
if __name__ == "__main__":
    example = add_job_manually(
        title="Junior Python Developer (m/w/d)",
        company="Example Tech GmbH",
        url="https://www.linkedin.com/jobs/view/1234567890/",
        description=(
            "We are looking for a junior Python developer to join our backend team. "
            "You will build REST APIs, write tests, and work with PostgreSQL. "
            "Requirements: Python basics, Git, willingness to learn."
        ),
        location="Berlin, Germany (Hybrid)",
    )
    print("Created manual job:\n")
    print(example)
