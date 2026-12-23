"""Agronomist Connect: a verified directory of agronomists farmers can call or message on WhatsApp.

- Any signed-in user (not an administrator) can create one listing for themselves, with their consent to show
  their phone number to signed-in farmers. Listings start PENDING and are hidden until an administrator verifies them.
- Farmers see only VERIFIED listings, nearest first when the farmer's location is known, else same district/state.
- Each contact tap is recorded (channel, urgent or not) for follow-up metrics; the call itself happens on the phone.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field as PField, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.rate_limit import enforce
from backend.app.core.roles import is_admin, problem
from backend.app.database import get_db
from backend.app.services.audit import write_audit
from backend.app.services.notifications import notify_user
from database.models import AgronomistProfile, User

router = APIRouter(prefix="/agronomists", tags=["Agronomist Connect"])
admin_router = APIRouter(prefix="/admin/agronomists", tags=["Agronomist Connect: Admin"])

KISAN_CALL_CENTRE = "1800-180-1551"
PHONE_PATTERN = re.compile(r"^\+?[0-9]{10,13}$")
CREDENTIAL_FIELDS = {"full_name", "qualification", "organisation", "credential_note"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def clean_phone(value: str | None) -> str | None:
    if value is None:
        return None
    digits = re.sub(r"[\s\-()]", "", value)
    if not digits:
        return None
    if not PHONE_PATTERN.match(digits):
        raise ValueError("Enter a phone number with 10 to 13 digits, optionally starting with +.")
    return digits


class AgronomistBody(BaseModel):
    full_name: str = PField(min_length=3, max_length=150)
    qualification: str = PField(min_length=2, max_length=200)
    organisation: str = PField(min_length=2, max_length=200)
    credential_note: str = PField(min_length=10, max_length=1000)
    phone: str
    whatsapp: str | None = None
    languages: list[str] = PField(min_length=1, max_length=12)
    crops: list[str] = PField(default_factory=list, max_length=30)
    district: str = PField(min_length=2, max_length=100)
    state: str = PField(min_length=2, max_length=100)
    latitude: float | None = PField(None, ge=-90, le=90)
    longitude: float | None = PField(None, ge=-180, le=180)
    available_hours: str = PField(min_length=3, max_length=200)
    consent_to_share_contact: bool

    @field_validator("phone")
    @classmethod
    def _phone(cls, value):
        cleaned = clean_phone(value)
        if cleaned is None:
            raise ValueError("Phone number is required.")
        return cleaned

    @field_validator("whatsapp")
    @classmethod
    def _whatsapp(cls, value):
        return clean_phone(value)

    @field_validator("languages", "crops")
    @classmethod
    def _items(cls, value):
        items = [item.strip()[:40] for item in value if item and item.strip()]
        return list(dict.fromkeys(items))

    @field_validator("consent_to_share_contact")
    @classmethod
    def _consent(cls, value):
        if not value:
            raise ValueError("Consent is required: farmers will see your phone and WhatsApp number.")
        return value


class VerifyBody(BaseModel):
    decision: str
    note: str = PField(min_length=5, max_length=1000)

    @field_validator("decision")
    @classmethod
    def _decision(cls, value):
        if value not in ("VERIFIED", "REJECTED", "SUSPENDED"):
            raise ValueError("decision must be VERIFIED, REJECTED or SUSPENDED")
        return value


class ContactBody(BaseModel):
    channel: str
    urgent: bool = False

    @field_validator("channel")
    @classmethod
    def _channel(cls, value):
        if value not in ("call", "whatsapp"):
            raise ValueError("channel must be call or whatsapp")
        return value


def own_view(profile: AgronomistProfile) -> dict:
    return {
        "id": str(profile.id), "full_name": profile.full_name, "qualification": profile.qualification,
        "organisation": profile.organisation, "credential_note": profile.credential_note, "phone": profile.phone,
        "whatsapp": profile.whatsapp, "languages": profile.languages, "crops": profile.crops, "district": profile.district,
        "state": profile.state, "latitude": profile.latitude, "longitude": profile.longitude,
        "available_hours": profile.available_hours, "consent_to_share_contact": profile.consent_to_share_contact,
        "verification_status": profile.verification_status, "verification_note": profile.verification_note,
        "verified_at": profile.verified_at.isoformat() if profile.verified_at else None,
        "created_at": profile.created_at.isoformat(), "updated_at": profile.updated_at.isoformat(),
    }


def public_view(profile: AgronomistProfile, distance_km: float | None) -> dict:
    """What a signed-in farmer sees. No exact location, no credential documents, no verification notes."""
    return {
        "id": str(profile.id), "full_name": profile.full_name, "qualification": profile.qualification,
        "organisation": profile.organisation, "phone": profile.phone, "whatsapp": profile.whatsapp,
        "languages": profile.languages, "crops": profile.crops, "district": profile.district, "state": profile.state,
        "available_hours": profile.available_hours,
        "distance_km": round(distance_km) if distance_km is not None else None,
        "verified_at": profile.verified_at.isoformat() if profile.verified_at else None,
    }


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def notify_admins(db: Session, profile: AgronomistProfile) -> None:
    for admin_id in db.scalars(select(User.id).where(User.role == "admin")).all():
        notify_user(db, owner_id=admin_id, notification_type="AGRONOMIST_VERIFICATION_REQUEST",
                    title="Agronomist listing to verify", message=f"{profile.full_name} ({profile.district}, {profile.state}) asked to be listed.",
                    resource_type="agronomist_profile", resource_id=profile.id)


def my_profile(db: Session, user_id) -> AgronomistProfile | None:
    return db.scalar(select(AgronomistProfile).where(AgronomistProfile.user_id == user_id))


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(body: AgronomistBody, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if is_admin(db, user.id):
        raise problem(403, "role_required", "Administrators cannot list themselves as agronomists.")
    if my_profile(db, user.id) is not None:
        raise problem(409, "profile_exists", "This account already has an agronomist listing.")
    enforce("registration", user.id)
    now = utcnow()
    profile = AgronomistProfile(user_id=user.id, verification_status="PENDING", created_at=now, updated_at=now,
                                **body.model_dump())
    db.add(profile)
    db.flush()
    write_audit(db, actor_id=user.id, event_type="agronomist.registered", resource_type="agronomist_profile",
                resource_id=profile.id, details={"district": body.district, "state": body.state})
    notify_admins(db, profile)
    db.commit()
    db.refresh(profile)
    return own_view(profile)


@router.get("/me")
def get_me(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    profile = my_profile(db, user.id)
    if profile is None:
        raise problem(404, "not_found", "No agronomist listing for this account.")
    return own_view(profile)


@router.put("/me")
def update_me(body: AgronomistBody, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    profile = my_profile(db, user.id)
    if profile is None:
        raise problem(404, "not_found", "No agronomist listing for this account.")
    if profile.verification_status == "SUSPENDED":
        raise problem(403, "profile_suspended", "This listing is suspended. Contact the administrator.")
    values = body.model_dump()
    credentials_changed = any(getattr(profile, key) != values[key] for key in CREDENTIAL_FIELDS)
    for key, value in values.items():
        setattr(profile, key, value)
    profile.updated_at = utcnow()
    if credentials_changed and profile.verification_status == "VERIFIED":
        profile.verification_status = "PENDING"
        profile.verification_note = "Name or credentials changed; waiting for verification again."
        notify_admins(db, profile)
    write_audit(db, actor_id=user.id, event_type="agronomist.updated", resource_type="agronomist_profile",
                resource_id=profile.id, details={"credentials_changed": credentials_changed})
    db.commit()
    db.refresh(profile)
    return own_view(profile)


@router.get("")
def list_agronomists(lat: float | None = Query(None, ge=-90, le=90), lon: float | None = Query(None, ge=-180, le=180),
                     state: str | None = Query(None, max_length=100), district: str | None = Query(None, max_length=100),
                     language: str | None = Query(None, max_length=40), limit: int = Query(20, ge=1, le=50),
                     user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(AgronomistProfile).where(AgronomistProfile.verification_status == "VERIFIED")).all()
    items = []
    for profile in rows:
        if language and language.lower() not in [item.lower() for item in profile.languages]:
            continue
        distance = None
        if lat is not None and lon is not None and profile.latitude is not None and profile.longitude is not None:
            distance = haversine_km(lat, lon, profile.latitude, profile.longitude)
        same_district = bool(district) and profile.district.lower() == district.lower()
        same_state = bool(state) and profile.state.lower() == state.lower()
        items.append((profile, distance, same_district, same_state))
    items.sort(key=lambda item: (not item[2], not item[3], item[1] if item[1] is not None else 1e9, item[0].full_name))
    return {"items": [public_view(profile, distance) for profile, distance, _, _ in items[:limit]],
            "kisan_call_centre": KISAN_CALL_CENTRE, "total_verified": len(rows)}


@router.post("/{profile_id}/contact", status_code=status.HTTP_204_NO_CONTENT)
def record_contact(profile_id: UUID, body: ContactBody, user: AuthenticatedUser = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    enforce("agronomist_contact", user.id)
    profile = db.get(AgronomistProfile, profile_id)
    if profile is None or profile.verification_status != "VERIFIED":
        raise problem(404, "not_found", "Agronomist not found.")
    write_audit(db, actor_id=user.id, event_type="agronomist.contacted", resource_type="agronomist_profile",
                resource_id=profile.id, details={"channel": body.channel, "urgent": body.urgent})
    db.commit()


@admin_router.get("")
def admin_list(status_filter: str | None = Query(None, alias="status"), user: AuthenticatedUser = Depends(get_current_user),
               db: Session = Depends(get_db)):
    if not is_admin(db, user.id):
        raise problem(403, "role_required", "Administrator access required.")
    query = select(AgronomistProfile).order_by(AgronomistProfile.created_at.desc())
    if status_filter:
        query = query.where(AgronomistProfile.verification_status == status_filter)
    return {"items": [own_view(profile) for profile in db.scalars(query).all()]}


@admin_router.post("/{profile_id}/verification")
def admin_verify(profile_id: UUID, body: VerifyBody, user: AuthenticatedUser = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    if not is_admin(db, user.id):
        raise problem(403, "role_required", "Administrator access required.")
    profile = db.get(AgronomistProfile, profile_id)
    if profile is None:
        raise problem(404, "not_found", "Agronomist listing not found.")
    now = utcnow()
    profile.verification_status = body.decision
    profile.verification_note = body.note
    profile.verified_by = user.id if body.decision == "VERIFIED" else profile.verified_by
    profile.verified_at = now if body.decision == "VERIFIED" else profile.verified_at
    profile.updated_at = now
    write_audit(db, actor_id=user.id, event_type=f"agronomist.{body.decision.lower()}", resource_type="agronomist_profile",
                resource_id=profile.id, details={"note": body.note})
    notify_user(db, owner_id=profile.user_id, notification_type="AGRONOMIST_VERIFICATION_RESULT",
                title="Your agronomist listing", message=f"Status: {body.decision.title()}. {body.note}",
                resource_type="agronomist_profile", resource_id=profile.id)
    db.commit()
    db.refresh(profile)
    return own_view(profile)
