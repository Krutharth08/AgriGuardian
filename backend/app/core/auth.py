import base64
import hashlib
import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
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

# Verified Supabase sessions are remembered briefly so each API call does not wait for a round trip to
# /auth/v1/user. An entry lives at most TOKEN_CACHE_TTL_SECONDS and never past the token's own `exp`, so a
# signed-out or revoked session stops working within a minute at most.
TOKEN_CACHE_TTL_SECONDS = 60.0
TOKEN_CACHE_MAX_ENTRIES = 1000
# The users row mirrors the Supabase profile; rewrite it only when something changed or it is this old.
PROFILE_REFRESH_INTERVAL = timedelta(hours=1)


@dataclass(frozen=True)
class AuthenticatedUser:
    id: UUID
    email: str | None
    phone: str | None
    name: str | None
    profile_photo_url: str | None


class _TokenCache:
    """Thread-safe, size-bounded map sha256(token) -> (expires_at monotonic, Supabase user payload).

    Only the digest of a token is kept, never the token itself."""

    def __init__(self, max_entries: int = TOKEN_CACHE_MAX_ENTRIES) -> None:
        self._max_entries = max_entries
        self._entries: OrderedDict[str, tuple[float, dict]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> dict | None:
        now = time.monotonic()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None
            if item[0] <= now:
                del self._entries[key]
                return None
            return item[1]

    def put(self, key: str, payload: dict, ttl: float) -> None:
        if ttl <= 0:
            return
        with self._lock:
            self._entries.pop(key, None)
            self._entries[key] = (time.monotonic() + ttl, payload)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)  # oldest insertion first

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


_token_cache = _TokenCache()


def reset_token_cache() -> None:
    """Forget every cached session (tests, or after changing the auth configuration)."""
    _token_cache.clear()


def _token_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _unverified_exp(token: str) -> float | None:
    """The JWT `exp` claim, read WITHOUT checking the signature. Used only to shorten the cache lifetime; the
    token itself is always verified by Supabase before it is cached."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        exp = claims.get("exp") if isinstance(claims, dict) else None
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            return None
        return float(exp)
    except (IndexError, ValueError, TypeError, UnicodeDecodeError):
        return None


def _cache_ttl(token: str) -> float:
    exp = _unverified_exp(token)
    if exp is None:
        return TOKEN_CACHE_TTL_SECONDS
    return min(TOKEN_CACHE_TTL_SECONDS, exp - time.time())


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def _verify_with_supabase(token: str) -> dict:
    try:
        response = httpx.get(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/user",
            headers={
                "apikey": settings.supabase_anon_key,
                "Authorization": f"Bearer {token}",
            },
            timeout=5.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication provider is unavailable.",
        ) from exc

    if response.status_code >= 500 or response.status_code == 429:
        # The provider failed, not the session: do not tell the user their sign-in is invalid.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication provider is unavailable.",
        )
    if response.status_code != 200:
        raise _unauthorized("Your session is invalid or expired. Sign in again.")

    try:
        payload = response.json()
        UUID(payload["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication provider returned an invalid user.",
        ) from exc
    return payload


def _supabase_user(token: str) -> dict:
    key = _token_key(token)
    payload = _token_cache.get(key)
    if payload is None:
        if _cache_ttl(token) <= 0:
            # Past its own expiry: Supabase would refuse it; skip the round trip.
            raise _unauthorized("Your session is invalid or expired. Sign in again.")
        payload = _verify_with_supabase(token)
        _token_cache.put(key, payload, _cache_ttl(token))
    return payload


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Sign in to continue.")
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY.",
        )

    payload = _supabase_user(credentials.credentials)
    user_id = UUID(payload["id"])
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


def _is_stale(updated_at, now: datetime) -> bool:
    if not isinstance(updated_at, datetime):
        return True
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    return now - updated_at >= PROFILE_REFRESH_INTERVAL


def _refresh_user(db: Session, user: User, email, phone, name, photo, now: datetime) -> None:
    """Mirror the Supabase profile into users, writing only when a field changed or the row is over an hour old."""
    new_values = {
        "email": email,
        "phone": phone,
        "name": user.name or name,
        "profile_photo_url": photo or user.profile_photo_url,
    }
    changed = any(getattr(user, field) != value for field, value in new_values.items())
    if not changed and not _is_stale(user.updated_at, now):
        return
    for field, value in new_values.items():
        setattr(user, field, value)
    user.updated_at = now
    db.commit()
