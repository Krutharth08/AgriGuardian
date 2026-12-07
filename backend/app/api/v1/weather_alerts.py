"""Weather forecast + alerts routes (docs/farm_planning/SPEC.md section 1).

GET /weather/fields/{field_id} replaced the old placeholder in field_services.py; the legacy
keys status/message/field_id/observations are kept so existing clients keep working.
"""
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.ownership import get_owned_field_or_404
from backend.app.database import get_db
from backend.app.services import weather, weather_alerts
from backend.app.services.audit import write_audit
from database.config import settings
from database.models import Farm, Field, User, WeatherAlert


router = APIRouter(prefix="/weather", tags=["Weather"])
SUPPORTED_PROVIDERS = {"", "open-meteo", "openmeteo"}


def _alerts_enabled(db: Session, user_id: UUID) -> bool:
    profile = db.get(User, user_id)
    return bool(profile.weather_alerts_enabled) if profile is not None else True


def _ist_today() -> str:
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()


@router.get("/fields/{field_id}")
def field_weather(field_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    field = get_owned_field_or_404(field_id, user.id, db)
    body = {
        "status": "ok", "reason": None, "message": "", "field_id": str(field.id),
        **weather.provider_info("open-meteo"), "fallback_reason": None, "fetched_at": None,
        "location_basis": None, "alerts_enabled": _alerts_enabled(db, user.id), "days": [],
        "alerts": weather_alerts.list_alerts(db, user.id, active=True, field_id=field.id),
        "thresholds": weather_alerts.thresholds(), "observations": [],
    }
    provider = (settings.weather_provider or "").strip().casefold()
    if provider not in SUPPORTED_PROVIDERS:
        # WEATHER_PROVIDER names a provider this build has no adapter for; say so instead of guessing.
        body.update(status="provider_adapter_unavailable", **weather.provider_info(None),
                    message="The configured weather provider has no active adapter. Leave WEATHER_PROVIDER empty to use Open-Meteo.")
        return body
    location = weather_alerts.field_location(db, field)
    if location is None:
        body.update(status="not_configured", reason="no_location",
                    message="Add a field boundary or the field's latitude/longitude to get weather forecasts and alerts.")
        return body
    lat, lon, basis = location
    body["location_basis"] = basis
    record = weather_alerts.get_forecast(lat, lon)
    if not record.get("ok"):
        # Open-Meteo and the MET Norway fallback both failed (fail closed; nothing substituted).
        body.update(status="unavailable", message="Weather forecast is unavailable right now. Try again later.")
        return body
    provider = record.get("source") or "open-meteo"
    body.update(**weather.provider_info(provider), fallback_reason=record.get("fallback_reason"),
                message=f"7-day forecast from {weather_alerts.source_label(provider)}.", fetched_at=record.get("fetched_at"),
                days=weather_alerts.public_days(weather_alerts.summarize(record), today=_ist_today()))
    return body


@router.get("/alerts")
def list_weather_alerts(active: bool = Query(True), user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return weather_alerts.list_alerts(db, user.id, active=active)


@router.post("/alerts/{alert_id}/dismiss")
def dismiss_weather_alert(alert_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    row = db.execute(
        select(WeatherAlert, Field, Farm)
        .join(Field, Field.id == WeatherAlert.field_id)
        .join(Farm, Farm.id == Field.farm_id)
        .where(WeatherAlert.id == alert_id, WeatherAlert.owner_id == user.id, Farm.owner_id == user.id)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Weather alert not found")
    alert, field, farm = row
    if alert.dismissed_at is None:
        alert.dismissed_at = datetime.now(timezone.utc)
        write_audit(db, actor_id=user.id, event_type="weather_alert.dismissed", resource_type="weather_alert",
                    resource_id=alert.id, details={"field_id": str(alert.field_id), "code": alert.code})
        db.commit()
        db.refresh(alert)
    return weather_alerts.serialize(alert, field, farm)
