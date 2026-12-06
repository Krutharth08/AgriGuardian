from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import get_owned_field_or_404
from backend.app.database import get_db
from database.config import settings
from database.models import Analysis


satellite_router = APIRouter(prefix="/satellite", tags=["Satellite"])
risk_router = APIRouter(prefix="/risk", tags=["Risk"])
recommendation_router = APIRouter(prefix="/recommendations", tags=["Recommendations"])


# GET /weather/fields/{field_id} moved to backend/app/api/v1/weather_alerts.py (farm planning forecast).


@satellite_router.get("/fields/{field_id}")
def field_satellite(field_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    field = get_owned_field_or_404(field_id, user.id, db)
    if not settings.satellite_provider or not settings.satellite_api_key:
        return {"status": "not_configured", "message": "Satellite service is not configured.", "field_id": field.id, "acquisitions": []}
    return {"status": "provider_adapter_unavailable", "message": "The configured satellite provider has no active adapter.", "field_id": field.id, "acquisitions": []}


@risk_router.get("/fields/{field_id}")
def field_risk(field_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    field = get_owned_field_or_404(field_id, user.id, db)
    latest = db.scalar(
        select(Analysis).where(Analysis.owner_id == user.id, Analysis.field_id == field.id, Analysis.status == "completed").order_by(Analysis.created_at.desc()).limit(1)
    )
    drivers = []
    if latest is not None and latest.health_status in {"unhealthy", "uncertain"}:
        drivers.append({"type": "ai_observation", "analysis_id": str(latest.id), "health_status": latest.health_status, "condition": latest.disease_name})
    return {"status": "insufficient_data", "message": "Insufficient data for reliable risk assessment.", "field_id": field.id, "level": None, "drivers": drivers, "evaluated_at": None}


@recommendation_router.get("")
def list_recommendations(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    analyses = db.scalars(
        select(Analysis).where(Analysis.owner_id == user.id, Analysis.status == "completed", Analysis.health_status.in_(["unhealthy", "uncertain"])).order_by(Analysis.created_at.desc()).limit(100)
    ).all()
    recommendations = []
    for analysis in analyses:
        recommendations.append({
            "id": f"analysis-review:{analysis.id}", "source": "rule_based_ai_observation",
            "title": "Verify the field observation in person",
            "description": "Inspect a representative area and consult a qualified agronomist. Do not apply treatment based on this unverified model output.",
            "reason": "The saved Health Gate observation was " + str(analysis.health_status) + ".",
            "priority": "review", "evidence": [{"analysis_id": str(analysis.id), "health_status": analysis.health_status, "condition": analysis.disease_name}],
            "confidence": None, "safety_note": "This is a field-check prompt, not a diagnosis or chemical treatment instruction.",
            "created_at": analysis.created_at,
        })
    return recommendations

