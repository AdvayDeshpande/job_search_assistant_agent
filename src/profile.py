"""
Load your résumé text.

Your real résumé goes in `profile/resume.md` (git-ignored, so it never lands
on GitHub). Until you create it, the committed `profile/resume.example.md`
is used and a warning is printed, so the pipeline still runs.
"""

from __future__ import annotations

from pathlib import Path

PROFILE_DIR = Path(__file__).resolve().parent.parent / "profile"
RESUME_PATH = PROFILE_DIR / "resume.md"
EXAMPLE_PATH = PROFILE_DIR / "resume.example.md"


def load_resume() -> str:
    if RESUME_PATH.exists():
        return RESUME_PATH.read_text(encoding="utf-8")
    if EXAMPLE_PATH.exists():
        print(f"[profile] WARNING: {RESUME_PATH.name} not found, using the SAMPLE résumé.")
        return EXAMPLE_PATH.read_text(encoding="utf-8")
    raise FileNotFoundError(f"Create {RESUME_PATH} with your résumé as plain text/Markdown.")