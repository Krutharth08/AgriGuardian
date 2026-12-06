from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.orm import Session

from database.models import UserNotification


def notify_user(
    db: Session,
    *,
    owner_id: UUID,
    notification_type: str,
    title: str,
    message: str,
    resource_type: str | None = None,
    resource_id: str | UUID | None = None,
) -> UserNotification:
    notification = UserNotification(
        owner_id=owner_id,
        notification_type=notification_type,
        title=title,
        message=message,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        created_at=datetime.now(timezone.utc),
    )
    db.add(notification)
    return notification
