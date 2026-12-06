"""Licensed drone operators, their drones and operator offers (spec §E.5)."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.api.v1.orders import Viewer, order_view
from backend.app.api.v1.stores import ensure_can_register, list_offers, notify_admins, respond_to_offer
from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.rate_limit import enforce
from backend.app.core.roles import OperatorContext, operator_credentials_valid, problem, profile_is_active, require_operator
from backend.app.database import get_db
from backend.app.schemas.drone import DeclineRequest, DroneCreate, DroneUpdate, OperatorAccept, OperatorRegister, OperatorUpdate, _check_actuator
from backend.app.services import orders as order_service
from backend.app.services import store_matching
from backend.app.services.audit import write_audit
from database.models import Drone, OperatorProfile


router = APIRouter(prefix="/operators", tags=["Drone: Operators"])
RPC_FIELDS = {"rpc_number", "rpc_category", "rpc_valid_until", "rpto_name", "base_location"}
DRONE_REVERIFY_FIELDS = {"uin", "type_certificate_number", "autopilot"}


def operator_view(profile: OperatorProfile) -> dict:
    lon, lat = profile.base_location["coordinates"][:2]
    return {
        "id": str(profile.id), "full_name": profile.full_name, "rpc_number": profile.rpc_number, "rpc_category": profile.rpc_category,
        "rpc_valid_until": profile.rpc_valid_until.isoformat(), "rpto_name": profile.rpto_name, "contact_phone": profile.contact_phone,
        "base_location": {"lat": lat, "lon": lon}, "service_radius_km": profile.service_radius_km,
        "verification_status": profile.verification_status, "verification_note": profile.verification_note,
        "verified_at": profile.verified_at.isoformat() if profile.verified_at else None,
        "suspended_at": profile.suspended_at.isoformat() if profile.suspended_at else None,
        "created_at": profile.created_at.isoformat(), "updated_at": profile.updated_at.isoformat(),
    }


def drone_view(drone: Drone) -> dict:
    return {
        "id": str(drone.id), "uin": drone.uin, "make_model": drone.make_model, "type_certificate_number": drone.type_certificate_number,
        "autopilot": drone.autopilot, "tank_capacity_l": drone.tank_capacity_l, "spray_swath_m": drone.spray_swath_m,
        "max_flow_l_per_min": drone.max_flow_l_per_min, "spray_actuator": drone.spray_actuator, "camera": drone.camera,
        "verification_status": drone.verification_status, "verification_note": drone.verification_note,
        "verified_at": drone.verified_at.isoformat() if drone.verified_at else None,
        "suspended_at": drone.suspended_at.isoformat() if drone.suspended_at else None,
        "created_at": drone.created_at.isoformat(), "updated_at": drone.updated_at.isoformat(),
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_operator(body: OperatorRegister, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    ensure_can_register(db, user.id)
    enforce("registration", user.id)
    now = order_service.utcnow()
    profile = OperatorProfile(
        user_id=user.id, full_name=body.full_name, rpc_number=body.rpc_number, rpc_category=body.rpc_category or None,
        rpc_valid_until=body.rpc_valid_until, rpto_name=body.rpto_name or None, contact_phone=body.contact_phone,
        base_location=body.base_location.geojson(), service_radius_km=body.service_radius_km, verification_status="PENDING",
        created_at=now, updated_at=now,
    )
    db.add(profile)
    db.flush()
    write_audit(db, actor_id=user.id, event_type="operator.registered", resource_type="operator_profile", resource_id=profile.id, details={})
    notify_admins(db, "Operator verification requested", "A new drone operator profile is waiting for verification.", "operator_profile", profile.id)
    db.commit()
    db.refresh(profile)
    return operator_view(profile)


@router.get("/me")
def get_me(ctx: OperatorContext = Depends(require_operator(verified=False))):
    return operator_view(ctx.profile)


@router.patch("/me")
def update_me(body: OperatorUpdate, ctx: OperatorContext = Depends(require_operator(verified=False)), db: Session = Depends(get_db)):
    profile = db.get(OperatorProfile, ctx.profile.id)
    changes = body.model_dump(exclude_unset=True)
    for name in ("full_name", "rpc_number", "rpc_valid_until", "contact_phone", "base_location", "service_radius_km"):
        if name in changes and changes[name] is None:
            raise HTTPException(status_code=422, detail=f"{name} cannot be null")
    now = order_service.utcnow()
    reverify = False
    for name, value in changes.items():
        if name == "base_location":
            value = body.base_location.geojson()
        if name in RPC_FIELDS and value != getattr(profile, name):
            reverify = True
        setattr(profile, name, value)
    profile.updated_at = now
    if reverify and profile.verification_status != "PENDING":
        profile.verification_status = "PENDING"
        profile.verified_by = None
        profile.verified_at = None
        store_matching.withdraw_party_offers(db, party="operator", profile_id=profile.id, now=now, actor_id=ctx.user.id,
                                             reason="operator profile changed; re-verification required")
        notify_admins(db, "Operator re-verification requested", "An operator changed RPC or base details.", "operator_profile", profile.id)
    write_audit(db, actor_id=ctx.user.id, event_type="operator.updated", resource_type="operator_profile", resource_id=profile.id,
                details={"fields": sorted(changes), "reverification": reverify})
    db.commit()
    db.refresh(profile)
    return operator_view(profile)


@router.post("/me/drones", status_code=status.HTTP_201_CREATED)
def register_drone(body: DroneCreate, ctx: OperatorContext = Depends(require_operator(verified=False)), db: Session = Depends(get_db)):
    if db.scalar(select(Drone.id).where(Drone.uin == body.uin)) is not None:
        raise problem(409, "uin_exists", "A drone with this UIN is already registered.")
    enforce("drone_registration", ctx.user.id)  # S-08: every registration notifies all admins
    now = order_service.utcnow()
    drone = Drone(
        operator_id=ctx.profile.id, uin=body.uin, make_model=body.make_model, type_certificate_number=body.type_certificate_number or None,
        autopilot=body.autopilot, tank_capacity_l=body.tank_capacity_l, spray_swath_m=body.spray_swath_m,
        max_flow_l_per_min=body.max_flow_l_per_min, spray_actuator=body.spray_actuator.model_dump(),
        camera=body.camera.model_dump() if body.camera else None, verification_status="PENDING", created_at=now, updated_at=now,
    )
    db.add(drone)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise problem(409, "uin_exists", "A drone with this UIN is already registered.")
    write_audit(db, actor_id=ctx.user.id, event_type="drone.registered", resource_type="drone", resource_id=drone.id,
                details={"autopilot": drone.autopilot})
    notify_admins(db, "Drone verification requested", "A new drone is waiting for verification.", "drone", drone.id)
    db.commit()
    db.refresh(drone)
    return drone_view(drone)


@router.get("/me/drones")
def list_drones(ctx: OperatorContext = Depends(require_operator(verified=False)), db: Session = Depends(get_db)):
    drones = db.scalars(select(Drone).where(Drone.operator_id == ctx.profile.id).order_by(Drone.created_at.desc()).limit(100)).all()
    return [drone_view(d) for d in drones]


@router.patch("/me/drones/{drone_id}")
def update_drone(drone_id: UUID, body: DroneUpdate, ctx: OperatorContext = Depends(require_operator(verified=False)),
                 db: Session = Depends(get_db)):
    drone = db.scalar(select(Drone).where(Drone.id == drone_id, Drone.operator_id == ctx.profile.id))
    if drone is None:
        raise HTTPException(status_code=404, detail="Drone not found")
    changes = body.model_dump(exclude_unset=True)
    for name in ("uin", "make_model", "autopilot", "tank_capacity_l", "spray_swath_m", "spray_actuator"):
        if name in changes and changes[name] is None:
            raise HTTPException(status_code=422, detail=f"{name} cannot be null")
    autopilot = changes.get("autopilot", drone.autopilot)
    actuator = changes.get("spray_actuator", drone.spray_actuator)
    try:
        _check_actuator(autopilot, actuator)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if "uin" in changes and changes["uin"] != drone.uin and db.scalar(select(Drone.id).where(Drone.uin == changes["uin"])) is not None:
        raise problem(409, "uin_exists", "A drone with this UIN is already registered.")
    reverify = any(name in DRONE_REVERIFY_FIELDS and changes[name] != getattr(drone, name) for name in changes)
    for name, value in changes.items():
        setattr(drone, name, value)
    drone.updated_at = order_service.utcnow()
    if reverify and drone.verification_status != "PENDING":
        drone.verification_status = "PENDING"
        drone.verified_by = None
        drone.verified_at = None
        notify_admins(db, "Drone re-verification requested", "An operator changed a drone's UIN, type certificate or autopilot.", "drone", drone.id)
    write_audit(db, actor_id=ctx.user.id, event_type="drone.updated", resource_type="drone", resource_id=drone.id,
                details={"fields": sorted(changes), "reverification": reverify})
    db.commit()
    db.refresh(drone)
    return drone_view(drone)


@router.get("/me/offers")
def my_operator_offers(status_filter: str | None = Query("OFFERED", alias="status"), before: datetime | None = None,
                       ctx: OperatorContext = Depends(require_operator(verified=True)), db: Session = Depends(get_db)):
    return list_offers(db, party="operator", profile_id=ctx.profile.id, status_filter=status_filter, before=before)


@router.post("/me/offers/{offer_id}/accept")
def accept_operator_offer(offer_id: UUID, body: OperatorAccept, ctx: OperatorContext = Depends(require_operator(verified=True)),
                          db: Session = Depends(get_db)):
    drone = db.scalar(select(Drone).where(Drone.id == body.drone_id, Drone.operator_id == ctx.profile.id))
    if drone is None:
        raise HTTPException(status_code=404, detail="Drone not found")
    if not profile_is_active(drone):
        raise problem(409, "drone_not_verified", "This drone is not verified or is suspended.")
    order, offer, now = respond_to_offer(db, party="operator", profile_id=ctx.profile.id, offer_id=offer_id, actor_id=ctx.user.id)
    profile = db.get(OperatorProfile, ctx.profile.id)
    if not operator_credentials_valid(profile, now.date()):
        db.rollback()
        raise problem(409, "rpc_expired", "Your Remote Pilot Certificate has expired. Update it and get it re-verified.")
    offer.status = "ACCEPTED"
    offer.responded_at = now
    order.operator_id = profile.id
    order.drone_id = drone.id
    write_audit(db, actor_id=ctx.user.id, event_type="offer.accepted", resource_type="order_offer", resource_id=offer.id,
                details={"order_id": str(order.id), "party_type": "operator", "drone_id": str(drone.id),
                         "operator_is_farmer": order.farmer_id == ctx.user.id})
    order_service.transition(db, order, "OPERATOR_ASSIGNED", ctx.user.id, "operator", now=now)
    db.commit()
    return order_view(db, order, Viewer(user_id=ctx.user.id, roles={"operator"}, operator=profile))


@router.post("/me/offers/{offer_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
def decline_operator_offer(offer_id: UUID, body: DeclineRequest | None = None,
                           ctx: OperatorContext = Depends(require_operator(verified=True)), db: Session = Depends(get_db)):
    order, offer, now = respond_to_offer(db, party="operator", profile_id=ctx.profile.id, offer_id=offer_id, actor_id=ctx.user.id)
    offer.status = "DECLINED"
    offer.responded_at = now
    offer.decline_reason = (body.reason if body else None) or None
    write_audit(db, actor_id=ctx.user.id, event_type="offer.declined", resource_type="order_offer", resource_id=offer.id,
                details={"order_id": str(order.id), "party_type": "operator"})
    store_matching.offer_next(db, order, "operator", now)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
