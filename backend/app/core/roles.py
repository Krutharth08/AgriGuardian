"""Capability guards for the store and operator roles (spec §B).

Authorisation is based on the profile row, not only on users.role:
- no profile                         -> 403 {"code": "role_required"}
- profile not VERIFIED, or suspended -> 403 {"code": "profile_not_verified"} (when verified=True)
"""
from dataclasses import dataclass
from datetime import date

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from database.models import OperatorProfile, StoreProfile, User


def problem(status_code: int, code: str, message: str) -> HTTPException:
    """HTTPException whose detail follows the drone API error shape {"code", "message"}."""
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


@dataclass(frozen=True)
class StoreContext:
    user: AuthenticatedUser
    profile: StoreProfile


@dataclass(frozen=True)
class OperatorContext:
    user: AuthenticatedUser
    profile: OperatorProfile


def is_admin(db: Session, user_id) -> bool:
    record = db.get(User, user_id)
    return record is not None and record.role == "admin"


def profile_is_active(profile) -> bool:
    return profile.verification_status == "VERIFIED" and profile.suspended_at is None


def operator_credentials_valid(profile: OperatorProfile, today: date | None = None) -> bool:
    return profile_is_active(profile) and profile.rpc_valid_until >= (today or date.today())


def require_store(verified: bool = True):
    def dependency(
        user: AuthenticatedUser = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> StoreContext:
        profile = db.scalar(select(StoreProfile).where(StoreProfile.user_id == user.id))
        if profile is None:
            raise problem(status.HTTP_403_FORBIDDEN, "role_required", "A store profile is required for this action.")
        if verified and not profile_is_active(profile):
            raise problem(status.HTTP_403_FORBIDDEN, "profile_not_verified", "Your store profile is not verified or is suspended.")
        return StoreContext(user=user, profile=profile)

    return dependency


def require_operator(verified: bool = True):
    def dependency(
        user: AuthenticatedUser = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> OperatorContext:
        profile = db.scalar(select(OperatorProfile).where(OperatorProfile.user_id == user.id))
        if profile is None:
            raise problem(status.HTTP_403_FORBIDDEN, "role_required", "An operator profile is required for this action.")
        if verified and not profile_is_active(profile):
            raise problem(status.HTTP_403_FORBIDDEN, "profile_not_verified", "Your operator profile is not verified or is suspended.")
        return OperatorContext(user=user, profile=profile)

    return dependency
