"""
LLM-based job-fit analysis with evidence checking.

Division of labour (the key design idea of this module):
  * The LLM does what it is good at: reading a messy job description, listing
    the requirements, and pointing to the résumé line that supports each one.
  * Our code does what the LLM is BAD at: being trustworthy.
      1. Every "evidence" quote is checked against the résumé text. If the
         quote isn't really there, the claim is downgraded to "missing".
         This stops the model from inventing skills you don't have.
      2. The fit score is computed by a fixed formula from the verified
         results, not taken from the model. Same inputs -> same score.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from src.llm import chat_json
from src.models import Job

MAX_DESCRIPTION_CHARS = 8000   # keeps prompts (and cost) bounded
WEIGHTS = {"must": 2.0, "nice": 1.0}
STATUS_POINTS = {"met": 1.0, "partial": 0.5, "missing": 0.0}
CATEGORIES = ("skill", "experience", "education", "language", "location")

SYSTEM_PROMPT = """You are a careful career assistant. You compare a job description with a candidate's résumé.

Rules:
- Extract the concrete requirements from the job description (skills, experience, education, languages). Max 15.
- Mark each as "must" (required) or "nice" (preferred / bonus).
- Give each a "category": "skill", "experience", "education", "language" or "location".
  Use "location" for where the job is based, relocation, visa or work-permit requirements.
