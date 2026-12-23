"""Sourced crop suggestions for a soil check.

Inputs: the soil type the farmer chose, the coming season, the crop grown last on that field (and how many
times in a row), and optional Soil Health Card values. Every suggestion carries the reasons that led to it,
each with its source from data/soil/crop_guide.json. Nothing here is a model prediction.

Ranking (a plain, explainable score, not a learned one):
  +3 the soil type is listed for the crop in a cited source
  +3 the crop is a recommended follow-up to the previous crop (pulses/oilseeds after paddy, legumes after a cereal)
  +1 a cereal after a pulse (it uses the nitrogen the pulse left)
  -4 the same crop as last time (the soil runs down in the nutrients that crop uses most)
Only crops of the chosen season are suggested. Crops with no positive reason are not suggested.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

GUIDE_PATH = Path(__file__).resolve().parents[3] / "data" / "soil" / "crop_guide.json"
SOIL_TYPES = ("alluvial", "black", "red_yellow", "laterite", "arid")
SEASONS = ("kharif", "rabi", "zaid")
MAX_SUGGESTIONS = 8


@lru_cache(maxsize=1)
def guide() -> dict:
    return json.loads(GUIDE_PATH.read_text(encoding="utf-8"))


def source(key: str) -> dict:
    item = guide()["sources"][key]
    return {"key": key, "title": item["title"], "publisher": item["publisher"], "url": item.get("url")}


def crop_options() -> list[dict]:
    """Crops a farmer can name as the previous crop, with season and group."""
    return [{"key": key, "name": crop["name"], "season": crop["season"], "group": crop["group"]}
            for key, crop in guide()["crops"].items()]


def soil_type_options() -> list[dict]:
    return [{"key": key, **{k: v for k, v in item.items() if k != "source"}, "source": source(item["source"])}
            for key, item in guide()["soil_types"].items()]


def _rate(value: float | None, low: float, high: float) -> str | None:
    if value is None:
        return None
    return "low" if value < low else ("high" if value > high else "medium")


def soil_test_notes(*, ph=None, ec_ds_m=None, organic_carbon_pct=None, nitrogen_kg_ha=None, phosphorus_kg_ha=None,
                    potassium_kg_ha=None) -> dict:
    """Low/medium/high ratings of Soil Health Card values (TNAU rating chart) with plain advice. No doses."""
    rating = guide()["soil_test_rating"]
    cited = source(rating["source"])
    ratings = {
        "nitrogen": _rate(nitrogen_kg_ha, rating["nitrogen_kg_ha"]["low"], rating["nitrogen_kg_ha"]["high"]),
        "phosphorus": _rate(phosphorus_kg_ha, rating["phosphorus_kg_ha"]["low"], rating["phosphorus_kg_ha"]["high"]),
        "potassium": _rate(potassium_kg_ha, rating["potassium_kg_ha"]["low"], rating["potassium_kg_ha"]["high"]),
        "organic_carbon": _rate(organic_carbon_pct, rating["organic_carbon_pct"]["low"], rating["organic_carbon_pct"]["high"]),
    }
    ratings = {key: value for key, value in ratings.items() if value is not None}
    advice: list[dict] = []
    low = [name for name, level in ratings.items() if level == "low"]
    if low:
        advice.append({"code": "nutrients_low", "nutrients": low,
                       "text": "Low in " + ", ".join(n.replace("_", " ") for n in low)
                               + ". Use the fertiliser dose printed on your Soil Health Card; adding farmyard manure or compost helps organic carbon."})
    if ratings.get("nitrogen") == "low":
        advice.append({"code": "nitrogen_low_pulse", "text": "Nitrogen is low: a pulse crop this season adds nitrogen back to the soil."})
    ph_class = None
    if ph is not None:
        if ph < rating["ph"]["acid_below"]:
            ph_class = "acidic"
            advice.append({"code": "ph_acidic", "text": "Soil is acidic (pH below 6). Ask your KVK whether liming is needed before sowing."})
        elif ph > rating["ph"]["alkaline_above"]:
            ph_class = "alkaline"
            advice.append({"code": "ph_alkaline", "text": "Soil is alkaline (pH above 8.5). Ask your KVK about gypsum and salt-tolerant crops."})
        else:
            ph_class = "normal"
    ec_class = None
    if ec_ds_m is not None:
        if ec_ds_m < rating["ec_ds_m"]["normal_below"]:
            ec_class = "normal"
        else:
            ec_class = "high"
            advice.append({"code": "ec_high", "text": "Salt level is high enough to harm germination of sensitive crops. Ask your KVK before sowing."})
    return {"ratings": ratings, "ph_class": ph_class, "ec_class": ec_class, "advice": advice, "source": cited}


def recommend(*, soil_type: str, season: str, previous_crop: str | None = None, same_crop_seasons: int = 0,
              soil_test: dict | None = None) -> dict:
    if soil_type not in SOIL_TYPES:
        raise ValueError("unknown soil type")
    if season not in SEASONS:
        raise ValueError("unknown season")
    data = guide()
    crops = data["crops"]
    if previous_crop is not None and previous_crop not in crops:
        raise ValueError("unknown previous crop")
    rotation = data["rotation"]
    candidates: dict[str, dict] = {}

    def add(crop_key: str, points: int, code: str, why: str, source_key: str) -> None:
        crop = crops[crop_key]
        if crop["season"] != season:
            return
        entry = candidates.setdefault(crop_key, {"crop": crop_key, "name": crop["name"], "group": crop["group"],
                                                 "season": crop["season"], "score": 0, "reasons": [], "soil_match": False,
                                                 "rotation_match": False})
        if any(reason["code"] == code for reason in entry["reasons"]):
            return
        entry["score"] += points
        entry["reasons"].append({"code": code, "text": why, "source": source(source_key)})
        if code == "soil":
            entry["soil_match"] = True
        if code in ("after_paddy", "legume_after_cereal"):
            entry["rotation_match"] = True

    for rule in data["soil_crops"]:
        if rule["soil"] == soil_type:
            for crop_key in rule["crops"]:
                add(crop_key, 3, "soil", rule["why"], rule["source"])

    previous = crops.get(previous_crop) if previous_crop else None
    if previous_crop == "paddy":
        rule = rotation["after_paddy"]
        for crop_key in rule["crops"]:
            add(crop_key, 3, "after_paddy", rule["why"], rule["source"])
    if previous is not None and previous["group"] == "cereal":
        rule = rotation["legume_after_cereal"]
        for crop_key, crop in crops.items():
            if crop["group"] == "pulse" and crop_key in candidates:
                add(crop_key, 3, "legume_after_cereal", rule["why"], rule["source"])
    if previous is not None and previous["group"] == "pulse":
        rule = rotation["cereal_after_legume"]
        for crop_key in list(candidates):
            if crops[crop_key]["group"] == "cereal":
                add(crop_key, 1, "cereal_after_legume", rule["why"], rule["source"])

    warnings: list[dict] = []
    if previous_crop and previous_crop in candidates:
        rule = rotation["same_crop_again"]
        entry = candidates[previous_crop]
        entry["score"] -= 4
        entry["reasons"].append({"code": "same_crop_again", "text": rule["why"], "source": source(rule["source"])})
        entry["caution"] = "same_crop_again"
    if previous_crop and same_crop_seasons >= 2:
        rule = rotation["same_crop_again"]
        warnings.append({"code": "monoculture", "text": f"{crops[previous_crop]['name']} has been grown {same_crop_seasons} seasons in a row on this field. "
                         + rule["why"] + " Change the crop this season.", "source": source(rule["source"])})

    notes = soil_test_notes(**(soil_test or {})) if soil_test else None
    if notes and notes["ratings"].get("nitrogen") == "low":
        for entry in candidates.values():
            if entry["group"] == "pulse":
                entry["score"] += 1
    if previous_crop == "paddy" and season == "rabi":
        tip = rotation["after_paddy"].get("wet_land_tip")
        if tip:
            warnings.append({"code": "wet_field_after_rice", "text": tip, "source": source(rotation["after_paddy"]["source"])})

    suggestions = [entry for entry in candidates.values() if entry["score"] > 0]
    suggestions.sort(key=lambda item: (-item["score"], not item["soil_match"], item["name"]))
    avoid = [entry for entry in candidates.values() if entry.get("caution") == "same_crop_again"]

    soil = data["soil_types"][soil_type]
    no_cited_crop = not any(entry["soil_match"] for entry in suggestions)
    return {
        "soil_type": soil_type, "soil_name": soil["name"], "soil_note": soil["note"], "soil_source": source(soil["source"]),
        "season": season, "previous_crop": previous_crop, "same_crop_seasons": same_crop_seasons,
        "suggestions": suggestions[:MAX_SUGGESTIONS], "avoid": avoid, "warnings": warnings,
        "soil_test": notes, "no_cited_soil_match": no_cited_crop,
        "disclaimer": data["disclaimer"], "guide_version": data["version"],
    }


ALIASES = {
    "rice": "paddy", "paddy": "paddy", "dhan": "paddy", "chickpea": "gram", "bengal gram": "gram", "chana": "gram",
    "pigeon pea": "tur", "pigeonpea": "tur", "arhar": "tur", "red gram": "tur", "redgram": "tur",
    "green gram": "moong", "greengram": "moong", "mung": "moong", "black gram": "urad", "blackgram": "urad",
    "sorghum": "jowar", "cholam": "jowar", "pearl millet": "bajra", "cumbu": "bajra", "masur": "lentil", "masoor": "lentil",
    "khesari": "lathyrus", "grass pea": "lathyrus", "corn": "maize", "soyabean": "soybean", "field pea": "peas", "pea": "peas",
    "rapeseed": "mustard", "sarson": "mustard", "flax": "linseed", "kapas": "cotton", "ganna": "sugarcane",
}


def crop_key_for(name: str | None) -> str | None:
    """Guide key for a free-text crop name from a crop cycle, or None when it is not in the guide."""
    if not name:
        return None
    text = " ".join(name.lower().replace("(", " ").replace(")", " ").replace("/", " ").split())
    crops = guide()["crops"]
    if text in crops:
        return text
    for alias in sorted(ALIASES, key=len, reverse=True):
        if alias in text:
            return ALIASES[alias]
    for key, crop in crops.items():
        if key in text or crop["name"].lower().split(" (")[0] in text:
            return key
    return None


def same_crop_run(previous_keys: list[str | None]) -> int:
    """How many of the most recent cycles (newest first) were the same crop."""
    if not previous_keys or previous_keys[0] is None:
        return 0
    run = 0
    for key in previous_keys:
        if key != previous_keys[0]:
            break
        run += 1
    return run
