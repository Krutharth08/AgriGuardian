"""MET Norway Locationforecast 2.0 adapter: the FALLBACK weather provider when Open-Meteo fails.

Why: Open-Meteo answers HTTP 429 to Vercel's shared egress IPs, so production needs a second free source.
weather.fetch() / weather.fetch_forecast() call this module only after Open-Meteo failed (429, 5xx,
timeout, network error or a malformed answer). If this provider fails too, the caller stays fail-closed.

MET Norway Terms of Service (https://api.met.no/doc/TermsOfService, read 2026-12-06) and how they are met:
  * Identify yourself: every request sends a User-Agent with app name/version and the project site,
    "AgriGuardian/1.0 github.com/Krutharth08/AgriGuardian", plus the contact address from the
    AGRIGUARDIAN_MET_NORWAY_CONTACT environment variable when it is set (the ToS asks for a site OR an
    e-mail; set the contact on the deployment so MET can reach the owner). AGRIGUARDIAN_MET_NORWAY_USER_AGENT
    replaces the whole header. A missing/forbidden User-Agent gets 403; fake or random ones can be banned.
  * Coordinates: at most 4 decimals (5+ decimals get 403). We send 2 decimals (~1 km), the same privacy
    rounding as for Open-Meteo, which also improves cache hits.
  * Caching: the parsed answer is kept in process with its Expires and Last-Modified headers. No identical
    request is made before Expires; after it, the request carries If-Modified-Since = the stored Last-Modified
    and a 304 keeps using the stored data. No HEAD requests.
  * Traffic: < 20 requests/s per application. This process spaces MET requests by MIN_INTERVAL_S (0.1 s,
    so at most 10/s per process); MET is only used as a fallback, so real traffic is far lower.
  * 429 (throttled): stop immediately. The adapter makes no MET request until Retry-After (or
    THROTTLE_S = 10 min) has passed; meanwhile cached data (if not expired) is still served.
  * 203 (product deprecated): logged as a warning, data still used. 403: logged (check User-Agent/coords).
  * HTTPS only; gzip is accepted (httpx default); redirects are followed only to https on the same host.
  * Licence: data is CC BY 4.0 / NLOD 2.0. Every record carries ATTRIBUTION ("Weather data from MET Norway")
    plus licence link and a note that AgriGuardian aggregated it, which the UI shows next to the forecast.
  * The product is not called "Yr" and no Yr logo is used.
  The Locationforecast docs add that identical requests should not repeat more often than every 30 min
  (Nordic) / 3 h (elsewhere); the server's Expires header encodes this and is what we honour
  (DEFAULT_TTL_S when it is missing).

Data model (https://docs.api.met.no/doc/locationforecast/datamodel, https://docs.api.met.no/doc/ForecastJSON):
properties.timeseries[] entries with UTC `time`; data.instant.details (air_temperature degC, wind_speed m/s,
wind_speed_of_gust m/s [complete only, Nordic only, <= +60 h], relative_humidity %), and
next_1_hours / next_6_hours / next_12_hours {summary.symbol_code, details.precipitation_amount mm,
air_temperature_max/min, probability_of_precipitation % [complete only, NOT available outside the Nordic
area]}. Steps are 1 hour for roughly the first 2-3 days, then 6 hours, so later days are coarser.
We request /complete (a superset of /compact) so gusts and precipitation probability are used where MET
has them; for India they are normally absent and stay null (never guessed).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx


logger = logging.getLogger("agriguardian.weather.met_norway")

PROVIDER = "met-norway"
SOURCE_NAME = "MET Norway"
SOURCE_URL = "https://api.met.no/"
ATTRIBUTION = "Weather data from MET Norway (CC BY 4.0); aggregated to IST days and km/h by AgriGuardian"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
DEFAULT_URL = "https://api.met.no/weatherapi/locationforecast/2.0/complete"
DEFAULT_USER_AGENT = "AgriGuardian/1.0 github.com/Krutharth08/AgriGuardian"
TIMEOUT_S = 5.0
MIN_INTERVAL_S = 0.1          # <= 10 requests/s per process (ToS limit: 20/s per application)
DEFAULT_TTL_S = 30 * 60       # used only when the answer has no usable Expires header
MIN_TTL_S = 60                # an Expires in the past still keeps data at least this long (no hammering)
THROTTLE_S = 10 * 60          # back-off after HTTP 429 when there is no Retry-After header
CACHE_MAX = 500
MAX_REDIRECTS = 2

IST = timezone(timedelta(hours=5, minutes=30), "IST")
MS_TO_KMH = 3.6

# ------------------------------------------------------------------ symbol_code -> WMO code
# Closest code of the WMO 4677 subset Open-Meteo uses (and frontend/farm/logic.js knows).
# Approximations (documented in docs/farm_planning/BACKEND_NOTES.md):
#   * MET symbols never carry hail, so every "...andthunder" symbol maps to 95 (thunderstorm);
#     96/99 (thunderstorm with hail) are never produced by this provider.
#   * "sleet" (rain and snow mixed) has no code in the Open-Meteo subset; it is mapped to the snow codes.
#   * "fair" -> 1 (mainly clear). Light/normal/heavy rain -> 61/63/65; showers -> 80/81/82; snow showers -> 85/86.
#   * MET has no drizzle or freezing-rain symbols, so 51-57 and 66/67 are never produced.
SYMBOL_TO_WMO = {
    "clearsky": 0, "fair": 1, "partlycloudy": 2, "cloudy": 3, "fog": 45,
    "lightrain": 61, "rain": 63, "heavyrain": 65,
    "lightrainshowers": 80, "rainshowers": 81, "heavyrainshowers": 82,
    "lightsleet": 71, "sleet": 73, "heavysleet": 75,
    "lightsleetshowers": 85, "sleetshowers": 85, "heavysleetshowers": 86,
    "lightsnow": 71, "snow": 73, "heavysnow": 75,
    "lightsnowshowers": 85, "snowshowers": 85, "heavysnowshowers": 86,
    "lightrainandthunder": 95, "rainandthunder": 95, "heavyrainandthunder": 95,
    "lightrainshowersandthunder": 95, "rainshowersandthunder": 95, "heavyrainshowersandthunder": 95,
    "lightsleetandthunder": 95, "sleetandthunder": 95, "heavysleetandthunder": 95,
    "lightsleetshowersandthunder": 95, "sleetshowersandthunder": 95, "heavysleetshowersandthunder": 95,
    "lightsnowandthunder": 95, "snowandthunder": 95, "heavysnowandthunder": 95,
    "lightsnowshowersandthunder": 95, "snowshowersandthunder": 95, "heavysnowshowersandthunder": 95,
    # MET's own spellings of two symbols (sic, "lights..."):
    "lightssleetshowersandthunder": 95, "lightssnowshowersandthunder": 95,
}
_SYMBOL_SUFFIXES = ("_day", "_night", "_polartwilight")


def symbol_to_wmo(symbol_code) -> int | None:
    """WMO-like code for a MET symbol_code such as "heavyrainandthunder" or "partlycloudy_day"; unknown -> None."""
    if not isinstance(symbol_code, str) or not symbol_code:
        return None
    base = symbol_code.strip().lower()
    for suffix in _SYMBOL_SUFFIXES:
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    if base in SYMBOL_TO_WMO:
        return SYMBOL_TO_WMO[base]
    return 95 if "thunder" in base else None  # a future thunder symbol still counts as thunder


def ms_to_kmh(value) -> float | None:
    number = _number(value)
    return round(number * MS_TO_KMH, 1) if number is not None else None


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def coordinate(value: float) -> str:
    """Privacy rounding to 2 decimals; always within MET's 'max 4 decimals' rule."""
    return f"{round(float(value), 2):.2f}"


