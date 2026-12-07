"""Build the AgriGuardian v4 multi-task dataset (crop, health, condition).

    .\\.venv\\Scripts\\python.exe scripts\\v4\\build_v4_dataset.py

Rules (fixed before training, never tuned on a test split):
- V2 field photos (ICAR, Digital Green) keep their train/validation/test split; the V2 test
  rows are the frozen benchmark `test_v2_frozen.csv`, exactly as in v3.
- V3 external rows (PlantDoc, Mendeley papaya) keep their v3 splits (test rows -> test_external).
- New v4 images (iNatAg-mini, Project-AgML) are split 70/15/15 by a hash of their SHA256 and
  join train / validation / test_external.
- Any image whose bytes appear in an earlier split group is dropped (no SHA256 leakage).
- Labels come only from sources_v4.py; an unmapped label stops the build.
Output: datasets/processed/agri_guardian_v4/ (new folder).
Columns: source, origin, image_path, sha256, crop, condition, health_label, split
(empty condition/health/crop = that head is not trained on the row).
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sources_v4 import (AGML_SETS, CROP_ALIASES, EXTRA_CROPS, INAT_CROPS, INAT_OTHER,  # noqa: E402
                        MIN_NEW_CONDITION_TRAIN)

ROOT = Path(__file__).resolve().parents[2]
V2 = ROOT / "datasets" / "processed" / "agri_guardian_v2"
V3 = ROOT / "datasets" / "processed" / "agri_guardian_v3"
RAW = ROOT / "datasets" / "raw" / "v4"
OUT = ROOT / "datasets" / "processed" / "agri_guardian_v4"
FIELD = {"ICAR", "DigitalGreen"}
CROPS = sorted(set(INAT_CROPS) | set(EXTRA_CROPS))
COLUMNS = ["source", "origin", "image_path", "sha256", "crop", "condition", "health_label", "split",
           "benchmark_health", "benchmark_condition"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def hash_split(sha: str) -> str:
    bucket = int(sha[:8], 16) % 100
    return "train" if bucket < 70 else "validation" if bucket < 85 else "test_external"


def canonical_crop(name) -> str:
    name = str(name or "").strip()
    if name in CROPS:
        return name
    if name in CROP_ALIASES:
        return CROP_ALIASES[name] or "Other"
    for crop in CROPS:  # case-insensitive match
        if crop.lower() == name.lower():
            return crop
    return "Other"


def earlier_rows() -> pd.DataFrame:
    """V2 field rows + V3 external rows.

    The V2 Health Gate table and the V2 condition table split the same photos differently (a photo can be in
    one model's test split and the other's train split). A photo in EITHER test split goes to test_v2_frozen
    (never trained on), with flags saying which benchmark it belongs to, so v4 is scored on exactly the rows each
    production model was scored on. Validation likewise takes either validation split; the rest is train."""
    health = pd.concat([pd.read_csv(V2 / "health_gate" / f"{s}.csv").assign(_split=s) for s in ("train", "validation", "test")])
    cond = pd.concat([pd.read_csv(V2 / "condition_classifier" / f"{s}.csv").assign(_split=s) for s in ("train", "validation", "test")])
    health["sha256"] = health.sha256.str.lower()
    cond["sha256"] = cond.sha256.str.lower()
    health = health.drop_duplicates("sha256")
    cond_label = dict(zip(cond.sha256, cond.condition))
    health_test, cond_test = set(health[health._split == "test"].sha256), set(cond[cond._split == "test"].sha256)
    evaluation = set(health[health._split == "validation"].sha256) | set(cond[cond._split == "validation"].sha256)

    def split_for(sha: str) -> str:
        if sha in health_test or sha in cond_test:
            return "test_v2_frozen"
        return "validation" if sha in evaluation else "train"

    v2 = pd.DataFrame({
        "source": health.source, "origin": "field", "image_path": health.image_path.str.replace("\\", "/", regex=False),
        "sha256": health.sha256, "crop": health.crop.map(canonical_crop),
        "condition": health.sha256.map(cond_label).fillna(""), "health_label": health.health_label,
        "split": health.sha256.map(split_for),
        "benchmark_health": health.sha256.isin(health_test).astype(int),
        "benchmark_condition": health.sha256.isin(cond_test).astype(int)})
    ext_frames = []
    for split in ("train", "validation", "test_external"):
        health = pd.read_csv(V3 / "health_gate" / f"{split}.csv")
        health = health[~health.source.isin(FIELD)]
        cond = pd.read_csv(V3 / "condition_classifier" / f"{split}.csv")
        cond = cond[~cond.source.isin(FIELD)]
        cond_map = dict(zip(cond.sha256.str.lower(), cond.condition))
        health = health.assign(sha256=health.sha256.str.lower())
        ext_frames.append(pd.DataFrame({
            "source": health.source, "origin": "leaf_dataset", "image_path": health.image_path.str.replace("\\", "/", regex=False),
            "sha256": health.sha256, "crop": health.crop.map(canonical_crop),
            "condition": health.sha256.map(cond_map).fillna(""), "health_label": health.health_label, "split": split}))
    return pd.concat([v2, *ext_frames], ignore_index=True)


def inat_rows() -> list[dict]:
    rows = []
    species_to_crop = {s: crop for crop, group in INAT_CROPS.items() for s in group}
    species_to_crop.update({s: "Other" for s in INAT_OTHER})
    for species, crop in species_to_crop.items():
        folder = RAW / "inatag_mini" / species
        if not folder.is_dir():
            print(f"iNatAg species not downloaded: {species}")
            continue
        for path in sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")):
            rows.append({"source": "iNatAg", "origin": "inat", "path": path, "crop": crop, "condition": "", "health_label": ""})
    return rows


def agml_rows() -> list[dict]:
    rows = []
    for spec in AGML_SETS:
        name = spec["repo"].split("/")[-1]
        manifest = RAW / "agml" / name / "manifest.csv"
        if not manifest.is_file():
            print(f"AgML set not downloaded (or licence not allowed): {name}")
            continue
        with manifest.open(encoding="utf-8") as handle:
            for record in csv.DictReader(handle):
                if spec.get("crop_column"):
                    crop = spec["crop_values"].get((record["crop_value"] or "").lower())
                    if crop is None:
                        raise SystemExit(f"{name}: unmapped crop value {record['crop_value']!r}")
                else:
                    crop = spec["crop"]
                if record["label"].isdigit() and spec.get("label_names"):
                    record["label"] = spec["label_names"][int(record["label"])]
                if record["label"] not in spec["labels"]:
                    raise SystemExit(f"{name}: unmapped label {record['label']!r}")
                mapping = spec["labels"][record["label"]]
                if isinstance(mapping, dict):
                    mapping = mapping.get(crop, mapping["*"])
                condition, health = mapping
                rows.append({"source": f"AgML:{name}", "origin": "leaf_dataset", "path": ROOT / record["path"], "crop": crop,
                             "condition": condition or "", "health_label": health or ""})
    return rows


def main() -> None:
    old = earlier_rows()
    seen = set(old.sha256)
    new_records, dropped = [], 0
    for item in agml_rows() + inat_rows():
        digest = sha256(item["path"])
        if digest in seen:
            dropped += 1
            continue
        seen.add(digest)
        new_records.append({"source": item["source"], "origin": item["origin"],
                            "image_path": item["path"].relative_to(ROOT).as_posix(), "sha256": digest,
                            "crop": item["crop"], "condition": item["condition"], "health_label": item["health_label"],
                            "split": hash_split(digest)})
    data = pd.concat([old, pd.DataFrame(new_records, columns=COLUMNS)], ignore_index=True)
    for flag in ("benchmark_health", "benchmark_condition"):
        data[flag] = data[flag].fillna(0).astype(int)
    data = data.fillna("")
    data = data.drop_duplicates("sha256", keep="first")

    v2_classes = sorted(pd.read_csv(V2 / "condition_classifier" / "train.csv").condition.unique())
    train = data[data.split == "train"]
    new_counts = train[(train.condition != "") & ~train.condition.isin(v2_classes)].condition.value_counts()
    new_classes = sorted(new_counts[new_counts >= MIN_NEW_CONDITION_TRAIN].index)
    too_small = new_counts[new_counts < MIN_NEW_CONDITION_TRAIN].to_dict()
    conditions = sorted(set(v2_classes) | set(new_classes))
    # Rows whose condition did not make the class list keep crop + health only.
    data.loc[(data.condition != "") & ~data.condition.isin(conditions), "condition"] = ""
    crops = CROPS + ["Other"]

    OUT.mkdir(parents=True, exist_ok=True)
    groups = {}
    for split in ("train", "validation", "test_v2_frozen", "test_external"):
        frame = data[data.split == split].reset_index(drop=True)
        frame.to_csv(OUT / f"{split}.csv", index=False)
        groups[split] = set(frame.sha256)
    names = list(groups)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if groups[a] & groups[b]:
                raise SystemExit(f"SHA256 leakage between {a} and {b}")
    labelled = data[(data.split == "train") & (data.condition != "") & (data.crop != "") & (data.crop != "Other")]
    crop_conditions = {crop: sorted(group.condition.unique()) for crop, group in labelled.groupby("crop")}
    summary = {
        "classes": {"crop": crops, "health": ["Healthy", "Unhealthy"], "condition": conditions,
                    # conditions seen on each crop in training; inference uses it to rule out impossible pairs
                    "crop_conditions": crop_conditions},
        "new_condition_classes": new_classes, "new_conditions_below_threshold": too_small,
        "dropped_duplicate_bytes": dropped,
        "splits": {s: {"rows": int((data.split == s).sum()),
                       "by_origin": data[data.split == s].origin.value_counts().to_dict(),
                       "with_condition": int(((data.split == s) & (data.condition != "")).sum()),
                       "with_health": int(((data.split == s) & (data.health_label != "")).sum())}
                   for s in names},
        "train_crop_counts": train.crop.value_counts().to_dict(),
        "train_condition_counts": data[(data.split == "train") & (data.condition != "")].condition.value_counts().to_dict(),
    }
    (OUT / "classes.json").write_text(json.dumps(summary["classes"], indent=2), encoding="utf-8")
    (OUT / "dataset_summary.json").write_text(json.dumps(summary, indent=2, default=int), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "classes"}, indent=2, default=int))
    print(f"crop classes: {len(crops)}  condition classes: {len(conditions)} (new: {new_classes})")


if __name__ == "__main__":
    main()
