"""
Evidence-based résumé edit suggestions for one job.

Same division of labour as analysis.py:
  * The LLM proposes rewrites of existing résumé lines so they speak more
    directly to the job's requirements.
  * Our code checks every proposal before you ever see it:
      1. `original` must be a real, complete line of your résumé, otherwise
         the suggestion is REJECTED (we could not apply it anyway).
      2. Words in the rewrite that appear in the JOB AD but nowhere in your
         résumé are FLAGGED. This is the typical way an LLM "tailors" a CV
         dishonestly: it copies the job's keywords into your bullets.
      3. Numbers that are not in your résumé are FLAGGED (invented metrics).
      4. The "facts_used" quotes must exist in your résumé.
  * You decide: nothing is applied without your explicit accept.

Requirements with no evidence at all are NOT turned into edits. They are
reported as "gaps" with advice (e.g. a small project that would close them).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from src.analysis import FitAnalysis, normalize_text, verify_evidence
from src.llm import chat_json
from src.models import Job

MAX_DESCRIPTION_CHARS = 8000
_BULLET = re.compile(r"^\s*(?:[\u2022\-*\u25cf\u25aa]\s*)?")
# Words of 3+ letters (hyphenated compounds are split into parts) or numbers.
_WORD = re.compile(r"[^\W\d_][\w+#]{2,}|\d[\d.,]*", re.UNICODE)

SYSTEM_PROMPT = """You help a candidate tailor their résumé to one job, honestly.

You get: the job description, the candidate's résumé, and a requirement-by-requirement gap analysis.

Produce at most {max_suggestions} edit suggestions. Each suggestion rewrites ONE existing résumé line.
Rules:
- "original" MUST be one complete line copied verbatim from the résumé (one bullet point or one skills line). Do not shorten or merge lines.
- "suggested" is the improved line. Write it in the SAME language as the résumé ({language}). Keep a leading label like "API- und Systemintegration:" if the original has one.
- You may rephrase, reorder, and put relevant existing facts first. You may use the job's terminology ONLY as an accurate name for something the résumé already states.
- NEVER add tools, technologies, numbers, durations, team sizes, responsibilities or results that are not in the résumé.
- "facts_used": verbatim quotes from the résumé that justify every claim in "suggested".
- "target_requirement": the job requirement this edit addresses.
- Prefer requirements that are "partial" or weakly evidenced. Skip lines that are already a good fit.

Requirements that the résumé cannot support at all go into "gaps", with short practical advice (what to learn, build or mention in a cover letter). Never turn a gap into a résumé edit.

