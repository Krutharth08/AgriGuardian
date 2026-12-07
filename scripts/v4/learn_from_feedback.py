"""AgriGuardian learning loop: retrain v4 on expert-reviewed farmer feedback and promote it only if it is better.

    python scripts/v4/learn_from_feedback.py --export-dir datasets/processed/app_feedback/<timestamp>

How the model "keeps learning" (supervised continual learning with a human in the loop, not reinforcement
learning: farmer feedback is noisy and sparse, so every label is checked by an expert first):
1. Farmers say whether a result was right and, if not, the right crop/condition (app feedback form).
2. An admin reviews each answer against the photo (Admin / ML page). Only CONFIRMED/CORRECTED answers count.
3. export_feedback_v4.py turns reviewed answers into training rows (80% train, 20% feedback hold-out).
4. This script continues training the current model on the original data PLUS the new rows (replay of the old
   data stops the model forgetting what it knew), producing a candidate.
5. Promotion gate (all must hold):
   - enough new feedback (MIN_TRAIN_ROWS);
   - on the farmers' hold-out photos the candidate is at least as accurate as the current model, for every head
     that has hold-out labels, and strictly better on at least one;
   - on the fixed benchmarks (frozen field test, external test) no released head loses more than MAX_DROP.
6. If promoted, the current model is archived in models/vision/v4/history/<timestamp>/ and replaced. The
   Learn_From_Feedback launcher then redeploys so the app uses it. A failed gate changes nothing.
Writes models/vision/v4/learning_report.json every run.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import torch
from torch.utils.data import DataLoader

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_v4 as trainer  # noqa: E402
from models.vision.v4 import model as v4  # noqa: E402

MODEL_DIR = ROOT / "models" / "vision" / "v4"
CHAMPION = MODEL_DIR / "agriguardian_v4.pth"
CANDIDATE = MODEL_DIR / "agriguardian_v4_candidate.pth"
MIN_TRAIN_ROWS = 20
MAX_DROP = 0.01
BENCHMARK_KEYS = {"crop": "crop_named_only", "health": "health", "condition": "condition_v2_classes"}


def holdout_scores(path: Path, frame: pd.DataFrame, classes: dict, device) -> dict:
    model, _ = v4.load(path, device)
    loader = DataLoader(trainer.Rows(frame, classes, v4.eval_transform(), False), batch_size=32, num_workers=0)
    scores = trainer.head_scores(trainer.collect(model, loader, device), classes)
    return {head: trainer.strip(score) for head, score in scores.items()}


def benchmark_drops(champion: dict, candidate: dict) -> list[str]:
    problems = []
    for head, released in (champion.get("release") or {}).items():
        if not released:
            continue
        key = BENCHMARK_KEYS[head]
        for split in ("test_v2_frozen", "test_external"):
            old = ((champion.get(split) or {}).get("v4") or {}).get(key) or {}
            new = ((candidate.get(split) or {}).get("v4") or {}).get(key) or {}
            for metric in ("accuracy", "macro_f1"):
                if old.get(metric) is not None and (new.get(metric) or 0) < old[metric] - MAX_DROP:
                    problems.append(f"{head} {metric} on {split} fell from {old[metric]:.4f} to {new.get(metric) or 0:.4f}")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-dir", required=True)
    parser.add_argument("--epochs", type=int)
    args = parser.parse_args()
    export = Path(args.export_dir)
    report = {"started_at": datetime.now(timezone.utc).isoformat(), "export_dir": str(export), "promoted": False}

    def finish(reason: str) -> None:
        report["decision"] = reason
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        (MODEL_DIR / "learning_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        print("PROMOTED" if report["promoted"] else "NOT PROMOTED")

    if not CHAMPION.is_file():
        return finish("no current v4 model to improve; run Train_AgriGuardian_AI.bat first")
    train_rows = pd.read_csv(export / "train.csv", dtype=str).fillna("")
    holdout = pd.read_csv(export / "feedback_holdout.csv", dtype=str).fillna("")
    report.update(train_rows=len(train_rows), holdout_rows=len(holdout))
    if len(train_rows) < MIN_TRAIN_ROWS:
        return finish(f"only {len(train_rows)} reviewed training rows; at least {MIN_TRAIN_ROWS} are needed")

    command = [sys.executable, str(Path(__file__).with_name("train_v4.py")), "--init", str(CHAMPION),
               "--extra", str(export / "train.csv")]
    if args.epochs:
        command += ["--epochs", str(args.epochs)]
    if subprocess.run(command, cwd=ROOT).returncode != 0 or not CANDIDATE.is_file():
        return finish("retraining failed; see models/vision/v4/train_log.txt")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    classes = json.loads((trainer.DATA / "classes.json").read_text(encoding="utf-8"))
    champion_eval = json.loads((MODEL_DIR / "evaluation.json").read_text(encoding="utf-8"))
    candidate_eval = json.loads((MODEL_DIR / "candidate_evaluation.json").read_text(encoding="utf-8"))
    drops = benchmark_drops(champion_eval, candidate_eval)
    report["benchmark_problems"] = drops
    if len(holdout):
        old, new = holdout_scores(CHAMPION, holdout, classes, device), holdout_scores(CANDIDATE, holdout, classes, device)
        report["holdout"] = {"current": old, "candidate": new}
        compared = [h for h in ("crop", "health", "condition") if old.get(h) and new.get(h)]
        worse = [h for h in compared if new[h]["accuracy"] < old[h]["accuracy"]]
        better = [h for h in compared if new[h]["accuracy"] > old[h]["accuracy"]]
    else:
        worse, better = [], []
    if drops:
        return finish("candidate got worse on the fixed benchmarks")
    if not better or worse:
        return finish("candidate is not better on farmers' hold-out photos" if not worse
                      else f"candidate is worse on farmers' hold-out photos for: {', '.join(worse)}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = MODEL_DIR / "history" / stamp
    archive.mkdir(parents=True, exist_ok=True)
    shutil.copy2(CHAMPION, archive / CHAMPION.name)
    shutil.copy2(MODEL_DIR / "evaluation.json", archive / "evaluation.json")
    # The candidate keeps the champion's release decisions (a head is never switched on by the learning loop);
    # its own calibration and benchmark numbers replace the old ones.
    promoted_eval = dict(candidate_eval)
    promoted_eval["release"] = champion_eval.get("release")
    promoted_eval["learning"] = {"promoted_at": stamp, "previous": str(archive.relative_to(ROOT)),
                                 "feedback_train_rows": len(train_rows), "holdout": report.get("holdout")}
    shutil.move(CANDIDATE, CHAMPION)
    (MODEL_DIR / "evaluation.json").write_text(json.dumps(promoted_eval, indent=2), encoding="utf-8")
    report["promoted"] = True
    report["archived_previous"] = str(archive.relative_to(ROOT))
    return finish(f"promoted: better on farmers' photos for {', '.join(better)}, no benchmark regression")


if __name__ == "__main__":
    main()
