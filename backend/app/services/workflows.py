"""Farmer workflows: follow-up after a diagnosis (workflow 2) and nearby outbreak alerts (workflow 3).

Follow-up: every completed, non-abstained analysis that reports a condition gets a follow-up row due
AGRIGUARDIAN_FOLLOWUP_DAYS (default 7) days later. When it is due the farmer is notified and asked how the crop
is doing (improved / no change / worse / not treated), optionally with a follow-up photo. The answers are real
farmer-reported outcomes; they are never generated.

Outbreak alerts: for each of a farmer's fields, count distinct fields within AGRIGUARDIAN_OUTBREAK_RADIUS_KM
(default 25) that had the same condition in the last AGRIGUARDIAN_OUTBREAK_WINDOW_DAYS (default 14), counting
only confident model results (>= AGRIGUARDIAN_OUTBREAK_MIN_CONFIDENCE, default 0.6) or results a farmer
confirmed, and never results a farmer marked incorrect. An alert needs AGRIGUARDIAN_OUTBREAK_MIN_FIELDS
(default 3) distinct fields. Other farmers are only ever shown as a count and a rounded distance band.
"""
from __future__ import annotations

import math
import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.app.services.notifications import notify_user
from database.models import Analysis, AnalysisFeedback, AnalysisFollowup, Farm, Field, UserNotification

OUTCOMES = ("improved", "no_change", "worse", "not_treated")
HEALTHY_WORDS = ("healthy",)


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def followup_days() -> float:
    return max(0.0, _float_env("AGRIGUARDIAN_FOLLOWUP_DAYS", 7.0))


def outbreak_settings() -> dict:
    return {
        "radius_km": max(1.0, _float_env("AGRIGUARDIAN_OUTBREAK_RADIUS_KM", 25.0)),
        "window_days": max(1.0, _float_env("AGRIGUARDIAN_OUTBREAK_WINDOW_DAYS", 14.0)),
        "min_fields": max(2, int(_float_env("AGRIGUARDIAN_OUTBREAK_MIN_FIELDS", 3))),
        "min_confidence": min(1.0, max(0.0, _float_env("AGRIGUARDIAN_OUTBREAK_MIN_CONFIDENCE", 0.6))),
    }


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def is_diagnosis(analysis: Analysis) -> bool:
    """A completed result that names a condition (not abstained, not healthy)."""
    if str(analysis.status or "").lower() != "completed" or analysis.abstained or not analysis.disease_name:
        return False
    name = analysis.disease_name.strip().casefold()
    return bool(name) and not any(word in name for word in HEALTHY_WORDS)


# ---------------------------------------------------------------- follow-ups
def ensure_followups(db: Session, *, owner_id: UUID | None = None, now: datetime | None = None, lookback_days: int = 60, limit: int = 500) -> int:
    """Create missing follow-up rows for recent diagnoses. Returns how many were created."""
    now = now or datetime.now(timezone.utc)
    query = (
        select(Analysis)
        .outerjoin(AnalysisFollowup, AnalysisFollowup.analysis_id == Analysis.id)
        .where(AnalysisFollowup.id.is_(None), Analysis.owner_id.is_not(None), Analysis.created_at >= now - timedelta(days=lookback_days))
        .order_by(Analysis.created_at.desc())
        .limit(limit)
    )
    if owner_id is not None:
        query = query.where(Analysis.owner_id == owner_id)
    created = 0
    delay = timedelta(days=followup_days())
    for analysis in db.scalars(query).all():
        if not is_diagnosis(analysis):
            continue
        db.add(AnalysisFollowup(
            analysis_id=analysis.id, owner_id=analysis.owner_id, due_at=_utc(analysis.created_at) + delay,
            status="due", created_at=now, updated_at=now,
        ))
        created += 1
    if created:
        db.flush()
    return created


def followup_view(row: AnalysisFollowup, analysis: Analysis | None, later: Analysis | None, now: datetime) -> dict:
    due_at = _utc(row.due_at)
    return {
        "id": str(row.id),
        "analysis_id": str(row.analysis_id),
        "status": row.status,
        "due_at": due_at.isoformat(),
        "is_due": row.status == "due" and due_at <= now,
        "outcome": row.outcome,
        "notes": row.notes,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "condition": analysis.disease_name if analysis else None,
        "crop_name": analysis.crop_name if analysis else None,
        "field_id": str(analysis.field_id) if analysis and analysis.field_id else None,
        "crop_cycle_id": str(analysis.crop_cycle_id) if analysis and analysis.crop_cycle_id else None,
        "diagnosed_at": _utc(analysis.created_at).isoformat() if analysis else None,
        "followup_analysis": None if later is None else {
            "id": str(later.id), "health_status": later.health_status, "condition": later.disease_name,
            "abstained": later.abstained, "created_at": _utc(later.created_at).isoformat(),
        },
    }


