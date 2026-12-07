"""Export expert-reviewed app feedback as v4 training rows (crop, health, condition).

    python scripts/v4/export_feedback_v4.py

Only feedback whose farmer opted in to training (training_consent) AND that an administrator CONFIRMED or
CORRECTED becomes a label (REJECTED, unreviewed and non-consented feedback never does). Label sources, in order:
- crop: the reviewer's verified crop; for a CONFIRMED review without one, the crop the farmer gave.
- condition: the reviewer's verified condition; for a CONFIRMED review without one, the model's saved condition,
  or Healthy when the confirmed result was healthy.
Labels outside the v4 class lists are written to unmatched.csv for ontology review, never guessed.
Photos are fetched from the app's storage (local files, or private Vercel Blob when AGRIGUARDIAN_STORAGE=blob)
into datasets/raw/app_feedback/. Rows are split by a hash of the photo: 80% train, 20% feedback_holdout (used
to check that a retrained model really got better on farmers' own photos).
Output: datasets/processed/app_feedback/<UTC timestamp>/{train.csv, feedback_holdout.csv, unmatched.csv, summary.json}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.app.services import storage  # noqa: E402
from database.models import Analysis, AnalysisFeedback  # noqa: E402
from database.session import SessionLocal  # noqa: E402

CLASSES = ROOT / "datasets" / "processed" / "agri_guardian_v4" / "classes.json"
PHOTOS = ROOT / "datasets" / "raw" / "app_feedback"
COLUMNS = ["source", "origin", "image_path", "sha256", "crop", "condition", "health_label", "split",
           "analysis_id", "reviewed_at"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def labels_for(feedback: AnalysisFeedback, analysis: Analysis) -> tuple[str | None, str | None]:
    """(crop label, condition label or 'Healthy') from a reviewed feedback row."""
    crop = (feedback.verified_crop or "").strip() or None
    if crop is None and feedback.review_status == "CONFIRMED":
        crop = (feedback.expected_crop or "").strip() or None
    condition = (feedback.verified_condition or "").strip() or None
    if condition is None and feedback.review_status == "CONFIRMED":
        if analysis.disease_name:
            condition = analysis.disease_name
        elif analysis.health_status == "healthy":
            condition = "Healthy"
    return crop, condition


def fetch_photo(analysis: Analysis) -> Path | None:
    if not analysis.image_path:
        return None
    source = Path(analysis.image_path)
    try:
        local = storage.ensure_local(source)
    except Exception:
        return None
    if not local.is_file():
        return None
    PHOTOS.mkdir(parents=True, exist_ok=True)
    target = PHOTOS / f"{analysis.id}{local.suffix.lower() or '.jpg'}"
    if not target.exists():
        shutil.copyfile(local, target)
    return target


def build_rows(pairs, classes: dict, fetch=fetch_photo) -> tuple[list[dict], list[dict]]:
    crops = {name.lower(): name for name in classes["crop"]}
    conditions = {name.lower(): name for name in classes["condition"]}
    rows, unmatched = [], []
    for feedback, analysis in pairs:
        crop, condition = labels_for(feedback, analysis)
        if crop is None and condition is None:
            continue
        crop_label = crops.get((crop or "").lower(), "") if crop else ""
        if crop and not crop_label:
            unmatched.append({"analysis_id": str(analysis.id), "label": crop, "reason": "crop not in the v4 crop list"})
        if condition and condition.lower() == "healthy":
            condition_label, health = "", "Healthy"
        elif condition and condition.lower() in conditions:
            condition_label, health = conditions[condition.lower()], "Unhealthy"
        else:
            if condition:
                unmatched.append({"analysis_id": str(analysis.id), "label": condition, "reason": "condition not in the v4 classes"})
            condition_label, health = "", ""
        if not (crop_label or condition_label or health):
            continue
        photo = fetch(analysis)
        if photo is None:
            unmatched.append({"analysis_id": str(analysis.id), "label": condition or crop, "reason": "photo unavailable"})
            continue
        digest = sha256(photo)
        rows.append({"source": "AppFeedback", "origin": "field",
                     "image_path": photo.relative_to(ROOT).as_posix() if photo.is_relative_to(ROOT) else str(photo),
                     "sha256": digest, "crop": crop_label, "condition": condition_label, "health_label": health,
                     "split": "feedback_holdout" if int(digest[:8], 16) % 100 < 20 else "train",
                     "analysis_id": str(analysis.id),
                     "reviewed_at": feedback.reviewed_at.isoformat() if feedback.reviewed_at else None})
    return rows, unmatched


def main() -> Path:
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args()
    classes = json.loads(CLASSES.read_text(encoding="utf-8"))
    with SessionLocal() as db:
        pairs = db.execute(
            select(AnalysisFeedback, Analysis)
            .join(Analysis, AnalysisFeedback.analysis_id == Analysis.id)
            .where(AnalysisFeedback.review_status.in_(["CONFIRMED", "CORRECTED"]), Analysis.status == "completed",
                   AnalysisFeedback.training_consent.is_(True))
            .order_by(AnalysisFeedback.reviewed_at)
        ).all()
    rows, unmatched = build_rows(pairs, classes)
    out = ROOT / "datasets" / "processed" / "app_feedback" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=False)
    frame = pd.DataFrame(rows, columns=COLUMNS).drop_duplicates("sha256")
    frame[frame.split == "train"].to_csv(out / "train.csv", index=False)
    frame[frame.split == "feedback_holdout"].to_csv(out / "feedback_holdout.csv", index=False)
    pd.DataFrame(unmatched, columns=["analysis_id", "label", "reason"]).to_csv(out / "unmatched.csv", index=False)
    summary = {"exported_at": datetime.now(timezone.utc).isoformat(), "reviewed_pairs": len(pairs), "rows": len(frame),
               "train_rows": int((frame.split == "train").sum()), "holdout_rows": int((frame.split == "feedback_holdout").sum()),
               "unmatched": len(unmatched), "consented_only": True}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"EXPORT_DIR={out}")
    return out


if __name__ == "__main__":
    main()
