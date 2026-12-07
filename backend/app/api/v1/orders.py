"""Treatment orders (spec §E.3) plus the shared, viewer-dependent OrderView (redaction §I.3)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field as dc_field
from datetime import date, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import ensure_field_active, get_owned_field_or_404
from backend.app.core.rate_limit import enforce
from backend.app.core.roles import StoreContext, problem, profile_is_active, require_store
from backend.app.database import get_db
from backend.app.schemas.drone import CancelRequest, ChemicalLoadCreate, FeedbackCreate, OrderCreate, RetryMatchingRequest
from backend.app.services import orders as order_service
from backend.app.services import store_matching
from backend.app.services.audit import write_audit
from backend.app.services.treatment_kb import dose_text, kb
from backend.app.services.treatment_reviews import refresh_kb
from database.models import (
    Analysis,
    ChemicalLoad,
    CropCycle,
    Drone,
    DroneMission,
    Farm,
    Field,
    OperatorProfile,
    OrderFeedback,
    OrderOffer,
    OrderStatusHistory,
    StoreProfile,
    TreatmentOrder,
    User,
)


router = APIRouter(prefix="/orders", tags=["Drone: Orders"])
OPEN_STATUSES_EXCLUDED = ("CLOSED", "CANCELLED")
SURVEY_ALLOWED = {"OPERATOR_ASSIGNED", "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED", "FLIGHT_COMPLETED"}
SPRAY_ALLOWED = {"OPERATOR_ASSIGNED", "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED"}
FALLBACK_NOTICES = {
    "operator_manual": "Spray area chosen by the operator on the map (aerial AI model not available)",
    "full_field": "Full-field spray (no spot map used)",
}


def max_field_ha() -> float:
    """Largest field (ha) a drone order may cover (security review S-11). Env: AGRIGUARDIAN_DRONE_MAX_FIELD_HA."""
    try:
        return float(os.getenv("AGRIGUARDIAN_DRONE_MAX_FIELD_HA", "200"))
    except ValueError:
        return 200.0


# ------------------------------------------------------------------ viewer / scoping
@dataclass
class Viewer:
    user_id: UUID
    roles: set[str] = dc_field(default_factory=set)  # subset of {"farmer", "store", "operator", "admin"}
    store: StoreProfile | None = None
    operator: OperatorProfile | None = None

    @property
    def full_access(self) -> bool:
        return bool(self.roles & {"farmer", "operator", "admin"})


def user_profiles(db: Session, user_id: UUID) -> tuple[StoreProfile | None, OperatorProfile | None, bool]:
    store = db.scalar(select(StoreProfile).where(StoreProfile.user_id == user_id))
    operator = db.scalar(select(OperatorProfile).where(OperatorProfile.user_id == user_id))
    record = db.get(User, user_id)
    return store, operator, bool(record and record.role == "admin")


def viewer_for(db: Session, user_id: UUID, order: TreatmentOrder) -> Viewer | None:
    """Roles the caller has on this order. None = out of scope (callers return 404)."""
    store, operator, admin = user_profiles(db, user_id)
    viewer = Viewer(user_id=user_id, store=store, operator=operator)
    if order.farmer_id == user_id:
        viewer.roles.add("farmer")
    if store is not None and order.store_id == store.id and profile_is_active(store):
        viewer.roles.add("store")
    if operator is not None and order.operator_id == operator.id and profile_is_active(operator):
        viewer.roles.add("operator")
    if admin:
        viewer.roles.add("admin")
    return viewer if viewer.roles else None


def get_order_for_viewer(db: Session, user_id: UUID, order_id: UUID, *, refresh: bool = True) -> tuple[TreatmentOrder, Viewer]:
    # S-13: scope check first; only callers who may see the order take its row lock (lazy expiry).
    existing = db.get(TreatmentOrder, order_id)
    if existing is None or viewer_for(db, user_id, existing) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    order = store_matching.refresh_order(db, order_id) if refresh else existing
    viewer = viewer_for(db, user_id, order) if order is not None else None
    if order is None or viewer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order, viewer


def field_geo(db: Session, field_id: UUID) -> dict:
    row = db.execute(text(
        "SELECT ST_Y(ST_PointOnSurface(boundary)) AS lat, ST_X(ST_PointOnSurface(boundary)) AS lon, "
        "ST_Area(boundary::geography) / 10000.0 AS area_ha FROM fields WHERE id = :id AND boundary IS NOT NULL"
    ), {"id": field_id}).first()
    if row is None:
        return {"lat": None, "lon": None, "area_ha": None}
    return {"lat": float(row.lat), "lon": float(row.lon), "area_ha": float(row.area_ha)}


def load_view(load: ChemicalLoad | None) -> dict | None:
    if load is None:
        return None
    return {"id": str(load.id), "drone_id": str(load.drone_id), "product_key": load.product_key, "batch_number": load.batch_number,
            "quantity_value": load.quantity_value, "quantity_unit": load.quantity_unit,
            "manufacture_date": load.manufacture_date.isoformat() if load.manufacture_date else None,
            "expiry_date": load.expiry_date.isoformat(), "confirmed_at": load.confirmed_at.isoformat()}


def allowed_actions(db: Session, order: TreatmentOrder, viewer: Viewer) -> list[str]:
    actions: list[str] = []
    st = order.status
    if "farmer" in viewer.roles:
        if st in order_service.CANCELLABLE:
            actions.append("cancel")
        if st in ("NO_STORE_AVAILABLE", "NO_OPERATOR_AVAILABLE"):
            actions.append("retry_matching")
        if st == "FLIGHT_COMPLETED" and db.scalar(select(OrderFeedback.id).where(OrderFeedback.order_id == order.id)) is None:
            actions.append("feedback")
    if "admin" in viewer.roles and st in order_service.CANCELLABLE and "cancel" not in actions:
        actions.append("cancel")
    if "store" in viewer.roles and st == "SPRAY_PLAN_APPROVED":
        actions.append("load")
    if "operator" in viewer.roles:
        if st in SURVEY_ALLOWED:
            actions.append("generate_survey")
        if st in SPRAY_ALLOWED:
            actions.append("generate_spray")
    return actions


def order_view(db: Session, order: TreatmentOrder, viewer: Viewer) -> dict:
    snapshot = order.recommendation_snapshot or {}
    entry = snapshot.get("entry") or {}
    product = entry.get("product") or {}
    field = db.get(Field, order.field_id)
    farm = db.get(Farm, field.farm_id) if field else None
    geo = field_geo(db, order.field_id)
    full = viewer.full_access
    cancelled_for_store = not full and order.status == "CANCELLED"
    centroid = [round(geo["lat"], 4), round(geo["lon"], 4)] if geo["lat"] is not None else None
    field_view = {
        "id": str(order.field_id) if full else None,
        "area_ha": round(order.field_area_ha, 4),
        "centroid": None if cancelled_for_store else centroid,
        "boundary": field.boundary if (full and field is not None) else None,
        "village": None if cancelled_for_store else (farm.village if farm else None),
        "district": farm.district if farm else None,
        "state": farm.state if farm else None,
    }
    farmer_user = db.get(User, order.farmer_id)
    if full:
        farmer = {"name": farmer_user.name if farmer_user else None, "phone": farmer_user.phone if farmer_user else None}
    elif cancelled_for_store:
        farmer = None
    else:  # store after accepting: name only (open question J.3 default: no phone to the store)
        farmer = {"name": farmer_user.name if farmer_user else None, "phone": None}
    store = db.get(StoreProfile, order.store_id) if order.store_id else None
    operator = db.get(OperatorProfile, order.operator_id) if order.operator_id else None
    drone = db.get(Drone, order.drone_id) if order.drone_id else None
    missions = []
    if full:
        rows = db.scalars(select(DroneMission).where(DroneMission.order_id == order.id).order_by(DroneMission.created_at)).all()
        missions = [{"id": str(m.id), "mission_type": m.mission_type, "status": m.status, "spray_cell_source": m.spray_cell_source,
                     "fallback_notice": FALLBACK_NOTICES.get(m.spray_cell_source)} for m in rows]
    load = db.scalar(select(ChemicalLoad).where(ChemicalLoad.order_id == order.id))
    return {
        "id": str(order.id),
        "status": order.status,
        "version": order.version,
        "created_at": order.created_at.isoformat(),
        "crop_name": order.crop_name,
        "target_condition": order.target_condition,
        "product": {
            "product_key": order.product_key,
            "active_ingredient": product.get("active_ingredient"),
            "formulation": product.get("formulation"),
            "trade_name": product.get("trade_name"),
            "label_dose": entry.get("label_dose"),
            "dose_text": dose_text(entry["label_dose"]) if entry.get("label_dose") else None,
        },
        "field": field_view,
        "farmer": farmer,
        "store": {"business_name": store.business_name, "phone": store.contact_phone, "licence_number": store.licence_number} if store else None,
        "operator": None if cancelled_for_store or operator is None else
        {"full_name": operator.full_name, "phone": operator.contact_phone, "rpc_number": operator.rpc_number},
        "drone": {"id": str(drone.id), "uin": drone.uin, "make_model": drone.make_model} if drone else None,
        "chemical_load": None if cancelled_for_store else load_view(load),
        "missions": missions,
        "allowed_actions": allowed_actions(db, order, viewer),
        "viewer_roles": sorted(viewer.roles),
        "cancel_reason": order.cancel_reason if full else None,
        "search_radius_km": order.search_radius_km if full else None,
    }


# ------------------------------------------------------------------ create
def _crop_for(db: Session, analysis: Analysis) -> str | None:
    if analysis.crop_cycle_id:
        cycle = db.get(CropCycle, analysis.crop_cycle_id)
        if cycle is not None:
            return cycle.crop_name
    return analysis.crop_name


@router.post("", status_code=status.HTTP_201_CREATED)
def create_order(body: OrderCreate, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    refresh_kb(db)
    analysis = db.scalar(select(Analysis).where(Analysis.id == body.analysis_id, Analysis.owner_id == user.id))
    if analysis is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    entry = kb.get(body.product_key)
    if entry is None:
        raise HTTPException(status_code=404, detail="Product not found in the verified treatment knowledge base")
    if analysis.status != "completed" or analysis.abstained or not analysis.disease_name or analysis.health_status != "unhealthy":
        raise problem(409, "analysis_not_usable", "The analysis must be completed, not abstained, and name a condition.")
    crop = _crop_for(db, analysis)
    if not crop or crop.strip().casefold() != entry.crop.strip().casefold() or \
            entry.data["target_condition"].casefold() != analysis.disease_name.casefold():
        raise problem(422, "product_not_for_condition", "This product is not listed for the analysed crop and condition.")
    if entry.data["type"] != "chemical" or not entry.data["approved_for_drone"]:
        raise problem(409, "not_approved_for_drone", "This product is not approved for drone application in the knowledge base.")
    if analysis.field_id is None:
        raise problem(409, "field_boundary_required", "Link the analysis to a field with a mapped boundary first.")
    field = get_owned_field_or_404(analysis.field_id, user.id, db)
    ensure_field_active(field, db)
    if field.boundary is None:
        raise problem(409, "field_boundary_required", "Draw the field boundary before ordering a drone treatment.")
    existing = db.scalar(select(TreatmentOrder.id).where(
        TreatmentOrder.field_id == field.id, TreatmentOrder.product_key == entry.product_key,
        TreatmentOrder.status.notin_(OPEN_STATUSES_EXCLUDED)))
    if existing is not None:
        raise problem(409, "open_order_exists", "An open order already exists for this field and product.")
    area_ha = field_geo(db, field.id)["area_ha"]
    if area_ha is None or area_ha > max_field_ha():
        # S-11: planning, spot grids and quantities scale with the field; an unbounded polygon is a DoS lever.
        raise problem(422, "field_too_large", f"Drone treatment orders are limited to fields of at most {max_field_ha():g} ha.")
    enforce("order_create", user.id)
    now = order_service.utcnow()
    order = TreatmentOrder(
        id=uuid4(), farmer_id=user.id, field_id=field.id, crop_cycle_id=analysis.crop_cycle_id, analysis_id=analysis.id,
        crop_name=crop, target_condition=analysis.disease_name, product_key=entry.product_key,
        recommendation_snapshot={"entry": entry.data, "crop": entry.crop, "kb_file": entry.file_name,
                                 "kb_file_sha256": entry.file_sha256, "kb_version": kb.version},
        field_area_ha=area_ha, status=None, search_radius_km=body.search_radius_km or store_matching.store_default_radius_km(),
        farmer_ack_at=now, version=1, created_at=now, updated_at=now,
    )
    db.add(order)
    try:
        # transition() flushes the new row first; a concurrent duplicate fails here on the partial unique
        # index. S-06: that race now answers 409 open_order_exists instead of 500.
        order_service.transition(db, order, "AWAITING_STORE", user.id, "farmer", now=now)
        write_audit(db, actor_id=user.id, event_type="order.created", resource_type="treatment_order", resource_id=order.id,
                    details={"product_key": order.product_key, "analysis_id": str(analysis.id), "kb_version": kb.version})
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if "ux_orders_open_field_product" not in str(exc.orig):
            raise
        raise problem(409, "open_order_exists", "An open order already exists for this field and product.")
    store_matching.offer_next(db, order, "store", now)
    db.commit()
    return order_view(db, order, Viewer(user_id=user.id, roles={"farmer"}))


# ------------------------------------------------------------------ read
@router.get("")
def list_orders(
    status_filter: str | None = Query(None, alias="status"),
    before: datetime | None = None,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    store, operator, admin = user_profiles(db, user.id)
    conditions = [TreatmentOrder.farmer_id == user.id]
    if store is not None and profile_is_active(store):
        conditions.append(TreatmentOrder.store_id == store.id)
    if operator is not None and profile_is_active(operator):
        conditions.append(TreatmentOrder.operator_id == operator.id)
    from sqlalchemy import or_

    statement = select(TreatmentOrder)
    if not admin:
        statement = statement.where(or_(*conditions))
    if status_filter:
        statement = statement.where(TreatmentOrder.status == status_filter)
    if before is not None:
        statement = statement.where(TreatmentOrder.created_at < before)
    orders = db.scalars(statement.order_by(TreatmentOrder.created_at.desc()).limit(100)).all()
    ids = [o.id for o in orders]
    if ids:
        due = set(db.scalars(select(OrderOffer.order_id).where(OrderOffer.order_id.in_(ids), OrderOffer.status == "OFFERED",
                                                               OrderOffer.expires_at <= order_service.utcnow())).all())
        for order_id in due:
            store_matching.refresh_order(db, order_id)
    result = []
    for order_id in ids:
        order = db.get(TreatmentOrder, order_id)
        viewer = viewer_for(db, user.id, order)
        if viewer is not None:
            result.append(order_view(db, order, viewer))
    return result


@router.get("/{order_id}")
def get_order(order_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    order, viewer = get_order_for_viewer(db, user.id, order_id)
    return order_view(db, order, viewer)


@router.get("/{order_id}/timeline")
def order_timeline(order_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    order, viewer = get_order_for_viewer(db, user.id, order_id)
    rows = db.scalars(select(OrderStatusHistory).where(OrderStatusHistory.order_id == order.id)
                      .order_by(OrderStatusHistory.created_at.desc(), OrderStatusHistory.id).limit(100)).all()
    show_actor = "admin" in viewer.roles
    missions = db.scalars(select(DroneMission).where(DroneMission.order_id == order.id, DroneMission.mission_type == "spray",
                                                     DroneMission.status.in_(("APPROVED", "IN_FLIGHT", "COMPLETED")))
                          .order_by(DroneMission.created_at.desc()).limit(1)).all()
    notice = FALLBACK_NOTICES.get(missions[0].spray_cell_source) if missions else None
    items = []
    for row in rows:
        item = {"to_status": row.to_status, "from_status": row.from_status, "actor_role": row.actor_role,
                "reason": row.reason, "created_at": row.created_at.isoformat()}
        if row.to_status in ("SPRAY_PLAN_APPROVED",) and notice and viewer.full_access:
            item["note"] = notice
        if show_actor:
            item["actor_id"] = str(row.actor_id) if row.actor_id else None
        items.append(item)
    return items


# ------------------------------------------------------------------ farmer / admin actions
@router.post("/{order_id}/cancel")
def cancel_order(order_id: UUID, body: CancelRequest, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    order, viewer = get_order_for_viewer(db, user.id, order_id)
    if not viewer.roles & {"farmer", "admin"}:
        raise HTTPException(status_code=404, detail="Order not found")
    order = order_service.lock_order(db, order_id)
    role = "farmer" if order.farmer_id == user.id else "admin"
    if order.status not in order_service.CANCELLABLE:
        raise problem(409, "invalid_transition", "This order cannot be cancelled in its current state."
                      + (" Abort the flight first." if order.status == "IN_FLIGHT" else ""))
    now = order_service.utcnow()
    store_matching.withdraw_open_offers(db, order, now, user.id, "order cancelled")
    order_service.transition(db, order, "CANCELLED", user.id, role, reason=body.reason, now=now)
    db.commit()
    return order_view(db, order, viewer)


@router.post("/{order_id}/retry-matching")
def retry_matching(order_id: UUID, body: RetryMatchingRequest, user: AuthenticatedUser = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    order, viewer = get_order_for_viewer(db, user.id, order_id)
    if "farmer" not in viewer.roles:
        raise HTTPException(status_code=404, detail="Order not found")
    order = order_service.lock_order(db, order_id)
    targets = {"NO_STORE_AVAILABLE": ("AWAITING_STORE", "store"), "NO_OPERATOR_AVAILABLE": ("AWAITING_OPERATOR", "operator")}
    if order.status not in targets:
        raise problem(409, "invalid_transition", "Matching can only be retried when no store or operator was available.")
    if body.search_radius_km is not None and body.search_radius_km < order.search_radius_km:
        raise HTTPException(status_code=422, detail="The new search radius must not be smaller than the current one.")
    enforce("retry_matching", user.id, order.id)
    now = order_service.utcnow()
    if body.search_radius_km is not None:
        order.search_radius_km = body.search_radius_km
    to_status, party = targets[order.status]
    order_service.transition(db, order, to_status, user.id, "farmer", reason="matching retried",
                             details={"search_radius_km": order.search_radius_km}, now=now)
    store_matching.offer_next(db, order, party, now)
    db.commit()
    return order_view(db, order, viewer)


@router.post("/{order_id}/feedback", status_code=status.HTTP_201_CREATED)
def order_feedback(order_id: UUID, body: FeedbackCreate, user: AuthenticatedUser = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    order, viewer = get_order_for_viewer(db, user.id, order_id)
    if "farmer" not in viewer.roles:
        raise HTTPException(status_code=404, detail="Order not found")
    order = order_service.lock_order(db, order_id)
    if db.scalar(select(OrderFeedback.id).where(OrderFeedback.order_id == order.id)) is not None:
        raise problem(409, "feedback_exists", "Feedback was already submitted for this order.")
    if order.status != "FLIGHT_COMPLETED":
        raise problem(409, "invalid_transition", "Feedback can be given after the flight is completed.")
    if body.follow_up_analysis_id is not None and db.scalar(select(Analysis.id).where(
            Analysis.id == body.follow_up_analysis_id, Analysis.owner_id == user.id)) is None:
        raise HTTPException(status_code=404, detail="Follow-up analysis not found")
    now = order_service.utcnow()
    feedback = OrderFeedback(order_id=order.id, farmer_id=user.id, rating=body.rating, efficacy=body.efficacy,
                             comment=body.comment or None, follow_up_analysis_id=body.follow_up_analysis_id, created_at=now)
    db.add(feedback)
    write_audit(db, actor_id=user.id, event_type="order.feedback", resource_type="treatment_order", resource_id=order.id,
                details={"rating": body.rating, "efficacy": body.efficacy})
    order_service.transition(db, order, "CLOSED", user.id, "farmer", reason="farmer feedback", now=now)
    db.commit()
    return {"id": str(feedback.id), "order_id": str(order.id), "rating": feedback.rating, "efficacy": feedback.efficacy,
            "comment": feedback.comment, "follow_up_analysis_id": str(feedback.follow_up_analysis_id) if feedback.follow_up_analysis_id else None,
            "created_at": feedback.created_at.isoformat()}


# ------------------------------------------------------------------ store: confirm load
@router.post("/{order_id}/load", status_code=status.HTTP_201_CREATED)
def confirm_load(order_id: UUID, body: ChemicalLoadCreate, ctx: StoreContext = Depends(require_store(verified=True)),
                 db: Session = Depends(get_db)):
    if db.scalar(select(TreatmentOrder.id).where(TreatmentOrder.id == order_id, TreatmentOrder.store_id == ctx.profile.id)) is None:
        raise HTTPException(status_code=404, detail="Order not found")  # S-13: scope check before the row lock
    order = order_service.lock_order(db, order_id)
    if order is None or order.store_id != ctx.profile.id or order.status == "CANCELLED":
        raise HTTPException(status_code=404, detail="Order not found")
    order_service.ensure_version(order, body.expected_version)
    if order.status != "SPRAY_PLAN_APPROVED":
        raise problem(409, "invalid_transition", "The chemical can be loaded only after the operator approved the spray plan.")
    if db.scalar(select(ChemicalLoad.id).where(ChemicalLoad.order_id == order.id)) is not None:
        raise problem(409, "invalid_transition", "The load was already confirmed.")
    if body.drone_id != order.drone_id:
        raise problem(409, "drone_mismatch", "The drone does not match the drone assigned to this order.")
    today = date.today()
    if body.expiry_date < today:
        raise problem(409, "product_expired", "The product batch has expired.")
    if body.manufacture_date and (body.manufacture_date > today or body.manufacture_date > body.expiry_date):
        raise HTTPException(status_code=422, detail="manufacture_date must be in the past and before expiry_date")
    if ctx.profile.licence_valid_until < today:
        raise problem(409, "licence_expired", "Your selling licence has expired. Update it and get it re-verified.")
    now = order_service.utcnow()
    load = ChemicalLoad(order_id=order.id, store_id=ctx.profile.id, drone_id=order.drone_id, product_key=order.product_key,
                        batch_number=body.batch_number, quantity_value=body.quantity_value, quantity_unit=body.quantity_unit,
                        manufacture_date=body.manufacture_date, expiry_date=body.expiry_date, confirmed_by=ctx.user.id, confirmed_at=now)
    db.add(load)
    db.flush()
    write_audit(db, actor_id=ctx.user.id, event_type="chemical_load.confirmed", resource_type="chemical_load", resource_id=load.id,
                details={"order_id": str(order.id), "product_key": order.product_key, "quantity_value": body.quantity_value,
                         "quantity_unit": body.quantity_unit})
    order_service.transition(db, order, "CHEMICAL_LOADED", ctx.user.id, "store", now=now)
    db.commit()
    return load_view(load)
