"""One unit of background work each, shared by the local worker loops (scripts/workers/run_job_worker.py,
scripts/drone/run_drone_worker.py) and the scheduled job runs on Vercel (backend/app/api/v1/internal.py).

The job functions themselves (job_runner.run_analysis_job, drone_jobs.run_video_job/run_spot_map_job,
drone_jobs.sweep, weather_alerts.run_cycle, job_runner.recover_stale_jobs) are unchanged; this module only
picks the next job and calls them.
"""
from __future__ import annotations

import logging
import time

from sqlalchemy import select

from backend.app.services import drone_jobs, weather_alerts
from backend.app.services.job_runner import recover_stale_jobs, run_analysis_job
from database.models import BackgroundJob
from database.session import SessionLocal

logger = logging.getLogger("agriguardian.worker_tasks")
ANALYSIS_JOB = "AI_INFERENCE"


def next_analysis_job_id():
    with SessionLocal() as db:
        return db.scalar(
            select(BackgroundJob.id)
            .where(BackgroundJob.status == "QUEUED", BackgroundJob.job_type == ANALYSIS_JOB)
            .order_by(BackgroundJob.queued_at)
            .limit(1)
        )


def recover_stale() -> int:
    with SessionLocal() as db:
        recovered = recover_stale_jobs(db)
    if recovered:
        logger.warning("Recovered %s stale running job(s)", recovered)
    return recovered


def run_next_drone_job() -> bool:
    """Run the oldest queued VIDEO_INFERENCE / AERIAL_SPOT_MAP job. False when there is none."""
    with SessionLocal() as db:
        job = drone_jobs.next_job(db)
        if job is None:
            return False
        job_id, job_type = job.id, job.job_type
    if job_type == drone_jobs.VIDEO_JOB:
        drone_jobs.run_video_job(job_id)
    else:
        drone_jobs.run_spot_map_job(job_id)
    return True


def drain_drone_jobs() -> int:
    processed = 0
    while run_next_drone_job():
        processed += 1
    return processed


def sweep_orders() -> dict:
    """Stale-job recovery plus the drone order sweeper (offer expiry, auto-close, reminders)."""
    with SessionLocal() as db:
        recovered = recover_stale_jobs(db)
        if recovered:
            logger.warning("Recovered %s stale running job(s)", recovered)
        counts = drone_jobs.sweep(db)
    if any(counts.values()):
        logger.info("Sweep: %s", counts)
    return counts


def workflows_once() -> dict | None:
    """Daily farmer workflows: create/notify treatment follow-ups and nearby outbreak alerts."""
    from backend.app.services import workflows
    try:
        with SessionLocal() as db:
            counts = workflows.run_daily(db)
        logger.info("Workflows: %s", counts)
        return counts
    except Exception:  # noqa: BLE001 - retried on the next run
        logger.exception("Workflow pass failed")
        return None


def weather_alerts_once() -> dict | None:
    try:
        counts = weather_alerts.run_cycle(SessionLocal)
        logger.info("Weather alerts: %s", counts)
        return counts
    except Exception:  # noqa: BLE001 - a failed pass is retried next interval; it never blocks drone jobs
        logger.exception("Weather alert pass failed")
        return None


def run_queued_jobs(budget_seconds: float, reserve_seconds: float, clock=time.monotonic) -> dict:
    """Recover stale jobs, then run queued photo, video and spot-map jobs oldest-first until the budget
    leaves less than reserve_seconds (the longest single job: the video budget) for another job."""
    started = clock()
    counts = {"recovered": recover_stale(), "analysis": 0, "drone": 0, "stopped": "queue_empty"}

    def time_left() -> float:
        return budget_seconds - (clock() - started)

    while True:
        if time_left() < reserve_seconds:
            counts["stopped"] = "time_budget"
            break
        job_id = next_analysis_job_id()
        if job_id is not None:
            run_analysis_job(job_id)
            counts["analysis"] += 1
            continue
        if run_next_drone_job():
            counts["drone"] += 1
            continue
        break
    return counts
