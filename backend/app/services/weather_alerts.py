"""Weather alerts for fields from the 7-day forecast (docs/farm_planning/SPEC.md section 1).

Provider: Open-Meteo, or MET Norway when Open-Meteo fails (weather.fetch_forecast); each alert stores
which one in `source`. With MET Norway outside the Nordic area there are no gusts: high_wind then fires
only from the sustained wind (gusts are always >= the sustained wind, so this never over-warns), and
thunder codes come from MET symbols (95 only; MET has no hail symbol, so never 96/99).

Rules (defaults; each overridable by environment variable):

  heavy_rain            daily precipitation >= 64.5 mm   warning   AGRIGUARDIAN_ALERT_HEAVY_RAIN_MM
  very_heavy_rain       daily precipitation >= 115.6 mm  severe    AGRIGUARDIAN_ALERT_VERY_HEAVY_RAIN_MM
  extremely_heavy_rain  daily precipitation >= 204.5 mm  extreme   AGRIGUARDIAN_ALERT_EXTREMELY_HEAVY_RAIN_MM
  high_wind             daily max gust >= 50 km/h        warning   AGRIGUARDIAN_ALERT_WIND_GUST_KMH
                        (no gust in the forecast: daily max sustained wind >= the same limit)
  thunderstorm_hail     WMO code 95 / 96 / 99            warning (96, 99: severe)
  heat                  daily max temperature >= 40 C    warning   AGRIGUARDIAN_ALERT_HEAT_C
                                              >= 45 C    severe    AGRIGUARDIAN_ALERT_HEAT_SEVERE_C
  cold_frost            daily min temperature <= 2 C     warning   AGRIGUARDIAN_ALERT_COLD_C

Rain categories were verified on 2026-12-03 against the legend of an IMD national press
release (internal.imd.gov.in/press_release/20240816_pr_3159.pdf): "Heavy Rain: 64.5-115.5mm,
Very Heavy Rain: 115.6-204.4mm, Extremely Heavy Rain: >204.4mm" (24-hour totals). IMD measures
24 h from 08:30 IST; Open-Meteo daily sums are calendar days in IST, so the comparison is
approximate. Wind, heat and cold limits are product defaults, not IMD warning criteria.

Rain is one family: a field/day keeps a single rain alert, upgraded in place (heavy ->
very heavy -> extremely heavy). Any severity upgrade notifies again; same or lower severity
never re-notifies. Fetch failures are logged and never create alerts.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.services import weather
from backend.app.services.audit import write_audit
from backend.app.services.notifications import notify_user
from backend.app.services.push import queue_push
from database.models import Farm, Field, User, WeatherAlert


logger = logging.getLogger("agriguardian.weather_alerts")
IST = timezone(timedelta(hours=5, minutes=30), "IST")  # fixed offset, no DST; avoids tzdata on Windows
SEVERITY_RANK = {"warning": 1, "severe": 2, "extreme": 3}
RAIN_CODES = ("heavy_rain", "very_heavy_rain", "extremely_heavy_rain")
THUNDER_CODES = {95: "warning", 96: "severe", 99: "severe"}
GRID_DEG = 0.05
MAX_CONSECUTIVE_FAILURES = 3
IMD_RAIN_SOURCE = "https://internal.imd.gov.in/press_release/20240816_pr_3159.pdf"

TITLES = {
    "heavy_rain": "Heavy rain forecast",
    "very_heavy_rain": "Very heavy rain forecast",
    "extremely_heavy_rain": "Extremely heavy rain forecast",
    "high_wind": "Strong wind gusts forecast",
    "thunderstorm_hail": "Thunderstorm forecast",
    "heat": "Very high temperature forecast",
    "cold_frost": "Cold night / frost risk forecast",
}
# Practical, non-chemical advice only (spec: no chemical advice here).
ADVICE = {
    "heavy_rain": "Clear drainage channels and field outlets. Postpone spraying, fertiliser and irrigation. "
                  "Move harvested produce and stored seed to a dry, raised place.",
    "very_heavy_rain": "Open drainage paths so water does not stand in the field. Do not spray, fertilise or irrigate. "
                       "Cover or move harvested produce, seed and fertiliser bags to a dry, raised place. Keep animals sheltered.",
    "extremely_heavy_rain": "Expect flooding. Secure harvested produce, seed, tools and animals on high ground. "
                            "Do not work in the field during the rain. Follow local disaster-management advice.",
    "high_wind": "Postpone spraying. Stake or support tall crops and young trees where possible. "
                 "Tie down sheds, covers and polythene; secure harvested produce.",
    "thunderstorm_hail": "Stay out of open fields during lightning. Postpone spraying and harvesting on that day. "
                         "Cover harvested produce and nursery beds; shelter animals.",
    "heat": "Irrigate in the early morning or evening if water is available. Avoid field work in the afternoon "
            "and keep water and shade for workers and animals. Use mulch to keep soil moisture.",
    "cold_frost": "Give a light irrigation in the evening before the cold night. Cover nurseries and young plants. "
                  "Smoke or windbreaks may reduce frost damage; protect animals from cold.",
}

_forecast_cache: dict[tuple[float, float], tuple[float, dict]] = {}
FORECAST_CACHE_TTL_S = 30 * 60
# Failed fetches (both providers down) are remembered briefly, in a separate map, so repeated page loads
# do not hit the providers again within the minute. The alert worker (use_cache=False) ignores both caches.
_failure_cache: dict[tuple[float, float], tuple[float, dict]] = {}
FAILURE_CACHE_TTL_S = 60
FORECAST_CACHE_MAX = 5000
_next_cell_offset = 0  # REVIEW S-05: rotate the start cell so a call cap never starves the same cells


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def thresholds() -> dict:
    return {
        "heavy_rain_mm": _env_float("AGRIGUARDIAN_ALERT_HEAVY_RAIN_MM", 64.5),
        "very_heavy_rain_mm": _env_float("AGRIGUARDIAN_ALERT_VERY_HEAVY_RAIN_MM", 115.6),
        "extremely_heavy_rain_mm": _env_float("AGRIGUARDIAN_ALERT_EXTREMELY_HEAVY_RAIN_MM", 204.5),
        "high_wind_gust_kmh": _env_float("AGRIGUARDIAN_ALERT_WIND_GUST_KMH", 50),
        "heat_c": _env_float("AGRIGUARDIAN_ALERT_HEAT_C", 40),
        "heat_severe_c": _env_float("AGRIGUARDIAN_ALERT_HEAT_SEVERE_C", 45),
        "cold_c": _env_float("AGRIGUARDIAN_ALERT_COLD_C", 2),
    }


def interval_minutes() -> float:
    return max(15.0, _env_float("AGRIGUARDIAN_WEATHER_ALERT_INTERVAL_MIN", 180))


def max_pass_seconds() -> float:
    """REVIEW S-07: wall-clock budget for one alert pass, so a slow provider cannot hold the shared drone worker."""
    return max(1.0, _env_float("AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS", 600))


def max_calls_per_cycle() -> int:
    # 8 cycles/day at the default interval x 400 = 3,200 calls/day, under Open-Meteo's 10,000/day fair use.
    return max(1, int(_env_float("AGRIGUARDIAN_WEATHER_MAX_CALLS_PER_CYCLE", 400)))


def today_ist(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(IST).date()


def grid_point(lat: float, lon: float) -> tuple[float, float]:
    """Round to the 0.05 degree grid used to batch fields (about 5 km)."""
    return (round(round(lat / GRID_DEG) * GRID_DEG, 2), round(round(lon / GRID_DEG) * GRID_DEG, 2))


def _number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


# ---------------------------------------------------------------- rule evaluation
def evaluate_day(day: dict, limits: dict | None = None) -> list[dict]:
    """Rule hits for one forecast day: [{"code","severity","value","threshold","unit","rule"}]."""
    limits = limits or thresholds()
    hits: list[dict] = []
    rain = _number(day.get("precipitation_mm"))
    if rain is not None:
        for code, key, severity, label in (
            ("extremely_heavy_rain", "extremely_heavy_rain_mm", "extreme", "IMD extremely heavy rain"),
            ("very_heavy_rain", "very_heavy_rain_mm", "severe", "IMD very heavy rain"),
            ("heavy_rain", "heavy_rain_mm", "warning", "IMD heavy rain"),
        ):
            if rain >= limits[key]:
                hits.append({"code": code, "severity": severity, "value": rain, "threshold": limits[key], "unit": "mm",
                             "rule": f"24-h precipitation >= {limits[key]:g} mm ({label})"})
                break
    gust = _number(day.get("wind_gust_max_kmh"))
    wind = _number(day.get("wind_speed_max_kmh"))
    if gust is not None and gust >= limits["high_wind_gust_kmh"]:
        hits.append({"code": "high_wind", "severity": "warning", "value": gust, "threshold": limits["high_wind_gust_kmh"],
                     "unit": "km/h", "rule": f"maximum wind gust >= {limits['high_wind_gust_kmh']:g} km/h"})
    elif gust is None and wind is not None and wind >= limits["high_wind_gust_kmh"]:
        # No gust data (MET Norway outside the Nordic area): gusts are at least the sustained wind, so this is safe.
        hits.append({"code": "high_wind", "severity": "warning", "value": wind, "threshold": limits["high_wind_gust_kmh"],
                     "unit": "km/h", "rule": f"maximum sustained wind >= {limits['high_wind_gust_kmh']:g} km/h (no gust forecast; gusts are at least this)"})
    codes = [int(c) for c in (day.get("weather_codes") or []) if _number(c) is not None]
    storm = [c for c in codes if c in THUNDER_CODES]
    if storm:
        worst = max(storm, key=lambda c: (SEVERITY_RANK[THUNDER_CODES[c]], c))
        hits.append({"code": "thunderstorm_hail", "severity": THUNDER_CODES[worst], "value": float(worst), "threshold": 95.0,
                     "unit": "wmo_code", "rule": "WMO weather code 95 (thunderstorm), 96 or 99 (thunderstorm with hail)"})
    tmax = _number(day.get("temp_max_c"))
    if tmax is not None and tmax >= limits["heat_c"]:
        severe = tmax >= limits["heat_severe_c"]
        threshold = limits["heat_severe_c"] if severe else limits["heat_c"]
        hits.append({"code": "heat", "severity": "severe" if severe else "warning", "value": tmax, "threshold": threshold,
                     "unit": "°C", "rule": f"maximum temperature >= {threshold:g} °C"})
    tmin = _number(day.get("temp_min_c"))
    if tmin is not None and tmin <= limits["cold_c"]:
        hits.append({"code": "cold_frost", "severity": "warning", "value": tmin, "threshold": limits["cold_c"],
                     "unit": "°C", "rule": f"minimum temperature <= {limits['cold_c']:g} °C"})
    return hits


def summarize(record: dict, limits: dict | None = None) -> list[dict]:
    """Turn a fetch_forecast() record into per-day summaries with live rule flags."""
    if not record.get("ok"):
        return []
    limits = limits or thresholds()
    daily = record.get("daily") or {}
    hourly = record.get("hourly") or {}
    hourly_codes: dict[str, list] = {}
    for stamp, code in zip(hourly.get("time") or [], hourly.get("weather_code") or []):
        if isinstance(stamp, str) and len(stamp) >= 10:
            hourly_codes.setdefault(stamp[:10], []).append(code)

    def column(name, index):
        values = daily.get(name) or []
        return _number(values[index]) if index < len(values) else None

    days = []
    for index, stamp in enumerate(daily.get("time") or []):
        if not isinstance(stamp, str):
            continue
        code = column("weather_code", index)
        day = {
            "date": stamp[:10],
            "weather_code": int(code) if code is not None else None,
            "temp_max_c": column("temperature_2m_max", index),
            "temp_min_c": column("temperature_2m_min", index),
            "precipitation_mm": column("precipitation_sum", index),
            "precipitation_probability_pct": column("precipitation_probability_max", index),
            "wind_gust_max_kmh": column("wind_gusts_10m_max", index),
            "wind_speed_max_kmh": column("wind_speed_10m_max", index),  # MET Norway only; null from Open-Meteo
            "coverage_hours": column("coverage_hours", index),  # MET Norway only: hours of the IST day covered
        }
        codes = ([code] if code is not None else []) + hourly_codes.get(day["date"], [])
        day["flags"] = [
            {key: hit[key] for key in ("code", "severity", "value", "threshold", "unit")}
            for hit in evaluate_day({**day, "weather_codes": codes}, limits)
        ]
        day["_codes"] = codes
        days.append(day)
    return days


def public_days(days: list[dict], today: str | None = None) -> list[dict]:
    """Days for display. With `today` (IST YYYY-MM-DD), days before it are dropped: a forecast cached or fetched
    just before IST midnight must never show yesterday as the first day."""
    return [{key: value for key, value in day.items() if not key.startswith("_")} for day in days
            if today is None or str(day.get("date") or "") >= today]


# ---------------------------------------------------------------- locations
def field_location(db: Session, field: Field) -> tuple[float, float, str] | None:
    """(lat, lon, basis) from the boundary centroid, else the field's own point, else None.

    Farms have no coordinates in this schema, so the field point is the only fallback.
    """
    if field.boundary is not None:
        row = db.execute(
            select(func.ST_Y(func.ST_Centroid(Field.__table__.c.boundary)), func.ST_X(func.ST_Centroid(Field.__table__.c.boundary)))
            .where(Field.__table__.c.id == field.id)
        ).first()
        if row and row[0] is not None and row[1] is not None:
            return float(row[0]), float(row[1]), "boundary_centroid"
    if field.latitude is not None and field.longitude is not None:
        return float(field.latitude), float(field.longitude), "field_point"
    return None


def alert_targets(db: Session) -> list[dict]:
    """Active fields of users who have alerts on, with a usable location."""
    boundary = Field.__table__.c.boundary
    rows = db.execute(
        select(
            Field.id, Field.name, Field.latitude, Field.longitude, Farm.owner_id,
            func.ST_Y(func.ST_Centroid(boundary)), func.ST_X(func.ST_Centroid(boundary)),
        )
        .join(Farm, Field.farm_id == Farm.id)
        .join(User, User.id == Farm.owner_id)
        .where(Field.archived_at.is_(None), Farm.archived_at.is_(None), User.weather_alerts_enabled.is_(True))
        .order_by(Field.id)
    ).all()
    targets = []
    for field_id, name, lat, lon, owner_id, c_lat, c_lon in rows:
        if c_lat is not None and c_lon is not None:
            point = (float(c_lat), float(c_lon))
        elif lat is not None and lon is not None:
            point = (float(lat), float(lon))
        else:
            continue  # no location: skipped; the UI explains how to add one
        targets.append({"field_id": field_id, "field_name": name, "owner_id": owner_id, "grid": grid_point(*point)})
    return targets


# ---------------------------------------------------------------- forecast access
def get_forecast(lat: float, lon: float, *, fetch=None, use_cache: bool = True) -> dict:
    """Forecast for the grid point of (lat, lon); successful results are cached for 30 min in-process."""
    key = grid_point(lat, lon)
    now = time.monotonic()
    if use_cache:
        cached = _forecast_cache.get(key)
        if cached and now - cached[0] < FORECAST_CACHE_TTL_S:
            return cached[1]
        failed = _failure_cache.get(key)
        if failed and now - failed[0] < FAILURE_CACHE_TTL_S:
            return failed[1]
    record = (fetch or weather.fetch_forecast)(*key)
    if record.get("ok"):
        _store(key, now, record)
        _failure_cache.pop(key, None)
    elif use_cache:
        if len(_failure_cache) >= FORECAST_CACHE_MAX:
            _failure_cache.clear()
        _failure_cache[key] = (now, record)
    return record


def _store(key: tuple[float, float], stamp: float, record: dict) -> None:
    """REVIEW S-03: bound the in-process cache (each new grid cell used to add an entry forever)."""
    if len(_forecast_cache) >= FORECAST_CACHE_MAX and key not in _forecast_cache:
        cutoff = time.monotonic() - FORECAST_CACHE_TTL_S
        for stale in [k for k, (t, _r) in _forecast_cache.items() if t < cutoff]:
            del _forecast_cache[stale]
        while len(_forecast_cache) >= FORECAST_CACHE_MAX:
            del _forecast_cache[min(_forecast_cache, key=lambda k: _forecast_cache[k][0])]
    _forecast_cache[key] = (stamp, record)


def clear_cache() -> None:
    _forecast_cache.clear()
    _failure_cache.clear()
    weather.reset_provider_state()


def source_label(source: str | None) -> str:
    return weather.PROVIDERS.get(source or "", {}).get("source_name") or "Open-Meteo"


# ---------------------------------------------------------------- alert upsert
def _message(field_name: str, hit: dict, day: str, source: str = "open-meteo") -> str:
    unit = hit["unit"]
    if unit == "wmo_code":
        value = f"weather code {int(hit['value'])}"
    elif unit == "mm":
        value = f"{hit['value']:g} mm of rain"
    elif unit == "km/h":
        value = f"wind gusts up to {hit['value']:g} km/h"
    else:
        value = f"{hit['value']:g} {unit}"
    credit = " Weather data from MET Norway (CC BY 4.0)." if source == "met-norway" else ""
    return f"{field_name}: {value} forecast on {day} (rule: {hit['rule']}). Source: {source_label(source)} forecast.{credit}"


def upsert_alert(db: Session, *, owner_id: UUID, field_id: UUID, field_name: str, day: date, hit: dict,
                 now: datetime, source: str = "open-meteo") -> str:
    """Create/upgrade one alert. Returns "created", "upgraded" or "unchanged"."""
    family = RAIN_CODES if hit["code"] in RAIN_CODES else (hit["code"],)
    existing = db.scalars(
        select(WeatherAlert).where(WeatherAlert.field_id == field_id, WeatherAlert.forecast_date == day,
                                   WeatherAlert.code.in_(family))
    ).all()
    current = max(existing, key=lambda a: SEVERITY_RANK.get(a.severity, 0)) if existing else None
    if current is not None and SEVERITY_RANK[hit["severity"]] <= SEVERITY_RANK.get(current.severity, 0):
        return "unchanged"
    title = TITLES[hit["code"]]
    source = (source or "open-meteo")[:40]
    message = _message(field_name, hit, day.isoformat(), source)
    if current is None:
        alert = WeatherAlert(
            owner_id=owner_id, field_id=field_id, code=hit["code"], severity=hit["severity"], forecast_date=day,
            value=hit["value"], threshold=hit["threshold"], unit=hit["unit"], rule=hit["rule"], title=title,
            message=message, advice=ADVICE[hit["code"]], source=source, notify_count=1, created_at=now, updated_at=now,
        )
        db.add(alert)
        db.flush()
        outcome = "created"
    else:
        alert = current
        for other in existing:
            if other is not current:  # cannot happen with the family rule, kept defensive
                db.delete(other)
        alert.code, alert.severity, alert.value, alert.threshold = hit["code"], hit["severity"], hit["value"], hit["threshold"]
        alert.unit, alert.rule, alert.title, alert.message, alert.advice = hit["unit"], hit["rule"], title, message, ADVICE[hit["code"]]
        alert.updated_at, alert.source = now, source
        alert.dismissed_at = None  # a worse forecast is a new alert even if the old one was dismissed
        alert.notify_count = (alert.notify_count or 0) + 1
        db.flush()
        outcome = "upgraded"
    severity_word = "" if hit["severity"] == "warning" else f" ({hit['severity']})"
    notify_user(db, owner_id=owner_id, notification_type="weather_alert", title=f"{title}{severity_word}"[:160],
                message=f"{message} Advice: {ADVICE[hit['code']]}", resource_type="weather_alert", resource_id=alert.id)
    # Push text stays generic: no field names or coordinates (push.py rule).
    queue_push(db, user_id=owner_id, title=f"{title}{severity_word}", body="Open AgriGuardian for the field, date and advice.",
               url="/#weather-alerts")
    write_audit(db, actor_id=None, event_type=f"weather_alert.{outcome}", resource_type="weather_alert", resource_id=alert.id,
                details={"field_id": str(field_id), "code": hit["code"], "severity": hit["severity"], "forecast_date": day.isoformat()})
    return outcome


def apply_forecast(db: Session, *, owner_id: UUID, field_id: UUID, field_name: str, days: list[dict],
                   now: datetime | None = None, source: str = "open-meteo") -> dict:
    now = now or datetime.now(timezone.utc)
    today = today_ist(now)
    counts = {"created": 0, "upgraded": 0, "unchanged": 0}
    limits = thresholds()
    for day in days:
        try:
            day_date = date.fromisoformat(day["date"])
        except (KeyError, ValueError):
            continue
        if day_date < today:
            continue
        for hit in evaluate_day({**day, "weather_codes": day.get("_codes", [])}, limits):
            counts[upsert_alert(db, owner_id=owner_id, field_id=field_id, field_name=field_name, day=day_date, hit=hit, now=now,
                                source=source)] += 1
    return counts


def run_cycle(db_factory, *, now: datetime | None = None, fetch=None, clock=time.monotonic) -> dict:
    """One alert pass over all eligible fields, one forecast call per 0.05 degree grid cell (Open-Meteo, else MET Norway).

    `db_factory` returns a new Session (SessionLocal). Each grid cell commits separately so one
    bad cell cannot roll back the others. Failed fetches are counted and skipped.
    """
    now = now or datetime.now(timezone.utc)
    counts = {"fields": 0, "grid_cells": 0, "calls": 0, "failed_calls": 0, "skipped_cells": 0,
              "created": 0, "upgraded": 0, "unchanged": 0, "stopped_early": False, "time_budget_hit": False}
    started, budget = clock(), max_pass_seconds()
    with db_factory() as db:
        targets = alert_targets(db)
    groups: dict[tuple[float, float], list[dict]] = {}
    for target in targets:
        groups.setdefault(target["grid"], []).append(target)
    counts["fields"], counts["grid_cells"] = len(targets), len(groups)
    global _next_cell_offset
    limit = max_calls_per_cycle()
    consecutive_failures = 0
    ordered = sorted(groups.items())
    start = _next_cell_offset % len(ordered) if ordered else 0
    ordered = ordered[start:] + ordered[:start]
    _next_cell_offset = 0
    for index, (grid, fields) in enumerate(ordered):
        if index >= limit:
            counts["skipped_cells"] = len(groups) - limit
            _next_cell_offset = start + limit  # the skipped cells go first next cycle
            logger.warning("Weather alert cycle hit the call limit (%s); %s grid cells wait for the next cycle", limit, counts["skipped_cells"])
            break
        if clock() - started >= budget:
            # S-07: stop cleanly between cells (each cell already committed); the rest go first next cycle.
            counts["skipped_cells"] = len(groups) - index
            counts["time_budget_hit"] = True
            _next_cell_offset = start + index
            logger.warning("Weather alert cycle used its %.0f s budget; %s grid cells wait for the next cycle", budget, counts["skipped_cells"])
            break
        counts["calls"] += 1
        record = get_forecast(*grid, fetch=fetch, use_cache=False)
        if not record.get("ok"):
            counts["failed_calls"] += 1
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                # Both providers look down: stop so the worker goes back to drone jobs; everything is retried next cycle.
                counts["stopped_early"] = True
                logger.warning("Weather alert cycle stopped after %s consecutive fetch failures", consecutive_failures)
                break
            continue  # fail closed: no alerts from missing data; retried next cycle
        consecutive_failures = 0
        _store(grid, time.monotonic(), record)
        days = summarize(record)
        try:
            with db_factory() as db:
                for target in fields:
                    result = apply_forecast(db, owner_id=target["owner_id"], field_id=target["field_id"],
                                            field_name=target["field_name"], days=days, now=now,
                                            source=record.get("source") or "open-meteo")
                    for key, value in result.items():
                        counts[key] += value
                db.commit()
        except Exception:  # noqa: BLE001 - one bad cell must not stop the others
            logger.exception("Weather alert update failed for grid cell %s", grid)
    return counts


# ---------------------------------------------------------------- queries / serialisation
def active_filter(now: datetime | None = None):
    return (WeatherAlert.dismissed_at.is_(None), WeatherAlert.forecast_date >= today_ist(now))


def serialize(alert: WeatherAlert, field: Field | None = None, farm: Farm | None = None) -> dict:
    return {
        "id": str(alert.id), "field_id": str(alert.field_id),
        "field_name": field.name if field else None,
        "farm_id": str(farm.id) if farm else (str(field.farm_id) if field else None),
        "farm_name": farm.name if farm else None,
        "code": alert.code, "severity": alert.severity, "forecast_date": alert.forecast_date.isoformat(),
        "value": alert.value, "threshold": alert.threshold, "unit": alert.unit, "rule": alert.rule,
        "title": alert.title, "message": alert.message, "advice": alert.advice, "source": alert.source,
        "created_at": alert.created_at.isoformat(), "updated_at": alert.updated_at.isoformat(),
        "dismissed_at": alert.dismissed_at.isoformat() if alert.dismissed_at else None,
    }


def list_alerts(db: Session, owner_id: UUID, *, active: bool = True, field_id: UUID | None = None, limit: int = 200) -> list[dict]:
    statement = (
        select(WeatherAlert, Field, Farm)
        .join(Field, Field.id == WeatherAlert.field_id)
        .join(Farm, Farm.id == Field.farm_id)
        .where(WeatherAlert.owner_id == owner_id, Farm.owner_id == owner_id)
    )
    if field_id is not None:
        statement = statement.where(WeatherAlert.field_id == field_id)
    if active:
        # REVIEW Q-08: alerts of archived fields or farms are not shown in active lists.
        statement = statement.where(*active_filter(), Field.archived_at.is_(None), Farm.archived_at.is_(None)).order_by(WeatherAlert.forecast_date, WeatherAlert.created_at.desc())
    else:
        statement = statement.order_by(WeatherAlert.created_at.desc())
    return [serialize(alert, field, farm) for alert, field, farm in db.execute(statement.limit(limit)).all()]