def list_followups(db: Session, owner_id: UUID, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    ensure_followups(db, owner_id=owner_id, now=now)
    rows = db.scalars(
        select(AnalysisFollowup).where(AnalysisFollowup.owner_id == owner_id).order_by(AnalysisFollowup.due_at.asc())
    ).all()
    ids = [row.analysis_id for row in rows]
    analyses = {a.id: a for a in db.scalars(select(Analysis).where(Analysis.id.in_(ids))).all()} if ids else {}
    later_by_previous: dict[UUID, Analysis] = {}
    if ids:
        for later in db.scalars(select(Analysis).where(Analysis.previous_analysis_id.in_(ids), Analysis.owner_id == owner_id).order_by(Analysis.created_at.asc())).all():
            later_by_previous[later.previous_analysis_id] = later  # newest wins
    views = []
    for row in rows:
        later = analyses.get(row.followup_analysis_id) if row.followup_analysis_id else None
        if later is None and row.followup_analysis_id:
            later = db.get(Analysis, row.followup_analysis_id)
        views.append(followup_view(row, analyses.get(row.analysis_id), later or later_by_previous.get(row.analysis_id), now))
    return {
        "due": [v for v in views if v["is_due"]],
        "upcoming": [v for v in views if v["status"] == "due" and not v["is_due"]],
        "completed": sorted([v for v in views if v["status"] != "due"], key=lambda v: v["completed_at"] or "", reverse=True)[:20],
        "followup_days": followup_days(),
    }


def complete_followup(db: Session, row: AnalysisFollowup, *, outcome: str | None, notes: str | None, followup_analysis_id: UUID | None, dismiss: bool = False, now: datetime | None = None) -> AnalysisFollowup:
    now = now or datetime.now(timezone.utc)
    if dismiss:
        row.status = "dismissed"
    else:
        if outcome not in OUTCOMES:
            raise ValueError("Choose how the crop is doing: improved, no change, worse or not treated.")
        row.status = "done"
        row.outcome = outcome
    if followup_analysis_id is not None:
        later = db.scalar(select(Analysis).where(Analysis.id == followup_analysis_id, Analysis.owner_id == row.owner_id))
        if later is None:
            raise LookupError("Follow-up photo analysis not found")
        row.followup_analysis_id = later.id
    row.notes = (notes or "").strip() or None
    row.completed_at = now
    row.updated_at = now
    return row


def notify_due_followups(db: Session, now: datetime | None = None, limit: int = 500) -> int:
    now = now or datetime.now(timezone.utc)
    rows = db.scalars(
        select(AnalysisFollowup).where(AnalysisFollowup.status == "due", AnalysisFollowup.due_at <= now, AnalysisFollowup.notified_at.is_(None)).limit(limit)
    ).all()
    for row in rows:
        analysis = db.get(Analysis, row.analysis_id)
        condition = analysis.disease_name if analysis else "the condition"
        notify_user(db, owner_id=row.owner_id, notification_type="followup_due",
                    title="How is your crop doing?",
                    message=f"It has been {int(followup_days())} days since {condition} was observed. Record whether the crop improved and take a follow-up photo.",
                    resource_type="analysis_followup", resource_id=row.id)
        row.notified_at = now
    return len(rows)


def efficacy_by_condition(db: Session) -> dict[str, dict]:
    """Farmer-reported outcomes per condition (for agronomists reviewing treatments)."""
    rows = db.execute(
        select(Analysis.disease_name, AnalysisFollowup.outcome)
        .join(Analysis, Analysis.id == AnalysisFollowup.analysis_id)
        .where(AnalysisFollowup.status == "done", AnalysisFollowup.outcome.is_not(None))
    ).all()
    result: dict[str, dict] = defaultdict(lambda: {key: 0 for key in OUTCOMES})
    for condition, outcome in rows:
        if condition:
            result[condition][outcome] += 1
    return dict(result)


# ---------------------------------------------------------------- outbreak alerts
def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def field_point(field: Field) -> tuple[float, float] | None:
    if field.latitude is not None and field.longitude is not None:
        return float(field.latitude), float(field.longitude)
    boundary = field.boundary
    try:
        ring = boundary["coordinates"][0]
        points = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
        if not points:
            return None
        return sum(float(p[1]) for p in points) / len(points), sum(float(p[0]) for p in points) / len(points)
    except (TypeError, KeyError, IndexError, ValueError):
        return None


def distance_band(km: float) -> int:
    """Distance rounded up to the next 5 km, so a neighbour's exact location is never revealed."""
    return max(5, int(math.ceil(km / 5.0)) * 5)


def condition_key(condition: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", condition.casefold()).strip("_")[:60]


def recent_cases(db: Session, now: datetime, settings: dict) -> list[dict]:
    since = now - timedelta(days=settings["window_days"])
    rows = db.execute(
        select(Analysis, Field, AnalysisFeedback.verdict)
        .join(Field, Field.id == Analysis.field_id)
        .outerjoin(AnalysisFeedback, AnalysisFeedback.analysis_id == Analysis.id)
        .where(Analysis.created_at >= since, Analysis.status == "completed", Analysis.abstained.is_(False), Analysis.disease_name.is_not(None))
        .order_by(Analysis.created_at.desc())
        .limit(5000)
    ).all()
    cases = []
    for analysis, field, verdict in rows:
        if not is_diagnosis(analysis) or verdict == "INCORRECT":
            continue
        confident = analysis.confidence is not None and analysis.confidence >= settings["min_confidence"]
        if not (confident or verdict == "CORRECT"):
            continue
        point = field_point(field)
        if point is None:
            continue
        cases.append({"field_id": field.id, "point": point, "condition": analysis.disease_name.strip(),
                      "crop": analysis.crop_name, "owner_id": analysis.owner_id, "seen_at": _utc(analysis.created_at)})
    return cases


def outbreaks_for_owner(db: Session, owner_id: UUID, now: datetime | None = None, cases: list[dict] | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    settings = outbreak_settings()
    fields = db.execute(
        select(Field, Farm).join(Farm, Farm.id == Field.farm_id)
        .where(Farm.owner_id == owner_id, Farm.archived_at.is_(None), Field.archived_at.is_(None))
    ).all()
    cases = recent_cases(db, now, settings) if cases is None else cases
    alerts = []
    fields_without_location = 0
    for field, farm in fields:
        point = field_point(field)
        if point is None:
            fields_without_location += 1
            continue
        groups: dict[str, dict] = {}
        for case in cases:
            km = haversine_km(point[0], point[1], case["point"][0], case["point"][1])
            if km > settings["radius_km"]:
                continue
            group = groups.setdefault(case["condition"].casefold(), {"condition": case["condition"], "fields": set(), "crops": set(), "latest": case["seen_at"], "nearest_other_km": None, "includes_yours": False})
            group["fields"].add(case["field_id"])
            if case["crop"]:
                group["crops"].add(case["crop"])
            group["latest"] = max(group["latest"], case["seen_at"])
            if case["field_id"] == field.id:
                group["includes_yours"] = True
            elif group["nearest_other_km"] is None or km < group["nearest_other_km"]:
                group["nearest_other_km"] = km
        for group in groups.values():
            if len(group["fields"]) < settings["min_fields"]:
                continue
            alerts.append({
                "field_id": str(field.id), "field_name": field.name, "farm_name": farm.name,
                "condition": group["condition"], "condition_key": condition_key(group["condition"]),
                "fields_affected": len(group["fields"]), "includes_your_field": group["includes_yours"],
                "within_km": distance_band(group["nearest_other_km"]) if group["nearest_other_km"] is not None else distance_band(0),
                "crops": sorted(group["crops"]), "latest_seen": group["latest"].isoformat(),
            })
    alerts.sort(key=lambda a: (-a["fields_affected"], a["field_name"]))
    return {"alerts": alerts, "settings": settings, "fields_checked": len(fields) - fields_without_location, "fields_without_location": fields_without_location}


def notify_outbreaks(db: Session, now: datetime | None = None) -> int:
    """Notify each farmer once per (field, condition) per window."""
    now = now or datetime.now(timezone.utc)
    settings = outbreak_settings()
    cases = recent_cases(db, now, settings)
    if not cases:
        return 0
    owners = db.scalars(select(Farm.owner_id).where(Farm.owner_id.is_not(None), Farm.archived_at.is_(None)).distinct()).all()
    since = now - timedelta(days=settings["window_days"])
    sent = 0
    for owner_id in owners:
        for alert in outbreaks_for_owner(db, owner_id, now, cases)["alerts"]:
            resource_id = f"{alert['field_id']}:{alert['condition_key']}"[:80]
            exists = db.scalar(select(UserNotification.id).where(and_(
                UserNotification.owner_id == owner_id, UserNotification.notification_type == "outbreak_alert",
                UserNotification.resource_id == resource_id, UserNotification.created_at >= since)))
            if exists:
                continue
            notify_user(db, owner_id=owner_id, notification_type="outbreak_alert",
                        title=f"{alert['condition']} reported near {alert['field_name']}",
                        message=(f"{alert['fields_affected']} fields within {alert['within_km']} km had {alert['condition']} in the last "
                                 f"{int(settings['window_days'])} days. Scout {alert['field_name']} this week and take a photo if you see symptoms."),
                        resource_type="outbreak_alert", resource_id=resource_id)
            sent += 1
    return sent


def run_daily(db: Session, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    created = ensure_followups(db, now=now, limit=2000)
    notified = notify_due_followups(db, now)
    outbreaks = notify_outbreaks(db, now)
    db.commit()
    return {"followups_created": created, "followups_notified": notified, "outbreak_notifications": outbreaks}
