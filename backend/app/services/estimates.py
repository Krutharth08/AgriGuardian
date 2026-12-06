"""Season estimate for a crop cycle: yield range, price, income, risks (docs/farm_planning/SPEC.md sections 3-4).

Evidence only: official reference yields (data/reference/yields.csv), the farmer's own past
harvests, Agmarknet mandi prices or MSP. No model, no percentage deductions for risks.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.app.services import market_prices, weather_alerts, yield_reference
from database.models import Analysis, CropCycle, Farm, Field, WeatherAlert


DISEASE_LOOKBACK_DAYS = 60
MIN_PAST_SEASONS = 2
DISCLAIMERS = [
    "This is an estimate, not a guarantee. Actual yield depends on the season, crop care, pests and weather.",
    "Official reference yields are averages for a large area over past years; one field can be much higher or lower.",
    "Prices change daily. The income range uses the price shown and does not include quality, moisture, grading, "
    "transport, commission or mandi fees.",
    "Net income is shown only when you enter your costs, and only those costs are subtracted.",
]
UNIT_CAVEATS = {
    "Rice": "Official rice yields are published as milled rice; they are converted here to paddy (paddy = rice / 0.67, the "
            "Government of India procurement out-turn ratio for raw rice) because mandi prices and MSP are for paddy. Actual "
            "out-turn varies with variety, grain quality and milling; your own recorded harvests are used as paddy without conversion.",
    "Cotton": "Official cotton yields are published as lint, while mandi prices and MSP are for seed cotton (kapas). There is no "
              "verified lint-to-kapas conversion, so no income is computed from official cotton yields.",
}

# REVIEW Q-01/Q-02: DES/ASAG rice yields are milled rice; prices are per quintal of paddy.
# Government of India out-turn ratio (OTR) for raw rice: 67 kg rice per 100 kg paddy (Gokak Committee),
# recorded in CAG Report No. 31 of 2015, Performance Audit of Procurement and Milling of Paddy for the Central Pool.
RICE_OUTTURN_RATIO = 0.67
RICE_CONVERSION = {
    "from": "milled rice", "to": "paddy", "factor": RICE_OUTTURN_RATIO, "formula": "paddy = rice / 0.67",
    "basis": "Government of India procurement out-turn ratio (raw rice), fixed on the Gokak Committee recommendation",
    "source": "https://cag.gov.in/uploads/download_audit_report/2015/Union_Performance_Procurement_Milling_of_Paddy_Central_Pool_31_2015_exe-sum.pdf",
    "source_title": "CAG Report No. 31 of 2015: Performance Audit of Procurement and Milling of Paddy for the Central Pool",
}
# REVIEW Q-06: official cotton yields are lint (DES bales x 170 kg); prices and MSP are for kapas. No official factor.
COTTON_INCOME_MESSAGE = ("Cotton yield statistics are for lint; the price is for kapas (seed cotton); there is no verified "
                         "conversion, so no income is estimated from the official yield.")


def _official_product(ref: dict | None) -> str | None:
    crop = yield_reference.norm((ref or {}).get("crop"))
    return {"rice": "milled rice", "cotton": "lint"}.get(crop) if ref else None


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def _triple(low, typical, high, factor=1.0, digits=1) -> dict:
    return {"low": _round(low * factor, digits), "typical": _round(typical * factor, digits), "high": _round(high * factor, digits)}


def past_yields(db: Session, cycle: CropCycle, field: Field) -> dict:
    others = db.scalars(
        select(CropCycle).where(CropCycle.field_id == cycle.field_id, CropCycle.id != cycle.id,
                                CropCycle.crop_name == cycle.crop_name, CropCycle.actual_yield_kg.is_not(None))
        .order_by(CropCycle.created_at)
    ).all()
    records = []
    for other in others:
        area = other.sown_area_ha or field.area_hectares
        if not area or area <= 0:
            continue
        records.append({"crop_cycle_id": str(other.id), "season": other.season, "actual_yield_kg": float(other.actual_yield_kg),
                        "area_ha": float(area), "kg_per_ha": round(float(other.actual_yield_kg) / float(area), 1)})
    median = round(statistics.median(r["kg_per_ha"] for r in records), 1) if records else None
    return {"seasons": len(records), "median_kg_per_ha": median, "used_as_typical": len(records) >= MIN_PAST_SEASONS,
            "records": records}


def yield_estimate(cycle: CropCycle, farm: Farm, area_ha: float, past: dict) -> dict:
    ref = yield_reference.lookup(cycle.crop_name, farm.state, farm.district, cycle.season)
    empty = {"available": False, "low": None, "typical": None, "high": None, "unit": "kg", "per_ha": None, "official_per_ha": None,
             "basis": None, "level": None, "statistic": None, "years": None, "reference_season": None,
             "source": None, "source_url": None, "message": None, "product": None, "official_product": None, "conversion": None}
    if ref is None and not past["used_as_typical"]:
        return {**empty, "message": "No official yield reference for this crop and location, so no yield estimate is shown."}
    official_product = _official_product(ref)
    lint_with_own_history = official_product == "lint" and past["used_as_typical"]
    if ref is not None and not lint_with_own_history:
        published = {"low": ref["_low"], "median": ref["_median"], "high": ref["_high"]}
        official, conversion, product = dict(published), None, None
        if official_product == "milled rice":
            # Q-01: convert all three official values the same way; the farmer's own yields are already paddy (Q-02).
            official = {key: round(value / RICE_OUTTURN_RATIO, 1) for key, value in published.items()}
            conversion = {**RICE_CONVERSION, "published_per_ha": {**published, "unit": "kg/ha", "product": "milled rice"}}
            product = "paddy"
        elif official_product == "lint":
            product = "lint"
        low, typical, high = official["low"], official["median"], official["high"]
        basis = "official_reference"
        if past["used_as_typical"]:
            typical, basis = past["median_kg_per_ha"], "your_past_yield"
        # Keep the range ordered if the farmer's own typical falls outside the official range.
        low, high = min(low, typical), max(high, typical)
        result = {
            **empty, "available": True, "basis": basis, "level": ref["level"], "statistic": ref.get("statistic"),
            "years": ref.get("years"), "reference_season": ref.get("season"), "source": ref.get("source"),
            "source_url": ref.get("source_url"), "product": product, "official_product": official_product, "conversion": conversion,
            "official_per_ha": {**official, "unit": "kg/ha"},
        }
        if ref["level"] != "district":
            result["message"] = {"state": "No district reference; the state reference is used.",
                                 "all_india": "No district or state reference; the all-India reference is used."}[ref["level"]]
    else:
        values = [r["kg_per_ha"] for r in past["records"]]
        low, typical, high = min(values), past["median_kg_per_ha"], max(values)
        result = {**empty, "available": True, "basis": "your_past_yield", "statistic": "min/median/max of your recorded seasons",
                  "years": ", ".join(r["season"] for r in past["records"]), "source": "Your recorded harvests on this field",
                  "message": "No official yield reference for this crop and location; your own past yields are used."}
        if lint_with_own_history:
            # Q-06: do not mix official lint values with the farmer's kapas harvests; show the official lint range separately.
            result.update(official_product="lint", level=ref["level"],
                          official_per_ha={"low": ref["_low"], "median": ref["_median"], "high": ref["_high"], "unit": "kg/ha"},
                          message="Official cotton yields are lint, not kapas, so only your own past harvests are used for this range.")
    result["per_ha"] = {**_triple(low, typical, high), "unit": "kg/ha"}
    result.update(_triple(low, typical, high, area_ha))
    return result


def price_estimate(db: Session, cycle: CropCycle, farm: Farm) -> dict:
    mandi = market_prices.mandi_price(db, cycle.crop_name, farm.state, farm.district, cycle.variety)
    msp = market_prices.msp_for(cycle.crop_name, cycle.variety, cycle.season)
    status = mandi.get("status")
    out = {"available": False, "basis": None, "rs_per_quintal": None, "min_rs_per_quintal": None, "max_rs_per_quintal": None,
           "markets": [], "scope": None, "date_from": None, "date_to": None, "source": None, "source_url": None,
           "fetched_at": None, "mandi_status": status, "msp": msp, "message": None}
    reasons = {
        "no_api_key": "Mandi prices unavailable (no data.gov.in API key configured)",
        "no_records": "No recent mandi prices for this crop in your district or state",
        "unavailable": "Mandi price service could not be reached",
        "no_commodity_mapping": "This crop has no Agmarknet commodity mapping",
    }
    if status == "ok":
        out.update(available=True, basis="mandi", rs_per_quintal=mandi["rs_per_quintal"],
                   min_rs_per_quintal=mandi["min_rs_per_quintal"], max_rs_per_quintal=mandi["max_rs_per_quintal"],
                   markets=mandi["markets"], scope=mandi["scope"], date_from=mandi["date_from"], date_to=mandi["date_to"],
                   source=market_prices.SOURCE_LABEL, source_url=market_prices.SOURCE_URL, fetched_at=mandi.get("fetched_at"))
        if mandi["scope"] == "state":
            out["message"] = "No recent prices from mandis in your district; state mandis are used."
    elif msp is not None:
        out.update(available=True, basis="msp", rs_per_quintal=msp["rs_per_quintal"], source=msp["source"], source_url=msp["source_url"],
                   message=f"{reasons.get(status, 'Mandi prices unavailable')}; showing MSP ({msp['marketing_season']}).")
        if msp.get("variety_note"):
            out["message"] += " " + msp["variety_note"]
    else:
        out["message"] = f"{reasons.get(status, 'Mandi prices unavailable')} and this crop has no MSP. No price data available."
    return out


def income_estimate(cycle: CropCycle, yield_part: dict, price: dict) -> dict:
    costs_entered = cycle.seed_cost_inr is not None or cycle.input_costs_inr is not None
    costs = None
    if costs_entered:
        seed, inputs = cycle.seed_cost_inr, cycle.input_costs_inr
        costs = {"seed_cost_inr": seed, "input_costs_inr": inputs, "total": round((seed or 0) + (inputs or 0), 2)}
    out = {"available": False, "currency": "INR", "basis": None, "gross": None, "at_msp": None, "costs": costs, "net": None,
           "message": None, "reason": None}
    if not yield_part["available"]:
        out.update(message="No yield estimate, so no income estimate.", reason="no_yield")
        return out
    if not price["available"]:
        out.update(message="No price data available, so no income estimate.", reason="no_price")
        return out
    if yield_part.get("product") == "lint":
        # REVIEW Q-06: lint kg x kapas price would understate income about threefold; the price is still returned.
        out.update(message=COTTON_INCOME_MESSAGE, reason="unit_mismatch")
        return out
    quintals = {key: yield_part[key] / 100.0 for key in ("low", "typical", "high")}
    gross = {key: round(quintals[key] * price["rs_per_quintal"], 0) for key in quintals}
    out.update(available=True, basis="mandi_modal" if price["basis"] == "mandi" else "msp", gross=gross)
    if price["basis"] == "mandi" and price.get("msp"):
        out["at_msp"] = {key: round(quintals[key] * price["msp"]["rs_per_quintal"], 0) for key in quintals}
    if costs is not None:
        out["net"] = {key: round(gross[key] - costs["total"], 0) for key in gross}
    return out


def risks(db: Session, cycle: CropCycle, field: Field, owner_id) -> list[dict]:
    items = []
    alerts = db.scalars(
        select(WeatherAlert).where(WeatherAlert.field_id == field.id, WeatherAlert.owner_id == owner_id,
                                   *weather_alerts.active_filter()).order_by(WeatherAlert.forecast_date)
    ).all()
    for alert in alerts:
        items.append({"type": "weather_alert", "code": alert.code, "severity": alert.severity,
                      "date": alert.forecast_date.isoformat(), "text": f"{alert.title} on {alert.forecast_date.isoformat()}: may reduce yield."})
    since = datetime.now(timezone.utc) - timedelta(days=DISEASE_LOOKBACK_DAYS)
    analyses = db.scalars(
        select(Analysis).where(
            Analysis.owner_id == owner_id, Analysis.status == "completed",
            Analysis.health_status.in_(["unhealthy", "uncertain"]), Analysis.created_at >= since,
            or_(Analysis.crop_cycle_id == cycle.id, Analysis.field_id == field.id),
        ).order_by(Analysis.created_at.desc()).limit(10)
    ).all()
    for analysis in analyses:
        condition = analysis.disease_name or "a possible problem"
        items.append({"type": "disease_analysis", "analysis_id": str(analysis.id), "condition": analysis.disease_name,
                      "health_status": analysis.health_status, "date": analysis.created_at.date().isoformat(),
                      "text": f"A photo analysis on {analysis.created_at.date().isoformat()} flagged {condition} "
                              f"({analysis.health_status}, not verified): may reduce yield."})
    return items


def build_estimate(db: Session, cycle: CropCycle, field: Field, farm: Farm, owner_id) -> dict:
    area_ha, area_basis = (float(cycle.sown_area_ha), "sown_area") if cycle.sown_area_ha else (float(field.area_hectares), "field_area")
    past = past_yields(db, cycle, field)
    yield_part = yield_estimate(cycle, farm, area_ha, past)
    price = price_estimate(db, cycle, farm)
    disclaimers = list(DISCLAIMERS)
    if cycle.crop_name in UNIT_CAVEATS:
        disclaimers.append(UNIT_CAVEATS[cycle.crop_name])
    return {
        "crop_cycle_id": str(cycle.id), "field_id": str(field.id), "crop_name": cycle.crop_name, "season": cycle.season,
        "status": cycle.status, "generated_at": datetime.now(timezone.utc).isoformat(),
        "area": {"value_ha": round(area_ha, 4), "basis": area_basis},
        "location": {"state": farm.state, "district": farm.district},
        "yield": yield_part, "past_yield": past, "price": price,
        "income": income_estimate(cycle, yield_part, price),
        "risks": risks(db, cycle, field, owner_id), "disclaimers": disclaimers,
    }
