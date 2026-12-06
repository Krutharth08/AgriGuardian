from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.schemas.user import PreferencesResponse, PreferencesUpdate, UserResponse, UserUpdate
from backend.app.services.audit import write_audit
from database.models import User


router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=UserResponse)
def get_profile(
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return db.get(User, user.id)


@router.patch("/me", response_model=UserResponse)
def update_profile(
    changes: UserUpdate,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    profile = db.get(User, user.id)
    for field, value in changes.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    profile.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(profile)
    write_audit(db, actor_id=user.id, event_type="profile.updated", resource_type="user", resource_id=user.id, details={"fields": list(changes.model_fields_set)})
    db.commit()
    return profile


@router.get("/me/preferences", response_model=PreferencesResponse)
def get_preferences(
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    profile = db.get(User, user.id)
    return {"weather_alerts_enabled": bool(profile.weather_alerts_enabled)}


@router.patch("/me/preferences", response_model=PreferencesResponse)
def update_preferences(
    changes: PreferencesUpdate,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    profile = db.get(User, user.id)
    if changes.weather_alerts_enabled is not None and changes.weather_alerts_enabled != profile.weather_alerts_enabled:
        profile.weather_alerts_enabled = changes.weather_alerts_enabled
        profile.updated_at = datetime.now(timezone.utc)
        write_audit(db, actor_id=user.id, event_type="preferences.updated", resource_type="user", resource_id=user.id,
                    details={"weather_alerts_enabled": changes.weather_alerts_enabled})
        db.commit()
    return {"weather_alerts_enabled": bool(profile.weather_alerts_enabled)}
