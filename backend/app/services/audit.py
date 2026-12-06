from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.orm import Session

from database.models import AuditLog


def write_audit(
    db: Session,
    *,
    actor_id: UUID | None,
    event_type: str,
    resource_type: str,
    resource_id: str | UUID | None = None,
    details: dict | None = None,
) -> AuditLog:
    record = AuditLog(
        actor_id=actor_id,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        details=details or {},
        created_at=datetime.now(timezone.utc),
    )
    db.add(record)
    return record