- The résumé may be in a different language than the job (e.g. German vs English). Match by meaning, but quote the résumé in ITS original language.
- University coursework alone is at most "partial" for professional-experience requirements.
- "N+ years of X" is "met" only if the dates in the résumé add up to N years of X.
- For each requirement decide: "met", "partial" or "missing", based ONLY on the résumé.
- For "met" or "partial", "evidence" MUST be an exact, verbatim quote copied from the résumé (a short phrase is fine). Never paraphrase. Never invent.
- For "missing", "evidence" is "".
- Do not assume skills that are not written in the résumé.
- "seniority" is the level the JOB asks for (not the candidate's level).

Return ONLY a JSON object with this shape:
{
  "requirements": [
    {"requirement": "...", "importance": "must|nice", "category": "skill|experience|education|language|location", "status": "met|partial|missing", "evidence": "..."}
  ],
  "seniority": "intern|junior|mid|senior|lead|unknown",
  "summary": "2-3 sentence honest assessment of fit",
  "recommendation": "apply|maybe|skip"
}"""


@dataclass
class Requirement:
    requirement: str
    importance: str          # "must" | "nice"
    category: str            # skill | experience | education | language | location
    status: str              # "met" | "partial" | "missing" (after verification)
    evidence: str
    evidence_verified: bool  # True if the quote was found in the résumé
    llm_status: str          # what the model originally claimed


@dataclass
class FitAnalysis:
    job_source: str
    job_id: str
    score: float                         # 0-100, computed by our formula
    recommendation: str
    seniority: str
    summary: str
    requirements: list[Requirement] = field(default_factory=list)
    model: str = ""

    @property
    def unverified_claims(self) -> list[Requirement]:
        return [r for r in self.requirements if r.llm_status != "missing" and not r.evidence_verified]

    def to_dict(self) -> dict:
        return asdict(self)

    def __str__(self) -> str:
        icons = {"met": "[x]", "partial": "[~]", "missing": "[ ]"}
        lines = [
            f"Fit score: {self.score:.0f}/100 | recommendation: {self.recommendation} | "
            f"seniority: {self.seniority} | model: {self.model}",
            f"Summary: {self.summary}",
            "Requirements (scored):",
        ]
        scored = [r for r in self.requirements if r.category != "location"]
        location = [r for r in self.requirements if r.category == "location"]
        for r in scored:
            line = f"  {icons.get(r.status, '[?]')} ({r.importance}, {r.category}) {r.requirement}"
            if r.evidence_verified:
                line += f'\n        evidence: "{r.evidence}"'
            elif r.llm_status != "missing":
                line += f'\n        ! model claimed "{r.llm_status}" but its quote is not in your résumé: "{r.evidence}"'
            lines.append(line)
        if location:
            lines.append("Location / eligibility (not scored, check yourself):")
            lines.extend(f"  - {r.requirement}" for r in location)
        return "\n".join(lines)


# Characters treated as "noise" when comparing quotes. Typographic quotes and
# dashes are written as \u escapes on purpose: copy-pasting the literal
# characters can silently turn them into plain " and break the string.
_DASHES = str.maketrans({"\u2013": "-", "\u2014": "-"})
_NOISE = re.compile("[*_#`>\"'()\\[\\]\u201c\u201d\u201e\u2018\u2019\u201a\u2022.,;:!?]")


def _normalize(text: str) -> str:
    """Lowercase, drop Markdown symbols/punctuation, collapse whitespace, for fuzzy-safe matching."""
    text = _NOISE.sub(" ", text.lower().translate(_DASHES))
    return re.sub(r"\s+", " ", text).strip()

def normalize_text(text: str) -> str:
    """Public alias, reused by the suggestions module."""
    return _normalize(text)


def verify_evidence(quote: str, resume: str) -> bool:
    """True only if the (normalized) quote literally appears in the (normalized) résumé."""
    q = _normalize(quote)
    return len(q) >= 3 and q in _normalize(resume)


def compute_score(requirements: list[Requirement]) -> float:
    """
    Weighted share of requirements met: must=2, nice=1; met=1, partial=0.5.
    Location requirements are excluded: they say whether you CAN take the job,
    not how well you FIT it. They are shown separately instead.
    """
    requirements = [r for r in requirements if r.category != "location"]
    total = sum(WEIGHTS.get(r.importance, 1.0) for r in requirements)
    if total == 0:
        return 0.0
    earned = sum(WEIGHTS.get(r.importance, 1.0) * STATUS_POINTS.get(r.status, 0.0) for r in requirements)
    return round(100 * earned / total, 1)


def analyze_job_fit(job: Job, resume: str) -> FitAnalysis:
    """Ask the LLM for a structured comparison, then verify and score it in code."""
    description = job.description[:MAX_DESCRIPTION_CHARS]
    user_prompt = (
        f"JOB TITLE: {job.title}\nCOMPANY: {job.company}\nLOCATION: {job.location}\n\n"
        f"JOB DESCRIPTION:\n{description}\n\n"
        f"CANDIDATE RÉSUMÉ:\n{resume}"
    )
    data, model = chat_json(SYSTEM_PROMPT, user_prompt)

    requirements: list[Requirement] = []
    for item in data.get("requirements", []):
        llm_status = str(item.get("status", "missing")).lower()
        if llm_status not in STATUS_POINTS:
            llm_status = "missing"
        importance = "must" if str(item.get("importance", "")).lower() == "must" else "nice"
        evidence = str(item.get("evidence", "")).strip()
        category = str(item.get("category", "skill")).lower()
        if category not in CATEGORIES:
            category = "skill"

        verified = llm_status != "missing" and verify_evidence(evidence, resume)
        requirements.append(
            Requirement(
                requirement=str(item.get("requirement", "")).strip(),
                importance=importance,
                category=category,
                status=llm_status if verified else "missing",   # no proof -> not met
                evidence=evidence,
                evidence_verified=verified,
                llm_status=llm_status,
            )
        )

    recommendation = str(data.get("recommendation", "maybe")).lower()
    return FitAnalysis(
        job_source=job.source,
        job_id=job.id,
        score=compute_score(requirements),
        recommendation=recommendation if recommendation in ("apply", "maybe", "skip") else "maybe",
        seniority=str(data.get("seniority", "unknown")).lower(),
        summary=str(data.get("summary", "")).strip(),
        requirements=requirements,
        model=model,
    )