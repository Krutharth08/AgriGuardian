"""Admin verification of stores, operators and drones; admin order list and CSV export (spec §E.6)."""
from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.v1.admin_reviews import require_admin
from backend.app.api.v1.missions import _record_log, as_utc, export_logs_csv, log_view
from backend.app.api.v1.operators import drone_view, operator_view
from backend.app.api.v1.orders import Viewer, order_view
from backend.app.api.v1.stores import store_view
from backend.app.core.auth import AuthenticatedUser
from backend.app.core.roles import OperatorContext, problem
from backend.app.database import get_db
from backend.app.schemas.drone import AdminAbortRequest, MissionLogCreate, VerificationDecision
from backend.app.services import orders as order_service
from backend.app.services import store_matching
from backend.app.services.audit import write_audit
from backend.app.services.notifications import notify_user
from database.models import Drone, DroneMission, OperatorProfile, OrderOffer, StoreProfile, TreatmentOrder, User


router = APIRouter(prefix="/admin/drone", tags=["Drone: Admin"])
KINDS = {"store": (StoreProfile, store_view), "operator": (OperatorProfile, operator_view), "drone": (Drone, drone_view)}


@router.get("/verifications")
def list_verifications(kind: str = Query(..., pattern="^(store|operator|drone)$"), status_filter: str | None = Query("PENDING", alias="status"),
                       _admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    model, view = KINDS[kind]
    statement = select(model)
    if status_filter == "SUSPENDED":
        statement = statement.where(model.suspended_at.is_not(None))
    elif status_filter:
        statement = statement.where(model.verification_status == status_filter)
    rows = db.scalars(statement.order_by(model.created_at.desc()).limit(100)).all()
    result = []
    for row in rows:
        item = view(row)
        if kind == "drone":
            operator = db.get(OperatorProfile, row.operator_id)
            item["operator"] = {"id": str(operator.id), "full_name": operator.full_name, "verification_status": operator.verification_status}
        else:
            user = db.get(User, row.user_id)
            item["user"] = {"id": str(row.user_id), "email": user.email if user else None, "name": user.name if user else None}
        result.append(item)
    return result


def _decide(db: Session, admin: AuthenticatedUser, kind: str, subject_id: UUID, body: VerificationDecision):
    model, view = KINDS[kind]
    subject = db.scalar(select(model).where(model.id == subject_id).with_for_update())
    if subject is None:
        raise HTTPException(status_code=404, detail=f"{kind.capitalize()} not found")
    now = order_service.utcnow()
    decision = body.decision
    if decision == "APPROVE":
        subject.verification_status = "VERIFIED"
        subject.verified_by = admin.id
        subject.verified_at = now
    elif decision == "REJECT":
        subject.verification_status = "REJECTED"
        subject.verified_by = admin.id
        subject.verified_at = None
    elif decision == "SUSPEND":
        if subject.suspended_at is None:
            subject.suspended_at = now
    elif decision == "REINSTATE":
        if subject.suspended_at is None:
            raise HTTPException(status_code=409, detail={"code": "invalid_transition", "message": "Not suspended."})
        subject.suspended_at = None
    subject.verification_note = body.note
    subject.updated_at = now
    owner_user_id = subject.user_id if kind != "drone" else db.get(OperatorProfile, subject.operator_id).user_id
    if decision == "APPROVE" and kind in ("store", "operator"):
        user = db.get(User, subject.user_id)
        if user is not None and user.role != "admin":
            user.role = kind
            user.updated_at = now
    withdrawn = 0
    if decision in ("SUSPEND", "REJECT") and kind in ("store", "operator"):
        withdrawn = store_matching.withdraw_party_offers(db, party=kind, profile_id=subject.id, now=now, actor_id=admin.id,
                                                         reason=f"{kind} {decision.lower()}ed by admin")
    write_audit(db, actor_id=admin.id, event_type="verification.decided", resource_type=f"{kind}_profile" if kind != "drone" else "drone",
                resource_id=subject.id, details={"kind": kind, "decision": decision, "document_checked": body.document_checked,
                                                 "note": body.note[:500], "offers_withdrawn": withdrawn})
    notify_user(db, owner_id=owner_user_id, notification_type="DRONE_VERIFICATION", title=f"{kind.capitalize()} verification update",
                message=f"An administrator recorded the decision: {decision}.", resource_type=kind, resource_id=subject.id)
    db.commit()
    db.refresh(subject)
    return view(subject)


@router.post("/stores/{store_id}/verification")
def decide_store(store_id: UUID, body: VerificationDecision, admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    return _decide(db, admin, "store", store_id, body)


@router.post("/operators/{operator_id}/verification")
def decide_operator(operator_id: UUID, body: VerificationDecision, admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    return _decide(db, admin, "operator", operator_id, body)


@router.post("/drones/{drone_id}/verification")
def decide_drone(drone_id: UUID, body: VerificationDecision, admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    return _decide(db, admin, "drone", drone_id, body)


@router.get("/orders")
def admin_orders(status_filter: str | None = Query(None, alias="status"), before: datetime | None = None,
                 admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    statement = select(TreatmentOrder)
    if status_filter:
        statement = statement.where(TreatmentOrder.status == status_filter)
    if before is not None:
        statement = statement.where(TreatmentOrder.created_at < before)
    orders = db.scalars(statement.order_by(TreatmentOrder.created_at.desc()).limit(100)).all()
    result = []
    for order in orders:
        item = order_view(db, order, Viewer(user_id=admin.id, roles={"admin"}))
        item["offers"] = [{"id": str(o.id), "party_type": o.party_type, "status": o.status, "rank": o.rank,
                           "offered_at": o.offered_at.isoformat(), "expires_at": o.expires_at.isoformat()}
                          for o in db.scalars(select(OrderOffer).where(OrderOffer.order_id == order.id).order_by(OrderOffer.offered_at)).all()]
        result.append(item)
    return result


@router.get("/mission-logs/export.csv")
def admin_export_csv(from_: date | None = Query(None, alias="from"), to: date | None = None, include_simulation: bool = False,
                     admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    return export_logs_csv(db, actor_id=admin.id, operator_id=None, date_from=from_, date_to=to, include_simulation=include_simulation)


@router.post("/missions/{mission_id}/abort", status_code=201)
def admin_abort_mission(mission_id: UUID, body: AdminAbortRequest, admin: AuthenticatedUser = Depends(require_admin),
                        db: Session = Depends(get_db)):
    """QA-02: abort an IN_FLIGHT mission that its operator cannot resolve (for example, suspended mid-flight).

    Records an `aborted` mission log (start = the recorded take-off, end = now, snapshots from the DB, the reason in
    the notes) so the regulatory record exists, sets the mission ABORTED and, for a spray mission, moves the order
    back to CHEMICAL_LOADED, where it can be re-flown or cancelled. Audited; the farmer, store and operator are notified.
    """
    mission = db.get(DroneMission, mission_id)
    if mission is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    order = order_service.lock_order(db, mission.order_id)
    db.refresh(mission)
    if order is None or mission.status != "IN_FLIGHT":
        raise problem(409, "invalid_transition", f"Only a mission in flight can be aborted (this one is {mission.status}).")
    operator = db.get(OperatorProfile, order.operator_id) if order.operator_id else None
    if operator is None:
        raise problem(409, "invalid_transition", "The order has no assigned operator.")
    now = order_service.utcnow()
    started = datetime.fromisoformat((mission.params or {}).get("_started_at") or now.isoformat())
    reason = body.reason.strip()
    log_body = MissionLogCreate(outcome="aborted", is_simulation=body.is_simulation, started_at=as_utc(started), ended_at=now,
                                notes=f"Aborted by an administrator: {reason}"[:4000])
    # The log belongs to the assigned operator (snapshots: operator name, RPC, drone UIN); the admin is the actor.
    ctx = OperatorContext(user=admin, profile=operator)
    log = _record_log(db, ctx, mission, order, log_body, None, actor_role="admin", actor_id=admin.id, reason=reason)
    if mission.mission_type != "spray":  # spray notifications come from the order transition
        for user_id in {order.farmer_id, operator.user_id} - {admin.id}:
            order_service.notify(db, user_id, "Flight aborted", "An administrator aborted a survey flight of this order.", order.id)
    db.commit()
    return log_view(log)
