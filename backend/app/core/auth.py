from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database import get_db
from database.config import settings
from database.models import User


bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthenticatedUser:
    id: UUID
    email: str | None
    phone: str | None
    name: str | None
    profile_photo_url: str | None


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY.",
        )

    try:
        response = httpx.get(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/user",
            headers={
                "apikey": settings.supabase_anon_key,
                "Authorization": f"Bearer {credentials.credentials}",
            },
            timeout=5.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication provider is unavailable.",
        ) from exc

    if response.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session is invalid or expired. Sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = response.json()
        user_id = UUID(payload["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication provider returned an invalid user.",
        ) from exc

    metadata = payload.get("user_metadata") or {}
    email = payload.get("email")
    phone = payload.get("phone")
    name = metadata.get("full_name") or metadata.get("name")
    photo = metadata.get("avatar_url") or metadata.get("picture")
    now = datetime.now(timezone.utc)
    user = db.get(User, user_id)
    if user is None:
        user = User(
            id=user_id,
            email=email,
            phone=phone,
            name=name,
            profile_photo_url=photo,
            language="en",
            role="farmer",
            created_at=now,
            updated_at=now,
        )
        db.add(user)
        try:
            db.commit()
        except IntegrityError:
            # A first sign-in sends several requests at once; another request created the same user row
            # first. Use that row instead of failing this request.
            db.rollback()
            user = db.get(User, user_id)
            if user is None:
                raise
            _refresh_user(db, user, email, phone, name, photo, now)
    else:
        _refresh_user(db, user, email, phone, name, photo, now)

    return AuthenticatedUser(user_id, email, phone, user.name, user.profile_photo_url)


def _refresh_user(db: Session, user: User, email, phone, name, photo, now: datetime) -> None:
    user.email = email
    user.phone = phone
    user.name = user.name or name
    user.profile_photo_url = photo or user.profile_photo_url
    user.updated_at = now
    db.commit()
