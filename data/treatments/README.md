# Treatment knowledge base

This folder holds the only treatment content AgriGuardian may show. The API serves `"verified"` entries first and also shows `"pending_review"` entries with a clear "not yet checked by an agronomist" warning; `"retired"` entries are never shown. Only verified entries can be ordered. If a crop and condition have no verified entry, the app shows exactly:

> No verified recommendation — contact your local KVK/agriculture officer.

**Status (2026-12-08): 71 entries across 12 crops (rice, maize, tomato, potato, chilli, onion, groundnut, black gram, banana, mango, brinjal, papaya); none are verified yet, and none has `approved_for_drone: true`.** Each entry was copied from an ICAR or SAU (TNAU) source opened on the date in `accessed_on`; no entry was written from memory, and no dose was converted (per-acre, per-10-litre and percent doses keep the source's unit). Since 2026-12-08 the app shows `pending_review` entries to farmers, clearly marked "Not yet checked by an agronomist" with an instruction to confirm with the local KVK; verified entries are listed first. Only `verified` entries can ever be ordered for drone spraying. Entries added on 2026-12-08 are listed in `scripts/treatments/add_sourced_entries_2026_12_08.py`.

## Files

- `schema.json` is the JSON Schema (draft 2020-12) that every file must pass. `target_condition` must be one of the 24 V2.1 condition labels.
- `<crop>.json` holds one file per crop, for example `rice.json`:

```json
{"schema_version": 1, "crop": "Rice", "entries": [ ... ]}
```

The crop name must match the crop name used in crop cycles (case is ignored). Each entry `id` must start with the crop slug, for example `rice.brown_spot.<active-ingredient-slug>.<formulation-slug>`. The `id` is the stable `product_key` used by stores and orders, so never change it once orders exist. To withdraw an entry, set `review.status` to `"retired"`.

The loader (`backend/app/services/treatment_kb.py`) reloads files when they change. It excludes an invalid entry and logs it; it never crashes the API. It also checks that `label_dose.min <= label_dose.max`, that ids are unique, and that every source URL uses https. `kb_version` is the SHA-256 of all crop files, and each order stores the full entry plus its file's SHA-256 at approval time.

## Rules for adding an entry

1. Open the source page yourself (ICAR, a state agricultural university, a KVK, CIB&RC, DPPQS or MoA&FW). Copy the active ingredient, formulation and **label dose range** exactly as the source states them, with the page or table in `sources[].section` and the date in `accessed_on`. Never estimate, convert or "typical-value" a dose.
2. `phi_days` is filled only if the source states it.
3. `approved_for_drone: true` needs `drone_approval` with the quoted line (`evidence`) from a CIB&RC, MoA&FW or DPPQS document that approves this product for drone application, plus its https `source_url`. Without that evidence, leave it `false`. Such a product can be shown, but it cannot be ordered for drone spraying.
4. New entries are always `"review": {"status": "pending_review", "reviewed_by": null, "reviewed_on": null, "notes": null}`.

## How an agronomist verifies an entry

Default reviewer (spec open question J.2): only the owner can set `verified`, by editing the file, after a qualified person (an agronomist or KVK scientist) has checked it. There is no UI for this.

1. Open every URL in `sources` and in `drone_approval.source_url`. Confirm that the page still says what the entry says: crop, target, active ingredient, formulation, dose range and unit, water volume, PHI, and the drone-use approval.
2. Check that the product is still registered with CIB&RC and that its label allows this crop and this target.
3. Check that `target_condition` really is the condition that the label and source address (it must equal the model's label).
4. If everything matches, set:

```json
"review": {"status": "verified", "reviewed_by": "<name, role, organisation>", "reviewed_on": "YYYY-MM-DD", "notes": "<what was checked>"}
```

The schema requires `reviewed_by` and `reviewed_on` for verified entries.
5. Run `python -m pytest tests/test_drone_treatment_kb.py -q` before deploying. The test fails on any schema violation.
6. Re-review entries at least once per season, and whenever a label or registration changes. Set outdated entries to `retired`.

Doses are always shown as the label range followed by: "Final dose is set by the licensed operator according to the label and SOP."
