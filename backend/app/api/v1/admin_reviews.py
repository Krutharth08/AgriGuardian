import mimetypes
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.schemas.feedback import FeedbackResponse, FeedbackReview
from backend.app.services.audit import write_audit
from backend.app.services import storage
from backend.app.services.notifications import notify_user
from database.models import Analysis, AnalysisFeedback, User


router = APIRouter(prefix="/admin/reviews", tags=["Admin Reviews"])


def require_admin(
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthenticatedUser:
    profile = db.get(User, user.id)
    if profile is None or profile.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required")
    return user


@router.get("/{feedback_id}/image")
def feedback_image(
    feedback_id: UUID,
    _admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """The analysed photo, so a reviewer labels what the farmer actually photographed (admins only)."""
    feedback = db.get(AnalysisFeedback, feedback_id)
    analysis = db.get(Analysis, feedback.analysis_id) if feedback else None
    if analysis is None or not analysis.image_path:
        raise HTTPException(status_code=404, detail="Image not found")
    path = Path(analysis.image_path)
    roots = [root.resolve() for root in storage.upload_roots().values()]
    if not any(path.resolve().is_relative_to(root) for root in roots):
        raise HTTPException(status_code=404, detail="Image not found")
    try:
        local = storage.ensure_local(path)
    except Exception:
        raise HTTPException(status_code=404, detail="Image not found") from None
    if not local.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    media_type = mimetypes.guess_type(local.name)[0] or "application/octet-stream"
    return FileResponse(local, media_type=media_type, headers={"Cache-Control": "no-store"})


@router.get("", response_model=list[FeedbackResponse])
def list_unreviewed_feedback(
    _admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return db.scalars(
        select(AnalysisFeedback).where(AnalysisFeedback.review_status == "UNREVIEWED").order_by(AnalysisFeedback.created_at)
    ).all()


@router.patch("/{feedback_id}", response_model=FeedbackResponse)
def review_feedback(
    feedback_id: UUID,
    review: FeedbackReview,
    admin: AuthenticatedUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    feedback = db.get(AnalysisFeedback, feedback_id)
    if feedback is None:
        raise HTTPException(status_code=404, detail="Feedback not found")
    if feedback.review_status != "UNREVIEWED":
        raise HTTPException(status_code=409, detail="Feedback has already been reviewed")
    feedback.review_status = review.decision
    feedback.reviewer_id = admin.id
    feedback.verified_condition = review.verified_condition.strip() if review.verified_condition else None
    feedback.verified_crop = review.verified_crop.strip() if review.verified_crop else None
    feedback.review_notes = review.review_notes
    feedback.reviewed_at = datetime.now(timezone.utc)
    feedback.updated_at = feedback.reviewed_at
    db.commit()
    db.refresh(feedback)
    write_audit(db, actor_id=admin.id, event_type="feedback.reviewed", resource_type="analysis_feedback", resource_id=feedback.id, details={"decision": feedback.review_status, "verified_condition": feedback.verified_condition,
                                                                                                                                             "verified_crop": feedback.verified_crop})
    notify_user(
        db,
        owner_id=feedback.owner_id,
        notification_type="FEEDBACK_REVIEWED",
        title="Your analysis feedback was reviewed",
        message=f"Review decision: {feedback.review_status.lower()}."
        + (f" Verified condition: {feedback.verified_condition}." if feedback.verified_condition else "")
        + (f" Verified crop: {feedback.verified_crop}." if feedback.verified_crop else ""),
        resource_type="analysis",
        resource_id=feedback.analysis_id,
    )
    db.commit()
    return feedback
