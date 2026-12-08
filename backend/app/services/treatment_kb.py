"""Curated treatment knowledge base loader and validator (spec §D.6, §E.2).

- Reads `data/treatments/*.json` (except schema.json) from AGRIGUARDIAN_TREATMENT_KB_DIR.
- Validates each file against `schema.json` plus semantic rules the schema cannot
  express (label_dose min <= max, unique ids, id prefix = crop slug).
- Invalid entries are excluded and logged; they never crash the API.
- Files are parsed and validated once per process and again only when a file's mtime/size changes (checked on
  every access with cheap stat calls; the parsed schema is kept with the entries).
- `kb_version` = SHA-256 over the sorted file bytes.
- Only entries whose review.status == "verified" are ever served to users.
- Agronomist decisions stored in the database (table treatment_reviews, see services/treatment_reviews.py) are
  overlaid on the file entries with `kb.set_reviews()`. A decision applies only while the entry's content still
  hashes to what the agronomist reviewed (`entry_content_sha256`); if the file changes, the entry falls back to
  its file status until it is reviewed again.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from jsonschema import Draft202012Validator


logger = logging.getLogger("agriguardian.treatment_kb")
ROOT = Path(__file__).resolve().parents[3]
NO_VERIFIED_MESSAGE = "No verified recommendation — contact your local KVK/agriculture officer."
UNVERIFIED_MESSAGE = ("Sourced from ICAR / state agricultural university guidance, but not yet checked by an agronomist. "
                      "Confirm the product, dose and timing with your local KVK or agriculture officer before use.")
OPERATOR_DOSE_SENTENCE = "Final dose is set by the licensed operator according to the label and SOP."


def kb_dir() -> Path:
    path = Path(os.getenv("AGRIGUARDIAN_TREATMENT_KB_DIR", "data/treatments"))
    return path if path.is_absolute() else ROOT / path


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


@dataclass
class KBEntry:
    crop: str
    file_name: str
    file_sha256: str
    data: dict

    @property
    def product_key(self) -> str:
        return self.data["id"]

    @property
    def verified(self) -> bool:
        return self.data["review"]["status"] == "verified"


@dataclass
class KBState:
    signature: tuple = ()
    version: str = hashlib.sha256(b"").hexdigest()
    entries: dict[str, KBEntry] = field(default_factory=dict)
    invalid: list[dict] = field(default_factory=list)
    schema: dict | None = None


def _load_schema(directory: Path) -> dict | None:
    schema_path = directory / "schema.json"
    if not schema_path.is_file():
        # Fall back to the schema shipped with the repository.
        schema_path = ROOT / "data/treatments/schema.json"
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        return schema
    except Exception:  # noqa: BLE001 - a broken schema must not crash the API
        logger.exception("Treatment KB schema could not be loaded; no entries will be served")
        return None


def validate_document(document, schema: dict) -> tuple[list[dict], list[dict]]:
    """Return (valid_entries, invalid) for one parsed KB file.

    A file whose top level is invalid yields no entries. Each entry is validated
    on its own so one bad entry does not hide the others.
    """
    validator = Draft202012Validator(schema)
    invalid: list[dict] = []
    if not isinstance(document, dict):
        return [], [{"id": None, "errors": ["file must be a JSON object"]}]
    top = dict(document)
    entries = top.get("entries") if isinstance(top.get("entries"), list) else None
    top["entries"] = []
    top_errors = [error.message for error in validator.iter_errors(top)]
    if top_errors or entries is None:
        return [], [{"id": None, "errors": top_errors or ["entries must be a list"]}]
    entry_validator = Draft202012Validator({"$schema": schema.get("$schema"), "$defs": schema["$defs"], "$ref": "#/$defs/entry"})
    crop_slug = slug(top["crop"])
    valid: list[dict] = []
    for entry in entries:
        entry_id = entry.get("id") if isinstance(entry, dict) else None
        errors = [f"{'/'.join(map(str, error.absolute_path)) or '(entry)'}: {error.message}"
                  for error in entry_validator.iter_errors(entry)]
        if not errors:
            dose = entry.get("label_dose")
            if dose and dose["min"] > dose["max"]:
                errors.append("label_dose: min is greater than max")
            if not entry["id"].startswith(crop_slug + "."):
                errors.append(f"id must start with the crop slug '{crop_slug}.'")
            for source in entry["sources"]:
                if not source["url"].startswith("https://"):
                    errors.append("sources: url must be https")
        if errors:
            invalid.append({"id": entry_id, "errors": errors})
        else:
            valid.append(entry)
    return valid, invalid


REVIEW_CONTROLLED_KEYS = ("review", "approved_for_drone", "drone_approval")


def entry_content_sha256(data: dict) -> str:
    """Hash of everything an agronomist checks (product, dose, target, sources), excluding review-controlled keys."""
    body = {key: value for key, value in data.items() if key not in REVIEW_CONTROLLED_KEYS}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def apply_review(entry: KBEntry, review: dict | None) -> KBEntry:
    """Return the entry with an agronomist decision applied, or unchanged when the decision does not apply."""
    if not review or review.get("entry_sha256") != entry_content_sha256(entry.data):
        return entry
    data = copy.deepcopy(entry.data)
    decision = review["decision"]
    data["review"] = {
        "status": decision,
        "reviewed_by": review.get("reviewed_by"),
        "reviewed_on": review.get("reviewed_on"),
        "notes": review.get("notes") or "",
    }
    if data["type"] == "chemical":
        # Drone use needs an explicit agronomist approval with official (CIB&RC / MoA&FW / DPPQS) evidence.
        if decision == "verified" and review.get("approved_for_drone") and review.get("drone_approval"):
            data["approved_for_drone"] = True
            data["drone_approval"] = copy.deepcopy(review["drone_approval"])
        else:
            data["approved_for_drone"] = False
    return KBEntry(crop=entry.crop, file_name=entry.file_name, file_sha256=entry.file_sha256, data=data)


class TreatmentKB:
    def __init__(self, directory: Path | None = None) -> None:
        self._directory = directory
        self._lock = threading.Lock()
        self._state = KBState(signature=("<unloaded>",))
        self._reviews: dict[str, dict] = {}
        self._reviews_version: object | None = None
        self._effective_cache: tuple[object, dict[str, KBEntry]] | None = None

    def set_reviews(self, reviews: dict[str, dict], version: object | None = None) -> None:
        """Replace the agronomist decisions overlay (entry id -> latest decision).

        `version` identifies the database state the overlay was read from (see treatment_reviews.refresh_kb);
        None, the default, means unknown, so the next refresh always reloads."""
        with self._lock:
            self._reviews = dict(reviews)
            self._reviews_version = version
            self._effective_cache = None

    @property
    def reviews_version(self) -> object | None:
        with self._lock:
            return self._reviews_version

    def schema(self) -> dict | None:
        """The validated schema.json, parsed once with the KB files (None when it could not be loaded)."""
        return self.state().schema

    def file_entries(self) -> dict[str, KBEntry]:
        """Entries exactly as the files state them, without agronomist decisions."""
        return self.state().entries

    def entries(self) -> dict[str, KBEntry]:
        """Entries with agronomist decisions applied."""
        state = self.state()
        with self._lock:
            reviews = self._reviews
            cached = self._effective_cache
            if cached is not None and cached[0] is state:
                return cached[1]
            merged = {key: apply_review(entry, reviews.get(key)) for key, entry in state.entries.items()}
            self._effective_cache = (state, merged)
            return merged

    @property
    def directory(self) -> Path:
        return self._directory or kb_dir()

    def _files(self) -> list[Path]:
        directory = self.directory
        if not directory.is_dir():
            return []
        return sorted(path for path in directory.glob("*.json") if path.name != "schema.json" and path.is_file())

    def _signature(self, files: list[Path]) -> tuple:
        signature = [str(self.directory)]
        for path in files:
            try:
                stat = path.stat()
            except OSError:
                continue
            signature.append((path.name, stat.st_mtime_ns, stat.st_size))
        schema = self.directory / "schema.json"
        if schema.is_file():
            stat = schema.stat()
            signature.append(("schema.json", stat.st_mtime_ns, stat.st_size))
        return tuple(signature)

    def state(self) -> KBState:
        files = self._files()
        signature = self._signature(files)
        with self._lock:
            if signature != self._state.signature:
                self._state = self._reload(files, signature)
            return self._state

    def _reload(self, files: list[Path], signature: tuple) -> KBState:
        state = KBState(signature=signature)
        schema = _load_schema(self.directory)
        state.schema = schema
        digest = hashlib.sha256()
        for path in files:
            try:
                raw = path.read_bytes()
            except OSError:
                logger.exception("Treatment KB file unreadable: %s", path.name)
                continue
            digest.update(raw)
            if schema is None:
                continue
            file_sha = hashlib.sha256(raw).hexdigest()
            try:
                document = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                state.invalid.append({"file": path.name, "id": None, "errors": [f"invalid JSON: {exc}"]})
                logger.warning("Treatment KB file %s is not valid JSON; excluded", path.name)
                continue
            valid, invalid = validate_document(document, schema)
            for item in invalid:
                state.invalid.append({"file": path.name, **item})
                logger.warning("Treatment KB entry excluded file=%s id=%s errors=%s", path.name, item.get("id"), item["errors"])
            for entry in valid:
                if entry["id"] in state.entries:
                    state.invalid.append({"file": path.name, "id": entry["id"], "errors": ["duplicate id"]})
                    logger.warning("Treatment KB duplicate id %s in %s; excluded", entry["id"], path.name)
                    continue
                state.entries[entry["id"]] = KBEntry(crop=document["crop"], file_name=path.name, file_sha256=file_sha, data=entry)
        state.version = digest.hexdigest()
        return state

    # ---- queries (verified only unless stated) ----
    @property
    def version(self) -> str:
        return self.state().version

    def get(self, product_key: str, *, verified_only: bool = True) -> KBEntry | None:
        entry = self.entries().get(product_key)
        if entry is None or (verified_only and not entry.verified):
            return None
        return entry

    def verified_for(self, crop: str, condition: str) -> list[KBEntry]:
        crop_key, condition_key = crop.strip().casefold(), condition.strip().casefold()
        return [
            entry for entry in self.entries().values()
            if entry.verified
            and entry.crop.strip().casefold() == crop_key
            and entry.data["target_condition"].casefold() == condition_key
        ]

    def sourced_for(self, crop: str | None, condition: str) -> list[KBEntry]:
        """Verified and pending_review entries (never retired) for a condition, verified first.

        With crop=None every crop that has an entry for the condition is returned (each view names its crop)."""
        crop_key, condition_key = crop_alias(crop) if crop else None, condition.strip().casefold()
        entries = [
            entry for entry in self.entries().values()
            if entry.data["review"]["status"] in ("verified", "pending_review")
            and (crop_key is None or crop_alias(entry.crop) == crop_key)
            and entry.data["target_condition"].casefold() == condition_key
        ]
        return sorted(entries, key=lambda e: (not e.verified, e.product_key))

    def verified_products(self, approved_for_drone: bool | None = None) -> list[KBEntry]:
        return [
            entry for entry in self.entries().values()
            if entry.verified and entry.data["type"] == "chemical"
            and (approved_for_drone is None or entry.data["approved_for_drone"] == approved_for_drone)
        ]


# Crop names used in crop cycles that the KB files spell differently.
CROP_ALIASES = {"urad": "black gram", "blackgram": "black gram", "moong": "green gram", "greengram": "green gram",
                "pigeon pea": "pigeon pea", "arhar": "pigeon pea", "red gram": "pigeon pea", "peas": "pea",
                "paddy": "rice", "chili": "chilli", "eggplant": "brinjal", "baingan": "brinjal", "bhindi": "okra"}


def crop_alias(name: str) -> str:
    key = " ".join(name.strip().casefold().split())
    return CROP_ALIASES.get(key, key)


kb = TreatmentKB()


def chemical_view(entry: KBEntry) -> dict:
    data = entry.data
    return {
        "product_key": data["id"],
        "active_ingredient": data["product"]["active_ingredient"],
        "formulation": data["product"]["formulation"],
        "trade_name": data["product"]["trade_name"],
        "cib_rc_registration_no": data["product"]["cib_rc_registration_no"],
        "label_dose": copy.deepcopy(data["label_dose"]),
        "dose_text": dose_text(data["label_dose"]),
        "phi_days": data.get("phi_days"),
        "approved_for_drone": data["approved_for_drone"],
        "drone_approval": copy.deepcopy(data["drone_approval"]),
        "target_type": data["target_type"],
        "sources": copy.deepcopy(data["sources"]),
        "review_status": data["review"]["status"],
        "crop": entry.crop,
    }


def non_chemical_view(entry: KBEntry) -> dict:
    return {"id": entry.data["id"], "target_type": entry.data["target_type"],
            "steps": list(entry.data["steps"]), "sources": copy.deepcopy(entry.data["sources"]),
            "review_status": entry.data["review"]["status"], "crop": entry.crop}


def _number(value: float) -> str:
    return f"{value:g}"


def dose_text(label_dose: dict) -> str:
    """Label range exactly as stored, always followed by the operator sentence (rule A.3.9)."""
    text = f"Label range: {_number(label_dose['min'])}–{_number(label_dose['max'])} {label_dose['unit']}"
    if label_dose.get("water_volume_l_per_ha"):
        text += f" in {_number(label_dose['water_volume_l_per_ha'])} L water/ha"
    return f"{text}. {OPERATOR_DOSE_SENTENCE}"


QUANTITY_UNITS = {"g/ha": "g", "ml/ha": "mL", "kg/ha": "kg", "L/ha": "L"}
PER_LITRE_UNITS = {"g/L": "g", "ml/L": "mL"}
PER_ACRE_UNITS = {"g/acre": "g", "ml/acre": "mL", "kg/acre": "kg"}
ACRES_PER_HECTARE = 2.47105  # stocking estimate only; the label dose itself is always shown as the source states it


def estimated_quantity(label_dose: dict, area_ha: float) -> dict:
    """Upper-bound product quantity = field area × label max (an estimate for stocking, not a dose)."""
    unit = label_dose["unit"]
    value = None
    out_unit = None
    if unit in QUANTITY_UNITS:
        value, out_unit = area_ha * label_dose["max"], QUANTITY_UNITS[unit]
    elif unit in PER_ACRE_UNITS:
        value, out_unit = area_ha * ACRES_PER_HECTARE * label_dose["max"], PER_ACRE_UNITS[unit]
    elif unit in PER_LITRE_UNITS and label_dose.get("water_volume_l_per_ha"):
        value, out_unit = area_ha * label_dose["water_volume_l_per_ha"] * label_dose["max"], PER_LITRE_UNITS[unit]
    return {"value": round(value, 3) if value is not None else None, "unit": out_unit, "basis": "field_area × label max"}
