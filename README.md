# Job Search Assistant Agent

**An AI assistant that finds relevant jobs, explains how well a résumé fits each one, and suggests honest résumé edits, while the human stays in control of every decision.**

Built with Python, SQLite and an LLM (via the OpenAI-compatible RouteLLM API).

---

## In 30 seconds

| | |
|---|---|
| **Problem** | Tailoring a résumé to every job ad takes time. Generic AI tools speed this up, but they often invent skills or copy the job's keywords into the CV. |
| **What this does** | It collects job postings, scores the fit against my real résumé, and proposes line-by-line résumé edits. Every claim must be backed by a quote from the résumé. |
| **Key idea** | **The LLM suggests, the code verifies, the human decides.** |
| **What it shows** | LLM integration with structured output, guardrails against hallucination, data modelling, SQL, a clean adapter architecture, and a human-in-the-loop design. |

---

## How it works

```mermaid
flowchart LR
    A[Job sources<br/>Lever API · manual entry] --> B[Adapters<br/>one common Job format]
    B --> C[(SQLite<br/>jobs · status · history)]
    C --> D[Fit analysis<br/>LLM + evidence check]
    D --> E[Résumé suggestions<br/>LLM + guardrails]
    E --> F{Human review<br/>accept · reject · edit}
    F --> G[Tailored résumé<br/>+ report]
```

1. **Collect jobs.** Jobs come from public APIs (Lever) or are pasted in by hand, for sites without an open API such as LinkedIn, StepStone or Xing. Every source is converted into the same `Job` format.
2. **Store and track.** Jobs are saved in SQLite. Fetching again updates the details but never overwrites my status (`new`, `shortlisted`, `applied`, `interview`, ...) or my notes.
3. **Analyse fit.** The LLM lists the job's requirements and marks each as met, partial or missing, **quoting the résumé line that proves it**.
4. **Suggest edits.** The LLM proposes rewrites of existing résumé lines. Gaps that rewording can't honestly close are reported with advice instead.
5. **Human review.** Each suggestion is accepted, rejected or rewritten by me. The original résumé is never modified. A new tailored copy and a report are created.

---

## Trust by design: what the code checks

The LLM is used for what it does well: reading messy text. **Code** is used for what LLMs do badly: staying truthful and consistent.

| Risk | Guardrail in code |
|---|---|
| The LLM claims a skill the candidate doesn't have | Every evidence quote is matched against the résumé text. If it isn't really there, the requirement is set to **missing** and flagged. |
| The fit score changes randomly between runs | The score is **computed by a fixed formula** (must-have = 2, nice-to-have = 1; met = 1, partial = 0.5), not taken from the LLM. |
| The "tailored" CV copies keywords from the job ad | Words in a rewrite that appear in the job ad but **nowhere in the résumé** are flagged. |
| Invented metrics ("improved performance by 40%") | Numbers that are not in the résumé are flagged. |
| A rewrite that can't be applied cleanly | The suggestion must name an exact, existing résumé line, otherwise it is rejected. |
| Location requirements distort the score | Location and eligibility are listed separately and **not scored**, because they decide whether you can take the job, not how well you fit it. |
| The model returns broken JSON | Tolerant parsing (strips Markdown fences, extracts the JSON object) plus one automatic retry. |

**Example (a real run):** the model claimed a requirement was partially met and quoted a sentence it had quietly reworded. The check caught it:

```
[ ] (must, skill) Experience developing backend services using Python or Java
      ! model claimed "partial" but its quote is not in your résumé: "..."
  -> 1 claim(s) rejected by the evidence check.
```

---

## Example usage

```powershell
# 1. Fetch jobs from a company's Lever job board and store them
python -m src.fetch_and_store spotify

# 2. Analyse matching jobs against your résumé (keyword pre-filter keeps LLM cost low)
python -m src.analyze_jobs --keyword "backend engineer" --limit 2

# 3. See all analysed jobs ranked by fit (no LLM calls)
python -m src.analyze_jobs --ranking

# 4. Get résumé suggestions for one job and review them interactively
python -m src.suggest_edits --job lever:<job-id>
```

Shortened output of step 2:

```
=== Backend Engineer - Subscriptions @ spotify (London) ===
Fit score: 68/100 | recommendation: maybe | seniority: mid | model: gpt-6-luna
Requirements (scored):
  [x] (must, skill) Understanding of data systems or pipelines
        evidence: "Entwicklung einer End-to-End-Datenpipeline für Kundenanalyse, ..."
  [~] (must, skill) Familiarity with database technologies such as PostgreSQL
        evidence: "DBMS/SQL"
  ...
Location / eligibility (not scored, check yourself):
  - Role based in London or Stockholm
```

The résumé can be in a different language than the job ad. Here the job ad is English and the résumé is German. Matching works on meaning, but quotes always stay in the résumé's original language, so they can be verified.

