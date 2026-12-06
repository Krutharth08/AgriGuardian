"""Train AgriGuardian v3 Health Gate and Condition Classifier, then compare with production.

Run from the repository root (GPU used automatically when available):
    .\\.venv\\Scripts\\python.exe scripts\\v3\\train_v3.py

Protocol, fixed before training:
- Data: datasets/processed/agri_guardian_v3 (built by build_v3_dataset.py).
- Recipes reuse what produced the current models: EfficientNet-B0 Health Gate (V2 recipe)
  and ConvNeXt-Tiny condition classifier (V2.1 experiment D recipe), more data only.
- Checkpoint selection uses validation Macro F1 only. Test splits are evaluated once,
  without augmentation, with the exact production preprocessing.
- Both the production checkpoints and the v3 checkpoints are scored on BOTH
  test_v2_frozen and test_external. A v3 model is marked deployable only if its
  Macro F1 is higher than production on both.
Outputs go to models/vision/v3/ only. Existing checkpoints are never modified.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from PIL import Image
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, precision_recall_fscore_support
from torch.utils.data import DataLoader, Dataset
from torchvision import models, transforms

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from models.vision.v2_1.inference import V21ConditionClassifier  # noqa: E402

DATA = ROOT / "datasets" / "processed" / "agri_guardian_v3"
CACHE = DATA / "cache_320"
OUT = ROOT / "models" / "vision" / "v3"
LOG = OUT / "train_log.txt"
PROD_HEALTH = ROOT / "models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth"
PROD_CONDITION = ROOT / "models/vision/v2_1/D/convnext_tiny/best.pth"
MEAN, STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
SEED = 42
FIELD_SOURCES = {"ICAR", "DigitalGreen"}   # the Indian field photos behind the frozen V2 benchmark
FINETUNE = {"enabled": False, "init_dir": None}
FINETUNE_RECIPES = {
    "health_gate": {"epochs": 20, "patience": 6, "lr": 1e-4},
    "condition_classifier": {"epochs": 25, "patience": 7, "lr": 1e-4},
}
RECIPES = {
    "health_gate": {"backbone": "efficientnet_b0", "epochs": 25, "patience": 6, "lr": 3e-4, "weight_decay": 1e-4,
                    "batch_size": 32, "label_smoothing": 0.05},
    "condition_classifier": {"backbone": "convnext_tiny", "epochs": 30, "patience": 7, "lr": 3e-4, "weight_decay": 1e-4,
                             "batch_size": 16, "label_smoothing": 0.1},
}


def log(message: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}"
    print(line, flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def seed_everything() -> None:
    random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(SEED)


def full_path(relative: str) -> Path:
    path = Path(str(relative).replace("\\", "/"))
    return path if path.is_absolute() else ROOT / path


def cache_path(sha: str) -> Path:
    return CACHE / sha[:2] / f"{sha}.png"


def build_cache(frames: list[pd.DataFrame]) -> None:
    """Resize train/validation images once (shorter side 320, lossless PNG) to speed epochs.
    EXIF orientation is ignored, exactly as in production inference."""
    rows = pd.concat(frames).drop_duplicates("sha256")
    todo = [(r.sha256, r.image_path) for r in rows.itertuples() if not cache_path(r.sha256).is_file()]
    if not todo:
        return
    log(f"Caching {len(todo)} resized training/validation images (one-time)")

    def work(item):
        sha, rel = item
        target = cache_path(sha)
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(full_path(rel)) as image:
            image = image.convert("RGB")
            width, height = image.size
            scale = 320 / min(width, height)
            if scale < 1:
                image = image.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.BICUBIC)
            image.save(target.with_suffix(".tmp.png"), format="PNG")
        target.with_suffix(".tmp.png").replace(target)

    with ThreadPoolExecutor(max_workers=8) as pool:
        for index, _ in enumerate(pool.map(work, todo), 1):
            if index % 250 == 0:
                log(f"  cached {index}/{len(todo)}")


class ImageFrame(Dataset):
    def __init__(self, frame: pd.DataFrame, label_column: str, classes: list[str], transform, cached: bool):
        self.items = [(r.sha256, r.image_path, classes.index(str(getattr(r, label_column))))
                      for r in frame.itertuples()]
        self.transform, self.cached = transform, cached

    def __len__(self):
        return len(self.items)

    def __getitem__(self, index):
        sha, rel, label = self.items[index]
        path = cache_path(sha) if self.cached else full_path(rel)
        with Image.open(path) as image:
            return self.transform(image.convert("RGB")), label


class ConditionModel(nn.Module):
    """Same layout as models/vision/v2_1/inference.py so production can load it unchanged."""

    def __init__(self, n_classes: int, pretrained: bool = True):
        super().__init__()
        self.backbone = models.convnext_tiny(weights=models.ConvNeXt_Tiny_Weights.DEFAULT if pretrained else None)
        width = self.backbone.classifier[2].in_features
        self.backbone.classifier = nn.Identity()
        self.condition_head = nn.Linear(width, n_classes)

    def forward(self, x):
        features = self.backbone(x)
        return self.condition_head(torch.flatten(features, 1) if features.ndim > 2 else features)


def health_model(n_classes: int, pretrained: bool) -> nn.Module:
    model = models.efficientnet_b0(weights=models.EfficientNet_B0_Weights.DEFAULT if pretrained else None)
    model.classifier[1] = nn.Linear(model.classifier[1].in_features, n_classes)
    return model


def transforms_for(task: str):
    if task == "health_gate":  # matches scripts/training/train_v2_health_gate.py and production
        train = transforms.Compose([transforms.RandomResizedCrop(224, scale=(0.6, 1.0)), transforms.RandomHorizontalFlip(),
                                    transforms.RandomVerticalFlip(0.2), transforms.RandomRotation(15),
                                    transforms.ColorJitter(0.2, 0.2, 0.2, 0.05), transforms.ToTensor(), transforms.Normalize(MEAN, STD)])
        evaluation = transforms.Compose([transforms.Resize(256), transforms.CenterCrop(224), transforms.ToTensor(), transforms.Normalize(MEAN, STD)])
    else:  # matches the V2.1 D training and models/vision/v2_1/inference.py
        train = transforms.Compose([transforms.Resize((224, 224)), transforms.RandomHorizontalFlip(0.5), transforms.RandomVerticalFlip(0.2),
                                    transforms.RandomRotation(15), transforms.ColorJitter(0.2, 0.2, 0.2, 0.05),
                                    transforms.ToTensor(), transforms.Normalize(MEAN, STD)])
        evaluation = transforms.Compose([transforms.Resize((224, 224)), transforms.ToTensor(), transforms.Normalize(MEAN, STD)])
    return train, evaluation


def metrics(y_true, y_pred, n_classes: int) -> dict:
    labels = list(range(n_classes))
    p, r, f1, _ = precision_recall_fscore_support(y_true, y_pred, labels=labels, average="macro", zero_division=0)
    weighted = precision_recall_fscore_support(y_true, y_pred, labels=labels, average="weighted", zero_division=0)[2]
    return {"accuracy": float(accuracy_score(y_true, y_pred)), "macro_precision": float(p), "macro_recall": float(r),
            "macro_f1": float(f1), "weighted_f1": float(weighted), "n": len(y_true)}


@torch.inference_mode()
def predict(model, loader, device):
    model.eval()
    truth, preds = [], []
    for images, labels in loader:
        logits = model(images.to(device, non_blocking=True))
        truth.extend(labels.tolist()); preds.extend(logits.argmax(1).cpu().tolist())
    return truth, preds


def train_task(task: str, device: torch.device) -> Path:
    recipe = dict(RECIPES[task])
    label = "condition" if task == "condition_classifier" else "health_label"
    train_df = pd.read_csv(DATA / task / "train.csv")
    val_df = pd.read_csv(DATA / task / "validation.csv")
    classes = sorted(train_df[label].astype(str).unique())  # class list from the full v3 train set
    if FINETUNE["enabled"]:
        # Stage 2: field photos only; checkpoint selection on field-photo validation only.
        recipe.update(FINETUNE_RECIPES[task])
        train_df = train_df[train_df.source.isin(FIELD_SOURCES)].reset_index(drop=True)
        val_df = val_df[val_df.source.isin(FIELD_SOURCES)].reset_index(drop=True)
    if task == "health_gate" and classes != ["Healthy", "Unhealthy"]:
        raise SystemExit(f"Unexpected health classes {classes}")
    build_cache([train_df, val_df])
    seed_everything()
    train_tf, eval_tf = transforms_for(task)
    workers = 4
    loaders = [DataLoader(ImageFrame(train_df, label, classes, train_tf, True), batch_size=recipe["batch_size"], shuffle=True,
                          num_workers=workers, pin_memory=device.type == "cuda", persistent_workers=True),
               DataLoader(ImageFrame(val_df, label, classes, eval_tf, True), batch_size=recipe["batch_size"], shuffle=False,
                          num_workers=workers, pin_memory=device.type == "cuda", persistent_workers=True)]
    if FINETUNE["enabled"]:
        init = Path(FINETUNE["init_dir"]) / task / "best.pth"
        checkpoint = torch.load(init, map_location="cpu", weights_only=False)
        init_classes = checkpoint.get("classes") or checkpoint.get("class_names")
        if list(init_classes) != classes:
            raise SystemExit(f"[{task}] stage-1 checkpoint classes differ from the dataset")
        model = ConditionModel(len(classes), pretrained=False) if task == "condition_classifier" else health_model(len(classes), False)
        model.load_state_dict(checkpoint["model_state_dict"])
        model = model.to(device)
        recipe["init_from"] = init.relative_to(ROOT).as_posix()
    else:
        model = (ConditionModel(len(classes)) if task == "condition_classifier" else health_model(len(classes), True)).to(device)
    counts = train_df[label].astype(str).value_counts()
    weights = torch.tensor([len(train_df) / (len(classes) * counts[name]) for name in classes], dtype=torch.float32, device=device)
    criterion = nn.CrossEntropyLoss(weight=weights, label_smoothing=recipe["label_smoothing"])
    optimizer = torch.optim.AdamW(model.parameters(), lr=recipe["lr"], weight_decay=recipe["weight_decay"])
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=recipe["epochs"], eta_min=1e-6)
    scaler = torch.amp.GradScaler("cuda", enabled=device.type == "cuda")
    target_dir = OUT / task
    target_dir.mkdir(parents=True, exist_ok=True)
    best_f1, best_epoch, stale, history = -1.0, 0, 0, []
    log(f"[{task}] train={len(train_df)} val={len(val_df)} classes={len(classes)} recipe={recipe}")
    for epoch in range(1, recipe["epochs"] + 1):
        started = time.time()
        model.train()
        total = 0.0
        for images, labels in loaders[0]:
            images, labels = images.to(device, non_blocking=True), labels.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=device.type == "cuda"):
                loss = criterion(model(images), labels)
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer); scaler.update()
            total += float(loss.item()) * images.size(0)
        scheduler.step()
        val_true, val_pred = predict(model, loaders[1], device)
        val = metrics(val_true, val_pred, len(classes))
        history.append({"epoch": epoch, "train_loss": total / len(train_df), **{f"val_{k}": v for k, v in val.items()}})
        log(f"[{task}] epoch {epoch:02d} loss={total / len(train_df):.4f} val_macro_f1={val['macro_f1']:.4f} "
            f"val_acc={val['accuracy']:.4f} ({time.time() - started:.0f}s)")
        if val["macro_f1"] > best_f1:
            best_f1, best_epoch, stale = val["macro_f1"], epoch, 0
            state = {"model_state_dict": model.state_dict(), "agriguardian_version": "V3", "task": task,
                     "best_validation_macro_f1": best_f1, "epoch": epoch, "recipe": recipe,
                     "trained_at": datetime.now(timezone.utc).isoformat(), "dataset": "datasets/processed/agri_guardian_v3"}
            if task == "health_gate":
                state["classes"] = classes
            else:
                state.update({"class_names": classes, "backbone": "convnext_tiny", "auxiliary": False})
            torch.save(state, target_dir / "best.pth")
        else:
            stale += 1
            if stale >= recipe["patience"]:
                log(f"[{task}] early stop at epoch {epoch}; best epoch {best_epoch}")
                break
    pd.DataFrame(history).to_csv(target_dir / "training_history.csv", index=False)
    (target_dir / "config.json").write_text(json.dumps({"recipe": recipe, "classes": classes, "best_epoch": best_epoch,
                                                        "best_validation_macro_f1": best_f1, "train_rows": len(train_df),
                                                        "validation_rows": len(val_df), "device": str(device)}, indent=2), encoding="utf-8")
    log(f"[{task}] done: best validation Macro F1 {best_f1:.4f} at epoch {best_epoch}")
    return target_dir / "best.pth"


def load_health(path: Path, device):
    checkpoint = torch.load(path, map_location="cpu", weights_only=False)
    model = health_model(len(checkpoint["classes"]), False)
    model.load_state_dict(checkpoint["model_state_dict"])
    return model.to(device).eval(), list(checkpoint["classes"])


def evaluate_task(task: str, device: torch.device, candidate: Path) -> dict:
    label = "condition" if task == "condition_classifier" else "health_label"
    _, eval_tf = transforms_for(task)
    if task == "health_gate":
        production, prod_classes = load_health(PROD_HEALTH, device)
        v3, v3_classes = load_health(candidate, device)
    else:
        prod_wrapper = V21ConditionClassifier(PROD_CONDITION, device=device)
        v3_wrapper = V21ConditionClassifier(candidate, device=device)
        production, prod_classes = prod_wrapper.model, prod_wrapper.class_names
        v3, v3_classes = v3_wrapper.model, v3_wrapper.class_names
    if prod_classes != v3_classes:
        raise SystemExit(f"[{task}] class lists differ between production and v3")
    results = {}
    for split in ("test_v2_frozen", "test_external"):
        frame = pd.read_csv(DATA / task / f"{split}.csv")
        if frame.empty:
            results[split] = None
            continue
        loader = DataLoader(ImageFrame(frame, label, v3_classes, eval_tf, False), batch_size=16, shuffle=False, num_workers=4)
        results[split] = {}
        for name, model in (("production", production), ("v3", v3)):
            truth, preds = predict(model, loader, device)
            results[split][name] = metrics(truth, preds, len(v3_classes))
            report = classification_report(truth, preds, labels=list(range(len(v3_classes))), target_names=v3_classes,
                                           output_dict=True, zero_division=0)
            pd.DataFrame(report).T.to_csv(OUT / task / f"{split}_{name}_classification_report.csv")
            pd.DataFrame(confusion_matrix(truth, preds, labels=list(range(len(v3_classes)))), index=v3_classes,
                         columns=v3_classes).to_csv(OUT / task / f"{split}_{name}_confusion_matrix.csv")
        log(f"[{task}] {split}: production macro F1 {results[split]['production']['macro_f1']:.4f} "
            f"acc {results[split]['production']['accuracy']:.4f} | v3 macro F1 {results[split]['v3']['macro_f1']:.4f} "
            f"acc {results[split]['v3']['accuracy']:.4f} (n={results[split]['v3']['n']})")
    wins = [r["v3"]["macro_f1"] > r["production"]["macro_f1"] for r in results.values() if r is not None]
    results["deployable"] = bool(wins) and all(wins) and len(wins) == 2
    results["rule"] = "v3 Macro F1 must exceed production on both test_v2_frozen and test_external"
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", choices=["health_gate", "condition_classifier", "all"], default="all")
    parser.add_argument("--evaluate-only", action="store_true")
    parser.add_argument("--finetune", action="store_true",
                        help="stage 2: start from models/vision/v3 and fine-tune on field photos only; writes models/vision/v3_finetuned")
    args = parser.parse_args()
    global OUT, LOG
    if args.finetune:
        FINETUNE.update(enabled=True, init_dir=str(OUT))
        OUT = ROOT / "models" / "vision" / "v3_finetuned"
        LOG = OUT / "train_log.txt"
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    log(f"Device: {torch.cuda.get_device_name(0) if device.type == 'cuda' else 'CPU (no CUDA GPU visible)'}; torch {torch.__version__}")
    tasks = ["health_gate", "condition_classifier"] if args.task == "all" else [args.task]
    comparison_path = OUT / "comparison.json"
    comparison = json.loads(comparison_path.read_text(encoding="utf-8")) if comparison_path.is_file() else {}
    for task in tasks:
        candidate = OUT / task / "best.pth"
        if not args.evaluate_only:
            candidate = train_task(task, device)
        comparison[task] = evaluate_task(task, device, candidate)
        comparison_path.write_text(json.dumps(comparison, indent=2), encoding="utf-8")
        log(f"[{task}] deployable: {comparison[task]['deployable']}")
    log("ALL DONE")


if __name__ == "__main__":
    main()
