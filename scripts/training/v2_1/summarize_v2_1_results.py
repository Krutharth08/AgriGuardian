"""Aggregate saved V2.1 test metrics and per-class F1 comparisons."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / "models/vision/v2_1"
BASELINE = ROOT / "models/vision/v2/condition_classifier/evaluation/classification_report.csv"
RUNS = {
    "A": "crop_hierarchical",
    "B": "source_balanced",
    "C": "minority_effective_number_focal",
    "D": "convnext_tiny",
    "E": "combined_crop_domain_minority_convnext",
}


def main() -> None:
    baseline_report = pd.read_csv(BASELINE, index_col=0)
    baseline_metrics = {
        "accuracy": 0.6627906977,
        "macro_precision": 0.589316,
        "macro_recall": 0.590625,
        "macro_f1": 0.575814,
        "weighted_f1": 0.662905,
    }
    rows = [{"experiment": "V2", "name": "EfficientNet-B0 baseline", **baseline_metrics,
             "delta_macro_f1": 0.0, "best_validation_macro_f1": None, "best_epoch": None}]
    comparisons = []
    for letter, name in RUNS.items():
        run_dir = OUTPUT / letter / name
        metrics_path = run_dir / "test_metrics.json"
        if not metrics_path.is_file():
            continue
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        config = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
        rows.append({"experiment": letter, "name": name, **metrics,
                     "delta_macro_f1": metrics["macro_f1"] - baseline_metrics["macro_f1"],
                     "best_validation_macro_f1": config["best_validation_macro_f1"],
                     "best_epoch": config["best_epoch"]})
        current = pd.read_csv(run_dir / "per_class_metrics.csv", index_col=0)
        for label in current.index:
            comparisons.append({"experiment": letter, "condition": label,
                                "baseline_f1": float(baseline_report.loc[label, "f1-score"]),
                                "experiment_f1": float(current.loc[label, "f1"]),
                                "delta_f1": float(current.loc[label, "f1"] - baseline_report.loc[label, "f1-score"]),
                                "test_support": int(current.loc[label, "support"])})
    OUTPUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(OUTPUT / "experiment_summary.csv", index=False)
    (OUTPUT / "experiment_summary.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    pd.DataFrame(comparisons).to_csv(OUTPUT / "per_class_f1_comparison.csv", index=False)
    print(pd.DataFrame(rows).to_string(index=False))


if __name__ == "__main__":
    main()
