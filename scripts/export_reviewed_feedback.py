"""Export admin-reviewed analyses as labelled training manifests.

    python scripts/export_reviewed_feedback.py --users-consented

Only feedback that an administrator CONFIRMED or CORRECTED is exported; REJECTED and
unreviewed feedback never becomes a label. Labels:
- CORRECTED: the reviewer's verified condition.
- CONFIRMED: the reviewer's verified condition if given, otherwise the model's saved
  condition, or "Healthy" when the confirmed result was healthy with no condition.
Labels that match one of the 24 condition classes go to the condition manifest;
"Healthy" and every matched condition go to the Health Gate manifest; anything else
is listed in unmatched.csv for ontology review instead of being guessed.

Images are user uploads. The --users-consented flag records that your terms or
consent flow allow using them for model training; without it the script stops.
Output: datasets/processed/app_reviewed/<UTC timestamp>/ (manifests only; images are
referenced in place, never copied or modified).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from database.models import Analysis, AnalysisFeedback  # noqa: E402
from database.session import SessionLocal  # noqa: E402

CLASSES_FROM = ROOT / "datasets/processed/agri_guardian_v2/condition_classifier/train.csv"
COLUMNS = ["source", "image_path", "image_file", "sha256", "crop", "condition", "health_label", "original_label", "split"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def reviewed_label(feedback: AnalysisFeedback, analysis: Analysis) -> str | None:
    if feedback.review_status == "CORRECTED":
        return feedback.verified_condition
    if feedback.review_status == "CONFIRMED":
        if feedback.verified_condition:
            return feedback.verified_condition
        if analysis.disease_name:
            return analysis.disease_name
        if analysis.health_status == "healthy":
            return "Healthy"
    return None


def build_rows(pairs, classes: list[str], root: Path = ROOT) -> tuple[list[dict], list[dict]]:
    lookup = {name.lower(): name for name in classes}
    rows, unmatched = [], []
    for feedback, analysis in pairs:
        label = (reviewed_label(feedback, analysis) or "").strip()
        if not label or not analysis.image_path:
            continue
        path = Path(analysis.image_path)
        path = path if path.is_absolute() else root / path
        if not path.is_file():
            unmatched.append({"analysis_id": str(analysis.id), "label": label, "reason": "image file missing"})
            continue
        if label.lower() == "healthy":
            condition, health = None, "Healthy"
        elif label.lower() in lookup:
            condition, health = lookup[label.lower()], "Unhealthy"
        else:
            unmatched.append({"analysis_id": str(analysis.id), "label": label, "reason": "not in the 24-class ontology"})
            continue
        relative = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)
        rows.append({"source": "AppReviewed", "image_path": relative, "image_file": path.name, "sha256": sha256(path),
                     "crop": analysis.crop_name or "Unknown", "condition": condition, "health_label": health,
                     "original_label": f"{feedback.review_status}:{label}", "split": "unassigned",
                     "analysis_id": str(analysis.id), "reviewed_at": feedback.reviewed_at.isoformat() if feedback.reviewed_at else None})
    return rows, unmatched


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--users-consented", action="store_true",
                        help="confirm that users agreed to their uploaded photos being used for training")
    args = parser.parse_args()
    if not args.users_consented:
        raise SystemExit("Refusing to export: pass --users-consented only if your terms/consent flow allow training on user photos.")
    classes = sorted(pd.read_csv(CLASSES_FROM).condition.unique())
    with SessionLocal() as db:
        pairs = db.execute(
            select(AnalysisFeedback, Analysis)
            .join(Analysis, AnalysisFeedback.analysis_id == Analysis.id)
            .where(AnalysisFeedback.review_status.in_(["CONFIRMED", "CORRECTED"]), Analysis.status == "completed")
            .order_by(AnalysisFeedback.reviewed_at)
        ).all()
    rows, unmatched = build_rows(pairs, classes)
    out = ROOT / "datasets/processed/app_reviewed" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=False)
    frame = pd.DataFrame(rows, columns=COLUMNS + ["analysis_id", "reviewed_at"]).drop_duplicates("sha256")
    frame.to_csv(out / "health_gate.csv", index=False)
    frame[frame.condition.notna()].to_csv(out / "condition_classifier.csv", index=False)
    pd.DataFrame(unmatched, columns=["analysis_id", "label", "reason"]).to_csv(out / "unmatched.csv", index=False)
    summary = {"exported_at": datetime.now(timezone.utc).isoformat(), "reviewed_pairs": len(pairs),
               "health_rows": len(frame), "condition_rows": int(frame.condition.notna().sum()),
               "unmatched": len(unmatched), "by_label": frame.condition.fillna(frame.health_label).value_counts().to_dict(),
               "users_consented_flag": True}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Written to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
