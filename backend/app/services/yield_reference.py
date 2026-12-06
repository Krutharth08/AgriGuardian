"""Official yield reference lookup (docs/farm_planning/SPEC.md section 3).

Reads data/reference/yields.csv (built by scripts/reference/build_yield_reference.py). No model,
no invented numbers: a lookup either returns a sourced row or None.
Match order: district -> state -> all-India; within a level, the row whose season matches the
cycle's season (Kharif / Rabi) is preferred, then the annual "Total" row.
"""
from __future__ import annotations

import csv
import os
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PATH = ROOT / "data" / "reference" / "yields.csv"
LEVEL_ORDER = ("district", "state", "all_india")


def reference_path() -> Path:
    return Path(os.getenv("AGRIGUARDIAN_YIELD_REFERENCE", str(DEFAULT_PATH)))


def norm(value: str | None) -> str:
    return "".join(ch for ch in (value or "").casefold() if ch.isalnum())


def season_of(text: str | None) -> str | None:
    """'Kharif 2026' -> 'Kharif'; 'Rabi 2026-27' -> 'Rabi'; summer/zaid -> 'Rabi' (DES groups them as Rabi/Summer)."""
    value = (text or "").casefold()
    if "kharif" in value or "monsoon" in value:
        return "Kharif"
    if re.search(r"\b(rabi|summer|zaid|zayed|winter)\b", value) or "rabi" in value:
        return "Rabi"
    return None


@lru_cache(maxsize=4)
def _load(path_text: str, _mtime: float) -> list[dict]:
    path = Path(path_text)
    rows = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                row["_low"] = float(row["yield_low_kg_ha"])
                row["_median"] = float(row["yield_median_kg_ha"])
                row["_high"] = float(row["yield_high_kg_ha"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (0 < row["_low"] <= row["_median"] <= row["_high"]):
                continue
            rows.append(row)
    return rows


def load_rows() -> list[dict]:
    path = reference_path()
    if not path.is_file():
        return []
    return _load(str(path), path.stat().st_mtime)


def lookup(crop_name: str, state: str | None, district: str | None, season_text: str | None) -> dict | None:
    """Best reference row for the crop and place, or None. Adds `level` and `season_match`."""
    crop_key, state_key, district_key = norm(crop_name), norm(state), norm(district)
    season = season_of(season_text)
    candidates = [row for row in load_rows() if norm(row.get("crop")) == crop_key]
    for level in LEVEL_ORDER:
        if level == "district":
            pool = [r for r in candidates if r.get("level") == "district" and state_key and district_key
                    and norm(r.get("state")) == state_key and norm(r.get("district")) == district_key]
        elif level == "state":
            pool = [r for r in candidates if r.get("level") == "state" and state_key and norm(r.get("state")) == state_key]
        else:
            pool = [r for r in candidates if r.get("level") == "all_india"]
        if not pool:
            continue
        by_season = {row.get("season"): row for row in pool}
        if season and season in by_season:
            return {**by_season[season], "season_match": "season"}
        if "Total" in by_season:
            return {**by_season["Total"], "season_match": "annual_total"}
        if len(by_season) == 1:
            # Single-season crop (e.g. wheat is only Rabi): use its one row; the response names the season used.
            return {**next(iter(by_season.values())), "season_match": "only_season"}
    return None
