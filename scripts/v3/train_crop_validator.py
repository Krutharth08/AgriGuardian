"""Train the AgriGuardian Crop Validator (which crop is in the photo?).

    .\\.venv\\Scripts\\python.exe scripts\\v3\\train_crop_validator.py

Data: datasets/processed/agri_guardian_v3/health_gate/*.csv (every row has a crop
label; splits are already SHA256 leak-free). A crop becomes its own class when it
has at least MIN_FIELD_TRAIN images among the Indian field photos (ICAR, Digital
Green) in the train split; every other crop is grouped as "Other".

Pre-registered release bar (fixed before training): on the frozen field-photo test
split, accuracy >= 0.85 and Macro F1 >= 0.75. Below that the model is saved but
marked not releasable, and the app keeps the crop check switched off.
Checkpoint selection uses field-photo validation only. Output: models/vision/crop_validator/v1/.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import torch
import torch.nn as nn
from sklearn.metrics import classification_report, confusion_matrix
from torch.utils.data import DataLoader

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_v3 as base  # noqa: E402  (shared dataset, cache, metrics and logging helpers)

DATA = base.DATA / "health_gate"
OUT = base.ROOT / "models" / "vision" / "crop_validator" / "v1"
MIN_FIELD_TRAIN = 30
RELEASE_BAR = {"accuracy": 0.85, "macro_f1": 0.75}
RECIPE = {"backbone": "efficientnet_b0", "epochs": 25, "patience": 6, "lr": 3e-4, "weight_decay": 1e-4,
          "batch_size": 32, "label_smoothing": 0.1}


def with_classes(frames: dict[str, pd.DataFrame]) -> tuple[dict[str, pd.DataFrame], list[str]]:
    train = frames["train"]
    field_counts = train[train.source.isin(base.FIELD_SOURCES)].crop.value_counts()
    named = sorted(field_counts[field_counts >= MIN_FIELD_TRAIN].index)
    classes = named + ["Other"]
    for frame in frames.values():
        frame["crop_class"] = frame.crop.where(frame.crop.isin(named), "Other")
    return frames, classes


def main() -> None:
    base.OUT, base.LOG = OUT, OUT / "train_log.txt"
    OUT.mkdir(parents=True, exist_ok=True)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    base.log(f"Crop Validator; device {torch.cuda.get_device_name(0) if device.type == 'cuda' else 'CPU'}")
    frames = {name: pd.read_csv(DATA / f"{name}.csv") for name in ("train", "validation", "test_v2_frozen", "test_external")}
    frames, classes = with_classes(frames)
    train_df = frames["train"]
    val_df = frames["validation"][frames["validation"].source.isin(base.FIELD_SOURCES)].reset_index(drop=True)
    base.log(f"classes={classes}; train={len(train_df)} field-validation={len(val_df)}")
    base.build_cache([train_df, val_df])
    base.seed_everything()
    train_tf, eval_tf = base.transforms_for("health_gate")  # same preprocessing as the Health Gate
    loaders = [
        DataLoader(base.ImageFrame(train_df, "crop_class", classes, train_tf, True), batch_size=RECIPE["batch_size"],
                   shuffle=True, num_workers=4, pin_memory=device.type == "cuda", persistent_workers=True),
        DataLoader(base.ImageFrame(val_df, "crop_class", classes, eval_tf, True), batch_size=RECIPE["batch_size"],
                   shuffle=False, num_workers=4, pin_memory=device.type == "cuda", persistent_workers=True),
    ]
    model = base.health_model(len(classes), True).to(device)
    counts = train_df.crop_class.value_counts()
    weights = torch.tensor([len(train_df) / (len(classes) * counts[name]) for name in classes], dtype=torch.float32, device=device)
    criterion = nn.CrossEntropyLoss(weight=weights, label_smoothing=RECIPE["label_smoothing"])
    optimizer = torch.optim.AdamW(model.parameters(), lr=RECIPE["lr"], weight_decay=RECIPE["weight_decay"])
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=RECIPE["epochs"], eta_min=1e-6)
    scaler = torch.amp.GradScaler("cuda", enabled=device.type == "cuda")
    best, best_epoch, stale = -1.0, 0, 0
    for epoch in range(1, RECIPE["epochs"] + 1):
        model.train()
        for images, labels in loaders[0]:
            images, labels = images.to(device, non_blocking=True), labels.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, dtype=torch.float16, enabled=device.type == "cuda"):
                loss = criterion(model(images), labels)
            scaler.scale(loss).backward(); scaler.step(optimizer); scaler.update()
        scheduler.step()
        val = base.metrics(*base.predict(model, loaders[1], device), len(classes))
        base.log(f"[crop_validator] epoch {epoch:02d} val_macro_f1={val['macro_f1']:.4f} val_acc={val['accuracy']:.4f}")
        if val["macro_f1"] > best:
            best, best_epoch, stale = val["macro_f1"], epoch, 0
            torch.save({"model_state_dict": model.state_dict(), "classes": classes, "agriguardian_version": "CV1",
                        "task": "crop_validator", "backbone": "efficientnet_b0", "recipe": RECIPE, "epoch": epoch,
                        "best_validation_macro_f1": best}, OUT / "best.pth")
        else:
            stale += 1
            if stale >= RECIPE["patience"]:
                break
    base.log(f"[crop_validator] best field-validation Macro F1 {best:.4f} at epoch {best_epoch}")

    checkpoint = torch.load(OUT / "best.pth", map_location="cpu", weights_only=False)
    model.load_state_dict(checkpoint["model_state_dict"])
    results = {"classes": classes, "release_bar": RELEASE_BAR, "min_field_train_images": MIN_FIELD_TRAIN}
    for split in ("test_v2_frozen", "test_external"):
        frame = frames[split]
        loader = DataLoader(base.ImageFrame(frame, "crop_class", classes, eval_tf, False), batch_size=16, num_workers=4)
        truth, preds = base.predict(model, loader, device)
        results[split] = base.metrics(truth, preds, len(classes))
        pd.DataFrame(classification_report(truth, preds, labels=list(range(len(classes))), target_names=classes,
                                           output_dict=True, zero_division=0)).T.to_csv(OUT / f"{split}_classification_report.csv")
        pd.DataFrame(confusion_matrix(truth, preds, labels=list(range(len(classes)))), index=classes, columns=classes).to_csv(OUT / f"{split}_confusion_matrix.csv")
        base.log(f"[crop_validator] {split}: acc {results[split]['accuracy']:.4f} macro F1 {results[split]['macro_f1']:.4f} (n={len(frame)})")
    field = results["test_v2_frozen"]
    results["releasable"] = field["accuracy"] >= RELEASE_BAR["accuracy"] and field["macro_f1"] >= RELEASE_BAR["macro_f1"]
    (OUT / "evaluation.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    base.log(f"[crop_validator] releasable: {results['releasable']}")
    base.log("ALL DONE")


if __name__ == "__main__":
    main()
