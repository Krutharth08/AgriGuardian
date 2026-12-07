"""Sourced treatment lookup (spec §E.2).

Verified KB entries are returned first. Entries still pending agronomist review are also returned, each marked
review_status="pending_review", with status "sourced_unverified" and a warning when no verified entry exists.
Only verified entries can ever be ordered (orders use kb.get, which is verified-only)."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.v1.actions import CHEMICAL_SAFETY_NOTE
from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.services.audit import write_audit
from backend.app.services.treatment_reviews import refresh_kb
from backend.app.services.treatment_kb import (
    NO_VERIFIED_MESSAGE,
    UNVERIFIED_MESSAGE,
    OPERATOR_DOSE_SENTENCE,
    chemical_view,
    kb,
    non_chemical_view,
)
from database.models import Analysis, CropCycle


router = APIRouter(prefix="/treatments", tags=["Drone: Treatments"])
CROP_UNKNOWN_NOTE = ("This analysis is not linked to a crop cycle, so options are shown for every crop with this condition. "
                     "Use only the options for your crop.")
DISCLAIMER = "AI observation, not a diagnosis. Confirm in the field before treatment."
STATUS_MESSAGES = {
    "analysis_not_completed": "The analysis has not completed yet.",
    "analysis_abstained": "The models were not confident enough to name a condition. " + NO_VERIFIED_MESSAGE,
    "crop_unknown": "The crop is unknown. Link the analysis to a crop cycle. " + NO_VERIFIED_MESSAGE,
    "healthy": "The models did not detect a condition that needs treatment.",
    "no_verified_recommendation": NO_VERIFIED_MESSAGE,
    "sourced_unverified": UNVERIFIED_MESSAGE,
}


def lookup_status(db: Session, analysis: Analysis) -> tuple[str, str | None]:
    crop = None
    if analysis.crop_cycle_id:
        cycle = db.get(CropCycle, analysis.crop_cycle_id)
        crop = cycle.crop_name if cycle else None
    crop = crop or analysis.crop_name
    if analysis.status != "completed":
        return "analysis_not_completed", crop
    if analysis.health_status == "healthy" and not analysis.abstained:
        return "healthy", crop
    if analysis.abstained or not analysis.disease_name:
        return "analysis_abstained", crop
    if not crop or crop.strip().casefold() == "other":
        return "crop_unknown", None
    return "lookup", crop


@router.get("/lookup")
def treatment_lookup(analysis_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    refresh_kb(db)
    analysis = db.scalar(select(Analysis).where(Analysis.id == analysis_id, Analysis.owner_id == user.id))
    if analysis is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    state, crop = lookup_status(db, analysis)
    chemical, non_chemical = [], []
    crop_unknown = state == "crop_unknown"
    if state in ("lookup", "crop_unknown"):
        # Unknown crop: show every crop's options for this condition (each option names its crop).
        entries = kb.sourced_for(None if crop_unknown else crop, analysis.disease_name)
        chemical = [chemical_view(e) for e in entries if e.data["type"] == "chemical"]
        non_chemical = [non_chemical_view(e) for e in entries if e.data["type"] == "non_chemical"]
        if any(e.verified for e in entries):
            state = "verified"
        elif entries:
            state = "sourced_unverified"
        else:
            state = "crop_unknown" if crop_unknown else "no_verified_recommendation"
    version = kb.version
    write_audit(db, actor_id=user.id, event_type="treatment.looked_up", resource_type="analysis", resource_id=analysis.id,
                details={"status": state, "kb_version": version, "results": len(chemical) + len(non_chemical)})
    db.commit()
    message = None if state == "verified" else STATUS_MESSAGES[state]
    if crop_unknown and (chemical or non_chemical):
        message = " ".join(filter(None, [CROP_UNKNOWN_NOTE, message]))
    return {
        "status": state,
        "crop_unknown": crop_unknown,
        "message": message,
        "crop": crop,
        "condition": analysis.disease_name if analysis.status == "completed" and not analysis.abstained else None,
        "analysis_id": str(analysis.id),
        "chemical": chemical,
        "non_chemical": non_chemical,
        "safety": [CHEMICAL_SAFETY_NOTE, OPERATOR_DOSE_SENTENCE],
        "kb_version": version,
        "disclaimer": DISCLAIMER,
    }


@router.get("/products")
def treatment_products(approved_for_drone: bool | None = Query(None), _user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    refresh_kb(db)
    return [
        {"product_key": e.product_key, "crop": e.crop, "target_condition": e.data["target_condition"],
         "active_ingredient": e.data["product"]["active_ingredient"], "formulation": e.data["product"]["formulation"],
         "trade_name": e.data["product"]["trade_name"], "approved_for_drone": e.data["approved_for_drone"]}
        for e in sorted(kb.verified_products(approved_for_drone), key=lambda e: e.product_key)
    ]
