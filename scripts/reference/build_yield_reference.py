"""Build data/reference/yields.csv (official yield reference for season estimates).

Spec: docs/farm_planning/SPEC.md section 3. Python standard library only (+ optional truststore),
so it runs in the project's Windows .venv (Python 3.14) as is:

    python scripts\\reference\\build_yield_reference.py                      # seed rows only
    python scripts\\reference\\build_yield_reference.py --apy-csv C:\\apy.csv   # + district/state rows
    python scripts\\reference\\build_yield_reference.py --download-apy        # try the mirror download

Inputs
1. data/reference/yield_seed_asag2021.csv (always): All-India yields (kg/ha) per crop and season,
   2016-17 to 2020-21, from "Agricultural Statistics at a Glance 2021" (DES, MoA&FW), read and
   cross-checked on 2026-12-03. Each row keeps its table, URL and verification note.
2. Optional DES district Area-Production-Yield (APY) data, the official source for district and
   state rows. Get it from https://data.desagri.gov.in/website/crops-apy-report-web ("Crop Wise
   Area Production Yield": choose crops, all states/districts, the last 5+ years, export CSV/Excel
   saved as CSV) and pass it with --apy-csv. Accepted headers (case-insensitive): year,
   state_name/state, district_name/district, crop_name/crop, season, area, area_unit, production,
   production_unit. Yield is recomputed as production / area so units are explicit.
   --download-apy tries India Data Portal's copy of the same DES table (CKAN resource
   f980409d-49a2-42ae-9eb0-182365005c04, a secondary mirror, Open Data Commons Attribution);
   rows built from it say so in `source`.

Output columns: state, district, crop, season, years, n_years, yield_low_kg_ha, yield_median_kg_ha,
yield_high_kg_ha, statistic, level, source, source_url, verification, retrieved_on.
level is district | state | all_india. low/median/high = min/median/max of the yearly yields of the
last 5 available years (at least 3 needed). No value is typed by hand: every number comes from the
seed file or the APY input.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import urllib.request
from datetime import date
from pathlib import Path

try:  # pragma: no cover - depends on the host (see scripts/aerial/common.py)
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[2]
REF = ROOT / "data" / "reference"
SEED = REF / "yield_seed_asag2021.csv"
OUT = REF / "yields.csv"
DOWNLOADS = ROOT / "datasets" / "raw" / "apy"
IDP_RESOURCE_API = "https://ckandev.indiadataportal.com/api/3/action/resource_show?id=f980409d-49a2-42ae-9eb0-182365005c04"
APY_PAGE = "https://data.desagri.gov.in/website/crops-apy-report-web"
USER_AGENT = "AgriGuardian-reference-build/1"
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024  # the APY mirror file is about 64 MB
MAX_YEARS = 5
MIN_YEARS = 3
OUT_FIELDS = ["state", "district", "crop", "season", "years", "n_years", "yield_low_kg_ha", "yield_median_kg_ha",
              "yield_high_kg_ha", "statistic", "level", "source", "source_url", "verification", "retrieved_on"]

# DES APY crop names -> AgriGuardian crop catalog names (database/migrations/versions/e20b6413da31).
# Matching is on lower-case names with spaces/punctuation removed.
CROP_MAP = {
    "rice": "Rice", "paddy": "Rice", "wheat": "Wheat", "maize": "Maize", "cottonlint": "Cotton", "cotton": "Cotton",
    "drychillies": "Chilli", "chillies": "Chilli", "potato": "Potato", "onion": "Onion",
    "rapeseedmustard": "Mustard", "rapeseedandmustard": "Mustard", "groundnut": "Groundnut",
    "soyabean": "Soybean", "soybean": "Soybean", "gram": "Chickpea", "arhartur": "Pigeon Pea", "tur": "Pigeon Pea",
    "arhar": "Pigeon Pea", "peasbeanspulses": "Peas", "sugarcane": "Sugarcane", "bajra": "Pearl Millet",
    "jowar": "Sorghum", "turmeric": "Turmeric", "sesamum": "Sesame", "moong": "Moong", "moonggreengram": "Moong",
    "urad": "Urad", "uradblackgram": "Urad", "bhindi": "Bhindi", "okra": "Bhindi", "tomato": "Tomato",
}
SEASON_MAP = {"kharif": "Kharif", "autumn": "Kharif", "rabi": "Rabi", "winter": "Rabi", "summer": "Rabi",
              "wholeyear": "Total", "total": "Total"}
# Production units -> kg per unit. Cotton bales are 170 kg of lint (DES convention).
PRODUCTION_KG = {"tonnes": 1000.0, "tonne": 1000.0, "tons": 1000.0, "ton": 1000.0, "kg": 1.0,
                 "bales": 170.0, "bale": 170.0, "quintal": 100.0, "quintals": 100.0}
AREA_HA = {"hectare": 1.0, "hectares": 1.0, "ha": 1.0}


# REVIEW S-08: text cells that a spreadsheet would read as a formula (or DDE) get a leading apostrophe.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
NUMERIC_FIELDS = {"n_years", "yield_low_kg_ha", "yield_median_kg_ha", "yield_high_kg_ha"}


def csv_safe(value):
    """Escape a text cell for spreadsheet use; numbers are left alone. The lookup's norm() ignores the apostrophe."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def write_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUT_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: value if key in NUMERIC_FIELDS else csv_safe(value) for key, value in row.items()})