Return ONLY JSON:
{{
  "suggestions": [
    {{"original": "...", "suggested": "...", "target_requirement": "...", "rationale": "...", "facts_used": ["..."]}}
  ],
  "gaps": [{{"requirement": "...", "advice": "..."}}]
}}"""


@dataclass
class Suggestion:
    original: str
    suggested: str
    target_requirement: str
    rationale: str
    facts_used: list[str]
    line_index: int | None              # which résumé line it replaces (None = not found)
    status: str                         # "ok" | "flagged" | "rejected"
    flags: list[str] = field(default_factory=list)
    decision: str = "pending"           # "pending" | "accepted" | "rejected" | "edited"
    final_text: str = ""                # what actually goes into the tailored résumé


@dataclass
class SuggestionSet:
    job_source: str
    job_id: str
    model: str
    suggestions: list[Suggestion]
    gaps: list[dict]

    def to_dict(self) -> dict:
        return asdict(self)


def strip_bullet(line: str) -> str:
    return _BULLET.sub("", line, count=1).strip()


def find_line(original: str, resume_lines: list[str]) -> int | None:
    """Index of the résumé line that equals `original` (ignoring bullets/punctuation), or None."""
    target = normalize_text(strip_bullet(original))
    if not target:
        return None
    for i, line in enumerate(resume_lines):
        if normalize_text(strip_bullet(line)) == target:
            return i
    return None


def unsupported_terms(suggested: str, resume: str, job_description: str) -> tuple[list[str], list[str]]:
    """
    Return (job_keywords_not_in_resume, numbers_not_in_resume) for a rewrite.
    A word counts as "in the résumé" if it appears anywhere in it (substring),
    and hyphenated compounds are checked part by part ("Backend-Services").
    """
    resume_norm = normalize_text(resume)
    # For the job ad we compare WHOLE words, otherwise "als" would match "also".
    job_words = set(normalize_text(job_description).replace("-", " ").split())
    keywords, numbers = [], []
    for token in _WORD.findall(suggested):
        norm = normalize_text(token)
        if not norm or norm in resume_norm:
            continue
        if norm[0].isdigit():
            numbers.append(token)
        elif norm in job_words:
            keywords.append(token)
    return sorted(set(keywords)), sorted(set(numbers))


def _gap_table(analysis: FitAnalysis | dict) -> str:
    reqs = analysis.requirements if isinstance(analysis, FitAnalysis) else analysis.get("requirements", [])
    rows = []
    for r in reqs:
        r = r if isinstance(r, dict) else asdict(r)
        if r.get("category") == "location":
            continue
        ev = f' | evidence: "{r["evidence"]}"' if r.get("evidence_verified") else ""
        rows.append(f'- [{r["status"]}] ({r["importance"]}) {r["requirement"]}{ev}')
    return "\n".join(rows) or "(no analysis available)"


def generate_suggestions(
    job: Job,
    resume: str,
    analysis: FitAnalysis | dict,
    max_suggestions: int = 5,
    language: str = "the résumé's language",
) -> SuggestionSet:
    """Ask the LLM for edits, then verify each one in code."""
    system = SYSTEM_PROMPT.format(max_suggestions=max_suggestions, language=language)
    user = (
        f"JOB: {job.title} @ {job.company} ({job.location})\n\n"
        f"JOB DESCRIPTION:\n{job.description[:MAX_DESCRIPTION_CHARS]}\n\n"
        f"GAP ANALYSIS:\n{_gap_table(analysis)}\n\n"
        f"RÉSUMÉ:\n{resume}"
    )
    data, model = chat_json(system, user)

    resume_lines = resume.splitlines()
    used_lines: set[int] = set()
    suggestions: list[Suggestion] = []
    for item in data.get("suggestions", [])[:max_suggestions]:
        original = str(item.get("original", "")).strip()
        suggested = strip_bullet(str(item.get("suggested", "")))
        facts = [str(f) for f in item.get("facts_used", []) if str(f).strip()]
        idx = find_line(original, resume_lines)

        flags: list[str] = []
        status = "ok"
        if idx is None:
            status, flags = "rejected", ["original line not found verbatim in your résumé"]
        elif idx in used_lines:
            status, flags = "rejected", ["another suggestion already edits this line"]
        elif normalize_text(suggested) == normalize_text(strip_bullet(original)) or not suggested:
            status, flags = "rejected", ["no actual change"]
        else:
            keywords, numbers = unsupported_terms(suggested, resume, job.description)
            if keywords:
                flags.append("job keywords not backed by your résumé: " + ", ".join(keywords))
            if numbers:
                flags.append("numbers not in your résumé: " + ", ".join(numbers))
            bad_facts = [f for f in facts if not verify_evidence(f, resume)]
            if bad_facts:
                flags.append("cited facts not found in résumé: " + "; ".join(bad_facts))
            if flags:
                status = "flagged"
            used_lines.add(idx)

        suggestions.append(
            Suggestion(
                original=original, suggested=suggested,
                target_requirement=str(item.get("target_requirement", "")).strip(),
                rationale=str(item.get("rationale", "")).strip(),
                facts_used=facts, line_index=idx, status=status, flags=flags,
            )
        )

    gaps = [
        {"requirement": str(g.get("requirement", "")), "advice": str(g.get("advice", ""))}
        for g in data.get("gaps", []) if isinstance(g, dict)
    ]
    return SuggestionSet(job.source, job.id, model, suggestions, gaps)


def apply_suggestions(resume: str, suggestions: list[Suggestion]) -> str:
    """Return a NEW résumé text with accepted/edited lines replaced. The bullet style is kept."""
    lines = resume.splitlines()
    for s in suggestions:
        if s.decision in ("accepted", "edited") and s.line_index is not None and s.final_text:
            old = lines[s.line_index]
            prefix = _BULLET.match(old).group(0)
            lines[s.line_index] = prefix + s.final_text
    return "\n".join(lines) + "\n"