import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from backend.app.api.v1.admin_reviews import require_admin
from backend.app.core.auth import AuthenticatedUser
from backend.app.database import get_db
from backend.app.services.ai_inference import CONDITION_CHECKPOINT, CROP_VALIDATOR_CHECKPOINT, HEALTH_CHECKPOINT, ROOT, service
from database.models import Analysis, AnalysisFeedback, AuditLog, BackgroundJob, ModelRegistryEntry


router = APIRouter(prefix="/admin", tags=["Admin ML"])

# Offline evaluation artifacts written by the training/evaluation scripts.
# They are read at request time so the API never reports a number that is not
# in the checked-out files.
V2_HEALTH_METRICS = ROOT / "models/vision/v2/health_gate/training_config.json"
V21_D_METRICS = ROOT / "models/vision/v2_1/D/convnext_tiny/test_metrics.json"
V3_FINETUNED_COMPARISON = ROOT / "models/vision/v3_finetuned/comparison.json"
OFFLINE_NOTES = {
    "health_gate": "Fixed held-out test split (275 images). Not production accuracy.",
    "condition_classifier": (
        "V2.1 experiment D on the fixed 172-image test split. docs/ml/v2_1_results.md records it as the best "
        "experimental candidate, not a validated production model. Not production accuracy."
    ),
    "condition_classifier_v3": (
        "V3 fine-tuned model on the frozen 172-image V2 field-photo test split (see docs/ml/v3_results.md). "
        "Macro F1 is within one image of V2.1 and accuracy is lower. Not production accuracy."
    ),
}


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    actor_id: UUID | None
    event_type: str
    resource_type: str
    resource_id: str | None
    details: dict
    created_at: datetime


def _offline_evaluation(model_key: str) -> dict | None:
    """Offline test metrics for the checkpoint that is actually configured, read from files."""
    note_key = model_key
    if model_key == "health_gate":
        if HEALTH_CHECKPOINT.resolve() != (ROOT / "models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth").resolve():
            return None  # no recorded evaluation for a non-default Health Gate checkpoint
        path, section = V2_HEALTH_METRICS, ("test_metrics",)
    elif model_key == "condition_classifier":
        configured = CONDITION_CHECKPOINT.resolve()
        if configured == (ROOT / "models/vision/v2_1/D/convnext_tiny/best.pth").resolve():
            path, section = V21_D_METRICS, ()
        elif configured == (ROOT / "models/vision/v3_finetuned/condition_classifier/best.pth").resolve():
            path, section, note_key = V3_FINETUNED_COMPARISON, ("condition_classifier", "test_v2_frozen", "v3"), "condition_classifier_v3"
        else:
            return None
    elif model_key == "crop_validator":
        path, section = CROP_VALIDATOR_CHECKPOINT.with_name("evaluation.json"), ("test_v2_frozen",)
    else:
        return None
    if not path.is_file():
        return None
    try:
        metrics = json.loads(path.read_text(encoding="utf-8"))
        for key in section:
            metrics = metrics[key]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    accuracy, macro_f1 = metrics.get("accuracy"), metrics.get("macro_f1")
    if accuracy is None or macro_f1 is None:
        return None
    return {
        "source": path.relative_to(ROOT).as_posix(),
        "test_accuracy": round(float(accuracy), 4),
        "test_macro_f1": round(float(macro_f1), 4),
        "note": OFFLINE_NOTES.get(note_key, "Fixed held-out field-photo test split. Not production accuracy."),
        "confidence_calibrated": False,
    }


