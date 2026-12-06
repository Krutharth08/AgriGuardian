import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.services import runtime, storage
from backend.app.services.ai_inference import service as ai_inference_service
from backend.app.services.audit import write_audit
from backend.app.services.notifications import notify_user
from database.models import Analysis, BackgroundJob
from database.session import SessionLocal


logger = logging.getLogger("agriguardian.jobs")
ROOT = Path(__file__).resolve().parents[3]
UPLOAD_DIR = Path(os.getenv("AGRIGUARDIAN_UPLOAD_DIR", str(ROOT / "uploads/analyses")))
STALE_RUNNING_AFTER = timedelta(minutes=int(os.getenv("AGRIGUARDIAN_STALE_JOB_MINUTES", "15")))
MAX_JOB_ATTEMPTS = 3


def recover_stale_jobs(db: Session, now: datetime | None = None) -> int:
    """Requeue or fail jobs left RUNNING by a process that stopped mid-inference.

    A job is only considered stale after STALE_RUNNING_AFTER. It is requeued
    while it has attempts left; otherwise it and its analysis are marked
    failed. No prediction is ever written here.
    """
    now = now or datetime.now(timezone.utc)
    stale = db.scalars(
        select(BackgroundJob)
        .where(BackgroundJob.status == "RUNNING", BackgroundJob.started_at < now - STALE_RUNNING_AFTER)
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        job.updated_at = now
        if job.attempts < MAX_JOB_ATTEMPTS:
            job.status = "QUEUED"
            job.started_at = None
            continue
        job.status = "FAILED"
        job.error = "Inference did not finish after repeated attempts. Check the worker logs."
        job.completed_at = now
        analysis_id = (job.payload or {}).get("analysis_id")
        analysis = db.get(Analysis, UUID(analysis_id)) if analysis_id else None
        if analysis is not None and analysis.status == "pending":
            analysis.status = "failed"
            analysis.error = "Stale job exceeded retry limit"
    db.commit()
    return len(stale)


def run_analysis_job(job_id: UUID) -> None:
    """Run persisted image inference after the request has returned."""
    db: Session = SessionLocal()
    try:
        job = db.scalar(
            select(BackgroundJob)
            .where(BackgroundJob.id == job_id, BackgroundJob.status == "QUEUED")
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return
        job.status = "RUNNING"
        job.started_at = datetime.now(timezone.utc)
        job.updated_at = job.started_at
        job.attempts += 1
        db.commit()

        analysis_id = UUID(job.payload["analysis_id"])
        analysis = db.get(Analysis, analysis_id)
        if analysis is None:
            raise RuntimeError("Analysis record was not found for the queued job")
        image_path = (ROOT / analysis.image_path).resolve()
        image_path.relative_to(UPLOAD_DIR.resolve())
        storage.ensure_local(image_path)  # Blob storage: fetch the upload when this instance does not have it
        if runtime.is_vercel():
            ai_inference_service.load()  # serverless: models load lazily, once per instance
        with Image.open(image_path) as image:
            image.load()
            prediction = ai_inference_service.analyze(image.convert("RGB"), expected_crop=analysis.crop_name)

        analysis.status = "completed"
        analysis.health_status = prediction["health_status"]
        analysis.health_confidence = prediction["health_confidence"]
        analysis.disease_name = prediction["condition"]
        analysis.confidence = prediction["confidence"]
        analysis.top_predictions = prediction["top_predictions"]
        analysis.condition_classifier_used = prediction["condition_classifier_used"]
        analysis.abstained = prediction["abstained"]
        analysis.crop_check = prediction.get("crop_check")
        analysis.model_name = prediction["model_name"]
        analysis.model_version = prediction["model_version"]
        analysis.inference_ms = prediction["inference_ms"]
        analysis.device = prediction["device"]
        analysis.error = None

        job.status = "COMPLETED"
        job.result = {
            "analysis_id": str(analysis.id),
            "status": analysis.status,
            "health_status": analysis.health_status,
            "health_confidence": analysis.health_confidence,
            "condition": analysis.disease_name,
            "confidence": analysis.confidence,
            "top_predictions": analysis.top_predictions or [],
            "model": {"name": analysis.model_name, "version": analysis.model_version, "device": analysis.device},
            "inference_ms": analysis.inference_ms,
            "abstained": analysis.abstained,
            "condition_classifier_used": analysis.condition_classifier_used,
            "crop_check": analysis.crop_check,
        }
        job.error = None
        job.completed_at = datetime.now(timezone.utc)
        job.updated_at = job.completed_at
        notify_user(
            db,
            owner_id=analysis.owner_id,
            notification_type="AI_ANALYSIS_COMPLETED",
            title="AI analysis completed",
            message=f"Health Gate result: {analysis.health_status}. Review the saved observation before deciding what to do next.",
            resource_type="analysis",
            resource_id=analysis.id,
        )
        write_audit(
            db,
            actor_id=analysis.owner_id,
            event_type="analysis.completed",
            resource_type="analysis",
            resource_id=analysis.id,
            details={"status": analysis.status, "health_status": analysis.health_status, "model_version": analysis.model_version, "device": analysis.device},
        )
        db.commit()
    except Exception as exc:
        logger.exception("Inference background job failed id=%s", job_id)
        db.rollback()
        job = db.get(BackgroundJob, job_id)
        if job is not None:
            job.status = "FAILED"
            job.error = "Inference failed. Check model readiness and the API service logs."
            job.completed_at = datetime.now(timezone.utc)
            job.updated_at = job.completed_at
            analysis_id = (job.payload or {}).get("analysis_id")
            analysis = db.get(Analysis, UUID(analysis_id)) if analysis_id else None
            if analysis is not None:
                analysis.status = "failed"
                analysis.error = f"{type(exc).__name__}: {exc}"
                write_audit(db, actor_id=analysis.owner_id, event_type="analysis.failed", resource_type="analysis", resource_id=analysis.id, details={"status": analysis.status})
            db.commit()
    finally:
        db.close()
