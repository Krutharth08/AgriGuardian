"""Agro-chemical store profile, stock and offers (spec §E.4)."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.v1.orders import Viewer, order_view
from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.rate_limit import enforce
from backend.app.core.roles import StoreContext, problem, require_store
from backend.app.database import get_db
from backend.app.schemas.drone import DeclineRequest, StockUpdate, StoreRegister, StoreUpdate
from backend.app.services import orders as order_service
from backend.app.services import store_matching
from backend.app.services.audit import write_audit
from backend.app.services.notifications import notify_user
from backend.app.services.treatment_kb import dose_text, estimated_quantity, kb
from backend.app.services.treatment_reviews import refresh_kb
from database.models import Farm, Field, OperatorProfile, OrderOffer, StoreProfile, StoreStock, TreatmentOrder, User


router = APIRouter(prefix="/stores", tags=["Drone: Stores"])
LICENCE_FIELDS = {"licence_number", "licence_issuing_authority", "licence_valid_until", "location"}


def store_view(profile: StoreProfile) -> dict:
    lon, lat = profile.location["coordinates"][:2]
    return {
        "id": str(profile.id), "business_name": profile.business_name, "licence_number": profile.licence_number,
        "licence_issuing_authority": profile.licence_issuing_authority, "licence_valid_until": profile.licence_valid_until.isoformat(),
        "contact_phone": profile.contact_phone, "address": profile.address, "district": profile.district, "state": profile.state,
        "location": {"lat": lat, "lon": lon}, "service_radius_km": profile.service_radius_km,
        "verification_status": profile.verification_status, "verification_note": profile.verification_note,
        "verified_at": profile.verified_at.isoformat() if profile.verified_at else None,
        "suspended_at": profile.suspended_at.isoformat() if profile.suspended_at else None,
        "created_at": profile.created_at.isoformat(), "updated_at": profile.updated_at.isoformat(),
    }


def notify_admins(db: Session, title: str, message: str, resource_type: str, resource_id) -> None:
    for admin_id in db.scalars(select(User.id).where(User.role == "admin")).all():
        notify_user(db, owner_id=admin_id, notification_type="DRONE_VERIFICATION_REQUEST", title=title, message=message,
                    resource_type=resource_type, resource_id=resource_id)


def ensure_can_register(db: Session, user_id: UUID) -> None:
    record = db.get(User, user_id)
    if record is not None and record.role == "admin":
        raise problem(403, "role_required", "Administrators cannot register a store or operator profile.")
    if db.scalar(select(StoreProfile.id).where(StoreProfile.user_id == user_id)) is not None or \
            db.scalar(select(OperatorProfile.id).where(OperatorProfile.user_id == user_id)) is not None:
        raise problem(409, "profile_exists", "This account already has a store or operator profile.")


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_store(body: StoreRegister, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    ensure_can_register(db, user.id)
    enforce("registration", user.id)
    now = order_service.utcnow()
    profile = StoreProfile(
        user_id=user.id, business_name=body.business_name, licence_number=body.licence_number,
        licence_issuing_authority=body.licence_issuing_authority, licence_valid_until=body.licence_valid_until,
        contact_phone=body.contact_phone, address=body.address, district=body.district, state=body.state,
        location=body.location.geojson(), service_radius_km=body.service_radius_km, verification_status="PENDING",
        created_at=now, updated_at=now,
    )
    db.add(profile)
    db.flush()
    write_audit(db, actor_id=user.id, event_type="store.registered", resource_type="store_profile", resource_id=profile.id,
                details={"district": body.district, "state": body.state})
    notify_admins(db, "Store verification requested", "A new store profile is waiting for verification.", "store_profile", profile.id)
    db.commit()
    db.refresh(profile)
    return store_view(profile)


@router.get("/me")
def get_my_store(ctx: StoreContext = Depends(require_store(verified=False))):
    return store_view(ctx.profile)


@router.patch("/me")
def update_my_store(body: StoreUpdate, ctx: StoreContext = Depends(require_store(verified=False)), db: Session = Depends(get_db)):
    profile = db.get(StoreProfile, ctx.profile.id)
    changes = body.model_dump(exclude_unset=True)
    for name, value in changes.items():
        if value is None:
            raise HTTPException(status_code=422, detail=f"{name} cannot be null")
    now = order_service.utcnow()
    reverify = False
    for name, value in changes.items():
        if name == "location":
            value = body.location.geojson()
            if value != profile.location:
                reverify = True
        elif name in LICENCE_FIELDS and value != getattr(profile, name):
            reverify = True
        setattr(profile, name, value)
    profile.updated_at = now
    if reverify and profile.verification_status != "PENDING":
        profile.verification_status = "PENDING"
        profile.verified_by = None
        profile.verified_at = None
        store_matching.withdraw_party_offers(db, party="store", profile_id=profile.id, now=now, actor_id=ctx.user.id,
                                             reason="store profile changed; re-verification required")
        notify_admins(db, "Store re-verification requested", "A store changed its licence or location details.", "store_profile", profile.id)
    write_audit(db, actor_id=ctx.user.id, event_type="store.updated", resource_type="store_profile", resource_id=profile.id,
                details={"fields": sorted(changes), "reverification": reverify})
    db.commit()
    db.refresh(profile)
    return store_view(profile)


@router.get("/me/stock")
def get_my_stock(ctx: StoreContext = Depends(require_store(verified=False)), db: Session = Depends(get_db)):
    rows = db.scalars(select(StoreStock).where(StoreStock.store_id == ctx.profile.id).order_by(StoreStock.product_key)).all()
    return [{"product_key": r.product_key, "in_stock": r.in_stock, "updated_at": r.updated_at.isoformat()} for r in rows]


@router.put("/me/stock")
def put_my_stock(body: StockUpdate, ctx: StoreContext = Depends(require_store(verified=False)), db: Session = Depends(get_db)):
    refresh_kb(db)
    keys = [item.product_key for item in body.items]
    if len(keys) != len(set(keys)):
        raise HTTPException(status_code=422, detail="Duplicate product_key in items")
    unknown = sorted(key for key in keys if kb.get(key) is None or kb.get(key).data["type"] != "chemical")
    if unknown:
        raise HTTPException(status_code=422, detail={"code": "unknown_product", "message": "Only verified chemical KB products can be stocked.",
                                                     "product_keys": unknown[:20]})
    now = order_service.utcnow()
    existing = {r.product_key: r for r in db.scalars(select(StoreStock).where(StoreStock.store_id == ctx.profile.id)).all()}
    for key, row in existing.items():
        if key not in keys:
            db.delete(row)
    for item in body.items:
        row = existing.get(item.product_key)
        if row is None:
            db.add(StoreStock(store_id=ctx.profile.id, product_key=item.product_key, in_stock=item.in_stock, updated_at=now))
        elif row.in_stock != item.in_stock:
            row.in_stock = item.in_stock
            row.updated_at = now
    write_audit(db, actor_id=ctx.user.id, event_type="stock.updated", resource_type="store_profile", resource_id=ctx.profile.id,
                details={"items": len(keys), "in_stock": sum(1 for i in body.items if i.in_stock)})
    db.commit()
    return get_my_stock(ctx, db)


# ------------------------------------------------------------------ offers (redacted until accepted)
def offer_summary(db: Session, offer: OrderOffer, order: TreatmentOrder) -> dict:
    """Pre-acceptance view: district, rounded distance, area, product, estimated quantity. No identity or coordinates."""
    field = db.get(Field, order.field_id)
    farm = db.get(Farm, field.farm_id) if field else None
    entry = (order.recommendation_snapshot or {}).get("entry") or {}
    product = entry.get("product") or {}
    label_dose = entry.get("label_dose")
    return {
        "offer_id": str(offer.id),
        "order_id": str(order.id),
        "status": offer.status,
        "expires_at": offer.expires_at.isoformat(),
        "distance_km": int(round(offer.distance_m / 1000.0)),
        "district": farm.district if farm else None,
        "crop_name": order.crop_name,
        "target_condition": order.target_condition,
        "product": {"product_key": order.product_key, "active_ingredient": product.get("active_ingredient"),
                    "formulation": product.get("formulation"), "trade_name": product.get("trade_name"),
                    "label_dose": label_dose, "dose_text": dose_text(label_dose) if label_dose else None},
        "estimated_quantity": estimated_quantity(label_dose, order.field_area_ha) if label_dose else None,
        "field_area_ha": round(order.field_area_ha, 2),
    }


def list_offers(db: Session, *, party: str, profile_id: UUID, status_filter: str | None, before: datetime | None) -> list[dict]:
    store_matching.refresh_due_for_party(db, party=party, profile_id=profile_id)
    column = OrderOffer.store_id if party == "store" else OrderOffer.operator_id
    statement = select(OrderOffer).where(column == profile_id)
    if status_filter:
        statement = statement.where(OrderOffer.status == status_filter)
    if before is not None:
        statement = statement.where(OrderOffer.offered_at < before)
    offers = db.scalars(statement.order_by(OrderOffer.offered_at.desc()).limit(100)).all()
    return [offer_summary(db, offer, db.get(TreatmentOrder, offer.order_id)) for offer in offers]


def respond_to_offer(db: Session, *, party: str, profile_id: UUID, offer_id: UUID, actor_id: UUID):
    """Lock the order, expire due offers, and return (order, offer) if this offer is still OFFERED to this party."""
    column = OrderOffer.store_id if party == "store" else OrderOffer.operator_id
    offer = db.scalar(select(OrderOffer).where(OrderOffer.id == offer_id, column == profile_id))
    if offer is None:
        raise HTTPException(status_code=404, detail="Offer not found")
    enforce("offer_response", actor_id)
    now = order_service.utcnow()
    order = order_service.lock_order(db, offer.order_id)
    expired = store_matching.expire_due_offers(db, order, now)
    db.flush()
    db.refresh(offer)
    if offer.status != "OFFERED" or offer.expires_at <= now:
        if expired:
            db.commit()
        else:
            db.rollback()
        raise problem(409, "offer_expired", "This offer has expired or is no longer open.")
    awaiting = "AWAITING_STORE" if party == "store" else "AWAITING_OPERATOR"
    if order.status != awaiting:
        db.rollback()
        raise problem(409, "offer_expired", "This order is no longer waiting for a response.")
    return order, offer, now


@router.get("/me/offers")
def my_store_offers(status_filter: str | None = Query("OFFERED", alias="status"), before: datetime | None = None,
                    ctx: StoreContext = Depends(require_store(verified=True)), db: Session = Depends(get_db)):
    return list_offers(db, party="store", profile_id=ctx.profile.id, status_filter=status_filter, before=before)


@router.post("/me/offers/{offer_id}/accept")
def accept_store_offer(offer_id: UUID, ctx: StoreContext = Depends(require_store(verified=True)), db: Session = Depends(get_db)):
    order, offer, now = respond_to_offer(db, party="store", profile_id=ctx.profile.id, offer_id=offer_id, actor_id=ctx.user.id)
    profile = db.get(StoreProfile, ctx.profile.id)
    if profile.licence_valid_until < now.date():
        db.rollback()
        raise problem(409, "licence_expired", "Your selling licence has expired. Update it and get it re-verified.")
    offer.status = "ACCEPTED"
    offer.responded_at = now
    order.store_id = profile.id
    write_audit(db, actor_id=ctx.user.id, event_type="offer.accepted", resource_type="order_offer", resource_id=offer.id,
                details={"order_id": str(order.id), "party_type": "store"})
    order_service.transition(db, order, "AWAITING_OPERATOR", ctx.user.id, "store", now=now)
    store_matching.offer_next(db, order, "operator", now)
    db.commit()
    return order_view(db, order, Viewer(user_id=ctx.user.id, roles={"store"}, store=profile))


@router.post("/me/offers/{offer_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
def decline_store_offer(offer_id: UUID, body: DeclineRequest | None = None, ctx: StoreContext = Depends(require_store(verified=True)),
                        db: Session = Depends(get_db)):
    order, offer, now = respond_to_offer(db, party="store", profile_id=ctx.profile.id, offer_id=offer_id, actor_id=ctx.user.id)
    offer.status = "DECLINED"
    offer.responded_at = now
    offer.decline_reason = (body.reason if body else None) or None
    write_audit(db, actor_id=ctx.user.id, event_type="offer.declined", resource_type="order_offer", resource_id=offer.id,
                details={"order_id": str(order.id), "party_type": "store"})
    store_matching.offer_next(db, order, "store", now)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
