"""Agronomist review workflow for the treatment knowledge base.

The KB files hold sourced entries (status pending_review). A qualified agronomist reviews each entry in the app
and records a decision here; the decision is stored in `treatment_reviews` (append-only history) and overlaid on
the file entry by `kb.set_reviews()`. Nothing in this module verifies an entry on its own.
"""
from __future__ import annotations

import copy
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.services.treatment_kb import (
    KBEntry,
    apply_review,
    entry_content_sha256,
    kb,
    validate_document,
)
from database.models import TreatmentReview

logger = logging.getLogger("agriguardian.treatment_reviews")

DECISIONS = ("verified", "retired", "pending_review")
REVIEWER_ROLES = ("admin", "agronomist")
DRONE_PUBLISHERS = ("CIB&RC", "MoA&FW", "DPPQS")


class ReviewError(ValueError):
    """A review that cannot be recorded; the message is safe to show to the reviewer."""


def review_record(row: TreatmentReview) -> dict:
    return {
        "entry_sha256": row.entry_sha256,
        "decision": row.decision,
        "approved_for_drone": row.approved_for_drone,
        "drone_approval": copy.deepcopy(row.drone_approval),
        "reviewed_by": f"{row.reviewer_name} ({row.reviewer_credentials})"[:200],
        "reviewed_on": row.created_at.date().isoformat() if row.created_at else None,
        "notes": row.notes,
    }


def latest_reviews(db: Session) -> dict[str, dict]:
    """Newest decision per entry id."""
    latest: dict[str, dict] = {}
    rows = db.scalars(select(TreatmentReview).order_by(TreatmentReview.created_at.asc(), TreatmentReview.id.asc())).all()
    for row in rows:
        latest[row.entry_id] = review_record(row)
    return latest


def reviews_version(db: Session) -> tuple:
    """Cheap fingerprint of treatment_reviews: (row count, newest created_at).

    The table is append-only (a new decision is a new row), so any new review changes it; a deleted row
    changes the count."""
    count, newest = db.execute(select(func.count(TreatmentReview.id), func.max(TreatmentReview.created_at))).one()
    return (int(count), newest)


def refresh_kb(db: Session) -> None:
    """Make sure the KB overlay holds the current agronomist decisions for this request.

    One small aggregate query per request; the decision rows are reloaded only when it shows the table changed,
    so a new review is applied on the next request in every server instance.
    On any database error the overlay is cleared, so the KB falls back to the file statuses (all unverified):
    a failure can only ever hide a verification, never invent or keep a stale one."""
    try:
        version = reviews_version(db)
        if version == kb.reviews_version:
            return
        kb.set_reviews(latest_reviews(db), version=version)
    except Exception:  # noqa: BLE001 - fail closed to file statuses
        logger.exception("Could not load treatment reviews; using KB file statuses only")
        kb.set_reviews({})


def validate_drone_approval(value) -> dict:
    if not isinstance(value, dict):
        raise ReviewError("Drone approval needs the official evidence, source URL and publisher.")
    evidence = str(value.get("evidence") or "").strip()
    url = str(value.get("source_url") or "").strip()
    publisher = value.get("publisher_type")
    if not evidence or len(evidence) > 2000:
        raise ReviewError("Describe the official drone-use approval (1–2000 characters).")
    if not url.startswith("https://") or any(ch.isspace() for ch in url) or len(url) > 2000:
        raise ReviewError("The drone approval source must be an https:// link to the official page.")
    if publisher not in DRONE_PUBLISHERS:
        raise ReviewError("Drone approval must come from CIB&RC, MoA&FW or DPPQS.")
    return {"evidence": evidence, "source_url": url, "publisher_type": publisher}


