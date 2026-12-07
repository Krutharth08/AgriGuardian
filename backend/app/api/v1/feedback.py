from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.schemas.feedback import FeedbackCreate, FeedbackResponse
from backend.app.services.audit import write_audit
from database.models import Analysis, AnalysisFeedback


router = APIRouter(prefix="/feedback", tags=["Feedback"])


@router.post("", response_model=FeedbackResponse, status_code=status.HTTP_201_CREATED)
def submit_feedback(
    payload: FeedbackCreate,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    analysis = db.scalar(select(Analysis).where(Analysis.id == payload.analysis_id, Analysis.owner_id == user.id))
    if analysis is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    if analysis.status != "completed":
        # Feedback becomes a candidate review label; only real model outputs qualify.
        raise HTTPException(status_code=409, detail="Feedback can only be given on a completed analysis")
    if db.scalar(select(AnalysisFeedback.id).where(AnalysisFeedback.analysis_id == analysis.id)):
        raise HTTPException(status_code=409, detail="Feedback has already been submitted for this analysis")
    now = datetime.now(timezone.utc)
    feedback = AnalysisFeedback(
        analysis_id=analysis.id,
        owner_id=user.id,
        verdict=payload.verdict,
        expected_condition=payload.expected_condition.strip() if payload.expected_condition else None,
        expected_crop=payload.expected_crop.strip() if payload.expected_crop else None,
        training_consent=payload.training_consent,
        notes=payload.notes,
        review_status="UNREVIEWED",
        created_at=now,
        updated_at=now,
    )
    db.add(feedback)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Feedback has already been submitted for this analysis") from exc
    db.refresh(feedback)
    write_audit(db, actor_id=user.id, event_type="feedback.submitted", resource_type="analysis_feedback", resource_id=feedback.id, details={"verdict": feedback.verdict})
    db.commit()
    return feedback


@router.get("", response_model=list[FeedbackResponse])
def list_feedback(
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return db.scalars(
        select(AnalysisFeedback).where(AnalysisFeedback.owner_id == user.id).order_by(AnalysisFeedback.created_at.desc())
    ).all()
