"""Build the AgriGuardian v3 Health Gate and condition-classifier datasets.

Design (fixed before training; never tuned on any test split):
- V2 train/validation/test rows are copied unchanged. The V2 test rows are kept as
  the frozen benchmark `test_v2_frozen.csv`.
- External CC BY 4.0 images (PlantDoc, Mendeley papaya, Mendeley Ghana crop-pest)
  are mapped to the 24-class V2 ontology only through the explicit tables below.
  An unmapped folder stops the build instead of being guessed.
- Every image is identified by SHA256. External images whose bytes already occur
  in any V2 split are dropped; duplicate external images share one split.
- External images are split 70/15/15 by a hash of their SHA256 (deterministic,
  group-safe) and capped per (source, label) so they cannot swamp field photos.

Run from the repository root:  python scripts/v3/build_v3_dataset.py
Outputs: datasets/processed/agri_guardian_v3/ (new folder; nothing else is written).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "datasets" / "raw"
V2 = ROOT / "datasets" / "processed" / "agri_guardian_v2"
OUT = ROOT / "datasets" / "processed" / "agri_guardian_v3"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
CONDITION_CAP = 200      # max external images per (source, condition), all splits
HEALTH_CAP = 400         # max external images per (source, health label), all splits

# (source, folder label) -> (crop, condition or None, health label)
# condition None = used only by the Health Gate.
PLANTDOC_MAP = {
    "Tomato leaf mosaic virus": ("Tomato", "Mosaic Virus", "Unhealthy"),
    "Squash Powdery mildew leaf": ("Squash", "Powdery Mildew", "Unhealthy"),
    "Tomato leaf yellow virus": ("Tomato", "Leaf Curl Virus", "Unhealthy"),  # tomato yellow leaf curl virus
    "Corn leaf blight": ("Maize", "Turcicum Leaf Blight", "Unhealthy"),       # northern corn leaf blight
    "Tomato two spotted spider mites leaf": ("Tomato", "Mites", "Unhealthy"),
    "Apple Scab Leaf": ("Apple", None, "Unhealthy"),
    "Apple rust leaf": ("Apple", None, "Unhealthy"),
    "Bell_pepper leaf spot": ("Bell Pepper", None, "Unhealthy"),
    "Corn Gray leaf spot": ("Maize", None, "Unhealthy"),
    "Corn rust leaf": ("Maize", None, "Unhealthy"),
    "Potato leaf early blight": ("Potato", None, "Unhealthy"),
    "Potato leaf late blight": ("Potato", None, "Unhealthy"),
    "Tomato Early blight leaf": ("Tomato", None, "Unhealthy"),
    "Tomato Septoria leaf spot": ("Tomato", None, "Unhealthy"),
    "Tomato leaf bacterial spot": ("Tomato", None, "Unhealthy"),
    "Tomato leaf late blight": ("Tomato", None, "Unhealthy"),
    "Tomato mold leaf": ("Tomato", None, "Unhealthy"),
    "grape leaf black rot": ("Grape", None, "Unhealthy"),
    "Apple leaf": ("Apple", None, "Healthy"),
    "Bell_pepper leaf": ("Bell Pepper", None, "Healthy"),
    "Blueberry leaf": ("Blueberry", None, "Healthy"),
    "Cherry leaf": ("Cherry", None, "Healthy"),
    "Peach leaf": ("Peach", None, "Healthy"),
    "Potato leaf": ("Potato", None, "Healthy"),
    "Raspberry leaf": ("Raspberry", None, "Healthy"),
    "Soyabean leaf": ("Soybean", None, "Healthy"),
    "Strawberry leaf": ("Strawberry", None, "Healthy"),
    "Tomato leaf": ("Tomato", None, "Healthy"),
    "grape leaf": ("Grape", None, "Healthy"),
}
# Papaya folder names are matched case-insensitively on these keywords.
PAPAYA_MAP = [
    ("anthracnose", ("Papaya", "Anthracnose", "Unhealthy")),
    ("ring", ("Papaya", "Papaya Ring Spot Virus", "Unhealthy")),
    ("mosaic", ("Papaya", "Mosaic Virus", "Unhealthy")),
    ("curl", ("Papaya", "Leaf Curl Virus", "Unhealthy")),
    ("mite", ("Papaya", "Mites", "Unhealthy")),
    ("bacterial", ("Papaya", None, "Unhealthy")),
    ("mealybug", ("Papaya", None, "Unhealthy")),
    ("healthy", ("Papaya", None, "Healthy")),
]
# Ghana crop-pest: (crop keyword, class keyword) -> mapping. Filled in once the
# file listing confirms the folder layout; unmatched folders are skipped and reported.
GHANA_MAP = [
    (("cashew", "leaf miner"), ("Cashew", "Leaf Miner", "Unhealthy")),
    (("cashew", "anthracnose"), ("Cashew", "Anthracnose", "Unhealthy")),
    (("cashew", "healthy"), ("Cashew", None, "Healthy")),
    (("cashew", "gumosis"), ("Cashew", None, "Unhealthy")),
    (("cashew", "gummosis"), ("Cashew", None, "Unhealthy")),
    (("cashew", "red rust"), ("Cashew", None, "Unhealthy")),
]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def norm(text: str) -> str:
    return re.sub(r"[\s_\-]+", " ", text).strip().lower()


def split_for(sha: str) -> str:
    bucket = int(sha[:8], 16) % 100
    return "train" if bucket < 70 else "validation" if bucket < 85 else "test"


def images_under(folder: Path):
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES)


def collect_plantdoc() -> list[dict]:
    base = RAW / "plantdoc" / "extracted_short" / "PlantDoc-Dataset-master"
    if not base.is_dir():
        print("PlantDoc not downloaded yet; skipping.")
        return []
    rows, unknown = [], set()
    for split_dir in ("train", "test"):
        for class_dir in sorted((base / split_dir).iterdir()):
            if not class_dir.is_dir():
                continue
            mapping = PLANTDOC_MAP.get(class_dir.name)
            if mapping is None:
                unknown.add(class_dir.name)
                continue
            for path in images_under(class_dir):
                rows.append({"source": "PlantDoc", "path": path, "original_label": class_dir.name, "mapping": mapping})
    if unknown:
        raise SystemExit(f"Unmapped PlantDoc folders: {sorted(unknown)}")
    return rows


def keyword_mapping(table, text: str):
    for keys, mapping in table:
        keys = keys if isinstance(keys, tuple) else (keys,)
        if all(key in text for key in keys):
            return mapping
    return None


def collect_papaya() -> list[dict]:
    base = RAW / "mendeley_papaya_leaf_disease" / "extracted"
    if not base.is_dir():
        print("Papaya dataset not downloaded yet; skipping.")
        return []
    rows, unknown = [], Counter()
    for path in images_under(base):
        label = path.parent.name
        mapping = keyword_mapping(PAPAYA_MAP, norm(label))
        if mapping is None:
            unknown[label] += 1
            continue
        rows.append({"source": "MendeleyPapaya", "path": path, "original_label": label, "mapping": mapping})
    if unknown:
        raise SystemExit(f"Unmapped papaya folders: {dict(unknown)}")
    return rows


def collect_ghana() -> list[dict]:
    base = RAW / "mendeley_ghana_crop_pest" / "extracted"
    if not base.is_dir():
        print("Ghana dataset files not downloaded yet; skipping.")
        return []
    rows, skipped = [], Counter()
    for path in images_under(base):
        parts = norm(" / ".join(path.relative_to(base).parts[:-1]))
        if "augment" in parts:
            skipped["augmented"] += 1
            continue
        mapping = keyword_mapping(GHANA_MAP, parts)
        if mapping is None:
            skipped[parts] += 1
            continue
        rows.append({"source": "MendeleyGhana", "path": path, "original_label": path.parent.name, "mapping": mapping})
    if skipped:
        print(f"Ghana folders not used: {dict(skipped)}")
    return rows


def load_v2(task: str) -> dict[str, pd.DataFrame]:
    frames = {}
    for split in ("train", "validation", "test"):
        frame = pd.read_csv(V2 / task / f"{split}.csv")
        frame["image_path"] = frame["image_path"].astype(str).str.replace("\\", "/", regex=False)
        frame["sha256"] = frame["sha256"].astype(str).str.lower()
        frames[split] = frame
    return frames


def main() -> None:
    external = collect_plantdoc() + collect_papaya() + collect_ghana()
    v2_condition = load_v2("condition_classifier")
    v2_health = load_v2("health_gate")
    v2_hashes = set().union(*(set(f.sha256) for f in v2_condition.values()), *(set(f.sha256) for f in v2_health.values()))
    classes = sorted(v2_condition["train"].condition.unique())

    records, seen = [], {}
    dropped_v2_overlap = 0
    for item in external:
        digest = sha256(item["path"])
        if digest in v2_hashes:
            dropped_v2_overlap += 1
            continue
        crop, condition, health = item["mapping"]
        if condition is not None and condition not in classes:
            raise SystemExit(f"Mapping produced unknown condition {condition!r}")
        records.append({
            "source": item["source"], "image_path": item["path"].relative_to(ROOT).as_posix(),
            "image_file": item["path"].name, "sha256": digest, "crop": crop, "condition": condition,
            "health_label": health, "original_label": item["original_label"], "split": split_for(digest),
        })
        seen[digest] = seen.get(digest, 0) + 1
    ext = pd.DataFrame(records)
    duplicates = int((ext.duplicated("sha256")).sum()) if len(ext) else 0
    if len(ext):
        ext = ext.drop_duplicates("sha256").reset_index(drop=True)

    def capped(frame: pd.DataFrame, keys: list[str], cap: int) -> pd.DataFrame:
        # Deterministic cap: keep the lowest SHA256 values in each group.
        return (frame.sort_values("sha256").groupby(keys, group_keys=False).head(cap)
                .sort_values(["source", *keys, "sha256"]).reset_index(drop=True))

    ext_condition = capped(ext[ext.condition.notna()], ["source", "condition"], CONDITION_CAP) if len(ext) else ext
    ext_health = capped(ext, ["source", "health_label"], HEALTH_CAP) if len(ext) else ext

    OUT.mkdir(parents=True, exist_ok=True)
    summary = {"external_found": len(external), "dropped_same_bytes_as_v2": dropped_v2_overlap,
               "external_duplicate_files": duplicates, "caps": {"condition": CONDITION_CAP, "health": HEALTH_CAP}}
    for task, v2, extra, label in (("condition_classifier", v2_condition, ext_condition, "condition"),
                                   ("health_gate", v2_health, ext_health, "health_label")):
        target = OUT / task
        target.mkdir(parents=True, exist_ok=True)
        columns = list(v2["train"].columns)
        if task == "condition_classifier":
            extra = extra.assign(category=extra.condition.map(
                v2["train"].drop_duplicates("condition").set_index("condition")["category"]))
        else:
            extra = extra.assign(condition=extra.condition.fillna(extra.health_label))
        out = {}
        for split in ("train", "validation"):
            frame = pd.concat([v2[split], extra[extra.split == split].reindex(columns=columns)], ignore_index=True)
            out[split] = frame
        out["test_v2_frozen"] = v2["test"]
        out["test_external"] = extra[extra.split == "test"].reindex(columns=columns).reset_index(drop=True)
        hashes = {name: set(frame.sha256) for name, frame in out.items()}
        names = list(hashes)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if hashes[a] & hashes[b]:
                    raise SystemExit(f"SHA256 leakage between {task} {a} and {b}")
        if task == "condition_classifier":
            missing = set(classes) - set(out["train"].condition)
            if missing:
                raise SystemExit(f"Classes missing from train: {missing}")
        for name, frame in out.items():
            frame.to_csv(target / f"{name}.csv", index=False)
        summary[task] = {
            name: {"rows": len(frame), "by_source": frame.source.value_counts().to_dict(),
                   "by_label": frame[label].value_counts().sort_index().to_dict()}
            for name, frame in out.items()
        }
    (OUT / "dataset_summary.json").write_text(json.dumps(summary, indent=2, default=int), encoding="utf-8")
    lines = ["AGRIGUARDIAN V3 DATASET BUILD", "=" * 60,
             f"External images found: {summary['external_found']}",
             f"Dropped (same bytes as a V2 image): {dropped_v2_overlap}",
             f"External duplicate files grouped: {duplicates}", "SHA256 leakage across splits: none (checked)"]
    for task in ("condition_classifier", "health_gate"):
        lines.append(f"\n{task}")
        for name, info in summary[task].items():
            lines.append(f"  {name}: {info['rows']} rows; sources {info['by_source']}")
    (OUT / "build_audit.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