def norm(value: str | None) -> str:
    return "".join(ch for ch in (value or "").casefold() if ch.isalnum())


def log(message: str) -> None:
    print(message, flush=True)


def summarize(values_by_year: dict[str, float]) -> dict | None:
    years = sorted(values_by_year)[-MAX_YEARS:]
    if len(years) < MIN_YEARS:
        return None
    values = [values_by_year[y] for y in years]
    return {
        "years": f"{years[0]} to {years[-1]}", "n_years": len(years),
        "yield_low_kg_ha": round(min(values), 1), "yield_median_kg_ha": round(statistics.median(values), 1),
        "yield_high_kg_ha": round(max(values), 1), "statistic": "min/median/max of yearly yields",
    }


def seed_rows() -> list[dict]:
    groups: dict[tuple, dict] = {}
    with SEED.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            key = (row["state"], row["district"], row["crop"], row["season"])
            entry = groups.setdefault(key, {"values": {}, "meta": row, "notes": set()})
            entry["values"][row["year"]] = float(row["yield_kg_ha"])
            entry["notes"].add(row["verification"])
            if row.get("estimate_type") and row["estimate_type"] != "as published":
                entry["notes"].add(f"{row['year']}: {row['estimate_type']}")
    out = []
    for (state, district, crop, season), entry in sorted(groups.items()):
        summary = summarize(entry["values"])
        if summary is None:
            continue
        meta = entry["meta"]
        out.append({"state": state, "district": district, "crop": crop, "season": season, **summary,
                    "level": "all_india" if state == "All India" else ("district" if district else "state"),
                    "source": meta["source"], "source_url": meta["source_url"],
                    "verification": "; ".join(sorted(entry["notes"])), "retrieved_on": meta["retrieved_on"]})
    return out


def _pick(row: dict, *names: str) -> str:
    lowered = {norm(k): v for k, v in row.items()}
    for name in names:
        if norm(name) in lowered and lowered[norm(name)] not in (None, ""):
            return str(lowered[norm(name)]).strip()
    return ""


