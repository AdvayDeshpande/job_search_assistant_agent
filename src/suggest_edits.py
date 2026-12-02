"""
Suggest résumé edits for one job and let YOU review each one.

Usage (from the project root, venv active):
    python -m src.suggest_edits --job lever:<id>
    python -m src.suggest_edits --job lever:<id> --max 3
    python -m src.suggest_edits --job lever:<id> --no-review     # just write the report

For every suggestion you choose:  [a]ccept  [r]eject  [e]dit (type your own)  [q]uit reviewing
Your original profile/resume.md is NEVER modified. Results go to:
    output/<company>_<job>_<date>/resume_tailored.md    (only your accepted edits applied)
    output/<company>_<job>_<date>/report.md             (all suggestions, flags, gaps, decisions)
"""

from __future__ import annotations

import argparse
import re
from datetime import date
from pathlib import Path

from src.analysis import analyze_job_fit
from src.db import get_job, get_latest_analysis, save_analysis, save_suggestion_run
from src.llm import LLMError
from src.profile import load_resume
from src.suggestions import Suggestion, SuggestionSet, apply_suggestions, generate_suggestions

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"


def _slug(text: str, max_len: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:max_len].rstrip("-")


def show(i: int, total: int, s: Suggestion) -> None:
    tag = {"ok": "OK", "flagged": "FLAGGED - check carefully", "rejected": "REJECTED by checks"}[s.status]
    print(f"\n--- Suggestion {i}/{total} [{tag}] ---")
    print(f"Target   : {s.target_requirement}")
    print(f"Why      : {s.rationale}")
    print(f"Original : {s.original}")
    print(f"Suggested: {s.suggested}")
    for f in s.flags:
        print(f"  ! {f}")


def review(result: SuggestionSet) -> None:
    """Ask the user about every suggestion that passed the checks."""
    reviewable = [s for s in result.suggestions if s.status != "rejected"]
    for i, s in enumerate(result.suggestions, 1):
        show(i, len(result.suggestions), s)
        if s.status == "rejected":
            s.decision = "rejected"
            continue
        while True:
            choice = input("[a]ccept / [r]eject / [e]dit / [q]uit > ").strip().lower()
            if choice in ("a", "r", "e", "q"):
                break
        if choice == "q":
            break
        if choice == "a":
            s.decision, s.final_text = "accepted", s.suggested
        elif choice == "r":
            s.decision = "rejected"
        else:
            text = input("Your version of the line: ").strip()
            if text:
                s.decision, s.final_text = "edited", text
            else:
                s.decision = "rejected"
    if not reviewable:
        print("\nNo suggestion passed the checks.")


def write_report(path: Path, job, result: SuggestionSet, score) -> None:
    lines = [
        f"# Résumé suggestions: {job.title} @ {job.company}",
        f"- Job: {job.url}",
        f"- Fit score at analysis time: {score}",
        f"- Model: {result.model}",
        "",
        "## Suggestions",
    ]
    for i, s in enumerate(result.suggestions, 1):
        lines += [
            f"### {i}. {s.target_requirement}  ({s.status}, decision: {s.decision})",
            f"- **Original:** {s.original}",
            f"- **Suggested:** {s.suggested}",
        ]
        if s.decision == "edited":
            lines.append(f"- **Your version:** {s.final_text}")
        lines.append(f"- **Why:** {s.rationale}")
        lines += [f"- **Fact used:** \"{f}\"" for f in s.facts_used]
        lines += [f"- **Flag:** {f}" for f in s.flags]
        lines.append("")
    lines.append("## Gaps (not fixable by rewording)")
    lines += [f"- **{g['requirement']}**: {g['advice']}" for g in result.gaps] or ["- none"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Suggest résumé edits for one job.")
    parser.add_argument("--job", required=True, help="job to tailor for, format source:id")
    parser.add_argument("--max", type=int, default=5, help="max suggestions (default 5)")
    parser.add_argument("--no-review", action="store_true", help="skip the interactive review")
    args = parser.parse_args()

    source, _, job_id = args.job.partition(":")
    row = get_job(source, job_id)
    if row is None:
        print(f"Job {args.job!r} not found. Use the source:id shown by: python -m src.analyze_jobs --ranking")
        return
    job, resume = row["job"], load_resume()

    try:
        analysis = get_latest_analysis(source, job_id)
        if analysis is None:
            print("No analysis yet for this job, running one first...")
            fit = analyze_job_fit(job, resume)
            save_analysis(fit.to_dict())
            analysis = fit.to_dict()
        print(f"Generating suggestions for: {job.title} @ {job.company} (fit {analysis['score']:.0f}/100)")
        result = generate_suggestions(job, resume, analysis, max_suggestions=args.max)
    except LLMError as exc:
        print(f"LLM error: {exc}")
        return

    if args.no_review:
        for i, s in enumerate(result.suggestions, 1):
            show(i, len(result.suggestions), s)
    else:
        review(result)

    if result.gaps:
        print("\nGaps (not fixable by rewording):")
        for g in result.gaps:
            print(f"  - {g['requirement']}: {g['advice']}")

    out = OUTPUT_DIR / f"{_slug(job.company)}_{_slug(job.title)}_{date.today().isoformat()}"
    out.mkdir(parents=True, exist_ok=True)
    write_report(out / "report.md", job, result, f"{analysis['score']:.0f}/100")
    applied = [s for s in result.suggestions if s.decision in ("accepted", "edited")]
    if applied:
        (out / "resume_tailored.md").write_text(apply_suggestions(resume, applied), encoding="utf-8")
    save_suggestion_run(result.to_dict())

    print(f"\nSaved report: {out / 'report.md'}")
    if applied:
        print(f"Saved tailored résumé ({len(applied)} edit(s) applied): {out / 'resume_tailored.md'}")
    else:
        print("No edits accepted, so no tailored résumé was written.")


if __name__ == "__main__":
    main()