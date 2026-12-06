from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.services.audit import write_audit


router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/session", status_code=204)
def record_session_start(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    write_audit(db, actor_id=user.id, event_type="auth.session_started", resource_type="user", resource_id=user.id)
    db.commit()


@router.post("/logout", status_code=204)
def record_logout(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    write_audit(db, actor_id=user.id, event_type="auth.logout_requested", resource_type="user", resource_id=user.id)
    db.commit()
