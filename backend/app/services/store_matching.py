"""Nearest-party matching for stores and operators (spec §C.4) plus offer expiry.

Field point = ST_PointOnSurface(fields.boundary) (always inside the field); all
distances use geography casts because fields.boundary is geometry(Polygon,4326).

A "matching round" starts each time the order enters AWAITING_STORE /
AWAITING_OPERATOR. Within a round each candidate is offered at most once and
at most MAX_OFFER_CANDIDATES offers are made; then the order moves to
NO_*_AVAILABLE. Parties that declined are excluded in every later round.
Callers must hold the order row lock (orders.lock_order) and commit.
"""
from __future__ import annotations

import os
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.app.services import orders as order_service
from backend.app.services.audit import write_audit
from database.models import OperatorProfile, OrderOffer, OrderStatusHistory, StoreProfile, TreatmentOrder


def operator_default_radius_km() -> float:
    try:
        return float(os.getenv("AGRIGUARDIAN_OPERATOR_SEARCH_RADIUS_KM", "50"))
    except ValueError:
        return 50.0


def store_default_radius_km() -> float:
    try:
        return float(os.getenv("AGRIGUARDIAN_STORE_SEARCH_RADIUS_KM", "25"))
    except ValueError:
        return 25.0


STORE_CANDIDATES_SQL = text("""
WITH point AS (SELECT ST_PointOnSurface(boundary)::geography AS g FROM fields WHERE id = :field_id)
SELECT s.id, ST_Distance(s.location::geography, point.g) AS distance_m
FROM store_profiles s
CROSS JOIN point
JOIN store_stock st ON st.store_id = s.id AND st.product_key = :product_key AND st.in_stock = true
WHERE s.verification_status = 'VERIFIED'
  AND s.suspended_at IS NULL
  AND s.licence_valid_until >= :today
  AND s.user_id <> :farmer_id
  AND ST_DWithin(s.location::geography, point.g, LEAST(:radius_km, s.service_radius_km) * 1000)
  AND NOT EXISTS (
      SELECT 1 FROM order_offers o
      WHERE o.order_id = :order_id AND o.store_id = s.id
        AND (o.status IN ('DECLINED', 'ACCEPTED') OR o.offered_at >= :round_start))
ORDER BY distance_m, s.id
LIMIT 1
""")

OPERATOR_CANDIDATES_SQL = text("""
WITH point AS (SELECT ST_PointOnSurface(boundary)::geography AS g FROM fields WHERE id = :field_id)
SELECT op.id, ST_Distance(op.base_location::geography, point.g) AS distance_m
FROM operator_profiles op
CROSS JOIN point
WHERE op.verification_status = 'VERIFIED'
  AND op.suspended_at IS NULL
  AND op.rpc_valid_until >= :today
  AND EXISTS (SELECT 1 FROM drones d WHERE d.operator_id = op.id AND d.verification_status = 'VERIFIED' AND d.suspended_at IS NULL)
  AND ST_DWithin(op.base_location::geography, point.g, LEAST(:radius_km, op.service_radius_km) * 1000)
  AND NOT EXISTS (
      SELECT 1 FROM order_offers o
      WHERE o.order_id = :order_id AND o.operator_id = op.id
        AND (o.status IN ('DECLINED', 'ACCEPTED') OR o.offered_at >= :round_start))
ORDER BY distance_m, op.id
LIMIT 1
""")

PARTY = {
    "store": {"awaiting": "AWAITING_STORE", "none": "NO_STORE_AVAILABLE", "sql": STORE_CANDIDATES_SQL,
              "timeout": lambda: order_service.STORE_OFFER_TIMEOUT, "model": StoreProfile},
    "operator": {"awaiting": "AWAITING_OPERATOR", "none": "NO_OPERATOR_AVAILABLE", "sql": OPERATOR_CANDIDATES_SQL,
                 "timeout": lambda: order_service.OPERATOR_OFFER_TIMEOUT, "model": OperatorProfile},
}


def _round_start(db: Session, order: TreatmentOrder, party: str) -> datetime:
    db.flush()
    started = db.scalar(
        select(func.max(OrderStatusHistory.created_at)).where(
            OrderStatusHistory.order_id == order.id, OrderStatusHistory.to_status == PARTY[party]["awaiting"])
    )
    return started or order.created_at


def _radius_km(order: TreatmentOrder, party: str) -> float:
    if party == "operator":
        return max(order.search_radius_km, operator_default_radius_km())
    return order.search_radius_km