---

## Feature status

| Feature | Status |
|---|---|
| Common `Job` data model and source-adapter architecture | ✅ Done |
| Lever public API adapter | ✅ Done |
| Manual job entry (for LinkedIn, StepStone, Xing, Indeed, ...) | ✅ Done |
| SQLite storage with status tracking and analysis history | ✅ Done |
| LLM fit analysis with evidence verification and deterministic scoring | ✅ Done |
| Résumé edit suggestions with guardrails and interactive review | ✅ Done |
| **MCP server** exposing the core functions as tools for AI clients (`search_jobs`, `get_job_details`, `analyze_job_fit`, `suggest_resume_edits`, `update_job_status`) | 🚧 In progress |
| **Evaluation set** measuring how reliably the guardrails catch invented claims | 🚧 Planned |
| Second ATS adapter (Greenhouse / Personio) to prove the adapter design scales | 🚧 Planned |
| Additional open job sources (e.g. Bundesagentur für Arbeit job search) | 🚧 Planned |

### Where the MCP server fits

The [Model Context Protocol](https://modelcontextprotocol.io) lets an AI client (for example Claude Desktop or an agent framework) call local tools. The server will be a thin layer over the existing functions, so no business logic is duplicated:

```
AI client / agent  ->  MCP server (tools)  ->  core Python functions  ->  sources + SQLite
```

The human-in-the-loop rule still applies: the agent can search, analyse and suggest, but writing a tailored résumé or marking a job as *applied* needs my confirmation.

---

## Design decisions

- **No scraping of LinkedIn, Indeed, StepStone or Xing.** Their terms restrict it and scrapers break often. Instead, I use official APIs where they exist and manual entry where they don't. This was a deliberate choice of reliability and compliance over coverage.
- **Adapters with one common format.** Each source is a small module that returns `Job` objects. Adding a source never touches the analysis code.
- **Upsert that protects human data.** Re-fetching jobs refreshes their details but never resets status or notes.
- **Provider-independent LLM layer.** All LLM calls go through one module (`src/llm.py`). Switching providers means changing three values in `.env`.
- **Cost control.** A free keyword filter runs before any LLM call. Jobs that have already been analysed are skipped unless you ask for a re-run.
- **Privacy.** The real résumé, the database and the generated outputs are git-ignored. Only a fictional sample résumé is committed.

---

## Tech stack

| Area | Tools |
|---|---|
| Language | Python 3.10+ |
| LLM | RouteLLM API (OpenAI-compatible), `openai` SDK, JSON-mode output |
| Storage | SQLite (`sqlite3`, standard library) |
| HTTP | `requests` |
| Config | `python-dotenv` |
| Agent interface | Model Context Protocol (in progress) |

---

## Project structure

```
job_search_assistant_agent/
├── src/
│   ├── models.py            # Job dataclass: the common format for all sources
│   ├── sources/
│   │   ├── lever.py         # Lever public API adapter
│   │   └── manual.py        # Manual job entry
│   ├── db.py                # SQLite: jobs, analyses, suggestion runs
│   ├── llm.py               # LLM client, JSON parsing, retry
│   ├── profile.py           # Loads the résumé
│   ├── analysis.py          # Fit analysis + evidence verification + scoring
│   ├── suggestions.py       # Résumé edit suggestions + guardrails
│   ├── fetch_and_store.py   # CLI: fetch and store jobs
│   ├── analyze_jobs.py      # CLI: analyse and rank jobs
│   └── suggest_edits.py     # CLI: suggest and review résumé edits
├── profile/
│   └── resume.example.md    # Fictional sample résumé (your real one: resume.md, git-ignored)
├── .env.example             # Required settings, without secrets
└── requirements.txt
```

---

## Run it yourself

```powershell
git clone https://github.com/<your-username>/job_search_assistant_agent.git
cd job_search_assistant_agent

python -m venv job_search
.\job_search\Scripts\Activate.ps1          # macOS/Linux: source job_search/bin/activate
pip install -r requirements.txt

copy .env.example .env                     # then add your API key to .env
# Optional: put your own résumé in profile/resume.md (otherwise the sample is used)

python -m src.fetch_and_store spotify
python -m src.analyze_jobs --keyword engineer --limit 2
```

Any OpenAI-compatible provider works. Set `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL` in `.env`.

---

## Limitations

- The guardrails check quotes, job-ad keywords and numbers. A rewrite can still overstate something in ordinary words, which is why every edit needs human approval.
- LLM output varies between models. Pinning one model in `.env` keeps results comparable.
- Your résumé text is sent to the configured LLM provider, so check their data policy.

---

## Author

**Advay Deshpande**: AI Engineer, M.Sc. Robotic Systems Engineering (RWTH Aachen University).
Interested in agentic AI and reliable LLM systems.
<!-- Add your LinkedIn / GitHub profile links here -->