"""Adds wheat rust and okra shoot-and-fruit-borer entries (2026-12-08, batch b).

Same rules as add_sourced_entries_2026_12_08.py: doses copied exactly as the source states them,
review.status = "pending_review", approved_for_drone = false. Existing ids are never changed.
Run from the repository root.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import add_sourced_entries_2026_12_08 as base  # noqa: E402

base.S.update({
    "dppqs_yr": ("Directorate of Plant Protection, Quarantine & Storage (MoA&FW)", "DPPQS",
                 "Advisory on yellow rust of wheat to major wheat growing areas - Annexure I: approved registered pesticides",
                 "https://ppqs.gov.in/sites/default/files/advisroy_yellow_rust.pdf"),
    "icar_yr": ("Indian Council of Agricultural Research", "ICAR",
                "Stripe Rust (Yellow Rust) of Wheat control in major wheat growing states", "https://icar.org.in/node/5291"),
    "tnau_bhendi": ("TNAU Agritech Portal", "SAU", "Bhendi - Shoot and fruit borer (Earias vitella, E. insulana)",
                    "https://agritech.tnau.ac.in/crop_protection/crop_prot_crop_insect-veg_bhendi_pest&disease.html"),
})

OCR = "The advisory PDF is a scanned table; figures were read from it and must be checked against the original before verifying."
YR = "The source is for yellow (stripe) rust of wheat; confirm before using it for brown or black rust."


def wheat(ai, form, lo, hi, unit, water, phi, source, section, quote, extra):
    entry = base.chem("Wheat", "Rust", "disease", ai, form, lo, hi, unit, source, section, quote, extra)
    entry["label_dose"]["water_volume_l_per_ha"] = water
    entry["phi_days"] = phi
    return entry


ENTRIES = {
    "Wheat": [
        wheat("Propiconazole", "25% EC", 500, 500, "ml/ha", 750, 30, "dppqs_yr", "Annexure-I, Propiconazole 25% EC",
              "Propiconazole 25% EC ... 125 g a.i. ... 500 (formulation) ... 750 L water ... 30 days", f"{YR} {OCR}"),
        wheat("Tebuconazole + Trifloxystrobin", "50% + 25% WG", 300, 300, "g/ha", None, 40, "dppqs_yr", "Annexure-I, Tebuconazole 50% + Trifloxystrobin 25% WG",
              "Tebuconazole 50% + Trifloxystrobin 25% WG ... 150+75 g a.i. ... 300 (formulation) ... 300-500 L water ... 40 days",
              f"{YR} Water volume is given as a range (300-500 L/ha). {OCR}"),
        wheat("Azoxystrobin + Tebuconazole", "11% + 18.3% w/w SC", 750, 750, "ml/ha", 500, None, "dppqs_yr", "Annexure-I, Azoxystrobin 11% + Tebuconazole 18.3% SC",
              "Azoxystrobin 11% + Tebuconazole 18.3% w/w SC ... 82.5+137.25 g a.i. ... 750 (formulation) ... 500 L water",
              f"{YR} Waiting period not legible in the source. {OCR}"),
        wheat("Propiconazole", "25 EC", 1, 1, "ml/L", None, None, "icar_yr", "Advisory",
              "spray the crop with Propiconazole (Tilt) 25 EC @ 0.1 % (1 ml / litre) using power sprayer or tractor mounted boom sprayers", YR),
    ],
    "Okra": [
        base.chem("Okra", "Shoot and Fruit Borer", "pest", "Emamectin benzoate", "5% SG", 3, 3, "g/10L", "tnau_bhendi", "Management",
                  "Emamectin benzoate 5 % SG 3.0 g/10 lit"),
        base.chem("Okra", "Shoot and Fruit Borer", "pest", "Quinalphos", "25% EC", 8, 8, "ml/10L", "tnau_bhendi", "Management",
                  "Quinalphos 25 % EC 8.0 ml/10 lit"),
        base.chem("Okra", "Shoot and Fruit Borer", "pest", "Azadirachtin", "5% Neem Extract Concentrate", 5, 5, "ml/10L", "tnau_bhendi", "Management",
                  "Azadirachtin 5% Neem Extract Concentrate 5.0 ml/10 lit"),
    ],
}


def main():
    base.ACCESSED = "2026-12-08"
    added = 0
    for crop, entries in ENTRIES.items():
        path = base.KB / f"{base.slug(crop)}.json"
        doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema_version": 1, "crop": crop, "entries": []}
        existing = {e["id"] for e in doc["entries"]}
        for entry in entries:
            if entry["id"] in existing:
                continue
            doc["entries"].append(entry); existing.add(entry["id"]); added += 1
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"added {added} entries")


if __name__ == "__main__":
    main()
