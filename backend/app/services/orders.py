"""TreatmentOrder state machine (spec §C.2).

Every status change goes through `transition()`. It validates the move against
ALLOWED_TRANSITIONS and the actor role, bumps `order.version`, inserts
`order_status_history`, writes the `order.status_changed` audit row and notifies
the affected parties, all in the caller's transaction (the caller commits).
Invalid moves raise 409 {"code": "invalid_transition"} before anything is written.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.roles import problem
from backend.app.services.audit import write_audit
from backend.app.services.notifications import notify_user
from backend.app.services.push import queue_push
from database.models import OperatorProfile, OrderStatusHistory, StoreProfile, TreatmentOrder


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


STORE_OFFER_TIMEOUT = timedelta(minutes=_env_int("AGRIGUARDIAN_STORE_OFFER_TIMEOUT_MIN", 30))
OPERATOR_OFFER_TIMEOUT = timedelta(minutes=_env_int("AGRIGUARDIAN_OPERATOR_OFFER_TIMEOUT_MIN", 60))
MAX_OFFER_CANDIDATES = _env_int("AGRIGUARDIAN_MAX_OFFER_CANDIDATES", 5)
PREFLIGHT_VALID = timedelta(minutes=_env_int("AGRIGUARDIAN_PREFLIGHT_VALID_MIN", 30))
AUTO_CLOSE_AFTER = timedelta(days=14)
IN_FLIGHT_ALERT_AFTER = timedelta(hours=4)
REPORTING_REMINDER_AFTER = timedelta(days=5)

TERMINAL = {"CLOSED", "CANCELLED"}
CANCELLABLE = {"AWAITING_STORE", "NO_STORE_AVAILABLE", "AWAITING_OPERATOR", "NO_OPERATOR_AVAILABLE",
               "OPERATOR_ASSIGNED", "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED"}

# (from, to) -> roles allowed to trigger it. None = order creation.
TRANSITION_ROLES: dict[tuple[str | None, str], set[str]] = {
    (None, "AWAITING_STORE"): {"farmer"},
    ("AWAITING_STORE", "NO_STORE_AVAILABLE"): {"system"},
    ("NO_STORE_AVAILABLE", "AWAITING_STORE"): {"farmer"},
    ("AWAITING_STORE", "AWAITING_OPERATOR"): {"store"},
    ("AWAITING_OPERATOR", "NO_OPERATOR_AVAILABLE"): {"system"},
    ("NO_OPERATOR_AVAILABLE", "AWAITING_OPERATOR"): {"farmer"},
    ("AWAITING_OPERATOR", "OPERATOR_ASSIGNED"): {"operator"},
    ("OPERATOR_ASSIGNED", "SPRAY_PLAN_APPROVED"): {"operator"},
    ("SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED"): {"store"},
    ("CHEMICAL_LOADED", "IN_FLIGHT"): {"operator"},
    ("IN_FLIGHT", "FLIGHT_COMPLETED"): {"operator"},
    ("IN_FLIGHT", "CHEMICAL_LOADED"): {"operator", "admin"},  # QA-02: admin abort of a stuck flight
    ("FLIGHT_COMPLETED", "CLOSED"): {"farmer", "system"},
    **{(state, "CANCELLED"): {"farmer", "admin"} for state in CANCELLABLE},
}
ALLOWED_TRANSITIONS: dict[str | None, set[str]] = {}
for (_from, _to) in TRANSITION_ROLES:
    ALLOWED_TRANSITIONS.setdefault(_from, set()).add(_to)

# Generic texts only: no names, phones, coordinates or villages (spec §I.3).
MESSAGES = {
    "AWAITING_STORE": ("Treatment order created", "Your treatment order was created. We are finding a verified store."),
    "NO_STORE_AVAILABLE": ("No store available", "No verified store with this product accepted the order. You can retry with a larger radius."),
    "AWAITING_OPERATOR": ("Store accepted", "A verified store accepted the order. We are finding a licensed drone operator."),
    "NO_OPERATOR_AVAILABLE": ("No operator available", "No verified drone operator accepted the order. The farmer can retry with a larger radius."),
    "OPERATOR_ASSIGNED": ("Operator assigned", "A verified drone operator accepted the order."),
    "SPRAY_PLAN_APPROVED": ("Spray plan approved", "The operator approved the spray plan. The store can now confirm the chemical load."),
    "CHEMICAL_LOADED": ("Chemical loaded", "The store confirmed the chemical load onto the assigned drone."),
    "IN_FLIGHT": ("Flight started", "The operator marked the spray flight as started."),
    "FLIGHT_COMPLETED": ("Flight completed", "The spray flight was completed. Please give feedback when you can."),
    "CLOSED": ("Order closed", "The treatment order is closed."),
    "CANCELLED": ("Order cancelled", "The treatment order was cancelled."),
}
FLIGHT_ABORTED = ("Flight aborted", "The spray flight was aborted. A new approved plan and a new preflight are needed before another flight.")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def order_url(order_id: UUID) -> str:
    return f"/#orders/{order_id}"


def notify(db: Session, user_id: UUID | None, title: str, message: str, order_id: UUID, notification_type: str = "DRONE_ORDER") -> None:
    if user_id is None:
        return
    notify_user(db, owner_id=user_id, notification_type=notification_type, title=title, message=message,
                resource_type="treatment_order", resource_id=order_id)
    queue_push(db, user_id=user_id, title=title, body=message, url=order_url(order_id))


def party_user_ids(db: Session, order: TreatmentOrder) -> dict[str, UUID | None]:
    store_user = operator_user = None
    if order.store_id:
        store = db.get(StoreProfile, order.store_id)
        store_user = store.user_id if store else None
    if order.operator_id:
        operator = db.get(OperatorProfile, order.operator_id)
        operator_user = operator.user_id if operator else None
    return {"farmer": order.farmer_id, "store": store_user, "operator": operator_user}


def _recipients(to_status: str, from_status: str | None) -> set[str]:
    if to_status in {"CANCELLED"}:
        return {"farmer", "store", "operator"}
    if to_status == "NO_OPERATOR_AVAILABLE":
        return {"farmer", "store"}
    if to_status == "SPRAY_PLAN_APPROVED":
        return {"farmer", "store"}
    if to_status == "CHEMICAL_LOADED" and from_status == "SPRAY_PLAN_APPROVED":
        return {"farmer", "operator"}
    if to_status == "CHEMICAL_LOADED":  # aborted flight; the operator is told when someone else (an admin) aborted it
        return {"farmer", "store", "operator"}
    if to_status in {"IN_FLIGHT", "FLIGHT_COMPLETED"}:
        return {"farmer", "store"}
    return {"farmer"}


def transition(db: Session, order: TreatmentOrder, to_status: str, actor_id: UUID | None, actor_role: str,
               reason: str | None = None, details: dict | None = None, now: datetime | None = None) -> OrderStatusHistory:
    from_status = order.status
    allowed_roles = TRANSITION_ROLES.get((from_status, to_status))
    if allowed_roles is None or actor_role not in allowed_roles:
        raise problem(409, "invalid_transition", f"Cannot move the order from {from_status} to {to_status}.")
    now = now or utcnow()
    order.status = to_status
    if from_status is not None:
        order.version = (order.version or 1) + 1
    order.updated_at = now
    if to_status in TERMINAL:
        order.closed_at = now
    if to_status == "CANCELLED":
        order.cancel_reason = reason
    if from_status is None:
        db.flush()  # the new order row must exist before its first history row (no ORM relationship orders the inserts)
    history = OrderStatusHistory(order_id=order.id, from_status=from_status, to_status=to_status, actor_id=actor_id,
                                 actor_role=actor_role, reason=reason, created_at=now)
    db.add(history)
    write_audit(db, actor_id=actor_id, event_type="order.status_changed", resource_type="treatment_order", resource_id=order.id,
                details={"from": from_status, "to": to_status, "actor_role": actor_role, "version": order.version, **(details or {})})
    title, message = FLIGHT_ABORTED if (from_status, to_status) == ("IN_FLIGHT", "CHEMICAL_LOADED") else MESSAGES[to_status]
    users = party_user_ids(db, order)
    if to_status == "CANCELLED" and from_status == "CHEMICAL_LOADED":
        message += " Return/secure the loaded chemical per label."
    notified = set()
    for party in _recipients(to_status, from_status):
        user_id = users.get(party)
        if user_id is None or user_id in notified or user_id == actor_id and party != "farmer":
            continue
        notified.add(user_id)
        notify(db, user_id, title, message, order.id)
    return history


def lock_order(db: Session, order_id: UUID) -> TreatmentOrder | None:
    """SELECT ... FOR UPDATE on the order row (spec §I.9); refreshes the identity map."""
    return db.scalar(select(TreatmentOrder).where(TreatmentOrder.id == order_id).with_for_update().execution_options(populate_existing=True))


def ensure_version(order: TreatmentOrder, expected: int | None) -> None:
    if expected is not None and order.version != expected:
        raise problem(409, "invalid_transition", "The order changed in the meantime. Reload and try again.")