def offer_next(db: Session, order: TreatmentOrder, party: str, now: datetime) -> OrderOffer | None:
    """Offer the order to the nearest remaining candidate, or move it to NO_*_AVAILABLE."""
    config = PARTY[party]
    if order.status != config["awaiting"]:
        return None
    db.flush()
    open_offer = db.scalar(select(OrderOffer).where(OrderOffer.order_id == order.id, OrderOffer.party_type == party,
                                                    OrderOffer.status == "OFFERED"))
    if open_offer is not None:
        return open_offer
    round_start = _round_start(db, order, party)
    made = db.scalar(select(func.count()).select_from(OrderOffer).where(
        OrderOffer.order_id == order.id, OrderOffer.party_type == party, OrderOffer.offered_at >= round_start)) or 0
    row = None
    if made < order_service.MAX_OFFER_CANDIDATES:
        row = db.execute(config["sql"], {
            "field_id": order.field_id, "product_key": order.product_key, "today": now.date() if isinstance(now, datetime) else date.today(),
            "farmer_id": order.farmer_id, "radius_km": _radius_km(order, party), "order_id": order.id, "round_start": round_start,
        }).first()
    if row is None:
        order_service.transition(db, order, config["none"], None, "system", reason="no candidate left within the radius", now=now)
        return None
    offer = OrderOffer(
        order_id=order.id, party_type=party, store_id=row.id if party == "store" else None,
        operator_id=row.id if party == "operator" else None, rank=made + 1, distance_m=float(row.distance_m),
        status="OFFERED", offered_at=now, expires_at=now + config["timeout"](),
    )
    db.add(offer)
    db.flush()
    write_audit(db, actor_id=None, event_type="offer.created", resource_type="order_offer", resource_id=offer.id,
                details={"order_id": str(order.id), "party_type": party, "rank": offer.rank})
    profile = db.get(config["model"], row.id)
    order_service.notify(db, profile.user_id, "New treatment order offer",
                         "A treatment order is waiting for your response. Open your offers to accept or decline.",
                         order.id, notification_type="DRONE_OFFER")
    return offer


def expire_due_offers(db: Session, order: TreatmentOrder, now: datetime) -> int:
    """Expire OFFERED offers past expires_at (caller holds the order lock) and move to the next candidate."""
    db.flush()
    due = db.scalars(select(OrderOffer).where(OrderOffer.order_id == order.id, OrderOffer.status == "OFFERED",
                                              OrderOffer.expires_at <= now)).all()
    for offer in due:
        offer.status = "EXPIRED"
        offer.responded_at = now
        write_audit(db, actor_id=None, event_type="offer.expired", resource_type="order_offer", resource_id=offer.id,
                    details={"order_id": str(order.id), "party_type": offer.party_type})
    for offer in due:
        offer_next(db, order, offer.party_type, now)
    return len(due)


def withdraw_open_offers(db: Session, order: TreatmentOrder, now: datetime, actor_id: UUID | None, reason: str) -> int:
    db.flush()
    offers = db.scalars(select(OrderOffer).where(OrderOffer.order_id == order.id, OrderOffer.status == "OFFERED")).all()
    for offer in offers:
        offer.status = "WITHDRAWN"
        offer.responded_at = now
        write_audit(db, actor_id=actor_id, event_type="offer.withdrawn", resource_type="order_offer", resource_id=offer.id,
                    details={"order_id": str(order.id), "party_type": offer.party_type, "reason": reason})
    return len(offers)


def withdraw_party_offers(db: Session, *, party: str, profile_id: UUID, now: datetime, actor_id: UUID | None, reason: str) -> int:
    """Withdraw every open offer to one store/operator (suspension, re-verification) and re-match those orders."""
    column = OrderOffer.store_id if party == "store" else OrderOffer.operator_id
    order_ids = db.scalars(select(OrderOffer.order_id).where(column == profile_id, OrderOffer.status == "OFFERED")).all()
    count = 0
    for order_id in order_ids:
        order = order_service.lock_order(db, order_id)
        offer = db.scalar(select(OrderOffer).where(OrderOffer.order_id == order_id, column == profile_id,
                                                   OrderOffer.status == "OFFERED"))
        if order is None or offer is None:
            continue
        offer.status = "WITHDRAWN"
        offer.responded_at = now
        write_audit(db, actor_id=actor_id, event_type="offer.withdrawn", resource_type="order_offer", resource_id=offer.id,
                    details={"order_id": str(order_id), "party_type": party, "reason": reason})
        count += 1
        offer_next(db, order, party, now)
    return count


def refresh_order(db: Session, order_id: UUID, now: datetime | None = None) -> TreatmentOrder | None:
    """Lazy timeout enforcement: lock the order, expire due offers, commit. Returns the fresh order."""
    now = now or order_service.utcnow()
    order = order_service.lock_order(db, order_id)
    if order is None:
        db.rollback()
        return None
    if expire_due_offers(db, order, now):
        db.commit()
        order = db.get(TreatmentOrder, order_id)
    else:
        db.rollback()  # releases the lock; nothing changed
        order = db.get(TreatmentOrder, order_id)
    return order


def refresh_due_for_party(db: Session, *, party: str, profile_id: UUID, now: datetime | None = None) -> None:
    now = now or order_service.utcnow()
    column = OrderOffer.store_id if party == "store" else OrderOffer.operator_id
    order_ids = db.scalars(select(OrderOffer.order_id).where(column == profile_id, OrderOffer.status == "OFFERED",
                                                             OrderOffer.expires_at <= now)).all()
    for order_id in set(order_ids):
        refresh_order(db, order_id, now)