def build_review(entry: KBEntry, *, decision: str, approved_for_drone: bool, drone_approval, reviewer_name: str,
                 credentials: str, notes: str) -> dict:
    """Validate a decision against the entry and return the record to store (without ids/timestamps)."""
    if decision not in DECISIONS:
        raise ReviewError("Decision must be verified, retired or pending_review.")
    reviewer_name = (reviewer_name or "").strip()
    credentials = (credentials or "").strip()
    notes = (notes or "").strip()
    if not reviewer_name:
        raise ReviewError("Add your name to your profile before reviewing.")
    if len(credentials) < 3 or len(credentials) > 120:
        raise ReviewError("State your qualification and organisation (for example 'MSc Agri (Plant Pathology), KVK Ludhiana').")
    if decision != "pending_review" and len(notes) < 10:
        raise ReviewError("Explain the decision in at least 10 characters (what you checked, e.g. the current CIB&RC label).")
    if len(notes) > 4000:
        raise ReviewError("Notes are limited to 4000 characters.")
    approval = None
    if approved_for_drone:
        if decision != "verified":
            raise ReviewError("Only a verified entry can be approved for drone spraying.")
        if entry.data["type"] != "chemical":
            raise ReviewError("Only chemical products can be approved for drone spraying.")
        approval = validate_drone_approval(drone_approval)
    record = {
        "entry_sha256": entry_content_sha256(entry.data),
        "decision": decision,
        "approved_for_drone": bool(approved_for_drone),
        "drone_approval": approval,
        "reviewed_by": f"{reviewer_name} ({credentials})"[:200],
        "reviewed_on": datetime.now(timezone.utc).date().isoformat(),
        "notes": notes,
    }
    merged = apply_review(entry, record)
    schema = kb.schema()
    if schema is not None:
        _, invalid = validate_document({"schema_version": 1, "crop": entry.crop, "entries": [merged.data]}, schema)
        if invalid:
            raise ReviewError("This decision would make the entry invalid: " + "; ".join(invalid[0]["errors"])[:500])
    return {**record, "reviewer_name": reviewer_name, "credentials": credentials}


def record_review(db: Session, *, entry_id: str, reviewer_id, decision: str, approved_for_drone: bool, drone_approval,
                  reviewer_name: str, credentials: str, notes: str) -> TreatmentReview:
    entry = kb.file_entries().get(entry_id)
    if entry is None:
        raise LookupError(entry_id)
    built = build_review(entry, decision=decision, approved_for_drone=approved_for_drone, drone_approval=drone_approval,
                         reviewer_name=reviewer_name, credentials=credentials, notes=notes)
    row = TreatmentReview(
        entry_id=entry_id,
        entry_sha256=built["entry_sha256"],
        decision=built["decision"],
        approved_for_drone=built["approved_for_drone"],
        drone_approval=built["drone_approval"],
        reviewer_id=reviewer_id,
        reviewer_name=built["reviewer_name"],
        reviewer_credentials=built["credentials"],
        notes=built["notes"],
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    return row


def queue_item(file_entry: KBEntry, effective: KBEntry, latest: dict | None) -> dict:
    data = effective.data
    item = {
        "entry_id": data["id"],
        "crop": file_entry.crop,
        "type": data["type"],
        "target_condition": data["target_condition"],
        "target_type": data["target_type"],
        "status": data["review"]["status"],
        "file_status": file_entry.data["review"]["status"],
        "source_notes": file_entry.data["review"].get("notes"),
        "sources": copy.deepcopy(data["sources"]),
        "approved_for_drone": data.get("approved_for_drone", False),
        "drone_approval": copy.deepcopy(data.get("drone_approval")),
        "reviewed_by": data["review"].get("reviewed_by"),
        "reviewed_on": data["review"].get("reviewed_on"),
        "review_notes": data["review"].get("notes") if latest else None,
        # A decision exists but the entry changed since it was made: it needs a fresh review.
        "review_outdated": bool(latest) and latest.get("entry_sha256") != entry_content_sha256(file_entry.data),
        "file_name": file_entry.file_name,
    }
    if data["type"] == "chemical":
        item["product"] = copy.deepcopy(data["product"])
        item["label_dose"] = copy.deepcopy(data["label_dose"])
        item["phi_days"] = data.get("phi_days")
    else:
        item["steps"] = list(data.get("steps") or [])
    return item


def review_queue(db: Session, status: str | None = None, crop: str | None = None) -> list[dict]:
    version = reviews_version(db)  # read before the rows, so a review added in between forces a later reload
    reviews = latest_reviews(db)
    kb.set_reviews(reviews, version=version)
    effective = kb.entries()
    items = []
    for key, file_entry in sorted(kb.file_entries().items(), key=lambda pair: (pair[1].crop, pair[0])):
        item = queue_item(file_entry, effective[key], reviews.get(key))
        if status and status != "all" and item["status"] != status:
            continue
        if crop and item["crop"].casefold() != crop.strip().casefold():
            continue
        items.append(item)
    return items


def summary(items: list[dict]) -> dict:
    counts = {decision: 0 for decision in DECISIONS}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "total": len(items),
        **counts,
        "approved_for_drone": sum(1 for item in items if item["approved_for_drone"]),
        "review_outdated": sum(1 for item in items if item["review_outdated"]),
        "crops": sorted({item["crop"] for item in items}),
    }
