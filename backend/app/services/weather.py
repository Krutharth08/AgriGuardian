"""Weather adapter: Open-Meteo first, MET Norway Locationforecast 2.0 as automatic fallback.

Used by the drone preflight gate (spec §E.9, fetch/evaluate) and the farm forecast + alerts (fetch_forecast).
Open-Meteo answers HTTP 429 to Vercel's shared egress IPs, so when Open-Meteo fails (429, 5xx, timeout,
network error or a malformed answer) the same normalised record is built from MET Norway
(services/met_norway.py). Every record says which provider was used: "source"/"provider" is
"open-meteo" or "met-norway", with source_name, source_url, attribution and license_url for the UI.

Fail closed: if both providers fail, or a value is missing, weather_ok=False with the reason
"weather unavailable". Nothing is substituted.
Coordinates sent to either provider are rounded to 2 decimals (~1 km).

The default limits are PLACEHOLDERS. Before any real-world use they must be
checked against the current MoA&FW/CIB&RC SOP for drone pesticide application
and the product label. The UI shows them as "configured limits".
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

import httpx

from backend.app.services import met_norway


logger = logging.getLogger("agriguardian.weather")
UNAVAILABLE = "weather unavailable"
CURRENT_FIELDS = ("wind_speed_10m", "wind_gusts_10m", "precipitation", "temperature_2m", "relative_humidity_2m")
HOURLY_FIELDS = ("precipitation", "precipitation_probability", "wind_speed_10m", "wind_gusts_10m")
TIMEOUT_S = 5.0

# Test hook: tests replace this with an httpx.MockTransport. Production leaves it None.
# MET Norway requests use _met_transport when set, else _transport (so a mock never lets a request go online).
_transport: httpx.BaseTransport | None = None
_met_transport: httpx.BaseTransport | None = None

PROVIDERS = {
    "open-meteo": {"source_name": "Open-Meteo", "source_url": "https://open-meteo.com/",
                   "attribution": "Weather data by Open-Meteo.com (CC BY 4.0)",
                   "license_url": "https://creativecommons.org/licenses/by/4.0/"},
    met_norway.PROVIDER: {"source_name": met_norway.SOURCE_NAME, "source_url": met_norway.SOURCE_URL,
                          "attribution": met_norway.ATTRIBUTION, "license_url": met_norway.LICENSE_URL},
}
# Values a provider structurally lacks are named in the blocked reasons (MET has no gusts or
# precipitation probability outside the Nordic area), so the operator sees why the gate blocked.
MISSING_LABELS = {"wind": "wind speed", "gust": "wind gusts", "precip_now": "precipitation",
                  "temp": "temperature", "hourly_precip": "hourly precipitation",
                  "hourly_prob": "precipitation probability"}


def provider_info(provider: str | None) -> dict:
    """{"provider", "source", "source_name", "source_url", "attribution", "license_url"} for a provider id."""
    info = PROVIDERS.get(provider or "", {})
    return {"provider": provider, "source": provider, "source_name": info.get("source_name"),
            "source_url": info.get("source_url"), "attribution": info.get("attribution"),
            "license_url": info.get("license_url")}


def reset_provider_state() -> None:
    """Clear the MET Norway cache and 429 back-off (tests)."""
    met_norway.reset_state()


def _met_transport_in_use() -> httpx.BaseTransport | None:
    return _met_transport if _met_transport is not None else _transport


def _open_meteo_get(params: dict, *, parse) -> tuple[dict | None, str | None]:
    """GET Open-Meteo with one retry; (parsed, None) or (None, error). A 429 is not retried (be polite)."""
    last_error = None
    for _attempt in range(2):  # one retry
        try:
            with httpx.Client(timeout=TIMEOUT_S, transport=_transport, follow_redirects=False) as client:
                response = client.get(open_meteo_url(), params=params)
            if response.status_code != 200:
                last_error = f"HTTP {response.status_code}"
                if response.status_code == 429:
                    break
                continue
            payload = response.json()
            if not isinstance(payload, dict):  # QA-01: a list/null/number body is "unavailable", never a 500
                last_error = "non-object JSON"
                continue
            parsed, error = parse(payload)
            if error:
                last_error = error
                continue
            return parsed, None
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            last_error = type(exc).__name__
    return None, last_error


def _with_fallback(record: dict, om_error: str | None, build_met) -> dict:
    """Open-Meteo failed: try MET Norway. Both failing keeps the Open-Meteo record with ok=False.

    `error` stays Open-Meteo's error (as before the fallback existed); `fallback_error` is MET Norway's.
    """
    logger.warning("Open-Meteo fetch failed: %s", om_error)
    record["error"] = om_error
    record["fallback_error"] = None
    record["providers_tried"] = ["open-meteo"]
    if not met_norway.enabled():
        return record
    record["providers_tried"].append(met_norway.PROVIDER)
    met = met_norway.get_timeseries(record["query"]["latitude"], record["query"]["longitude"],
                                    transport=_met_transport_in_use())
    if not met["ok"]:
        logger.warning("MET Norway fallback failed too: %s", met["error"])
        record["fallback_error"] = met["error"]
        return record
    built = build_met(met["timeseries"])
    if built is None:
        record["fallback_error"] = "no usable data"
        return record
    fallback = {**record, **provider_info(met_norway.PROVIDER), "ok": True, "error": None, "fallback_error": None,
                "fallback_reason": f"open-meteo: {om_error}", "fetched_at": datetime.now(timezone.utc).isoformat()}
    fallback.update(built)
    return fallback


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def thresholds(mission_type: str) -> dict:
    if mission_type == "survey":
        return {
            "max_wind_kmh": _env_float("AGRIGUARDIAN_SURVEY_MAX_WIND_KMH", 20),
            "max_precip_mm": _env_float("AGRIGUARDIAN_SURVEY_MAX_PRECIP_MM", 0.5),
            "lookahead_h": int(_env_float("AGRIGUARDIAN_SPRAY_LOOKAHEAD_H", 2)),
            "placeholder_limits": True,
        }
    return {
        "max_wind_kmh": _env_float("AGRIGUARDIAN_SPRAY_MAX_WIND_KMH", 10),
        "max_gust_kmh": _env_float("AGRIGUARDIAN_SPRAY_MAX_GUST_KMH", 15),
        "max_precip_mm": _env_float("AGRIGUARDIAN_SPRAY_MAX_PRECIP_MM", 0.0),
        "max_precip_prob_pct": _env_float("AGRIGUARDIAN_SPRAY_MAX_PRECIP_PROB_PCT", 30),
        "max_temp_c": _env_float("AGRIGUARDIAN_SPRAY_MAX_TEMP_C", 35),
        "lookahead_h": int(_env_float("AGRIGUARDIAN_SPRAY_LOOKAHEAD_H", 2)),
        "placeholder_limits": True,
    }


def open_meteo_url() -> str:
    return os.getenv("AGRIGUARDIAN_OPEN_METEO_URL", "https://api.open-meteo.com/v1/forecast")


def query_params(lat: float, lon: float) -> dict:
    return {
        "latitude": f"{round(lat, 2):.2f}",
        "longitude": f"{round(lon, 2):.2f}",
        "current": ",".join(CURRENT_FIELDS),
        "hourly": ",".join(HOURLY_FIELDS),
        "forecast_hours": "3",
        "wind_speed_unit": "kmh",
        "timezone": "Asia/Kolkata",
    }


def _as_list(value) -> list:
    return list(value) if isinstance(value, list) else []


def fetch(lat: float, lon: float) -> dict:
    """Return {"ok", "fetched_at", "source", "provider", ..., "query": {...rounded coords}, "current", "hourly", "error"}."""
    params = query_params(lat, lon)
    record = {"ok": False, "fetched_at": datetime.now(timezone.utc).isoformat(), **provider_info("open-meteo"),
              "query": {"latitude": float(params["latitude"]), "longitude": float(params["longitude"])},
              "current": None, "hourly": None, "error": None}

    def parse(payload):
        current = payload.get("current")
        hourly = payload.get("hourly")
        current = current if isinstance(current, dict) else {}
        hourly = hourly if isinstance(hourly, dict) else {}
        return {"current": {key: current.get(key) for key in ("time", *CURRENT_FIELDS)},
                "hourly": {key: _as_list(hourly.get(key)) for key in ("time", *HOURLY_FIELDS)}}, None

    parsed, error = _open_meteo_get(params, parse=parse)
    if parsed is not None:
        record.update(parsed, ok=True, fetched_at=datetime.now(timezone.utc).isoformat())
        return record

    def from_met(timeseries):
        current, hourly = met_norway.current(timeseries, now=datetime.now(timezone.utc), hours=int(params["forecast_hours"]))
        if current["time"] is None:
            return None  # no step for the current hour (stale answer): fail closed
        return {"current": current, "hourly": hourly}

    return _with_fallback(record, error, from_met)


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def evaluate(record: dict, mission_type: str) -> tuple[bool, list[str], dict]:
    """(weather_ok, blocked_reasons, thresholds). Missing data always blocks."""
    limits = thresholds(mission_type)
    if not record.get("ok"):
        return False, [UNAVAILABLE], limits
    current = record.get("current") or {}
    hourly = record.get("hourly") or {}
    lookahead = max(1, limits["lookahead_h"])
    wind = _number(current.get("wind_speed_10m"))
    gust = _number(current.get("wind_gusts_10m"))
    precip_now = _number(current.get("precipitation"))
    temp = _number(current.get("temperature_2m"))
    hourly_precip = [_number(v) for v in (hourly.get("precipitation") or [])[:lookahead]]
    hourly_prob = [_number(v) for v in (hourly.get("precipitation_probability") or [])[:lookahead]]
    required = [wind, precip_now]
    if mission_type == "spray":
        required += [gust, temp]
        if len(hourly_precip) < lookahead or len(hourly_prob) < lookahead:
            return False, [UNAVAILABLE], limits
        required += hourly_precip + hourly_prob
    if any(value is None for value in required):
        reasons = [UNAVAILABLE]
        if record.get("provider") not in (None, "open-meteo"):
            # Fallback provider (MET Norway) structurally lacks some values; say which ones, never pass on them.
            named = {"wind": [wind], "precip_now": [precip_now]}
            if mission_type == "spray":
                named.update(gust=[gust], temp=[temp], hourly_precip=hourly_precip, hourly_prob=hourly_prob)
            missing = [MISSING_LABELS[key] for key, values in named.items() if any(v is None for v in values)]
            reasons.append(f"not provided by {record.get('source_name') or record.get('provider')}: {', '.join(missing)}")
        return False, reasons, limits
    reasons = []
    if wind > limits["max_wind_kmh"]:
        reasons.append(f"wind {wind:g} km/h > {limits['max_wind_kmh']:g} km/h")
    precip_values = [precip_now] + [v for v in hourly_precip if v is not None]
    if max(precip_values) > limits["max_precip_mm"]:
        reasons.append(f"precipitation {max(precip_values):g} mm > {limits['max_precip_mm']:g} mm (now or next {lookahead} h)")
    if mission_type == "spray":
        if gust > limits["max_gust_kmh"]:
            reasons.append(f"gusts {gust:g} km/h > {limits['max_gust_kmh']:g} km/h")
        if max(hourly_prob) > limits["max_precip_prob_pct"]:
            reasons.append(f"precipitation probability {max(hourly_prob):g}% > {limits['max_precip_prob_pct']:g}% (next {lookahead} h)")
        if temp > limits["max_temp_c"]:
            reasons.append(f"temperature {temp:g} °C > {limits['max_temp_c']:g} °C")
    return not reasons, reasons, limits


# ---------------------------------------------------------------------------
# Farm planning (docs/farm_planning/SPEC.md section 1): 7-day forecast for weather alerts.
# Same client, retry and fail-closed rules as fetch(): any error -> ok=False, nothing substituted.
# ---------------------------------------------------------------------------
FORECAST_DAILY_FIELDS = (
    "weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_sum",
    "precipitation_probability_max", "wind_gusts_10m_max",
)
FORECAST_HOURLY_FIELDS = ("weather_code",)
FORECAST_DAYS = 7


def forecast_params(lat: float, lon: float) -> dict:
    return {
        "latitude": f"{round(lat, 2):.2f}",
        "longitude": f"{round(lon, 2):.2f}",
        "daily": ",".join(FORECAST_DAILY_FIELDS),
        "hourly": ",".join(FORECAST_HOURLY_FIELDS),
        "forecast_days": str(FORECAST_DAYS),
        "wind_speed_unit": "kmh",
        "precipitation_unit": "mm",
        "temperature_unit": "celsius",
        "timezone": "Asia/Kolkata",
    }


def fetch_forecast(lat: float, lon: float) -> dict:
    """Return {"ok", "fetched_at", "source", "provider", ..., "query", "daily", "hourly", "error"}.

    `daily` maps "time" and each FORECAST_DAILY_FIELDS name to a list (dates are local IST days);
    `hourly` maps "time" and "weather_code" to lists. A missing/odd payload is ok=False.
    From MET Norway, `daily` also has "wind_speed_10m_max" and "coverage_hours" (see met_norway.daily).
    """
    params = forecast_params(lat, lon)
    record = {"ok": False, "fetched_at": datetime.now(timezone.utc).isoformat(), **provider_info("open-meteo"),
              "query": {"latitude": float(params["latitude"]), "longitude": float(params["longitude"])},
              "daily": None, "hourly": None, "error": None}

    def parse(payload):
        daily = payload.get("daily")
        hourly = payload.get("hourly")
        if not isinstance(daily, dict) or not _as_list(daily.get("time")):
            return None, "no daily data"
        hourly = hourly if isinstance(hourly, dict) else {}
        return {"daily": {key: _as_list(daily.get(key)) for key in ("time", *FORECAST_DAILY_FIELDS)},
                "hourly": {key: _as_list(hourly.get(key)) for key in ("time", *FORECAST_HOURLY_FIELDS)}}, None

    parsed, error = _open_meteo_get(params, parse=parse)
    if parsed is not None:
        record.update(parsed, ok=True, fetched_at=datetime.now(timezone.utc).isoformat())
        return record

    def from_met(timeseries):
        today = datetime.now(timezone.utc).astimezone(met_norway.IST).date()
        built = met_norway.daily(timeseries, start_day=today, days=FORECAST_DAYS)
        daily = built["daily"]
        if not any(value is not None for key in ("precipitation_sum", "temperature_2m_max", "weather_code") for value in daily[key]):
            return None  # nothing for the requested IST days: fail closed
        return built

    return _with_fallback(record, error, from_met)
