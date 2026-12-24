"""Build the AgriGuardian v4.1 dataset = the v4 dataset + the "Crop Diseases" folder (corn, potato, rice, sugarcane, wheat).

    .\\.venv\\Scripts\\python.exe scripts\\v4\\build_v41_dataset.py --extra "..\\Downloads\\archive (1)\\Crop Diseases"

Rules (same as v4, fixed before training):
- Every v4 row keeps its split; the frozen field-photo benchmark (test_v2_frozen) is unchanged.
- New photos are split 70/15/15 by a hash of their SHA256 (train / validation / test_external).
- A new photo whose bytes already appear anywhere in v4 is dropped (no leakage).
- The crop, health and condition class lists stay exactly as in v4, so v4's weights can be fine-tuned.
  Labels map onto existing v4 conditions; a disease with no v4 class (sugarcane red rot) keeps crop + health only.
- Licence of this folder was NOT checked (the owner chose to train without checking). The source column records
  that, and models trained on it must not be published until the licence is confirmed.
Output: datasets/processed/agri_guardian_v4_1/ (new folder; the v4 folder is not touched).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
V4 = ROOT / "datasets" / "processed" / "agri_guardian_v4"
OUT = ROOT / "datasets" / "processed" / "agri_guardian_v4_1"
SOURCE = "CropDiseases-Kaggle (licence unverified)"
# folder -> (crop, condition or "", health)
LABELS = {
    "Corn___Common_Rust": ("Maize", "Rust", "Unhealthy"),
    "Corn___Gray_Leaf_Spot": ("Maize", "Cercospora Leaf Spot", "Unhealthy"),
    "Corn___Healthy": ("Maize", "", "Healthy"),
    "Corn___Northern_Leaf_Blight": ("Maize", "Turcicum Leaf Blight", "Unhealthy"),
    "Potato___Early_Blight": ("Potato", "Early Blight", "Unhealthy"),
    "Potato___Healthy": ("Potato", "", "Healthy"),
    "Potato___Late_Blight": ("Potato", "Late Blight", "Unhealthy"),
    "Rice___Brown_Spot": ("Rice", "Brown Spot", "Unhealthy"),
    "Rice___Healthy": ("Rice", "", "Healthy"),
    "Rice___Leaf_Blast": ("Rice", "Blast", "Unhealthy"),
    "Rice___Neck_Blast": ("Rice", "Blast", "Unhealthy"),
    "Sugarcane_Bacterial Blight": ("Sugarcane", "Bacterial Leaf Blight", "Unhealthy"),
    "Sugarcane_Healthy": ("Sugarcane", "", "Healthy"),
    "Sugarcane_Red Rot": ("Sugarcane", "", "Unhealthy"),  # no v4 class; crop + health only
    "Wheat___Brown_Rust": ("Wheat", "Rust", "Unhealthy"),
    "Wheat___Healthy": ("Wheat", "", "Healthy"),
    "Wheat___Yellow_Rust": ("Wheat", "Rust", "Unhealthy"),
}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def hash_split(sha: str) -> str:
    bucket = int(sha[:8], 16) % 100
    return "train" if bucket < 70 else "validation" if bucket < 85 else "test_external"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--extra", required=True, help="folder with one sub-folder per class")
    args = parser.parse_args()
    extra = Path(args.extra)
    if not extra.is_absolute():
        extra = (ROOT / extra).resolve()
    classes = json.loads((V4 / "classes.json").read_text(encoding="utf-8"))
    splits = {s: pd.read_csv(V4 / f"{s}.csv", dtype=str).fillna("") for s in ("train", "validation", "test_v2_frozen", "test_external")}
    seen = set().union(*(set(f.sha256) for f in splits.values()))
    folders = sorted(p for p in extra.iterdir() if p.is_dir())
    unknown = [p.name for p in folders if p.name not in LABELS]
    if unknown:
        raise SystemExit(f"unmapped class folders: {unknown}")
    new_rows, dropped, unreadable = [], 0, 0
    for folder in folders:
        crop, condition, health = LABELS[folder.name]
        assert crop in classes["crop"] and (not condition or condition in classes["condition"]), folder.name
        for path in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXT):
            try:
                digest = sha256(path)
            except OSError:
                unreadable += 1
                continue
            if digest in seen:
                dropped += 1
                continue
            seen.add(digest)
            rel = Path(os.path.relpath(path, ROOT)).as_posix()
            new_rows.append({"source": SOURCE, "origin": "leaf_dataset", "image_path": rel, "sha256": digest, "crop": crop,
                             "condition": condition, "health_label": health, "split": hash_split(digest),
                             "benchmark_health": "0", "benchmark_condition": "0"})
    new = pd.DataFrame(new_rows)
    OUT.mkdir(parents=True, exist_ok=True)
    for split, frame in splits.items():
        add = new[new.split == split] if split != "test_v2_frozen" else new.iloc[0:0]
        combined = pd.concat([frame, add.reindex(columns=frame.columns, fill_value="")], ignore_index=True)
        combined.to_csv(OUT / f"{split}.csv", index=False)
        splits[split] = combined
    groups = {s: set(f.sha256) for s, f in splits.items()}
    names = list(groups)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if groups[a] & groups[b]:
                raise SystemExit(f"SHA256 leakage between {a} and {b}")
    train = splits["train"]
    labelled = train[(train.condition != "") & (train.crop != "") & (train.crop != "Other")]
    classes["crop_conditions"] = {crop: sorted(g.condition.unique()) for crop, g in labelled.groupby("crop")}
    (OUT / "classes.json").write_text(json.dumps(classes, indent=2), encoding="utf-8")
    summary = {"added": len(new), "dropped_duplicate_bytes": dropped, "unreadable": unreadable,
               "added_by_split": new.split.value_counts().to_dict() if len(new) else {},
               "added_by_class": new.groupby(["crop", "condition", "health_label"]).size().reset_index(name="n").to_dict("records") if len(new) else [],
               "rows": {s: len(f) for s, f in splits.items()}, "licence": "not checked (owner's choice); do not publish models trained on it",
               "crop_conditions_changed": {c: v for c, v in classes["crop_conditions"].items()}}
    (OUT / "dataset_summary.json").write_text(json.dumps(summary, indent=2, default=int), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "crop_conditions_changed"}, indent=2, default=int))
    print("BUILD_OK")


if __name__ == "__main__":
    main()
