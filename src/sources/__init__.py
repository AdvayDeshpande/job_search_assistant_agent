"""
Job source adapters. Each one returns `Job` objects.

Usage:
    from src.sources import fetch_jobs, add_job_manually

The imports below are "lazy": a submodule is only loaded the first time you
access one of its names. We do this so that `python -m src.sources.lever`
doesn't import lever.py twice (Python would print a RuntimeWarning).
"""

__all__ = ["fetch_jobs", "add_job_manually"]


def __getattr__(name: str):
    """Called by Python when `name` isn't found in this module (PEP 562)."""
    if name == "fetch_jobs":
        from src.sources.lever import fetch_jobs
        return fetch_jobs
    if name == "add_job_manually":
        from src.sources.manual import add_job_manually
        return add_job_manually
    raise AttributeError(f"module 'src.sources' has no attribute '{name}'")