# ------------------------------------------------------------------ settings
def enabled() -> bool:
    return os.getenv("AGRIGUARDIAN_MET_NORWAY_ENABLED", "1").strip().casefold() not in ("0", "false", "no", "off")


def url() -> str:
    return os.getenv("AGRIGUARDIAN_MET_NORWAY_URL", DEFAULT_URL)


def user_agent() -> str:
    override = os.getenv("AGRIGUARDIAN_MET_NORWAY_USER_AGENT", "").strip()
    if override:
        return override
    contact = os.getenv("AGRIGUARDIAN_MET_NORWAY_CONTACT", "").strip()
    return f"{DEFAULT_USER_AGENT} {contact}" if contact else DEFAULT_USER_AGENT


# ------------------------------------------------------------------ HTTP + cache (Expires / If-Modified-Since)
_lock = threading.Lock()
_cache: dict[tuple[str, str], dict] = {}
_state = {"throttled_until": 0.0, "last_request": 0.0}


def reset_state() -> None:
    """Forget cached answers and any 429 back-off (tests; never needed in production)."""
    with _lock:
        _cache.clear()
        _state["throttled_until"] = 0.0
        _state["last_request"] = 0.0


def _wall() -> float:
    return time.time()


def _expires_at(response: httpx.Response, now: float) -> float:
    header = response.headers.get("Expires")
    if header:
        try:
            stamp = parsedate_to_datetime(header).timestamp()
            return max(stamp, now + MIN_TTL_S)
        except (TypeError, ValueError, IndexError, OverflowError):
            pass
    return now + DEFAULT_TTL_S


