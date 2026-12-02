"""
SQLite storage for the job-search assistant.

Why a database?  Without one, every run starts from zero: you lose which jobs
you've already seen, which ones you shortlisted, and which ones you applied to.
SQLite is a full SQL database stored in a single file. It ships with Python
(`import sqlite3`), so there is nothing to install.

Design decisions:
  * A job is identified by (source, id). Two sources could in theory use the
    same id, so the pair is the primary key.
  * Saving jobs is an "upsert": new jobs are inserted, already-known jobs get
    their details refreshed, but YOUR fields (status, notes) are never
    overwritten by a re-fetch.
  * `status` tracks your human-in-the-loop decisions. Only values from
    VALID_STATUSES are accepted.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from src.models import Job

# Database file lives in <project root>/data/jobs.db (already ignored by .gitignore via *.db).
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "jobs.db"

# The life cycle of a job from your point of view.
VALID_STATUSES = ("new", "shortlisted", "applied", "interview", "rejected", "archived")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    source            TEXT NOT NULL,
    id                TEXT NOT NULL,
    title             TEXT NOT NULL,
    company           TEXT NOT NULL,
    location          TEXT,
    description       TEXT,
    url               TEXT,
    posted_at         TEXT,
    raw_json          TEXT,                         -- original payload, stored as JSON text
    status            TEXT NOT NULL DEFAULT 'new',
    notes             TEXT NOT NULL DEFAULT '',
    first_seen        TEXT NOT NULL,                -- when we first saved this job
    last_seen         TEXT NOT NULL,                -- last time a fetch returned it
    status_updated_at TEXT NOT NULL,
    PRIMARY KEY (source, id)
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

-- One row per analysis run. Keeping history lets you compare runs
-- (e.g. after you update your résumé or change the prompt).
CREATE TABLE IF NOT EXISTS analyses (
    analysis_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    source         TEXT NOT NULL,
    id             TEXT NOT NULL,
    score          REAL NOT NULL,
    recommendation TEXT NOT NULL,
    model          TEXT,
    result_json    TEXT NOT NULL,                  -- full FitAnalysis as JSON
    created_at     TEXT NOT NULL,
    FOREIGN KEY (source, id) REFERENCES jobs(source, id)
);
CREATE INDEX IF NOT EXISTS idx_analyses_job ON analyses(source, id);

-- One row per suggestion run, including YOUR accept/reject decisions.
-- Later this becomes evaluation data: how often are suggestions useful?
CREATE TABLE IF NOT EXISTS suggestion_runs (
    run_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    id          TEXT NOT NULL,
    model       TEXT,
    result_json TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (source, id) REFERENCES jobs(source, id)
);
"""

def _now() -> str:
    """Current UTC time as an ISO string, e.g. '2026-11-29T14:03:12+00:00'."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """
    Open a connection, make sure the table exists, and close it afterwards.

    Usage:
        with get_connection() as conn:
            ...
    Changes are committed if the block succeeds and rolled back if it raises.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)   # create data/ on first run
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row                     # rows behave like dicts: row["title"]
    try:
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_jobs(jobs: list[Job], db_path: Path | str = DEFAULT_DB_PATH) -> dict[str, int]:
    """
    Insert new jobs and refresh known ones. Returns {"new": n, "updated": m}.

    `ON CONFLICT ... DO UPDATE` is SQLite's upsert. Note that status, notes
    and first_seen are NOT in the update list, so your decisions survive.
    """
    now = _now()
    counts = {"new": 0, "updated": 0}
    with get_connection(db_path) as conn:
        for job in jobs:
            exists = conn.execute(
                "SELECT 1 FROM jobs WHERE source = ? AND id = ?", (job.source, job.id)
            ).fetchone()
            conn.execute(
                """
                INSERT INTO jobs (source, id, title, company, location, description, url,
                                  posted_at, raw_json, first_seen, last_seen, status_updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, id) DO UPDATE SET
                    title       = excluded.title,
                    company     = excluded.company,
                    location    = excluded.location,
                    description = excluded.description,
                    url         = excluded.url,
                    posted_at   = excluded.posted_at,
                    raw_json    = excluded.raw_json,
                    last_seen   = excluded.last_seen
                """,
                (
                    job.source, job.id, job.title, job.company, job.location,
                    job.description, job.url, job.posted_at,
                    json.dumps(job.raw, ensure_ascii=False), now, now, now,
                ),
            )
            counts["updated" if exists else "new"] += 1
    return counts


def _row_to_dict(row: sqlite3.Row) -> dict:
    """Turn a DB row into a plain dict, with the Job object rebuilt under 'job'."""
    data = dict(row)
    data["job"] = Job(
        id=data["id"], title=data["title"], company=data["company"],
        location=data["location"] or "", description=data["description"] or "",
        url=data["url"] or "", source=data["source"], posted_at=data["posted_at"],
        raw=json.loads(data["raw_json"]) if data["raw_json"] else {},
    )
    return data


