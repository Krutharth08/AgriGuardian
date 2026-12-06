"""Train the aerial spot model (torchvision LR-ASPP MobileNetV3-Large, binary), pick its operating point on
VALIDATION only, and pre-register evaluation.json before the test split is touched.

    .\\.venv\\Scripts\\python.exe scripts\\aerial\\train_aerial.py --detects weed --version v1

Protocol (fixed before training):
- Data: datasets/processed/aerial/<detects>/{train,val}.csv from build_aerial_manifests.py. test.csv is
  NOT read here except for its sha256, which must equal the frozen split_record.json.
- Loss: BCE (pos_weight from training pixels, clipped 1-20) + soft Dice, unlabelled pixels ignored.
  Random 512-px crops, flips/90-degree rotations, mild brightness/contrast jitter. AdamW, cosine LR, AMP fp16 on CUDA.
- Checkpoint selection: validation pixel IoU(positive) at probability 0.5.
- Operating threshold: on validation patches, the highest-precision threshold with recall >= 0.85
  (if none reaches 0.85: the best-F1 threshold, recorded as such). Abstain band: the widest
  +-delta (0..0.20 step 0.025) around the threshold that abstains on <= 10% of validation patches.
  Blur check: 0.5 x the 5th percentile of train+val image sharpness. GSD range: x0.5-x2 of the median
  training GSD (only sources with a published GSD; unknown -> no range -> not releasable).
- Writes models/vision/aerial/<version>/ (a NEW folder): best.pth, last.pth, train_log.txt,
  evaluation.json (status "pre_registered"). Never overwrites an evaluated model.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import MODELS, PROC, ROOT, add_log_file, file_hash, log, now, write_json  # noqa: E402
from backend.app.services import aerial_inference as ai  # noqa: E402  (shared model, patch and release code)

SEED = 42
HIST_BINS = 1000
RECALL_TARGET = 0.85
VAL_ABSTAIN_MAX = 0.10
BAND_DELTAS = [round(0.025 * i, 3) for i in range(9)]
MODEL_VERSION = "AERIAL-V1"


def seed_everything(seed: int = SEED) -> None:
    import torch
    random.seed(seed); np.random.seed(seed); torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def full_path(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def read_rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for r in rows:
        r["gsd_cm"] = float(r["gsd_cm"]) if r.get("gsd_cm") else None
        for key in ("indian", "commercial_ok", "research_only"):
            r[key] = str(r.get(key)).lower() == "true"
        r["width"], r["height"] = int(r["width"]), int(r["height"])
    return rows


def load_pair(row: dict) -> tuple[np.ndarray, np.ndarray]:
    with Image.open(full_path(row["image"])) as im:
        image = np.array(im.convert("RGB"))
    with Image.open(full_path(row["mask"])) as m:
        mask = np.array(m)
    return image, mask


class CropDataset:
    """Random crops for training (torch Dataset protocol)."""

    def __init__(self, rows: list[dict], crop: int, samples: int):
        self.rows, self.crop, self.samples = rows, crop, samples

    def __len__(self):
        return self.samples

    def __getitem__(self, index):
        import torch
        # torch's RNG is seeded by seed_everything (main process) and per worker/epoch by the DataLoader.
        rng = np.random.default_rng(int(torch.randint(0, 2**31 - 1, (1,)).item()))
        image, mask = load_pair(self.rows[int(rng.integers(len(self.rows)))])
        h, w = mask.shape
        c = self.crop
        if h < c or w < c:   # pad: image reflect, mask ignored
            ph, pw = max(0, c - h), max(0, c - w)
            image = np.pad(image, ((0, ph), (0, pw), (0, 0)), mode="reflect" if min(h, w) > 1 else "edge")
            mask = np.pad(mask, ((0, ph), (0, pw)), constant_values=ai.IGNORE)
            h, w = mask.shape
        top, left = int(rng.integers(h - c + 1)), int(rng.integers(w - c + 1))
        image, mask = image[top:top + c, left:left + c], mask[top:top + c, left:left + c]
        k = int(rng.integers(4))
        image, mask = np.rot90(image, k), np.rot90(mask, k)
        if rng.random() < 0.5:
            image, mask = image[:, ::-1], mask[:, ::-1]
        x = image.astype(np.float32)
        x = np.clip((x - x.mean()) * rng.uniform(0.85, 1.15) + x.mean() * rng.uniform(0.9, 1.1), 0, 255).astype(np.uint8)
        return ai.to_tensor(x), torch.from_numpy(np.ascontiguousarray(mask)).long()


def loss_fn(logits, target, pos_weight):
    import torch
    import torch.nn.functional as F
    valid = (target != ai.IGNORE).float()
    y = (target == 1).float()
    logits = logits[:, 0]
    bce = F.binary_cross_entropy_with_logits(logits, y, pos_weight=pos_weight, reduction="none")
    bce = (bce * valid).sum() / valid.sum().clamp_min(1.0)
    p = torch.sigmoid(logits) * valid
    dice = 1 - (2 * (p * y).sum() + 1) / (p.sum() + (y * valid).sum() + 1)
    return bce + dice


# --------------------------------------------------------------------------- evaluation helpers (shared with evaluate_aerial.py)

def patch_px_for_row(row: dict, cell_m: float) -> int:
    if row["gsd_cm"]:
        return ai.patch_px_for(cell_m, row["gsd_cm"])
    return max(row["width"], row["height"])   # unknown GSD: whole image = one patch (flagged in reports)


def score_rows(model, rows: list[dict], device, cell_m: float, min_sharpness: float | None = None) -> dict:
    """Per image: patch scores/truth, quality; plus pixel probability histograms for positive/negative pixels."""
    hist_pos = np.zeros(HIST_BINS, np.int64)
    hist_neg = np.zeros(HIST_BINS, np.int64)
    items = []
    for row in rows:
        image, mask = load_pair(row)
        quality = ai.image_quality(image)
        rejected = ai.quality_rejection(quality, min_sharpness) if min_sharpness is not None else None
        prob = ai.predict_prob(model, image, device)
        bins = np.minimum((prob * HIST_BINS).astype(np.int64), HIST_BINS - 1)
        hist_pos += np.bincount(bins[mask == 1], minlength=HIST_BINS)
        hist_neg += np.bincount(bins[mask == 0], minlength=HIST_BINS)
        px = patch_px_for_row(row, cell_m)
        items.append({"row": row, "scores": ai.patch_scores(prob, px), "truth": ai.patch_truth(mask, px), "quality": quality,
                      "rejected": rejected, "patch_px": px})
    return {"items": items, "hist_pos": hist_pos, "hist_neg": hist_neg}


def pixel_iou(scored: dict, threshold: float) -> float | None:
    cut = min(HIST_BINS, int(math.ceil(threshold * HIST_BINS)))
    tp = int(scored["hist_pos"][cut:].sum()); fn = int(scored["hist_pos"][:cut].sum()); fp = int(scored["hist_neg"][cut:].sum())
    return None if tp + fn + fp == 0 else round(tp / (tp + fn + fp), 4)


def patch_metrics(items: list[dict], threshold: float, band) -> dict:
    tp = fp = fn = tn = abstained = total = positives = 0
    lo, hi = band if band else (None, None)
    for it in items:
        for s, t in zip(it["scores"].ravel().tolist(), it["truth"].ravel().tolist()):
            if t < 0:
                continue
            total += 1
            positives += t == 1
            if it["rejected"] or (lo is not None and lo <= s <= hi):
                abstained += 1
                continue
            pred = s >= threshold
            tp += pred and t == 1; fp += pred and t == 0; fn += (not pred) and t == 1; tn += (not pred) and t == 0
    recall = tp / (tp + fn) if tp + fn else None
    precision = tp / (tp + fp) if tp + fp else None
    return {"patch_recall": None if recall is None else round(recall, 4), "patch_precision": None if precision is None else round(precision, 4),
            "abstention_rate": round(abstained / total, 4) if total else None, "patches": total, "positive_patches": int(positives),
            "tp": int(tp), "fp": int(fp), "fn": int(fn), "tn": int(tn), "abstained_patches": int(abstained)}


def choose_operating_point(items: list[dict]) -> dict:
    candidates = [round(0.05 + 0.01 * i, 2) for i in range(91)]
    best, best_f1, note = None, None, "highest precision with validation recall >= 0.85"
    for t in candidates:
        m = patch_metrics(items, t, None)
        if m["patch_recall"] is not None and m["patch_recall"] >= RECALL_TARGET:
            key = (m["patch_precision"] or 0.0, t)
            if best is None or key > best[0]:
                best = (key, t)
        if m["patch_recall"] is not None and m["patch_precision"] is not None and m["patch_recall"] + m["patch_precision"] > 0:
            f1 = 2 * m["patch_recall"] * m["patch_precision"] / (m["patch_recall"] + m["patch_precision"])
            if best_f1 is None or f1 > best_f1[0]:
                best_f1 = (f1, t)
    if best is not None:
        threshold = best[1]
    elif best_f1 is not None:
        threshold, note = best_f1[1], "validation recall never reached 0.85; best-F1 threshold used"
    else:
        threshold, note = 0.5, "validation had no positive patches; default 0.5 used"
    delta = 0.0
    for d in BAND_DELTAS:
        band = [max(0.0, round(threshold - d, 3)), min(1.0, round(threshold + d, 3))] if d > 0 else None
        m = patch_metrics(items, threshold, band)
        if m["abstention_rate"] is not None and m["abstention_rate"] <= VAL_ABSTAIN_MAX:
            delta = d
    band = [max(0.0, round(threshold - delta, 3)), min(1.0, round(threshold + delta, 3))] if delta > 0 else None
    return {"operating_threshold": threshold, "abstain_band": band, "selection_note": note}


# --------------------------------------------------------------------------- training

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--detects", default="weed", choices=["weed", "crop_stress", "disease_symptom"])
    parser.add_argument("--data", type=Path, help="default datasets/processed/aerial/<detects>")
    parser.add_argument("--version", default="v1", help="output folder models/vision/aerial/<version> (new)")
    parser.add_argument("--out", type=Path, help="override output folder (tests)")
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--patience", type=int, default=12)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--crop", type=int, default=512)
    parser.add_argument("--samples-per-epoch", type=int, default=800)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--workers", type=int, default=0 if os.name == "nt" else 2)
    parser.add_argument("--cell-m", type=float, default=float(os.getenv("AGRIGUARDIAN_SPOT_GRID_M") or 5))
    parser.add_argument("--max-minutes", type=float, default=150.0)
    parser.add_argument("--no-pretrained", action="store_true", help="do not use ImageNet backbone weights")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--log")
    args = parser.parse_args(argv)
    import torch

    data = args.data or PROC / args.detects
    data = data if data.is_absolute() else ROOT / data
    out = args.out or MODELS / args.version
    out = out if out.is_absolute() else ROOT / out
    out.mkdir(parents=True, exist_ok=True)
    add_log_file(out / "train_log.txt")
    if args.log:
        add_log_file(Path(args.log))
    evaluation_file = out / "evaluation.json"
    if evaluation_file.is_file() and json.loads(evaluation_file.read_text(encoding="utf-8")).get("status") == "evaluated":
        log(f"{out} already holds an evaluated model; refusing to overwrite. Use a new --version.")
        return 2
    done_file = out / "train_done.json"
    if done_file.is_file() and evaluation_file.is_file():
        log("training already complete and pre-registered; nothing to do")
        return 0

    record = json.loads((data / "split_record.json").read_text(encoding="utf-8"))
    from build_aerial_manifests import csv_bytes  # same canonical bytes as the frozen record
    with (data / "test.csv").open(encoding="utf-8") as handle:
        test_rows_raw = list(csv.DictReader(handle))
    import hashlib
    test_sha = hashlib.sha256(csv_bytes(test_rows_raw)).hexdigest()
    if test_sha != record["test_split_sha256"]:
        log("test.csv does not match the frozen split record; stop")
        return 3
    train_rows, val_rows = read_rows(data / "train.csv"), read_rows(data / "val.csv")
    if not train_rows or not val_rows:
        log(f"need training and validation images (train={len(train_rows)}, val={len(val_rows)})")
        return 3
    summary = json.loads((data / "build_summary.json").read_text(encoding="utf-8"))

    device = torch.device(("cuda" if torch.cuda.is_available() else "cpu") if args.device == "auto" else args.device)
    if device.type == "cuda":
        props = torch.cuda.get_device_properties(0)
        log(f"device {torch.cuda.get_device_name(0)} {props.total_memory / 1024**3:.1f} GB; torch {torch.__version__}")
    else:
        log(f"device CPU; torch {torch.__version__} (training on CPU is slow)")
    seed_everything()
    pretrained = None if args.no_pretrained else "torchvision MobileNet_V3_Large_Weights.IMAGENET1K_V1"
    try:
        model = ai.build_model(pretrained_backbone=pretrained is not None).to(device)
    except Exception as exc:   # e.g. no internet for the one-time weight download: continue unattended, record it
        log(f"WARNING: ImageNet backbone weights unavailable ({type(exc).__name__}: {exc}); training from random initialisation")
        pretrained = None
        model = ai.build_model(pretrained_backbone=False).to(device)
    labelled = sum(float(r["labelled_fraction"]) for r in train_rows)
    pos = sum(float(r["positive_fraction"]) * float(r["labelled_fraction"]) for r in train_rows)
    pos_frac = pos / labelled if labelled else 0.0
    pos_weight = torch.tensor(float(np.clip((1 - pos_frac) / max(pos_frac, 1e-6), 1.0, 20.0)), device=device)
    log(f"train={len(train_rows)} val={len(val_rows)} images; positive pixel fraction {pos_frac:.4f}; pos_weight {pos_weight.item():.2f}")

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs, eta_min=1e-6)
    scaler = torch.amp.GradScaler("cuda", enabled=device.type == "cuda")
    start_epoch, best, best_epoch, stale = 1, -1.0, 0, 0
    last_file = out / "last.pth"
    if last_file.is_file():
        state = torch.load(last_file, map_location="cpu", weights_only=False)
        model.load_state_dict(state["model_state_dict"]); optimizer.load_state_dict(state["optimizer"])
        scheduler.load_state_dict(state["scheduler"]); scaler.load_state_dict(state["scaler"])
        start_epoch, best, best_epoch, stale = state["epoch"] + 1, state["best"], state["best_epoch"], state["stale"]
        log(f"resuming after epoch {state['epoch']} (best val IoU {best:.4f} at epoch {best_epoch})")
    loader = torch.utils.data.DataLoader(CropDataset(train_rows, args.crop, args.samples_per_epoch), batch_size=args.batch,
                                         shuffle=False, num_workers=args.workers, pin_memory=device.type == "cuda", drop_last=True)
    started = time.time()
    meta = {"arch": ai.ARCH, "detects": args.detects, "cell_m": args.cell_m, "agriguardian_version": MODEL_VERSION,
            "pretrained_backbone": pretrained,
            "recipe": {k: getattr(args, k) for k in ("epochs", "patience", "batch", "crop", "samples_per_epoch", "lr")}}
    for epoch in range(start_epoch, args.epochs + 1):
        if stale >= args.patience:
            break
        if (time.time() - started) / 60 > args.max_minutes:
            log(f"time budget of {args.max_minutes} min reached; stopping")
            break
        model.train()
        total, batches = 0.0, 0
        for images, masks in loader:
            images, masks = images.to(device, non_blocking=True), masks.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=device.type == "cuda"):
                logits = model(images)["out"]
            loss = loss_fn(logits.float(), masks, pos_weight)
            scaler.scale(loss).backward(); scaler.step(optimizer); scaler.update()
            total += float(loss.item()); batches += 1
        scheduler.step()
        scored = score_rows(model, val_rows, device, args.cell_m)
        val_iou = pixel_iou(scored, 0.5) or 0.0
        log(f"epoch {epoch:03d} loss {total / max(1, batches):.4f} val_pixel_iou@0.5 {val_iou:.4f} ({(time.time() - started) / 60:.1f} min)")
        if val_iou > best:
            best, best_epoch, stale = val_iou, epoch, 0
            torch.save({"model_state_dict": model.state_dict(), "epoch": epoch, "best_val_pixel_iou": best, **meta}, out / "best.pth")
        else:
            stale += 1
        torch.save({"model_state_dict": model.state_dict(), "optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict(),
                    "scaler": scaler.state_dict(), "epoch": epoch, "best": best, "best_epoch": best_epoch, "stale": stale}, last_file)
    if not (out / "best.pth").is_file():
        log("no checkpoint was saved"); return 4
    log(f"best validation pixel IoU {best:.4f} at epoch {best_epoch}")

    payload = torch.load(out / "best.pth", map_location="cpu", weights_only=False)
    model.load_state_dict(payload["model_state_dict"])
    scored = score_rows(model, val_rows, device, args.cell_m)
    point = choose_operating_point(scored["items"])
    sharp = [it["quality"]["sharpness"] for it in scored["items"]]
    for row in train_rows[:300]:
        sharp.append(ai.image_quality(load_pair(row)[0])["sharpness"])
    min_sharpness = round(0.5 * float(np.percentile(sharp, 5)), 3)
    gsds = sorted(r["gsd_cm"] for r in train_rows if r["gsd_cm"])
    gsd_range = [round(0.5 * float(np.median(gsds)), 4), round(2.0 * float(np.median(gsds)), 4)] if gsds else None
    for it in scored["items"]:
        it["rejected"] = ai.quality_rejection(it["quality"], min_sharpness)
    val_metrics = patch_metrics(scored["items"], point["operating_threshold"], point["abstain_band"])
    val_metrics["pixel_iou_positive"] = pixel_iou(scored, point["operating_threshold"])
    licences = summary["dataset_licences"]
    evaluation = {
        "model_key": ai.MODEL_KEY, "model_name": ai.MODEL_NAME, "model_version": MODEL_VERSION, "arch": ai.ARCH,
        "detects": args.detects, "cell_m": args.cell_m, "status": "pre_registered", "releasable": False,
        "not_releasable_reason": "test split not evaluated yet",
        "release_bar": ai.RELEASE_BAR, "operating_threshold": point["operating_threshold"], "abstain_band": point["abstain_band"],
        "threshold_selection": point["selection_note"], "gsd_cm_range": gsd_range,
        "input_checks": {"min_sharpness": min_sharpness, "mean_luma": [ai.MIN_MEAN_LUMA, ai.MAX_MEAN_LUMA], "max_clipped_fraction": ai.MAX_CLIPPED_FRACTION},
        "patch_definition": {"score": f"{ai.PATCH_QUANTILE} quantile of pixel probabilities", "positive_if_positive_pixel_fraction_at_least": ai.PATCH_POSITIVE_FRACTION,
                             "ignored_if_labelled_fraction_below": ai.PATCH_MIN_LABELLED, "unknown_gsd": "whole image = one patch"},
        "dataset_licences": licences, "test_split_sha256": record["test_split_sha256"], "test_sites": record["test_sites"],
        "checkpoint_sha256": file_hash(out / "best.pth"),
        "training": {**meta, "best_epoch": best_epoch, "best_val_pixel_iou_at_0_5": best, "train_images": len(train_rows),
                     "val_images": len(val_rows), "device": str(device), "minutes": round((time.time() - started) / 60, 1)},
        "metrics": {"validation": val_metrics}, "per_dataset": {}, "pre_registered_at": now(),
        "note": "Metrics come only from scripts/aerial/evaluate_aerial.py on the frozen test split. Release still needs human review of this file.",
    }
    write_json(evaluation_file, evaluation)
    write_json(done_file, {"finished_at": now(), "best_epoch": best_epoch})
    log(f"pre-registered: threshold {point['operating_threshold']} band {point['abstain_band']} gsd_range {gsd_range} ({point['selection_note']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