def _retry_after(response: httpx.Response) -> float:
    header = response.headers.get("Retry-After", "")
    try:
        return max(1.0, min(float(header), 3600.0))
    except ValueError:
        return THROTTLE_S


def _wait_for_slot() -> None:
    with _lock:
        now = time.monotonic()
        slot = max(now, _state["last_request"] + MIN_INTERVAL_S)
        _state["last_request"] = slot
    if slot > now:
        time.sleep(slot - now)


def _trim(timeseries: list) -> list[dict]:
    """Keep only the values we use, so the in-process cache stays small (complete.json is large)."""
    keep_instant = ("air_temperature", "wind_speed", "wind_speed_of_gust", "relative_humidity")
    keep_period = ("precipitation_amount", "probability_of_precipitation", "air_temperature_max", "air_temperature_min")
    trimmed = []
    for entry in timeseries:
        if not isinstance(entry, dict) or not isinstance(entry.get("time"), str):
            continue
        data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
        instant_block = data.get("instant") if isinstance(data.get("instant"), dict) else {}
        instant = instant_block.get("details") if isinstance(instant_block.get("details"), dict) else {}
        out = {"time": entry["time"], "instant": {k: instant.get(k) for k in keep_instant}}
        for period in ("next_1_hours", "next_6_hours", "next_12_hours"):
            block = data.get(period)
            if not isinstance(block, dict):
                continue
            summary = block.get("summary") if isinstance(block.get("summary"), dict) else {}
            details = block.get("details") if isinstance(block.get("details"), dict) else {}
            out[period] = {"symbol_code": summary.get("symbol_code"), **{k: details.get(k) for k in keep_period}}
        trimmed.append(out)
    return trimmed


