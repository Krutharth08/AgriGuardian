"""Aerial spot model (`aerial_spot_detector`): release-gated loader and per-patch probability grid.

Pure functions (no DB, no HTTP, no FastAPI). The checkpoint is loaded ONLY when the
`evaluation.json` next to it says `releasable: true`, its recorded checkpoint hash matches the file,
and the recorded metrics really meet the pre-registered release bar (re-checked here). Otherwise
`status()["state"]` is "unavailable", "disabled_below_release_bar" or "error", and
`analyze_aerial_image` returns status "unavailable" so the backend falls back to operator_manual or
full_field. Nothing is ever predicted without a released model.

The model/patch/metric helpers below are shared with scripts/aerial/ so that training, evaluation
and inference use exactly the same preprocessing and patch scoring.
Contract: docs/drone/PRODUCT_SPEC.md §F.2, §G.3. Model card: docs/ml/aerial_model.md.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

MODEL_KEY = "aerial_spot_detector"
MODEL_NAME = "LR-ASPP MobileNetV3-Large (binary)"
ARCH = "lraspp_mobilenet_v3_large"
ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CHECKPOINT = "models/vision/aerial/v1/best.pth"
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)
TILE_PX = 1024                 # inference runs on tiles of at most this size (memory bound)
PATCH_QUANTILE = 0.95          # patch score = 95th percentile of pixel probabilities (robust max)
PATCH_POSITIVE_FRACTION = 0.01 # ground truth: patch positive when >= 1% of its labelled pixels are positive
PATCH_MIN_LABELLED = 0.5       # ground truth: patch ignored when < 50% of its pixels are labelled
IGNORE = 255
# Image-level input checks (fixed constants; the blur threshold comes from evaluation.json).
MIN_MEAN_LUMA, MAX_MEAN_LUMA = 0.08, 0.92
MAX_CLIPPED_FRACTION = 0.30
DETECTS = ("crop_stress", "disease_symptom", "weed")

# Pre-registered release bar (§G.3). Copied into evaluation.json before the test split is evaluated.
RELEASE_BAR = {
    "patch_recall_min": 0.85,
    "patch_precision_min": 0.60,
    "pixel_iou_positive_min": 0.50,
    "abstention_rate_max": 0.20,
    "indian_test_recall_min": 0.80,
    "indian_test_min_positive_patches": 30,
    "test_min_positive_patches": 30,
    "test_min_negative_patches": 30,
    "all_training_data_commercial_ok": True,
    "training_gsd_known": True,
    "level": "patch = grid cell of cell_m metres at the image GSD; threshold and abstain band chosen on validation only",
}


# --------------------------------------------------------------------------- shared model code

def build_model(pretrained_backbone: bool = False):
    """torchvision LR-ASPP with a MobileNetV3-Large backbone and one output channel (BSD-3 code)."""
    from torchvision.models import MobileNet_V3_Large_Weights
    from torchvision.models.segmentation import lraspp_mobilenet_v3_large
    weights_backbone = MobileNet_V3_Large_Weights.IMAGENET1K_V1 if pretrained_backbone else None
    return lraspp_mobilenet_v3_large(weights=None, weights_backbone=weights_backbone, num_classes=1)


def to_tensor(array: np.ndarray):
    """HxWx3 uint8 RGB -> normalised 3xHxW float tensor."""
    import torch
    x = torch.from_numpy(np.ascontiguousarray(array)).permute(2, 0, 1).float().div_(255.0)
    mean = torch.tensor(MEAN).view(3, 1, 1)
    std = torch.tensor(STD).view(3, 1, 1)
    return (x - mean) / std


def predict_prob(model, array: np.ndarray, device, tile: int = TILE_PX) -> np.ndarray:
    """Per-pixel positive-class probability (HxW float32), tiled to bound memory."""
    import torch
    height, width = array.shape[:2]
    out = np.zeros((height, width), dtype=np.float32)
    model.eval()
    with torch.inference_mode():
        for top in range(0, height, tile):
            for left in range(0, width, tile):
                piece = array[top:top + tile, left:left + tile]
                h, w = piece.shape[:2]
                ph, pw = math.ceil(h / 32) * 32, math.ceil(w / 32) * 32   # backbone stride
                padded = np.pad(piece, ((0, ph - h), (0, pw - w), (0, 0)), mode="reflect" if min(h, w) > 1 else "edge")
                x = to_tensor(padded).unsqueeze(0).to(device)
                with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=device.type == "cuda"):
                    logits = model(x)["out"]
                out[top:top + h, left:left + w] = torch.sigmoid(logits.float())[0, 0, :h, :w].cpu().numpy()
    return out


def patch_px_for(cell_m: float, gsd_cm: float) -> int:
    return max(1, int(round(cell_m * 100.0 / gsd_cm)))


def patch_slices(height: int, width: int, patch_px: int):
    """Row-major patches; row 0 = image top. Edge patches are partial."""
    rows, cols = max(1, math.ceil(height / patch_px)), max(1, math.ceil(width / patch_px))
    for r in range(rows):
        for c in range(cols):
            yield r, c, slice(r * patch_px, min(height, (r + 1) * patch_px)), slice(c * patch_px, min(width, (c + 1) * patch_px))


def patch_scores(prob: np.ndarray, patch_px: int) -> np.ndarray:
    height, width = prob.shape
    rows, cols = max(1, math.ceil(height / patch_px)), max(1, math.ceil(width / patch_px))
    scores = np.zeros((rows, cols), dtype=np.float32)
    for r, c, rs, cs in patch_slices(height, width, patch_px):
        scores[r, c] = float(np.quantile(prob[rs, cs], PATCH_QUANTILE))
    return scores


def patch_truth(mask: np.ndarray, patch_px: int) -> np.ndarray:
    """1 positive, 0 negative, -1 ignored (mostly unlabelled)."""
    height, width = mask.shape
    rows, cols = max(1, math.ceil(height / patch_px)), max(1, math.ceil(width / patch_px))
    truth = np.full((rows, cols), -1, dtype=np.int8)
    for r, c, rs, cs in patch_slices(height, width, patch_px):
        block = mask[rs, cs]
        labelled = block != IGNORE
        if labelled.mean() < PATCH_MIN_LABELLED:
            continue
        truth[r, c] = 1 if (block[labelled] == 1).mean() >= PATCH_POSITIVE_FRACTION else 0
    return truth


def apply_abstain(scores: np.ndarray, band) -> list[list[float | None]]:
    lo, hi = (band or (None, None))
    grid = []
    for row in scores.tolist():
        grid.append([None if (lo is not None and lo <= v <= hi) else round(float(v), 4) for v in row])
    return grid


def sharpness(array: np.ndarray) -> float:
    """Variance of the Laplacian of the grayscale image (0-255 scale) at its own resolution."""
    gray = array[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    if min(gray.shape) < 3:
        return 0.0
    lap = gray[1:-1, :-2] + gray[1:-1, 2:] + gray[:-2, 1:-1] + gray[2:, 1:-1] - 4.0 * gray[1:-1, 1:-1]
    return float(lap.var())


def image_quality(array: np.ndarray) -> dict:
    luma = (array[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)) / 255.0
    clipped = float(((luma < 0.02) | (luma > 0.98)).mean())
    return {"sharpness": sharpness(array), "mean_luma": float(luma.mean()), "clipped_fraction": clipped}


def quality_rejection(quality: dict, min_sharpness: float | None) -> str | None:
    if min_sharpness is not None and quality["sharpness"] < min_sharpness:
        return f"image too blurred (sharpness {quality['sharpness']:.1f} < {min_sharpness:.1f})"
    if not MIN_MEAN_LUMA <= quality["mean_luma"] <= MAX_MEAN_LUMA:
        return "image under- or over-exposed"
    if quality["clipped_fraction"] > MAX_CLIPPED_FRACTION:
        return "too many clipped (black/white) pixels"
    return None


def check_release(evaluation: dict) -> tuple[bool, list[str]]:
    """Re-check the pre-registered bar against the recorded test metrics. Returns (met, reasons not met)."""
    bar = evaluation.get("release_bar") or {}
    metrics = (evaluation.get("metrics") or {}).get("test") or {}
    reasons = []
    if not metrics:
        return False, ["no test metrics recorded"]
    def below(key, value, limit, larger_is_better=True):
        if value is None or limit is None or (value < limit if larger_is_better else value > limit):
            reasons.append(f"{key} {value} vs bar {limit}")
    below("patch_recall", metrics.get("patch_recall"), bar.get("patch_recall_min"))
    below("patch_precision", metrics.get("patch_precision"), bar.get("patch_precision_min"))
    below("pixel_iou_positive", metrics.get("pixel_iou_positive"), bar.get("pixel_iou_positive_min"))
    below("abstention_rate", metrics.get("abstention_rate"), bar.get("abstention_rate_max"), larger_is_better=False)
    positives = metrics.get("positive_patches")
    negatives = None if positives is None or metrics.get("patches") is None else metrics["patches"] - positives
    below("test positive patches", positives, bar.get("test_min_positive_patches", 0))
    below("test negative patches", negatives, bar.get("test_min_negative_patches", 0))
    indian = [d for d in (evaluation.get("per_dataset") or {}).values()
              if d.get("split") == "test" and d.get("indian")
              and (d.get("positive_patches") or 0) >= bar.get("indian_test_min_positive_patches", 30)
              and (d.get("patch_recall") or 0) >= bar.get("indian_test_recall_min", 0.80)]
    if not indian:
        reasons.append("no Indian-field test set meets recall >= %.2f with enough positive patches" % bar.get("indian_test_recall_min", 0.80))
    if bar.get("all_training_data_commercial_ok") and not all(
            lic.get("commercial_ok") for lic in (evaluation.get("dataset_licences") or {}).values() if lic.get("used_for_training")):
        reasons.append("a training dataset is not cleared for commercial use")
    if bar.get("training_gsd_known") and not evaluation.get("gsd_cm_range"):
        reasons.append("training GSD unknown, so the input GSD range cannot be enforced")
    if evaluation.get("detects") not in DETECTS:
        reasons.append("detects not declared")
    if evaluation.get("operating_threshold") is None:
        reasons.append("no operating threshold")
    return (not reasons), reasons


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------- service state

def checkpoint_path() -> Path:
    path = Path(os.getenv("AGRIGUARDIAN_AERIAL_CHECKPOINT") or DEFAULT_CHECKPOINT)
    return path if path.is_absolute() else ROOT / path


_lock = threading.Lock()
_state: dict = {"state": "unavailable", "reason": "not loaded", "model": None, "evaluation": None, "device": "cpu", "loaded": False}


def _set(state: str, reason: str | None, evaluation: dict | None = None, model=None, device: str = "cpu") -> None:
    _state.update(state=state, reason=reason, evaluation=evaluation, model=model, device=device, loaded=True)


def load() -> None:
    """Idempotent, never raises; loads only if evaluation.json says releasable (and the bar re-check agrees)."""
    with _lock:
        if _state["loaded"] and _state["state"] == "ready":
            return
        try:
            checkpoint = checkpoint_path()
            evaluation_file = checkpoint.with_name("evaluation.json")
            if not checkpoint.is_file() or not evaluation_file.is_file():
                _set("unavailable", "no released aerial model (checkpoint or evaluation.json missing)")
                return
            evaluation = json.loads(evaluation_file.read_text(encoding="utf-8"))
            if evaluation.get("releasable") is not True:
                _set("disabled_below_release_bar", evaluation.get("not_releasable_reason") or "evaluation.json: releasable is false", evaluation)
                return
            met, reasons = check_release(evaluation)
            if not met:
                _set("disabled_below_release_bar", "release bar re-check failed: " + "; ".join(reasons), evaluation)
                return
            if evaluation.get("checkpoint_sha256") != file_sha256(checkpoint):
                _set("error", "checkpoint does not match the evaluated checkpoint (sha256 mismatch)", evaluation)
                return
            import torch
            device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            payload = torch.load(checkpoint, map_location="cpu", weights_only=False)
            if payload.get("arch") != ARCH:
                raise ValueError(f"unexpected architecture {payload.get('arch')}")
            model = build_model(False)
            model.load_state_dict(payload["model_state_dict"])
            _set("ready", None, evaluation, model.to(device).eval(), str(device))
        except Exception as exc:
            _set("error", f"{type(exc).__name__}: {exc}")


def reset() -> None:
    """Forget the loaded state (tests, or after a new release has been reviewed)."""
    with _lock:
        _state.update(state="unavailable", reason="not loaded", model=None, evaluation=None, device="cpu", loaded=False)


def status() -> dict:
    if not _state["loaded"]:
        load()
    evaluation = _state["evaluation"] or {}
    ready = _state["state"] == "ready"
    return {
        "state": _state["state"],
        "model_name": (evaluation.get("model_name") or MODEL_NAME) if evaluation else None,
        "model_version": evaluation.get("model_version") if evaluation else None,
        "detects": evaluation.get("detects") if evaluation else None,
        "operating_threshold": evaluation.get("operating_threshold") if ready else None,
        "abstain_band": evaluation.get("abstain_band") if ready else None,
        "gsd_cm_range": evaluation.get("gsd_cm_range") if ready else None,
        "release_bar": evaluation.get("release_bar") if evaluation else None,
        "metrics": evaluation.get("metrics") if evaluation else None,
        "reason": _state["reason"],
    }


def _result(status_value: str, started: float, **extra) -> dict:
    evaluation = _state["evaluation"] or {}
    result = {"status": status_value, "model_name": evaluation.get("model_name") or (MODEL_NAME if evaluation else None),
              "model_version": evaluation.get("model_version"), "detects": evaluation.get("detects"),
              "grid": None, "image_score": None, "threshold": None, "abstain_reason": None,
              "inference_ms": round((time.perf_counter() - started) * 1000, 2), "device": _state["device"]}
    result.update(extra)
    return result


def analyze_aerial_image(image: Image.Image, *, gsd_cm: float | None = None) -> dict:
    """Per-patch probability grid for one nadir RGB survey image. Never raises for bad input."""
    started = time.perf_counter()
    if not _state["loaded"]:
        load()
    if _state["state"] != "ready":
        return _result("unavailable", started, abstain_reason=_state["reason"])
    evaluation = _state["evaluation"]
    lo, hi = evaluation["gsd_cm_range"]
    if gsd_cm is None or not (gsd_cm > 0):
        return _result("rejected_input", started, abstain_reason="ground sampling distance (gsd_cm) is required")
    if not lo <= gsd_cm <= hi:
        return _result("rejected_input", started, abstain_reason=f"GSD {gsd_cm:.2f} cm outside the model range {lo:.2f}-{hi:.2f} cm")
    try:
        array = np.asarray(image.convert("RGB"), dtype=np.uint8)
    except Exception as exc:
        return _result("rejected_input", started, abstain_reason=f"unreadable image: {type(exc).__name__}")
    rejection = quality_rejection(image_quality(array), evaluation.get("input_checks", {}).get("min_sharpness"))
    if rejection:
        return _result("rejected_input", started, abstain_reason=rejection)
    import torch
    prob = predict_prob(_state["model"], array, torch.device(_state["device"]))
    scores = patch_scores(prob, patch_px_for(float(evaluation["cell_m"]), gsd_cm))
    grid = apply_abstain(scores, evaluation.get("abstain_band"))
    flat = [v for row in grid for v in row]
    known = [v for v in flat if v is not None]
    abstained_fraction = 1 - len(known) / len(flat)
    status_value = "abstained" if abstained_fraction > 0.25 else "ok"
    return _result(status_value, started, grid={"rows": len(grid), "cols": len(grid[0]), "prob": grid},
                   image_score=max(known) if known else None, threshold=evaluation["operating_threshold"],
                   abstain_reason=(f"{abstained_fraction:.0%} of patches inside the abstain band" if status_value == "abstained" else None))
