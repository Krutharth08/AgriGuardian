"""Evaluate a pre-registered aerial model ONCE on the frozen test split and decide `releasable`.

    .\\.venv\\Scripts\\python.exe scripts\\aerial\\evaluate_aerial.py --version v1

Requires evaluation.json with status "pre_registered" (written by train_aerial.py before any test
image is scored). Verifies the checkpoint hash and the frozen test-split hash, then applies the
recorded operating threshold, abstain band and input checks unchanged. Writes the test metrics,
per-dataset metrics, per-image report (test_per_image.csv) and `releasable` (via the same
check_release() the app uses). Status becomes "evaluated"; a second run refuses to re-evaluate.
`releasable: true` still requires a human to review the file before the registry row is set AVAILABLE.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import MODELS, PROC, ROOT, add_log_file, file_hash, log, now, write_json  # noqa: E402
from build_aerial_manifests import csv_bytes  # noqa: E402
from train_aerial import patch_metrics, pixel_iou, read_rows, score_rows  # noqa: E402
from backend.app.services import aerial_inference as ai  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", default="v1")
    parser.add_argument("--out", type=Path, help="model folder override (tests)")
    parser.add_argument("--data", type=Path, help="default datasets/processed/aerial/<detects>")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--log")
    args = parser.parse_args(argv)
    import torch

    out = args.out or MODELS / args.version
    out = out if out.is_absolute() else ROOT / out
    add_log_file(out / "train_log.txt")
    if args.log:
        add_log_file(Path(args.log))
    evaluation_file = out / "evaluation.json"
    evaluation = json.loads(evaluation_file.read_text(encoding="utf-8"))
    if evaluation.get("status") == "evaluated":
        log(f"already evaluated (releasable={evaluation.get('releasable')}); the frozen test split is used once")
        return 0
    if evaluation.get("status") != "pre_registered":
        log("evaluation.json is not pre-registered; run train_aerial.py first"); return 2
    checkpoint = out / "best.pth"
    if file_hash(checkpoint) != evaluation["checkpoint_sha256"]:
        log("checkpoint changed after pre-registration; refusing"); return 2
    data = args.data or PROC / evaluation["detects"]
    data = data if data.is_absolute() else ROOT / data
    with (data / "test.csv").open(encoding="utf-8") as handle:
        raw = list(csv.DictReader(handle))
    if hashlib.sha256(csv_bytes(raw)).hexdigest() != evaluation["test_split_sha256"]:
        log("test split differs from the pre-registered hash; refusing"); return 2
    rows = read_rows(data / "test.csv")

    device = torch.device(("cuda" if torch.cuda.is_available() else "cpu") if args.device == "auto" else args.device)
    payload = torch.load(checkpoint, map_location="cpu", weights_only=False)
    model = ai.build_model(False)
    model.load_state_dict(payload["model_state_dict"])
    model.to(device).eval()
    threshold, band = evaluation["operating_threshold"], evaluation["abstain_band"]
    min_sharpness = evaluation["input_checks"]["min_sharpness"]
    gsd_range = evaluation.get("gsd_cm_range")
    log(f"evaluating {len(rows)} frozen test images at threshold {threshold}, band {band}")
    scored = score_rows(model, rows, device, float(evaluation["cell_m"]), min_sharpness)
    for it in scored["items"]:   # the app rejects images outside the training GSD range, so the test does too
        g = it["row"]["gsd_cm"]
        if it["rejected"] is None and gsd_range and (g is None or not gsd_range[0] <= g <= gsd_range[1]):
            it["rejected"] = "GSD unknown or outside the model range"
    test = patch_metrics(scored["items"], threshold, band)
    test["pixel_iou_positive"] = pixel_iou(scored, threshold)
    test["images"] = len(rows)
    test["rejected_images"] = sum(1 for it in scored["items"] if it["rejected"])
    per_dataset = {}
    for source in sorted({it["row"]["source"] for it in scored["items"]}):
        items = [it for it in scored["items"] if it["row"]["source"] == source]
        m = patch_metrics(items, threshold, band)
        per_dataset[f"test:{source}"] = {"split": "test", "source": source, "indian": any(it["row"]["indian"] for it in items),
                                         "images": len(items), "gsd_known": all(it["row"]["gsd_cm"] for it in items), **m}
    with (out / "test_per_image.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "source", "site", "patch_px", "patches", "max_score", "positive_patches", "rejected", "sharpness"])
        for it in scored["items"]:
            t = it["truth"]
            writer.writerow([it["row"]["id"], it["row"]["source"], it["row"]["site"], it["patch_px"], int((t >= 0).sum()),
                             round(float(it["scores"].max()), 4), int((t == 1).sum()), it["rejected"] or "", round(it["quality"]["sharpness"], 2)])
    evaluation["metrics"]["test"] = test
    evaluation["per_dataset"] = per_dataset
    met, reasons = ai.check_release(evaluation)
    evaluation.update(status="evaluated", releasable=bool(met), not_releasable_reason=None if met else "; ".join(reasons),
                      evaluated_at=now())
    write_json(evaluation_file, evaluation)
    log(f"test: recall {test['patch_recall']} precision {test['patch_precision']} pixel IoU {test['pixel_iou_positive']} "
        f"abstention {test['abstention_rate']} (patches {test['patches']}, positives {test['positive_patches']})")
    log(f"releasable={evaluation['releasable']}" + ("" if met else f" because: {evaluation['not_releasable_reason']}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
