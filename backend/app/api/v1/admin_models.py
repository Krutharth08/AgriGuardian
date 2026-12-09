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
from backend.app.services import runtime, storage
from backend.app.services.ai_service import service
from backend.app.services.model_paths import (
    CONDITION_CHECKPOINT, CROP_VALIDATOR_CHECKPOINT, HEALTH_CHECKPOINT, ROOT, V4_CHECKPOINT,
)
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


# AgriGuardian v4: one BioCLIP ViT-B/16 encoder with crop / health / condition heads. ai_inference.py serves a head
# only when evaluation.json releases it; the registry reads the same file so it never shows a number it does not have.
V4_EVALUATION = V4_CHECKPOINT.with_name("evaluation.json")
V4_DISPLAY = "BioCLIP v4 (ViT-B/16 multi-head)"
V4_HEAD_METRIC = {"health": "health", "condition": "condition_all_classes", "crop": "crop_named_only"}
V4_SPLITS = (("test_v2_frozen", "frozen V2 field-photo test split"), ("test_external", "external test set"))
V4_CALIBRATED_NOTE = "Temperature-calibrated; abstains below threshold."
V4_STATUS = {"disabled": "DISABLED", "disabled_below_release_bar": "NOT_RELEASED"}
V4_STATUS_NOTE = {
    "disabled": "Switched off with AGRIGUARDIAN_V4=off.",
    "disabled_below_release_bar": "No v4 head passed its release rule in evaluation.json.",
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


def _relative(path: Path) -> str:
    """Repository-relative path for display, so the API does not publish the server's directory layout."""
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.name


def _artifact_present(path: Path, runtime_ready: bool) -> bool:
    """A loaded model had its artifact. Otherwise look on disk, or in the Blob download cache
    (AGRIGUARDIAN_MODEL_SOURCE=blob: checkpoints are not in the deployment bundle)."""
    if runtime_ready or path.is_file():
        return True
    if storage.model_source() == storage.LOCAL:
        return False
    try:
        relative = path.resolve().relative_to((ROOT / "models").resolve())
    except ValueError:
        return False
    return (storage.model_cache_dir() / relative).is_file()


def _read_v4_evaluation() -> dict | None:
    if not V4_EVALUATION.is_file():
        return None  # e.g. not bundled: show no v4 numbers rather than invent them
    try:
        evaluation = json.loads(V4_EVALUATION.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return evaluation if isinstance(evaluation, dict) else None


def _v4_split_metrics(evaluation: dict, head: str) -> dict:
    """{split: {accuracy, macro_f1, n}} for one v4 head, only for the splits evaluation.json records."""
    splits = {}
    for split, _label in V4_SPLITS:
        try:
            metrics = evaluation[split]["v4"][V4_HEAD_METRIC[head]]
            accuracy, macro_f1 = float(metrics["accuracy"]), float(metrics["macro_f1"])
        except (KeyError, TypeError, ValueError):
            continue
        n = metrics.get("n")
        splits[split] = {"accuracy": round(accuracy, 4), "macro_f1": round(macro_f1, 4), "n": int(n) if isinstance(n, int) else None}
    return splits


def _v4_calibrated(evaluation: dict, head: str) -> bool:
    calibration = (evaluation.get("calibration") or {}).get(head)
    return isinstance(calibration, dict) and isinstance(calibration.get("temperature"), (int, float))


def _v4_offline_evaluation(evaluation: dict | None, head: str, extra_note: str | None = None, serving: bool = True) -> dict | None:
    if evaluation is None:
        return None
    splits = _v4_split_metrics(evaluation, head)
    if not splits:
        return None
    primary = splits.get("test_v2_frozen") or splits.get("test_external")
    labels = dict(V4_SPLITS)
    parts = [
        f"{labels[split]}: accuracy {values['accuracy'] * 100:.1f}% · macro-F1 {values['macro_f1']:.3f}"
        + (f" (n={values['n']})" if values["n"] is not None else "")
        for split, values in splits.items()
    ]
    calibrated = _v4_calibrated(evaluation, head)
    if calibrated and serving:
        parts.append(V4_CALIBRATED_NOTE)
    if extra_note:
        parts.append(extra_note)
    parts.append("Not production accuracy.")
    return {
        "source": _relative(V4_EVALUATION),
        "test_accuracy": primary["accuracy"],
        "test_macro_f1": primary["macro_f1"],
        "splits": splits,
        "note": " · ".join(parts),
        "confidence_calibrated": calibrated,
    }


def _v4_crop_head_message(evaluation: dict) -> str:
    try:
        macro_f1 = float(evaluation["test_v2_frozen"]["v4"][V4_HEAD_METRIC["crop"]]["macro_f1"])
        bar = float(evaluation["release_rules"]["crop_macro_f1"])
    except (KeyError, TypeError, ValueError):
        return "v4 crop head not released (see evaluation.json); farmer's crop record used"
    if macro_f1 < bar:
        return f"v4 crop head below release bar (macro-F1 {macro_f1:.2f} < {bar:.2f}); farmer's crop record used"
    return "v4 crop head not released in evaluation.json; farmer's crop record used"


def _v4_serves(head: str) -> bool:
    return service.status.v4 == "ready" and head in service.status.v4_heads


def _v4_entry(model_key: str, display_name: str, head: str, evaluation: dict | None, metadata: dict) -> dict:
    """The model that answers this question in production: a released v4 head (the V2 Health Gate must still be
    loaded, because analyze() refuses to run without it)."""
    health_gate_loaded = service.status.health_gate == "ready"
    return {
        "model_key": model_key,
        "display_name": f"{display_name} · {V4_DISPLAY}",
        "status": "AVAILABLE" if health_gate_loaded else "NOT_LOADED",
        "version": "V4",
        "artifact_present": True,  # the v4 runtime loaded this checkpoint
        "artifact_path": _relative(V4_CHECKPOINT),
        "runtime_ready": health_gate_loaded,
        "runtime_error": None if health_gate_loaded else "v4 is loaded, but the V2 Health Gate it still needs is not. See API startup logs.",
        "device": service.status.device,
        "serving": True,
        "offline_evaluation": _v4_offline_evaluation(evaluation, head),
        "metadata": {**metadata, "v4_head": head},
    }


def _legacy_entry(model_key: str, display_name: str, checkpoint: Path, ready: bool, version: str, *,
                  serving: bool, offline: dict | None, metadata: dict, role: str | None = None) -> dict:
    present = _artifact_present(checkpoint, ready)
    if ready:
        status = "AVAILABLE" if serving else "FALLBACK"
    else:
        status = "NOT_LOADED"
    return {
        "model_key": model_key,
        "display_name": display_name,
        "status": status,
        "version": version,
        "artifact_present": present,
        "artifact_path": _relative(checkpoint),
        "runtime_ready": ready,
        "runtime_error": None if ready else "Not loaded in this API instance. See API startup logs.",
        "device": service.status.device if ready else None,
        "serving": serving and ready,
        "offline_evaluation": offline,
        "metadata": {**metadata, **({"role": role} if role else {})},
    }


def _v4_crop_entry(evaluation: dict) -> dict:
    message = _v4_crop_head_message(evaluation)
    return {
        "model_key": "crop_id_v4",
        "display_name": f"Crop identification · {V4_DISPLAY} crop head",
        "status": "NOT_RELEASED",
        "version": "V4",
        "artifact_present": _artifact_present(V4_CHECKPOINT, service.status.v4 == "ready"),
        "artifact_path": _relative(V4_CHECKPOINT),
        "runtime_ready": False,
        "runtime_error": message,
        "device": None,
        "serving": False,
        "offline_evaluation": _v4_offline_evaluation(evaluation, "crop", extra_note=message, serving=False),
        "metadata": {"note": message + ". Inside the v4 model a confident crop-head guess still narrows the "
                     "condition head's candidate conditions.", "v4_head": "crop"},
    }


def _v4_status_entry(evaluation: dict | None) -> dict:
    """Shown only when no v4 head is serving, so the admin sees why."""
    state = service.status.v4
    return {
        "model_key": "bioclip_v4",
        "display_name": V4_DISPLAY,
        "status": V4_STATUS.get(state, "NOT_LOADED"),
        "version": "V4",
        "artifact_present": _artifact_present(V4_CHECKPOINT, False),
        "artifact_path": _relative(V4_CHECKPOINT),
        "runtime_ready": False,
        "runtime_error": V4_STATUS_NOTE.get(state, "Not loaded in this API instance; the V2 / V2.1 models answer instead. See API startup logs."),
        "device": None,
        "serving": False,
        "offline_evaluation": None,
        "metadata": {"release": (evaluation or {}).get("release") if isinstance((evaluation or {}).get("release"), dict) else None},
    }


def _registry_entry(entry: ModelRegistryEntry) -> dict:
    """Unchanged behaviour for every model that is not Health Gate / Condition Classifier."""
    artifact_exists = False
    runtime_ready = False
    version = entry.version
    artifact_path = entry.artifact_path
    runtime_error = None
    if entry.model_key == "crop_validator":
        runtime_ready = service.status.crop_validator == "ready"
        artifact_exists = _artifact_present(CROP_VALIDATOR_CHECKPOINT, runtime_ready)
        version = service.crop_version or entry.version
        artifact_path = _relative(CROP_VALIDATOR_CHECKPOINT)
        runtime_error = None if runtime_ready else {
            "disabled_below_release_bar": "Trained, but below its pre-registered release bar; crop checks are off.",
        }.get(service.status.crop_validator, "Not trained yet. Run scripts/v3/train_crop_validator.py.")
    status = "AVAILABLE" if artifact_exists and runtime_ready else entry.status
    return {
        "model_key": entry.model_key,
        "display_name": entry.display_name,
        "status": status,
        "version": version if status == "AVAILABLE" else entry.version,
        "artifact_present": artifact_exists,
        "artifact_path": artifact_path,
        "runtime_ready": runtime_ready,
        "runtime_error": runtime_error,
        "device": service.status.device if runtime_ready else None,
        "serving": status == "AVAILABLE",
        "offline_evaluation": _offline_evaluation(entry.model_key),
        "metadata": entry.metadata_json,
    }


def _health_and_condition_entries(entry: ModelRegistryEntry, evaluation: dict | None) -> list[dict]:
    metadata = dict(entry.metadata_json or {})
    if entry.model_key == "health_gate":
        head, checkpoint, ready, version = "health", HEALTH_CHECKPOINT, service.status.health_gate == "ready", service.health_version
        legacy_key, arch = "health_gate_v2", "EfficientNet-B0"
        fallback_role = ("Legacy fallback. Still loaded and required before any analysis runs; it answers the "
                         "health question only when the v4 health head is not serving.")
    else:
        head, checkpoint, ready, version = "condition", CONDITION_CHECKPOINT, service.status.condition_classifier == "ready", service.condition_version
        legacy_key, arch = "condition_classifier_v2_1", "ConvNeXt-Tiny"
        fallback_role = "Legacy fallback. Used only when the v4 condition head is not serving."
    offline = _offline_evaluation(entry.model_key)
    if _v4_serves(head):
        return [
            _v4_entry(entry.model_key, entry.display_name, head, evaluation, metadata),
            _legacy_entry(legacy_key, f"{entry.display_name} {version} ({arch}) · legacy fallback", checkpoint, ready, version,
                          serving=False, offline=offline, metadata={}, role=fallback_role),
        ]
    return [_legacy_entry(entry.model_key, f"{entry.display_name} · {arch}", checkpoint, ready, version,
                          serving=True, offline=offline, metadata=metadata)]


@router.get("/models")
def model_registry(_admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    if runtime.is_vercel():
        service.load()  # serverless: models load lazily once per instance, exactly like /health/ready
    entries = db.scalars(select(ModelRegistryEntry).order_by(ModelRegistryEntry.display_name)).all()
    evaluation = _read_v4_evaluation()
    result = []
    for entry in entries:
        if entry.model_key in {"health_gate", "condition_classifier"}:
            result.extend(_health_and_condition_entries(entry, evaluation))
            if entry.model_key == "condition_classifier" and evaluation is not None:
                result.append(_v4_crop_entry(evaluation))
        else:
            result.append(_registry_entry(entry))
    if service.status.v4 != "ready" or not service.status.v4_heads:
        result.insert(0, _v4_status_entry(evaluation))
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
            "v4": service.status.v4,
            "v4_active_heads": list(service.status.v4_heads),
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