def _number(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except (AttributeError, ValueError):
        return None


def _year_label(text: str) -> str:
    text = text.strip()
    if len(text) == 4 and text.isdigit():  # "2019" -> "2019-20" (DES agricultural year starts in July)
        return f"{text}-{str(int(text) + 1)[-2:]}"
    return text.replace("/", "-")


def apy_rows(path: Path, source_label: str, source_url: str) -> list[dict]:
    """District, state and All-India rows from a DES APY table (yield = production / area)."""
    district: dict[tuple, dict[str, list[float]]] = {}
    skipped = {"crop": 0, "season": 0, "units": 0, "values": 0}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            crop = CROP_MAP.get(norm(_pick(row, "crop_name", "crop")))
            season = SEASON_MAP.get(norm(_pick(row, "season")))
            if crop is None:
                skipped["crop"] += 1
                continue
            if season is None:
                skipped["season"] += 1
                continue
            area_unit = norm(_pick(row, "area_unit")) or "hectare"
            prod_unit = norm(_pick(row, "production_unit")) or "tonnes"
            if area_unit not in AREA_HA or prod_unit not in PRODUCTION_KG:
                skipped["units"] += 1
                continue
            area, production = _number(_pick(row, "area")), _number(_pick(row, "production"))
            if not area or area <= 0 or production is None or production < 0:
                skipped["values"] += 1
                continue
            key = (_pick(row, "state_name", "state").title(), _pick(row, "district_name", "district").title(), crop, season)
            bucket = district.setdefault(key, {})
            year = _year_label(_pick(row, "year", "crop_year"))
            area_ha, prod_kg = area * AREA_HA[area_unit], production * PRODUCTION_KG[prod_unit]
            acc = bucket.setdefault(year, [0.0, 0.0])
            acc[0] += area_ha
            acc[1] += prod_kg
    log(f"APY input: {len(district)} district/crop/season series; skipped {skipped}")
    out: list[dict] = []
    today = date.today().isoformat()

    def emit(level, state, dist, crop, season, series):
        yields = {year: prod / area for year, (area, prod) in series.items() if area > 0}
        summary = summarize(yields)
        if summary:
            out.append({"state": state, "district": dist, "crop": crop, "season": season, **summary, "level": level,
                        "source": source_label, "source_url": source_url,
                        "verification": "computed as production / area from the APY input", "retrieved_on": today})

    states: dict[tuple, dict[str, list[float]]] = {}
    for (state, dist, crop, season), series in sorted(district.items()):
        emit("district", state, dist, crop, season, series)
        target = states.setdefault((state, crop, season), {})
        for year, (area, prod) in series.items():
            acc = target.setdefault(year, [0.0, 0.0])
            acc[0] += area
            acc[1] += prod
    for (state, crop, season), series in sorted(states.items()):
        emit("state", state, "", crop, season, series)
    return out


def download_apy() -> Path | None:
    """Fetch the India Data Portal copy of the DES APY table. Returns the saved path or None."""
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    try:
        request = urllib.request.Request(IDP_RESOURCE_API, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=60) as response:
            meta = json.load(response)
        url = (meta.get("result") or {}).get("url")
        if not url or not url.startswith("https://"):
            log(f"No https download URL in the resource metadata. Export the CSV manually from {APY_PAGE}")
            return None
        target = DOWNLOADS / "apy_idp.csv"
        log(f"Downloading {url} -> {target} (about 64 MB)")
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        # REVIEW S-06: untrusted mirror. Refuse redirects off https and stop at MAX_DOWNLOAD_BYTES so a bad
        # response cannot fill the disk; a partial file is removed.
        written = 0
        with urllib.request.urlopen(request, timeout=600) as response:
            if not str(response.geturl()).startswith("https://"):
                log(f"Refusing non-https download location. Export the CSV manually from {APY_PAGE}")
                return None
            with target.open("wb") as handle:
                while chunk := response.read(1 << 20):
                    written += len(chunk)
                    if written > MAX_DOWNLOAD_BYTES:
                        break
                    handle.write(chunk)
        if written > MAX_DOWNLOAD_BYTES:
            target.unlink(missing_ok=True)
            log(f"Download larger than {MAX_DOWNLOAD_BYTES // (1 << 20)} MB; stopped. Export the CSV manually from {APY_PAGE}")
            return None
        return target
    except Exception as exc:  # noqa: BLE001 - tell the owner what to do instead
        log(f"Download failed ({type(exc).__name__}: {exc}). Export the CSV manually from {APY_PAGE} and use --apy-csv.")
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Build data/reference/yields.csv")
    parser.add_argument("--apy-csv", type=Path, help="DES APY export (CSV) for district and state rows")
    parser.add_argument("--download-apy", action="store_true", help="try the India Data Portal mirror of the DES APY table")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    rows = seed_rows()
    log(f"Seed (ASAG 2021, All India): {len(rows)} crop/season rows")
    apy_path, label, url = args.apy_csv, "DES Area-Production-Yield (data.desagri.gov.in)", APY_PAGE
    if apy_path is None and args.download_apy:
        apy_path = download_apy()
        label = "DES Area-Production-Yield via India Data Portal mirror (ckandev.indiadataportal.com)"
        url = IDP_RESOURCE_API.split("/api/")[0] + "/dataset/area-production-yield-apy"
    if apy_path is not None:
        if not apy_path.is_file():
            log(f"Not found: {apy_path}")
            return 2
        rows = apy_rows(apy_path, label, url) + rows
    write_rows(args.out, rows)
    counts = {}
    for row in rows:
        counts[row["level"]] = counts.get(row["level"], 0) + 1
    log(f"Wrote {len(rows)} rows to {args.out} by level: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
