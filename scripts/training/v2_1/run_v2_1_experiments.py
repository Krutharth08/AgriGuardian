"""Run prespecified AgriGuardian V2.1 condition-classifier experiments A-E.

Validation Macro F1 selects the checkpoint. The fixed test set is evaluated
once for each prespecified run and is never augmented or used for tuning.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from PIL import Image
from sklearn.metrics import (accuracy_score, classification_report,
                             confusion_matrix, precision_recall_fscore_support)
from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler
from torchvision import models, transforms


ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = ROOT / "datasets/processed/agri_guardian_v2_1/condition_classifier"
OUTPUT_ROOT = ROOT / "models/vision/v2_1"
CONFIG_PATH = OUTPUT_ROOT / "configs/experiments.json"
SOURCE_CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
SEED = int(SOURCE_CONFIG["seed"])
EPOCHS = int(SOURCE_CONFIG["epochs"])
PATIENCE = int(SOURCE_CONFIG["early_stopping_patience"])
IMAGE_SIZE = int(SOURCE_CONFIG["image_size"])
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)

EXPERIMENTS = {
    letter: {
        "name": spec["name"],
        "backbone": spec["backbone"],
        "auxiliary": bool(spec["crop_auxiliary"] or spec["category_auxiliary"]),
        "domain_sampler": bool(spec["source_balanced_sampler"]),
        "minority_loss": bool(spec["effective_number_focal_loss"]),
        "batch_size": int(spec["batch_size"]),
    }
    for letter, spec in SOURCE_CONFIG["experiments"].items()
}


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True


def load_splits() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    frames = []
    expected = (760, 178, 172)
    required = {"image_path", "sha256", "condition", "crop", "category", "source"}
    for name, count in zip(("train", "validation", "test"), expected):
        path = DATA_DIR / f"{name}.csv"
        if not path.is_file():
            raise FileNotFoundError(f"Missing V2.1 derived split {path}; run build_v2_1_dataset.py first.")
        frame = pd.read_csv(path)
        missing = required - set(frame.columns)
        if missing:
            raise ValueError(f"{path} missing required columns {sorted(missing)}")
        if len(frame) != count:
            raise ValueError(f"{path} has {len(frame)} rows; expected immutable V2 count {count}.")
        frames.append(frame)
    hashes = [set(frame["sha256"].astype(str).str.lower()) for frame in frames]
    if hashes[0] & hashes[1] or hashes[0] & hashes[2] or hashes[1] & hashes[2]:
        raise ValueError("SHA256 group leakage detected across V2.1 splits; refusing to train.")
    classes = set(frames[0]["condition"].astype(str))
    if any(set(frame["condition"].astype(str)) != classes for frame in frames[1:]):
        raise ValueError("The fixed split files do not contain the same 24 condition classes.")
    return tuple(frames)  # type: ignore[return-value]


class ConditionDataset(Dataset):
    def __init__(self, frame: pd.DataFrame, transform, condition_to_id, crop_to_id, category_to_id):
        self.frame = frame.reset_index(drop=True)
        self.transform = transform
        self.condition_to_id = condition_to_id
        self.crop_to_id = crop_to_id
        self.category_to_id = category_to_id

    def __len__(self):
        return len(self.frame)

    def __getitem__(self, index):
        row = self.frame.iloc[index]
        path = Path(str(row.image_path))
        if not path.is_absolute():
            path = ROOT / path
        with Image.open(path) as opened:
            image = opened.convert("RGB")
        return (self.transform(image), self.condition_to_id[str(row.condition)],
                self.crop_to_id.get(str(row.crop), self.crop_to_id["__OTHER__"]),
                self.category_to_id.get(str(row.category), self.category_to_id["__OTHER__"]))


class MultiTaskModel(nn.Module):
    def __init__(self, backbone_name: str, n_conditions: int, n_crops: int, n_categories: int, auxiliary: bool):
        super().__init__()
        if backbone_name == "efficientnet_b0":
            weights = models.EfficientNet_B0_Weights.DEFAULT
            backbone = models.efficientnet_b0(weights=weights)
            width = backbone.classifier[1].in_features
            backbone.classifier = nn.Identity()
        elif backbone_name == "convnext_tiny":
            weights = models.ConvNeXt_Tiny_Weights.DEFAULT
            backbone = models.convnext_tiny(weights=weights)
            width = backbone.classifier[2].in_features
            backbone.classifier = nn.Identity()
        else:
            raise ValueError(backbone_name)
        self.backbone = backbone
        self.condition_head = nn.Linear(width, n_conditions)
        self.auxiliary = auxiliary
        self.crop_head = nn.Linear(width, n_crops) if auxiliary else None
        self.category_head = nn.Linear(width, n_categories) if auxiliary else None

    def forward(self, x):
        features = self.backbone(x)
        if isinstance(features, (tuple, list)):
            features = features[0]
        if features.ndim > 2:
            features = torch.flatten(features, 1)
        condition_logits = self.condition_head(features)
        if not self.auxiliary:
            return condition_logits, None, None
        return condition_logits, self.crop_head(features), self.category_head(features)


class EffectiveNumberFocalLoss(nn.Module):
    def __init__(self, counts: np.ndarray, device: torch.device, beta: float = 0.999, gamma: float = 1.5):
        super().__init__()
        effective = 1.0 - np.power(beta, counts.astype(np.float64))
        weights = (1.0 - beta) / np.maximum(effective, 1e-12)
        weights = weights / weights.mean()
        self.register_buffer("weights", torch.tensor(weights, dtype=torch.float32, device=device))
        self.gamma = gamma

    def forward(self, logits, target):
        log_probs = torch.log_softmax(logits, dim=1)
        log_pt = log_probs.gather(1, target.unsqueeze(1)).squeeze(1)
        pt = log_pt.exp()
        alpha = self.weights.gather(0, target)
        return (-alpha * (1.0 - pt).pow(self.gamma) * log_pt).mean()


def compute_metrics(y_true, y_pred, class_names):
    p, r, f1, _ = precision_recall_fscore_support(
        y_true, y_pred, labels=list(range(len(class_names))), average="macro", zero_division=0)
    weighted_f1 = precision_recall_fscore_support(
        y_true, y_pred, labels=list(range(len(class_names))), average="weighted", zero_division=0)[2]
    return {"accuracy": float(accuracy_score(y_true, y_pred)),
            "macro_precision": float(p), "macro_recall": float(r),
            "macro_f1": float(f1), "weighted_f1": float(weighted_f1)}


def evaluate(model, loader, condition_criterion, auxiliary):
    model.eval()
    total_loss = 0.0
    y_true, y_pred = [], []
    with torch.inference_mode():
        for images, conditions, crops, categories in loader:
            images = images.to(DEVICE, non_blocking=True)
            conditions = conditions.to(DEVICE, non_blocking=True)
            crops = crops.to(DEVICE, non_blocking=True)
            categories = categories.to(DEVICE, non_blocking=True)
            logits, crop_logits, category_logits = model(images)
            loss = condition_criterion(logits, conditions)
            if auxiliary:
                loss = loss + 0.25 * nn.functional.cross_entropy(crop_logits, crops) + 0.20 * nn.functional.cross_entropy(category_logits, categories)
            total_loss += float(loss.item()) * images.size(0)
            y_true.extend(conditions.cpu().tolist())
            y_pred.extend(logits.argmax(1).cpu().tolist())
    return total_loss / len(loader.dataset), y_true, y_pred


def source_balanced_weights(frame: pd.DataFrame) -> list[float]:
    # Within every condition, equalize source contribution only when the class
    # has multiple sources while retaining the original class sampling mass.
    source_counts = frame.groupby(["condition", "source"]).size().to_dict()
    class_counts = frame.condition.value_counts().to_dict()
    class_sources = frame.groupby("condition")["source"].nunique().to_dict()
    result = []
    for row in frame.itertuples(index=False):
        pair_count = source_counts[(row.condition, row.source)]
        n_sources = class_sources[row.condition]
        result.append(float(class_counts[row.condition] / (max(n_sources, 1) * pair_count)))
    return result


def run_one(letter: str, frames, args) -> dict:
    cfg = dict(EXPERIMENTS[letter])
    seed_everything(SEED)
    train_df, val_df, test_df = frames
    class_names = sorted(train_df.condition.astype(str).unique())
    condition_to_id = {name: idx for idx, name in enumerate(class_names)}
    crop_counts = train_df.crop.astype(str).value_counts()
    retained_crops = set(crop_counts[crop_counts >= 10].index.astype(str))
    crop_names = sorted(retained_crops) + ["__OTHER__"]
    crop_to_id = {name: idx for idx, name in enumerate(crop_names)}
    category_names = sorted(train_df.category.astype(str).unique()) + ["__OTHER__"]
    category_to_id = {name: idx for idx, name in enumerate(category_names)}
    train_transform = transforms.Compose([
        transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),
        transforms.RandomHorizontalFlip(0.5),
        transforms.RandomVerticalFlip(0.2),
        transforms.RandomRotation(15),
        transforms.ColorJitter(brightness=0.2, contrast=0.2, saturation=0.2, hue=0.05),
        transforms.ToTensor(), transforms.Normalize(MEAN, STD),
    ])
    eval_transform = transforms.Compose([
        transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)), transforms.ToTensor(), transforms.Normalize(MEAN, STD),
    ])
    datasets = [ConditionDataset(frame, train_transform if i == 0 else eval_transform,
                                 condition_to_id, crop_to_id, category_to_id)
                for i, frame in enumerate(frames)]
    batch_size = cfg["batch_size"]
    sampler = None
    shuffle = True
    if cfg["domain_sampler"]:
        sampler = WeightedRandomSampler(source_balanced_weights(train_df), len(train_df), replacement=True)
        shuffle = False
    loaders = [DataLoader(datasets[0], batch_size=batch_size, sampler=sampler, shuffle=shuffle,
                          num_workers=0, pin_memory=torch.cuda.is_available()),
               DataLoader(datasets[1], batch_size=batch_size, shuffle=False, num_workers=0,
                          pin_memory=torch.cuda.is_available()),
               DataLoader(datasets[2], batch_size=batch_size, shuffle=False, num_workers=0,
                          pin_memory=torch.cuda.is_available())]
    counts = train_df.condition.astype(str).value_counts()
    count_array = np.array([counts[name] for name in class_names])
    model = MultiTaskModel(cfg["backbone"], len(class_names), len(crop_names), len(category_names), cfg["auxiliary"]).to(DEVICE)
    if cfg["minority_loss"]:
        condition_criterion = EffectiveNumberFocalLoss(count_array, DEVICE)
    else:
        weights = len(train_df) / (len(class_names) * count_array.astype(np.float32))
        condition_criterion = nn.CrossEntropyLoss(weight=torch.tensor(weights, dtype=torch.float32, device=DEVICE), label_smoothing=0.1)
    optimizer = torch.optim.AdamW(model.parameters(), lr=float(SOURCE_CONFIG["learning_rate"]),
                                  weight_decay=float(SOURCE_CONFIG["weight_decay"]))
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=EPOCHS, eta_min=1e-6)
    scaler = torch.amp.GradScaler("cuda", enabled=DEVICE.type == "cuda")
    exp_dir = OUTPUT_ROOT / letter / cfg["name"]
    exp_dir.mkdir(parents=True, exist_ok=True)
    history = []
    best_f1, best_epoch, stale = -1.0, 0, 0
    for epoch in range(1, EPOCHS + 1):
        model.train()
        total_loss, y_true, y_pred = 0.0, [], []
        for images, conditions, crops, categories in loaders[0]:
            images = images.to(DEVICE, non_blocking=True)
            conditions = conditions.to(DEVICE, non_blocking=True)
            crops = crops.to(DEVICE, non_blocking=True)
            categories = categories.to(DEVICE, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type=DEVICE.type, dtype=torch.float16, enabled=DEVICE.type == "cuda"):
                logits, crop_logits, category_logits = model(images)
                loss = condition_criterion(logits, conditions)
                if cfg["auxiliary"]:
                    loss = loss + 0.25 * nn.functional.cross_entropy(crop_logits, crops) + 0.20 * nn.functional.cross_entropy(category_logits, categories)
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer)
            scaler.update()
            total_loss += float(loss.item()) * images.size(0)
            y_true.extend(conditions.detach().cpu().tolist())
            y_pred.extend(logits.detach().argmax(1).cpu().tolist())
        scheduler.step()
        train_metrics = compute_metrics(y_true, y_pred, class_names)
        val_loss, val_true, val_pred = evaluate(model, loaders[1], condition_criterion, cfg["auxiliary"])
        val_metrics = compute_metrics(val_true, val_pred, class_names)
        record = {"epoch": epoch, "learning_rate": optimizer.param_groups[0]["lr"],
                  "train_loss": total_loss / len(datasets[0]), "val_loss": val_loss,
                  **{f"train_{k}": v for k, v in train_metrics.items()},
                  **{f"val_{k}": v for k, v in val_metrics.items()}}
        history.append(record)
        print(f"{letter} {cfg['name']} epoch {epoch:02d}: train F1={train_metrics['macro_f1']:.4f} val F1={val_metrics['macro_f1']:.4f}", flush=True)
        if val_metrics["macro_f1"] > best_f1:
            best_f1, best_epoch, stale = val_metrics["macro_f1"], epoch, 0
            torch.save({"model_state_dict": model.state_dict(), "class_names": class_names,
                        "crop_names": crop_names, "category_names": category_names,
                        "backbone": cfg["backbone"], "auxiliary": cfg["auxiliary"],
                        "best_validation_macro_f1": best_f1, "epoch": epoch}, exp_dir / "best.pth")
        else:
            stale += 1
        if stale >= PATIENCE:
            break
    pd.DataFrame(history).to_csv(exp_dir / "training_history.csv", index=False)
    checkpoint = torch.load(exp_dir / "best.pth", map_location=DEVICE, weights_only=False)
    model.load_state_dict(checkpoint["model_state_dict"])
    # Exactly one non-augmented test evaluation for this prespecified run.
    _, test_true, test_pred = evaluate(model, loaders[2], condition_criterion, cfg["auxiliary"])
    test_metrics = compute_metrics(test_true, test_pred, class_names)
    exp_labels = list(range(len(class_names)))
    report = classification_report(test_true, test_pred, labels=exp_labels, target_names=class_names,
                                  output_dict=True, zero_division=0)
    pd.DataFrame(report).T.to_csv(exp_dir / "classification_report.csv")
    per_class = pd.DataFrame(report).T.loc[class_names, ["precision", "recall", "f1-score", "support"]]
    per_class.rename(columns={"f1-score": "f1"}).to_csv(exp_dir / "per_class_metrics.csv")
    pd.DataFrame(confusion_matrix(test_true, test_pred, labels=exp_labels),
                 index=class_names, columns=class_names).to_csv(exp_dir / "confusion_matrix.csv")
    config = {**SOURCE_CONFIG["experiments"][letter], "experiment": letter, "seed": SEED,
              "config_source": "models/vision/v2_1/configs/experiments.json",
              "image_size": IMAGE_SIZE, "epochs_requested": EPOCHS,
              "best_epoch": best_epoch, "best_validation_macro_f1": best_f1,
              "early_stopping_patience": PATIENCE, "classes": class_names,
              "crop_auxiliary_classes": crop_names, "category_auxiliary_classes": category_names,
              "train_rows": len(train_df), "validation_rows": len(val_df), "test_rows": len(test_df),
              "fixed_test_protocol": "V2 test rows unchanged; deterministic resize/normalize only; one evaluation.",
              "device": str(DEVICE), "test_metrics": test_metrics}
    (exp_dir / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    (exp_dir / "test_metrics.json").write_text(json.dumps(test_metrics, indent=2), encoding="utf-8")
    print(f"{letter} COMPLETE: test Macro F1={test_metrics['macro_f1']:.4f}", flush=True)
    return {"experiment": letter, "name": cfg["name"], **test_metrics, "best_validation_macro_f1": best_f1,
            "best_epoch": best_epoch, "artifact_dir": str(exp_dir.relative_to(ROOT))}


def main() -> None:
    global DEVICE
    parser = argparse.ArgumentParser()
    parser.add_argument("--experiment", choices=[*EXPERIMENTS, "all"], default="all")
    parser.add_argument("--force-cpu", action="store_true")
    args = parser.parse_args()
    DEVICE = torch.device("cpu" if args.force_cpu else ("cuda" if torch.cuda.is_available() else "cpu"))
    if DEVICE.type == "cuda":
        print(f"Device: {torch.cuda.get_device_name(0)}; VRAM={torch.cuda.get_device_properties(0).total_memory / 1024**3:.2f} GB")
    frames = load_splits()
    letters = list(EXPERIMENTS) if args.experiment == "all" else [args.experiment]
    results = []
    for letter in letters:
        results.append(run_one(letter, frames, args))
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(results).to_csv(OUTPUT_ROOT / "experiment_summary.csv", index=False)
    (OUTPUT_ROOT / "experiment_summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(pd.DataFrame(results).to_string(index=False))


if __name__ == "__main__":
    main()