@router.get("/models")
def model_registry(_admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    entries = db.scalars(select(ModelRegistryEntry).order_by(ModelRegistryEntry.display_name)).all()
    result = []
    for entry in entries:
        artifact_exists = False
        runtime_ready = False
        version = entry.version
        artifact_path = entry.artifact_path
        runtime_error = None
        if entry.model_key == "health_gate":
            artifact_exists = HEALTH_CHECKPOINT.is_file()
            runtime_ready = service.status.health_gate == "ready"
            version = service.health_version
            artifact_path = str(HEALTH_CHECKPOINT)
            runtime_error = None if runtime_ready else "Not loaded. See API startup logs."
        elif entry.model_key == "condition_classifier":
            artifact_exists = CONDITION_CHECKPOINT.is_file()
            runtime_ready = service.status.condition_classifier == "ready"
            version = service.condition_version
            artifact_path = str(CONDITION_CHECKPOINT)
            runtime_error = None if runtime_ready else "Not loaded. See API startup logs."
        elif entry.model_key == "crop_validator":
            artifact_exists = CROP_VALIDATOR_CHECKPOINT.is_file()
            runtime_ready = service.status.crop_validator == "ready"
            version = service.crop_version or entry.version
            artifact_path = str(CROP_VALIDATOR_CHECKPOINT)
            runtime_error = None if runtime_ready else {
                "disabled_below_release_bar": "Trained, but below its pre-registered release bar; crop checks are off.",
            }.get(service.status.crop_validator, "Not trained yet. Run scripts/v3/train_crop_validator.py.")
        status = "AVAILABLE" if artifact_exists and runtime_ready else entry.status
        result.append({
            "model_key": entry.model_key,
            "display_name": entry.display_name,
            "status": status,
            "version": version if status == "AVAILABLE" else entry.version,
            "artifact_present": artifact_exists,
            "artifact_path": artifact_path,
            "runtime_ready": runtime_ready,
            "runtime_error": runtime_error,
            "device": service.status.device if runtime_ready else None,
            "offline_evaluation": _offline_evaluation(entry.model_key),
            "metadata": entry.metadata_json,
        })
    return result


@router.get("/monitoring")
def model_monitoring(_admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    analysis_counts = db.execute(select(
        func.count(Analysis.id),
        func.sum(case((Analysis.status == "completed", 1), else_=0)),
        func.sum(case((Analysis.status == "failed", 1), else_=0)),
        func.avg(Analysis.inference_ms),
        func.sum(case((and_(Analysis.status == "completed", Analysis.abstained.is_(True)), 1), else_=0)),
    )).one()
    feedback_counts = db.execute(select(
        func.count(AnalysisFeedback.id),
        func.sum(case((AnalysisFeedback.review_status == "UNREVIEWED", 1), else_=0)),
        func.sum(case((and_(AnalysisFeedback.review_status.in_(["CONFIRMED", "CORRECTED"]), AnalysisFeedback.verified_condition.is_not(None)), 1), else_=0)),
    )).one()
    job_counts = {status: count for status, count in db.execute(select(BackgroundJob.status, func.count(BackgroundJob.id)).group_by(BackgroundJob.status)).all()}
    return {
        "production_usage": {
            "analysis_requests": analysis_counts[0] or 0,
            "completed": analysis_counts[1] or 0,
            "failed": analysis_counts[2] or 0,
            "average_latency_ms": round(analysis_counts[3], 2) if analysis_counts[3] is not None else None,
            "abstentions": analysis_counts[4] or 0,
        },
        "feedback": {
            "submitted": feedback_counts[0] or 0,
            "unreviewed": feedback_counts[1] or 0,
            "verified_labels": feedback_counts[2] or 0,
        },
        "verified_performance": None,
        "verified_performance_message": "Verified performance unavailable — awaiting labeled feedback.",
        "model_health": {
            "health_gate": service.status.health_gate,
            "condition_classifier": service.status.condition_classifier,
            "device": service.status.device,
        },
        "jobs": job_counts,
        "drift": {"status": "unavailable", "message": "Drift indicators require a labeled reference set and production feature baseline."},
    }


@router.get("/training")
def training_jobs(_admin: AuthenticatedUser = Depends(require_admin)):
    return {"status": "not_configured", "message": "No training job runner is configured.", "jobs": []}


@router.get("/audit", response_model=list[AuditLogResponse])
def audit_logs(_admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    return db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(500)).all()
