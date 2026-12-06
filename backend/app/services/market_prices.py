"""Crop prices for season estimates (docs/farm_planning/SPEC.md section 4).

Primary: Agmarknet daily mandi prices through the data.gov.in OGD API, resource
9ef84268-d588-465a-a308-a864a43d0070 "Current Daily Price of Various Commodities from Various
Markets (Mandi)". Needs a free key in the environment as DATA_GOV_IN_API_KEY (never committed).
Records carry state, district, market, commodity, variety, grade, arrival_date (DD/MM/YYYY),
min_price, max_price, modal_price (Rs per quintal). The request filters by state and district;
commodity matching is done here on normalised names because Agmarknet spellings vary
("Paddy(Dhan)(Common)" vs "Paddy (Dhan) (Common)"). Every record is re-checked locally, so a
filter the API ignores can only cost data, never mix in another district or crop.
Records for one state/district are cached in market_price_cache for 24 h.

Fallback: Minimum Support Price from data/reference/msp.csv (PIB releases for KMS 2026-27,
RMS 2026-27 and RMS 2027-28). MSP exists only for notified crops.
"""
from __future__ import annotations

import csv
import logging
import os
import re
import statistics
import time
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import MarketPriceCache


logger = logging.getLogger("agriguardian.market_prices")
ROOT = Path(__file__).resolve().parents[3]
MSP_PATH = ROOT / "data" / "reference" / "msp.csv"
RESOURCE_ID = "9ef84268-d588-465a-a308-a864a43d0070"
SOURCE_LABEL = "Agmarknet via data.gov.in (Current Daily Price of Various Commodities from Various Markets)"
SOURCE_URL = "https://www.data.gov.in/resource/current-daily-price-various-commodities-various-markets-mandi"
CACHE_TTL = timedelta(hours=24)
PAGE_LIMIT = 500
MAX_PAGES = 6
TIMEOUT_S = 15.0
LATEST_DAYS = 3  # median of modal prices over the last 3 distinct arrival dates
MSP_NOTE = ("MSP is the price at which notified crops can be procured by government agencies. It applies only to the "
            "crops in the official notification and is not a market price.")

# Test hook: tests replace this with an httpx.MockTransport. Production leaves it None.
_transport: httpx.BaseTransport | None = None

# REVIEW S-01: httpx logs every request URL at INFO ("HTTP Request: GET ...?api-key=..."). The data.gov.in
# key travels in the query string, so redact it from any httpx/httpcore log record before it is emitted.
_KEY_PATTERN = re.compile(r"(api[-_]key=)[^&\s\"']+", re.IGNORECASE)


