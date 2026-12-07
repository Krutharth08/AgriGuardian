"""Scheduled background work for serverless hosting (docs/deploy/VERCEL.md).

Vercel Schedules call these paths with `Authorization: Bearer <CRON_SECRET>`. Each run reuses the same
functions as the local worker loops (backend/app/services/worker_tasks.py) and stops within a time budget,
so it always ends before the function's maximum duration.

The routes answer 404 unless CRON_SECRET is set, so a local install (which runs the worker scripts
instead) exposes nothing new. Wrong or missing credentials answer 401; the secret is compared in
constant time and never logged.
"""
from __future__ import annotations

import hmac
import logging
import os

from fastapi import APIRouter, Header, HTTPException, status

from backend.app.services import drone_jobs, worker_tasks

logger = logging.getLogger("agriguardian.internal")
router = APIRouter(prefix="/internal", tags=["Internal"], include_in_schema=False)
MIN_SECRET_LENGTH = 16


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def job_run_budget_seconds() -> float:
    """Wall-clock budget for one scheduled job run. Keep it well below the function's maxDuration (300 s on Hobby)."""
    return max(1.0, _float_env("AGRIGUARDIAN_JOB_RUN_BUDGET_S", 240.0))


def job_reserve_seconds() -> float:
    """A new job only starts when at least this much budget is left: the video job's own limit plus margin."""
    return max(0.0, _float_env("AGRIGUARDIAN_JOB_RESERVE_S", drone_jobs.VIDEO_BUDGET_S + 15.0))


def require_scheduler(authorization: str | None) -> None:
    secret = os.getenv("CRON_SECRET", "")
    if len(secret) < MIN_SECRET_LENGTH:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    expected = f"Bearer {secret}".encode()
    supplied = (authorization or "").encode()
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")


@router.api_route("/jobs/run", methods=["GET", "POST"])
def run_jobs(authorization: str | None = Header(default=None)):
    """Recover stale jobs, then process queued photo, video and spot-map jobs within the time budget."""
    require_scheduler(authorization)
    counts = worker_tasks.run_queued_jobs(job_run_budget_seconds(), job_reserve_seconds())
    logger.info("Scheduled job run: %s", counts)
    return {"status": "ok", **counts}


@router.api_route("/orders/sweep", methods=["GET", "POST"])
def sweep_orders(authorization: str | None = Header(default=None)):
    """Drone order timeouts: offer expiry, auto-close, long-flight alerts, reporting reminders."""
    require_scheduler(authorization)
    return {"status": "ok", "counts": worker_tasks.sweep_orders()}


@router.api_route("/weather-alerts/run", methods=["GET", "POST"])
def run_weather_alerts(authorization: str | None = Header(default=None)):
    """One weather-alert pass (Open-Meteo), bounded by AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS."""
    require_scheduler(authorization)
    counts = worker_tasks.weather_alerts_once()
    if counts is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Weather alert pass failed; see the function logs.")
    return {"status": "ok", "counts": counts}


@router.api_route("/workflows/run", methods=["GET", "POST"])
def run_workflows(authorization: str | None = Header(default=None)):
    """Daily: treatment follow-up reminders and nearby outbreak alerts."""
    require_scheduler(authorization)
    counts = worker_tasks.workflows_once()
    if counts is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Workflow pass failed; see the function logs.")
    return {"status": "ok", "counts": counts}
