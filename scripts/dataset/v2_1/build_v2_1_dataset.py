"""Freeze the original V2 condition splits as an immutable V2.1 input."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "datasets/processed/agri_guardian_v2/condition_classifier"
OUTPUT = ROOT / "datasets/processed/agri_guardian_v2_1/condition_classifier"
SPLITS = ("train", "validation", "test")
REQUIRED = {"source", "image_path", "sha256", "crop", "condition", "category"}
EXPECTED = {"train": 760, "validation": 178, "test": 172}

def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def main() -> None:
    frames: dict[str, pd.DataFrame] = {}
    for split in SPLITS:
        path = SOURCE / f"{split}.csv"
        if not path.is_file():
            raise FileNotFoundError(f"Required fixed V2 split is missing: {path}")
        frame = pd.read_csv(path)
        missing = REQUIRED - set(frame.columns)
        if missing:
            raise ValueError(f"{path} is missing columns: {sorted(missing)}")
        if len(frame) != EXPECTED[split]:
            raise ValueError(f"{path} has {len(frame)} rows; expected fixed V2 count {EXPECTED[split]}.")
        frames[split] = frame

    # Verify hashes against actual image bytes and prove split disjointness.
    digest_split: dict[str, str] = {}
    audit_rows = []
    for split, frame in frames.items():
        for row in frame.itertuples(index=False):
            image = Path(str(row.image_path))
            if not image.is_absolute():
                image = ROOT / image
            if not image.is_file():
                raise FileNotFoundError(f"Missing source image for {split}: {image}")
            actual = file_sha256(image)
            recorded = str(row.sha256).strip().lower()
            if actual != recorded:
                raise ValueError(f"SHA256 mismatch for {image}: manifest={recorded}, actual={actual}")
            previous = digest_split.setdefault(actual, split)
            if previous != split:
                raise ValueError(f"Cross-split SHA256 leakage: digest {actual} in {previous} and {split}")
            audit_rows.append({"sha256": actual, "split": split, "image_path": str(row.image_path)})

    OUTPUT.mkdir(parents=True, exist_ok=True)
    for split in SPLITS:
        shutil.copy2(SOURCE / f"{split}.csv", OUTPUT / f"{split}.csv")
    pd.DataFrame(audit_rows).to_csv(OUTPUT / "sha256_split_audit.csv", index=False)
    metadata = {
        "dataset": "AgriGuardian V2.1 derived fixed-input condition dataset",
        "source": "datasets/processed/agri_guardian_v2/condition_classifier",
        "split_counts": {split: len(frames[split]) for split in SPLITS},
        "unique_sha256_groups": len(digest_split),
        "cross_split_sha256_leakage_groups": 0,
        "source_csv_sha256": {split: hashlib.sha256((SOURCE / f"{split}.csv").read_bytes()).hexdigest() for split in SPLITS},
        "split_policy": "No resplitting; exact V2 train/validation/test membership preserved.",
    }
    (OUTPUT / "dataset_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(json.dumps(metadata, indent=2))

if __name__ == "__main__":
    main()