def get_job(source: str, job_id: str, db_path: Path | str = DEFAULT_DB_PATH) -> Optional[dict]:
    """Fetch one job (plus status/notes) or None if it isn't stored."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE source = ? AND id = ?", (source, job_id)
        ).fetchone()
    return _row_to_dict(row) if row else None


def list_jobs(
    status: Optional[str] = None,
    source: Optional[str] = None,
    limit: int = 50,
    db_path: Path | str = DEFAULT_DB_PATH,
) -> list[dict]:
    """
    List stored jobs, newest first, optionally filtered by status and/or source.

    The WHERE clause is built from fixed strings and the VALUES are passed as
    `?` parameters. Never format user input directly into SQL (SQL injection).
    """
    if status is not None and status not in VALID_STATUSES:
        raise ValueError(f"Unknown status {status!r}. Valid: {', '.join(VALID_STATUSES)}")

    clauses, params = [], []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if source:
        clauses.append("source = ?")
        params.append(source)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM jobs {where} ORDER BY first_seen DESC, posted_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def update_status(
    source: str,
    job_id: str,
    status: str,
    notes: Optional[str] = None,
    db_path: Path | str = DEFAULT_DB_PATH,
) -> bool:
    """
    Record your decision about a job. Returns False if the job doesn't exist.
    If `notes` is given it replaces the existing notes; otherwise notes are kept.
    """
    if status not in VALID_STATUSES:
        raise ValueError(f"Unknown status {status!r}. Valid: {', '.join(VALID_STATUSES)}")

    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE jobs
               SET status = ?, status_updated_at = ?, notes = COALESCE(?, notes)
             WHERE source = ? AND id = ?
            """,
            (status, _now(), notes, source, job_id),
        )
    return cur.rowcount > 0


def count_by_status(db_path: Path | str = DEFAULT_DB_PATH) -> dict[str, int]:
    """Quick overview, e.g. {'new': 98, 'shortlisted': 2}."""
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
    return {r["status"]: r["n"] for r in rows}


def save_analysis(analysis: dict, db_path: Path | str = DEFAULT_DB_PATH) -> int:
    """Store a FitAnalysis (as dict, via analysis.to_dict()). Returns the new analysis_id."""
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO analyses (source, id, score, recommendation, model, result_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                analysis["job_source"], analysis["job_id"], analysis["score"],
                analysis["recommendation"], analysis.get("model", ""),
                json.dumps(analysis, ensure_ascii=False), _now(),
            ),
        )
        return cur.lastrowid


def get_latest_analysis(source: str, job_id: str, db_path: Path | str = DEFAULT_DB_PATH) -> Optional[dict]:
    """Most recent analysis for a job as a dict, or None."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT result_json FROM analyses WHERE source = ? AND id = ? "
            "ORDER BY analysis_id DESC LIMIT 1",
            (source, job_id),
        ).fetchone()
    return json.loads(row["result_json"]) if row else None


def save_suggestion_run(result: dict, db_path: Path | str = DEFAULT_DB_PATH) -> int:
    """Store a SuggestionSet (via .to_dict()) with decisions. Returns the run_id."""
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO suggestion_runs (source, id, model, result_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (result["job_source"], result["job_id"], result.get("model", ""),
             json.dumps(result, ensure_ascii=False), _now()),
        )
        return cur.lastrowid


  
def ranked_jobs(limit: int = 20, db_path: Path | str = DEFAULT_DB_PATH) -> list[dict]:
    """Jobs joined with their LATEST analysis, best score first."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT j.source, j.id, j.title, j.company, j.location, j.status, j.url,
                   a.score, a.recommendation
              FROM jobs j
              JOIN analyses a ON a.source = j.source AND a.id = j.id
             WHERE a.analysis_id = (SELECT MAX(analysis_id) FROM analyses
                                     WHERE source = j.source AND id = j.id)
             ORDER BY a.score DESC
             LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    # Demo: save a manual job twice, change its status, and show that a
    # re-save does NOT reset the status. Uses a separate demo database file.
    from src.sources.manual import add_job_manually

    demo_db = DEFAULT_DB_PATH.parent / "demo.db"
    if demo_db.exists():
        demo_db.unlink()   # start clean each time the demo runs

    job = add_job_manually(
        title="Junior Python Developer (m/w/d)",
        company="Example Tech GmbH",
        url="https://example.com/jobs/123",
        description="Build Python services and LLM tooling. Requirements: Python, SQL, Git.",
        location="Aachen",
    )

    print("1st save:", save_jobs([job], db_path=demo_db))
    update_status(job.source, job.id, "shortlisted", notes="Good fit, check visa wording", db_path=demo_db)
    print("2nd save:", save_jobs([job], db_path=demo_db))

    stored = get_job(job.source, job.id, db_path=demo_db)
    print(f"\nStatus after re-save: {stored['status']}  (should still be 'shortlisted')")
    print(f"Notes: {stored['notes']}")
    print(f"Counts: {count_by_status(db_path=demo_db)}\n")
    print(stored["job"])