def get_timeseries(lat: float, lon: float, *, transport: httpx.BaseTransport | None = None) -> dict:
    """{"ok", "timeseries", "error", "from_cache", "query"} for the rounded point; honours the ToS cache rules."""
    key = (coordinate(lat), coordinate(lon))
    result = {"ok": False, "timeseries": None, "error": None, "from_cache": False,
              "query": {"latitude": float(key[0]), "longitude": float(key[1])}}
    now = _wall()
    with _lock:
        entry = _cache.get(key)
        throttled_until = _state["throttled_until"]
    if entry and now < entry["expires"]:
        result.update(ok=True, timeseries=entry["timeseries"], from_cache=True)
        return result
    if now < throttled_until:
        result["error"] = "HTTP 429 back-off"
        return result
    headers = {"User-Agent": user_agent(), "Accept": "application/json"}
    if entry and entry.get("last_modified"):
        headers["If-Modified-Since"] = entry["last_modified"]
    target = url()
    allowed_host = urlsplit(target).hostname
    params = {"lat": key[0], "lon": key[1]}
    try:
        _wait_for_slot()
        with httpx.Client(timeout=TIMEOUT_S, transport=transport, follow_redirects=False) as client:
            response = client.get(target, params=params, headers=headers)
            for _hop in range(MAX_REDIRECTS):
                if response.status_code not in (301, 302, 303, 307, 308):
                    break
                next_url = response.url.join(response.headers.get("Location", ""))
                if next_url.scheme != "https" or next_url.host != allowed_host:
                    break  # never follow a redirect off the MET host
                response = client.get(next_url, headers=headers)
        status = response.status_code
        if status == 304 and entry:
            with _lock:
                entry["expires"] = _expires_at(response, now)
            result.update(ok=True, timeseries=entry["timeseries"], from_cache=True)
            return result
        if status == 429:
            with _lock:
                _state["throttled_until"] = now + _retry_after(response)
            logger.warning("MET Norway throttled this app (HTTP 429); no MET requests until the back-off ends")
            result["error"] = "HTTP 429"
            return result
        if status == 403:
            logger.warning("MET Norway refused the request (HTTP 403): check User-Agent and coordinate decimals")
        if status not in (200, 203):
            result["error"] = f"HTTP {status}"
            return result
        if status == 203:
            logger.warning("MET Norway: Locationforecast 2.0 is marked deprecated (HTTP 203); plan an upgrade")
        payload = response.json()
        properties = payload.get("properties") if isinstance(payload, dict) else None
        series = properties.get("timeseries") if isinstance(properties, dict) else None
        trimmed = _trim(series) if isinstance(series, list) else []
        if not trimmed:
            result["error"] = "no timeseries"
            return result
        with _lock:
            if len(_cache) >= CACHE_MAX and key not in _cache:
                del _cache[min(_cache, key=lambda k: _cache[k]["expires"])]
            _cache[key] = {"timeseries": trimmed, "expires": _expires_at(response, now),
                           "last_modified": response.headers.get("Last-Modified")}
        result.update(ok=True, timeseries=trimmed)
        return result
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as exc:
        result["error"] = type(exc).__name__
        return result


