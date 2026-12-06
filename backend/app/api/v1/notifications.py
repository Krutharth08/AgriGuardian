from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.schemas.notification import NotificationResponse
from database.models import UserNotification


router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=list[NotificationResponse])
def list_notifications(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.scalars(select(UserNotification).where(UserNotification.owner_id == user.id).order_by(UserNotification.created_at.desc()).limit(100)).all()


@router.patch("/{notification_id}/read", response_model=NotificationResponse)
def mark_notification_read(notification_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    notification = db.scalar(select(UserNotification).where(UserNotification.id == notification_id, UserNotification.owner_id == user.id))
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    notification.read_at = notification.read_at or datetime.now(timezone.utc)
    db.commit()
    db.refresh(notification)
    return notification