class _RedactApiKey(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:  # noqa: BLE001 - never break logging
            return True
        redacted = _KEY_PATTERN.sub(r"\1[REDACTED]", text)
        if redacted != text:
            record.msg, record.args = redacted, ()
        return True


for _name in ("httpx", "httpcore"):
    _logger = logging.getLogger(_name)
    if not any(isinstance(f, _RedactApiKey) for f in _logger.filters):
        _logger.addFilter(_RedactApiKey())

# REVIEW S-04: a failed data.gov.in fetch is not cached, so every estimate request would call the API again
# (up to MAX_PAGES x TIMEOUT_S per place). Back off for a few minutes per place after a failure.
FAILURE_BACKOFF_S = 600.0
_failed_until: dict[str, float] = {}

# Catalog crop -> Agmarknet commodity names, normalised (lower-case letters and digits only).
# Spellings checked against the Agmarknet commodity list mirrored at agmarknet.ceda.ashoka.edu.in.
COMMODITIES: dict[str, tuple[str, ...]] = {
    "Rice": ("paddydhancommon", "paddycommon"),
    "Wheat": ("wheat",),
    "Maize": ("maize",),
    "Cotton": ("cotton",),
    "Chilli": ("greenchilli",),
    "Tomato": ("tomato",),
    "Potato": ("potato",),
    "Onion": ("onion",),
    "Mustard": ("mustard",),
    "Groundnut": ("groundnut",),
    "Soybean": ("soyabean", "soybean"),
    "Chickpea": ("bengalgramgramwhole", "bengalgramwhole"),
    "Pigeon Pea": ("arharturredgramwhole",),
    "Peas": ("peaswet",),
    "Bhindi": ("bhindiladiesfinger",),
    "Sugarcane": ("sugarcane",),
    "Pearl Millet": ("bajrapearlmilletcumbu",),
    "Sorghum": ("jowarsorghum",),
    "Turmeric": ("turmeric",),
    "Cumin": ("cuminseedjeera", "cumminseedjeera"),
    "Sesame": ("sesamumsesamegingellytil",),
    "Moong": ("greengrammoongwhole",),
    "Urad": ("blackgramurdbeanswhole", "blackgramuradbeanswhole"),
}


def norm(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


class _DataGovSettings(BaseSettings):
    """DATA_GOV_IN_API_KEY from the process environment or `.env` (same lookup as database/config.py)."""

    data_gov_in_api_key: str = ""
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


def api_key() -> str | None:
    """Read per call so a key added to .env or the environment works without code changes."""
    key = (_DataGovSettings().data_gov_in_api_key or "").strip()
    return key or None


def api_url() -> str:
    return os.getenv("AGRIGUARDIAN_DATA_GOV_IN_URL", f"https://api.data.gov.in/resource/{RESOURCE_ID}")


# ---------------------------------------------------------------- MSP
@lru_cache(maxsize=2)
def _load_msp(path_text: str, _mtime: float) -> list[dict]:
    rows = []
    with Path(path_text).open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                row["_price"] = float(row["msp_rs_per_quintal"])
            except (KeyError, TypeError, ValueError):
                continue
            match = re.search(r"(\d{4})-(\d{2})", row.get("marketing_season", ""))
            row["_start_year"] = int(match.group(1)) if match else 0
            rows.append(row)
    return rows


def msp_rows() -> list[dict]:
    path = Path(os.getenv("AGRIGUARDIAN_MSP_REFERENCE", str(MSP_PATH)))
    if not path.is_file():
        return []
    return _load_msp(str(path), path.stat().st_mtime)


def _target_marketing_year(season_text: str | None) -> int | None:
    """Kharif YYYY -> KMS YYYY-YY+1; Rabi YYYY or YYYY-YY -> RMS (YYYY+1)-(YY+2). None if no year."""
    text = (season_text or "").casefold()
    match = re.search(r"(20\d{2})", text)
    if not match:
        return None
    year = int(match.group(1))
    return year + 1 if "rabi" in text else year


def msp_for(crop_name: str, variety: str | None = None, season_text: str | None = None) -> dict | None:
    rows = [row for row in msp_rows() if norm(row.get("crop")) == norm(crop_name)]
    if not rows:
        return None
    target = _target_marketing_year(season_text)
    years = sorted({row["_start_year"] for row in rows})
    chosen_year = target if target in years else years[-1]
    pool = [row for row in rows if row["_start_year"] == chosen_year]
    variety_key = norm(variety)
    chosen = next((row for row in pool if row.get("variety") and norm(row["variety"]) and norm(row["variety"]) in variety_key), None)
    if chosen is None:
        # Base variety = the lowest MSP in the season (Paddy Common, Cotton Medium Staple, Jowar Hybrid).
        chosen = min(pool, key=lambda row: row["_price"])
    note = MSP_NOTE
    variety_note = None
    if norm(crop_name) == "rice" and "basmati" in variety_key and "basmati" not in norm(chosen.get("variety")):
        # REVIEW Q-07: Basmati is not an MSP-notified variety; say which MSP is shown, invent no number.
        variety_note = (f"No MSP is notified for Basmati; the MSP shown is for {chosen.get('variety') or 'Common'} paddy. "
                        "Basmati usually sells above MSP.")
    if target is not None and target != chosen_year:
        note += f" The MSP for the season you entered is not in the table; the latest notified ({chosen['marketing_season']}) is shown."
    return {
        "rs_per_quintal": chosen["_price"], "marketing_season": chosen["marketing_season"],
        "variety": chosen.get("variety") or None, "official_crop": chosen.get("official_crop"),
        "source": chosen.get("source"), "source_url": chosen.get("source_url"), "announced_on": chosen.get("announced_on"),
        "note": note, "variety_note": variety_note,
    }


# ---------------------------------------------------------------- Agmarknet
def parse_arrival_date(text) -> date | None:
    match = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*", str(text or ""))
    if match:
        day, month, year = (int(g) for g in match.groups())
    else:
        match = re.fullmatch(r"\s*(\d{4})-(\d{2})-(\d{2}).*", str(text or ""))
        if not match:
            return None
        year, month, day = (int(g) for g in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _price(value) -> float | None:
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def normalise_record(raw: dict) -> dict | None:
    """Keep a record only if it has a commodity, market, date and min <= modal <= max prices."""
    if not isinstance(raw, dict):
        return None
    fields = {norm(key): value for key, value in raw.items()}
    commodity, market = str(fields.get("commodity") or "").strip(), str(fields.get("market") or "").strip()
    arrival = parse_arrival_date(fields.get("arrivaldate"))
    low, high, modal = _price(fields.get("minprice")), _price(fields.get("maxprice")), _price(fields.get("modalprice"))
    if not commodity or not market or arrival is None or None in (low, high, modal):
        return None
    if not (low <= modal <= high):
        return None
    return {
        "state": str(fields.get("state") or "").strip(), "district": str(fields.get("district") or "").strip(),
        "market": market, "commodity": commodity, "variety": str(fields.get("variety") or "").strip() or None,
        "arrival_date": arrival.isoformat(), "min_price": low, "max_price": high, "modal_price": modal,
    }


def fetch_records(state: str, district: str | None) -> tuple[str, list[dict]]:
    """(status, records) from data.gov.in. status: ok | no_records | no_api_key | unavailable."""
    key = api_key()
    if key is None:
        return "no_api_key", []
    records: list[dict] = []
    params = {"api-key": key, "format": "json", "limit": str(PAGE_LIMIT), "filters[state]": state}
    if district:
        params["filters[district]"] = district
    try:
        with httpx.Client(timeout=TIMEOUT_S, transport=_transport, follow_redirects=False) as client:
            for page in range(MAX_PAGES):
                params["offset"] = str(page * PAGE_LIMIT)
                response = client.get(api_url(), params=params)
                if response.status_code != 200:
                    logger.warning("data.gov.in returned HTTP %s", response.status_code)
                    return "unavailable", []
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("records"), list):
                    logger.warning("data.gov.in returned an unexpected payload")
                    return "unavailable", []
                batch = payload["records"]
                records.extend(rec for rec in (normalise_record(item) for item in batch) if rec is not None)
                if len(batch) < PAGE_LIMIT:
                    break
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        # Never log the URL: it contains the API key.
        logger.warning("data.gov.in request failed: %s", type(exc).__name__)
        return "unavailable", []
    # Local re-check of the place filter (the API may ignore an unknown filter field).
    records = [r for r in records if norm(r["state"]) == norm(state) and (not district or norm(r["district"]) == norm(district))]
    return ("ok" if records else "no_records"), records


def cached_records(db: Session, state: str, district: str | None, *, now: datetime | None = None) -> tuple[str, list[dict], datetime | None]:
    """Records for a place from the 24 h cache, refreshing it when stale. Failures are not cached."""
    now = now or datetime.now(timezone.utc)
    key = f"{norm(state)}|{norm(district)}"
    row = db.scalar(select(MarketPriceCache).where(MarketPriceCache.cache_key == key))
    if row is not None:
        fetched = row.fetched_at if row.fetched_at.tzinfo else row.fetched_at.replace(tzinfo=timezone.utc)
        if now - fetched < CACHE_TTL:
            return row.status, list(row.records or []), fetched
    clock = time.monotonic()
    if _failed_until.get(key, 0.0) > clock:
        return "unavailable", [], None
    status, records = fetch_records(state, district)
    if status not in ("ok", "no_records"):
        if status == "unavailable":
            if len(_failed_until) > 1000:
                for stale in [k for k, until in _failed_until.items() if until <= clock]:
                    _failed_until.pop(stale, None)
            _failed_until[key] = clock + FAILURE_BACKOFF_S
        return status, [], None
    _failed_until.pop(key, None)
    if row is None:
        row = MarketPriceCache(cache_key=key[:240], state=state[:100], district=(district or None) and district[:100],
                               status=status, records=records, fetched_at=now)
        db.add(row)
    else:
        row.status, row.records, row.fetched_at = status, records, now
    db.commit()
    return status, records, now


def clear_failure_backoff() -> None:
    _failed_until.clear()


def match_commodity(crop_name: str, records: list[dict], variety: str | None = None) -> list[dict]:
    names = COMMODITIES.get(crop_name)
    if not names:
        return []
    if crop_name == "Rice" and "basmati" in norm(variety):
        names = ("paddydhanbasmati", "paddybasmati")
    return [r for r in records if norm(r["commodity"]) in names]


def summarise(records: list[dict]) -> dict | None:
    """Median modal price over the last LATEST_DAYS arrival dates, with the markets used."""
    if not records:
        return None
    dates = sorted({r["arrival_date"] for r in records}, reverse=True)[:LATEST_DAYS]
    used = sorted((r for r in records if r["arrival_date"] in dates), key=lambda r: (r["arrival_date"], r["market"]), reverse=True)
    return {
        "rs_per_quintal": round(statistics.median(r["modal_price"] for r in used), 2),
        "min_rs_per_quintal": min(r["min_price"] for r in used),
        "max_rs_per_quintal": max(r["max_price"] for r in used),
        "date_from": min(dates), "date_to": max(dates),
        "markets": [{key: r[key] for key in ("market", "district", "state", "arrival_date", "min_price", "max_price",
                                             "modal_price", "variety", "commodity")} for r in used[:20]],
    }


def mandi_price(db: Session, crop_name: str, state: str | None, district: str | None, variety: str | None = None) -> dict:
    """{"status", "scope", "fetched_at", ...summary} for the crop near the farm."""
    if not COMMODITIES.get(crop_name):
        return {"status": "no_commodity_mapping"}
    if api_key() is None:
        return {"status": "no_api_key"}
    if not state:
        return {"status": "no_records"}
    last_status = "no_records"
    for scope, place_district in (("district", district), ("state", None)):
        if scope == "district" and not district:
            continue
        status, records, fetched_at = cached_records(db, state, place_district)
        if status == "unavailable":
            return {"status": "unavailable"}
        summary = summarise(match_commodity(crop_name, records, variety))
        if summary:
            return {"status": "ok", "scope": scope, "fetched_at": fetched_at.isoformat() if fetched_at else None, **summary}
        last_status = status if status != "ok" else "no_records"
    return {"status": last_status}