# ------------------------------------------------------------------ normalisation
def _parse_time(stamp) -> datetime | None:
    try:
        value = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _ist_stamp(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%Y-%m-%dT%H:%M")


def _entries(timeseries: list[dict]) -> list[tuple[datetime, dict]]:
    """Sorted (UTC time, entry) pairs; accepts raw API entries ({"time", "data": ...}) or trimmed ones."""
    items = [entry for entry in timeseries or [] if isinstance(entry, dict)]
    items = [_trim([entry])[0] if "data" in entry and _trim([entry]) else entry for entry in items]
    parsed = [(_parse_time(entry.get("time")), entry) for entry in items]
    return sorted([(moment, entry) for moment, entry in parsed if moment is not None], key=lambda item: item[0])


def intervals(timeseries: list[dict]) -> list[dict]:
    """Non-overlapping UTC periods [start, end) with precipitation and symbol, built from 1 h and 6 h blocks.

    An entry uses next_1_hours when the next entry is at most 1 h later (the hourly part), otherwise
    next_6_hours (the 6-hourly part), otherwise next_12_hours (symbol only). Where a period overlaps
    one already counted (around the 1 h -> 6 h switch) only the uncounted part is kept and its
    precipitation is scaled by that fraction (uniform-rate assumption), so nothing is counted twice.
    """
    entries = _entries(timeseries)
    out: list[dict] = []
    covered_until: datetime | None = None
    for index, (start, entry) in enumerate(entries):
        following = entries[index + 1][0] if index + 1 < len(entries) else None
        one, six, twelve = entry.get("next_1_hours"), entry.get("next_6_hours"), entry.get("next_12_hours")
        if isinstance(one, dict) and (following is None or following - start <= timedelta(hours=1)):
            block, hours = one, 1
        elif isinstance(six, dict):
            block, hours = six, 6
        elif isinstance(one, dict):
            block, hours = one, 1
        elif isinstance(twelve, dict):
            block, hours = twelve, 12
        else:
            continue
        end = start + timedelta(hours=hours)
        begin = start
        if covered_until is not None and begin < covered_until:
            if end <= covered_until:
                continue
            begin = covered_until
        fraction = (end - begin) / (end - start)
        precip = _number(block.get("precipitation_amount")) if hours != 12 else None
        out.append({
            "start": begin, "end": end, "hours": hours,
            "precipitation_mm": precip * fraction if precip is not None else None,
            "symbol_code": block.get("symbol_code"), "weather_code": symbol_to_wmo(block.get("symbol_code")),
            "probability_pct": _number(block.get("probability_of_precipitation")),
            "temp_max_c": _number(block.get("air_temperature_max")), "temp_min_c": _number(block.get("air_temperature_min")),
        })
        covered_until = end if covered_until is None else max(covered_until, end)
    return out


def _ist_day_splits(begin: datetime, end: datetime) -> list[tuple[date, float]]:
    """[(IST date, hours of [begin, end) inside that date)]."""
    splits = []
    cursor = begin.astimezone(IST)
    stop = end.astimezone(IST)
    while cursor < stop:
        midnight = datetime.combine(cursor.date() + timedelta(days=1), datetime.min.time(), IST)
        piece_end = min(midnight, stop)
        splits.append((cursor.date(), (piece_end - cursor).total_seconds() / 3600))
        cursor = piece_end
    return splits


def daily(timeseries: list[dict], *, start_day: date, days: int = 7) -> dict:
    """Open-Meteo-shaped {"daily": {...}, "hourly": {...}} for `days` IST calendar days from start_day.

    precipitation_sum: sum of the intervals' precipitation, split across IST midnight in proportion to time
      (the 18-24 UTC block = 23:30-05:30 IST puts 1/12 in the earlier day). Null if no hour of the day is covered.
      Today only covers the hours from now on (MET has no past hours).
    temperature max/min: instant air_temperature at each step (assigned to its IST day) plus a block's
      air_temperature_max/min (assigned to the IST day of the block's midpoint).
    wind_gusts_10m_max: max instant wind_speed_of_gust x 3.6 (null when MET does not provide gusts, e.g.
      outside the Nordic area or after +60 h). wind_speed_10m_max: max instant wind_speed x 3.6.
    precipitation_probability_max: max probability_of_precipitation of the day's blocks, else null.
    weather_code: highest WMO code of blocks whose midpoint is in the day; hourly.weather_code lists every
      block's code under each IST day it touches (so thunder late on one day also flags the next: conservative).
    coverage_hours: hours of the day that the precipitation sum covers (24 = full day).
    """
    wanted = [start_day + timedelta(days=offset) for offset in range(days)]
    slots = {day: {"precip": 0.0, "covered": 0.0, "tmax": None, "tmin": None, "gust": None, "wind": None,
                   "prob": None, "codes_mid": [], "codes_any": []} for day in wanted}

    def bump(day, key, value, pick):
        if day in slots and value is not None:
            held = slots[day][key]
            slots[day][key] = value if held is None else pick(held, value)

    for moment, entry in _entries(timeseries):
        day = moment.astimezone(IST).date()
        instant = entry.get("instant") or {}
        temp = _number(instant.get("air_temperature"))
        bump(day, "tmax", temp, max)
        bump(day, "tmin", temp, min)
        bump(day, "gust", ms_to_kmh(instant.get("wind_speed_of_gust")), max)
        bump(day, "wind", ms_to_kmh(instant.get("wind_speed")), max)

    hourly_time: list[str] = []
    hourly_code: list[int] = []
    for period in intervals(timeseries):
        mid_day = (period["start"] + (period["end"] - period["start"]) / 2).astimezone(IST).date()
        bump(mid_day, "tmax", period["temp_max_c"], max)
        bump(mid_day, "tmin", period["temp_min_c"], min)
        bump(mid_day, "prob", period["probability_pct"], max)
        if period["weather_code"] is not None and mid_day in slots:
            slots[mid_day]["codes_mid"].append(period["weather_code"])
        total = (period["end"] - period["start"]).total_seconds() / 3600
        for day, hours in _ist_day_splits(period["start"], period["end"]):
            if day not in slots:
                continue
            if period["precipitation_mm"] is not None:
                slots[day]["precip"] += period["precipitation_mm"] * hours / total
                slots[day]["covered"] += hours
            if period["weather_code"] is not None:
                slots[day]["codes_any"].append(period["weather_code"])
                first_hour = max(period["start"].astimezone(IST), datetime.combine(day, datetime.min.time(), IST))
                hourly_time.append(_ist_stamp(first_hour))
                hourly_code.append(period["weather_code"])

    def r1(value):
        return round(value, 1) if value is not None else None

    out = {key: [] for key in ("time", "weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_sum",
                               "precipitation_probability_max", "wind_gusts_10m_max", "wind_speed_10m_max", "coverage_hours")}
    for day in wanted:
        slot = slots[day]
        codes = slot["codes_mid"] or slot["codes_any"]
        out["time"].append(day.isoformat())
        out["weather_code"].append(max(codes) if codes else None)
        out["temperature_2m_max"].append(r1(slot["tmax"]))
        out["temperature_2m_min"].append(r1(slot["tmin"]))
        out["precipitation_sum"].append(r1(slot["precip"]) if slot["covered"] > 0 else None)
        out["precipitation_probability_max"].append(slot["prob"])
        out["wind_gusts_10m_max"].append(r1(slot["gust"]))
        out["wind_speed_10m_max"].append(r1(slot["wind"]))
        out["coverage_hours"].append(round(min(slot["covered"], 24.0), 2))
    return {"daily": out, "hourly": {"time": hourly_time, "weather_code": hourly_code}}


def current(timeseries: list[dict], *, now: datetime, hours: int = 3) -> tuple[dict, dict]:
    """Open-Meteo-shaped (current, hourly) for the preflight gate.

    current = the hourly step containing `now` (or starting within the next hour): wind_speed_10m and
    wind_gusts_10m in km/h (m/s x 3.6; gusts null when MET has none), precipitation = that hour's
    next_1_hours amount (Open-Meteo's is the preceding period: an approximation that looks ahead, i.e. stricter),
    temperature_2m, relative_humidity_2m. hourly = that step and the following ones, hourly steps only.
    Missing values stay None, so weather.evaluate() blocks instead of passing.
    """
    names = ("time", "wind_speed_10m", "wind_gusts_10m", "precipitation", "temperature_2m", "relative_humidity_2m")
    empty_current = {key: None for key in names}
    hourly = {key: [] for key in ("time", "precipitation", "precipitation_probability", "wind_speed_10m", "wind_gusts_10m")}
    steps = [(moment, entry) for moment, entry in _entries(timeseries) if moment + timedelta(hours=1) > now]
    if not steps or steps[0][0] > now + timedelta(hours=1):
        return empty_current, hourly
    chosen = [steps[0]]
    for moment, entry in steps[1:]:
        if len(chosen) >= hours or moment - chosen[-1][0] != timedelta(hours=1):
            break
        chosen.append((moment, entry))
    for moment, entry in chosen:
        instant = entry.get("instant") or {}
        one = entry.get("next_1_hours") if isinstance(entry.get("next_1_hours"), dict) else {}
        hourly["time"].append(_ist_stamp(moment))
        hourly["precipitation"].append(_number(one.get("precipitation_amount")))
        hourly["precipitation_probability"].append(_number(one.get("probability_of_precipitation")))
        hourly["wind_speed_10m"].append(ms_to_kmh(instant.get("wind_speed")))
        hourly["wind_gusts_10m"].append(ms_to_kmh(instant.get("wind_speed_of_gust")))
    moment, entry = chosen[0]
    instant = entry.get("instant") or {}
    one = entry.get("next_1_hours") if isinstance(entry.get("next_1_hours"), dict) else {}
    current_values = {
        "time": _ist_stamp(moment),
        "wind_speed_10m": ms_to_kmh(instant.get("wind_speed")),
        "wind_gusts_10m": ms_to_kmh(instant.get("wind_speed_of_gust")),
        "precipitation": _number(one.get("precipitation_amount")),
        "temperature_2m": _number(instant.get("air_temperature")),
        "relative_humidity_2m": _number(instant.get("relative_humidity")),
    }
    return current_values, hourly
