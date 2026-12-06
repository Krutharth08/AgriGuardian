from pathlib import Path
import json
import random

import numpy as np
import pandas as pd
from PIL import Image

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms, models

from sklearn.metrics import (
    accuracy_score,
    precision_recall_fscore_support,
    classification_report,
    confusion_matrix,
)


# ============================================================
# CONFIGURATION
# ============================================================

ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = ROOT / "datasets" / "processed" / "agri_guardian_v2" / "condition_classifier"
OUTPUT_DIR = ROOT / "models" / "vision" / "v2" / "condition_classifier"

CHECKPOINT_DIR = OUTPUT_DIR / "checkpoints"
EVAL_DIR = OUTPUT_DIR / "evaluation"

TRAIN_CSV = DATA_DIR / "train.csv"
VAL_CSV = DATA_DIR / "validation.csv"
TEST_CSV = DATA_DIR / "test.csv"

IMAGE_SIZE = 224
BATCH_SIZE = 32
EPOCHS = 30

LEARNING_RATE = 1e-3
WEIGHT_DECAY = 1e-4

LABEL_SMOOTHING = 0.1

EARLY_STOPPING_PATIENCE = 6
LR_PATIENCE = 2

SEED = 42
NUM_WORKERS = 0

DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")


# ============================================================
# REPRODUCIBILITY
# ============================================================

def set_seed(seed: int = 42):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)

    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False


# ============================================================
# DATASET
# ============================================================

class ConditionDataset(Dataset):

    def __init__(self, dataframe, class_to_idx, transform=None):
        self.df = dataframe.reset_index(drop=True)
        self.class_to_idx = class_to_idx
        self.transform = transform

    def __len__(self):
        return len(self.df)

    def __getitem__(self, index):

        row = self.df.iloc[index]

        image_path = ROOT / row["image_path"]

        try:
            image = Image.open(image_path).convert("RGB")
        except Exception as exc:
            raise RuntimeError(
                f"Could not load image:\n{image_path}\n{exc}"
            )

        label = self.class_to_idx[row["condition"]]

        if self.transform:
            image = self.transform(image)

        return image, label


# ============================================================
# TRANSFORMS
# ============================================================

IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD = [0.229, 0.224, 0.225]


train_transform = transforms.Compose([
    transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),

    transforms.RandomHorizontalFlip(p=0.5),

    transforms.RandomVerticalFlip(p=0.2),

    transforms.RandomRotation(
        degrees=15
    ),

    transforms.ColorJitter(
        brightness=0.20,
        contrast=0.20,
        saturation=0.20,
        hue=0.05,
    ),

    transforms.ToTensor(),

    transforms.Normalize(
        mean=IMAGENET_MEAN,
        std=IMAGENET_STD,
    ),
])


eval_transform = transforms.Compose([
    transforms.Resize((IMAGE_SIZE, IMAGE_SIZE)),

    transforms.ToTensor(),

    transforms.Normalize(
        mean=IMAGENET_MEAN,
        std=IMAGENET_STD,
    ),
])


# ============================================================
# MODEL
# ============================================================

def build_model(num_classes):

    weights = models.EfficientNet_B0_Weights.IMAGENET1K_V1

    model = models.efficientnet_b0(
        weights=weights
    )

    in_features = model.classifier[1].in_features

    model.classifier[1] = nn.Linear(
        in_features,
        num_classes
    )

    return model


# ============================================================
# CLASS WEIGHTS
# ============================================================

def calculate_class_weights(train_df, class_to_idx):

    counts = train_df["condition"].value_counts()

    weights = []

    for class_name, idx in sorted(
        class_to_idx.items(),
        key=lambda x: x[1]
    ):
        count = counts[class_name]

        weights.append(
            len(train_df) / (len(class_to_idx) * count)
        )

    return torch.tensor(
        weights,
        dtype=torch.float32
    )


# ============================================================
# EVALUATION
# ============================================================

def evaluate_model(
    model,
    loader,
    criterion,
    class_names,
):

    model.eval()

    losses = []

    y_true = []
    y_pred = []

    with torch.no_grad():

        for images, labels in loader:

            images = images.to(
                DEVICE,
                non_blocking=True
            )

            labels = labels.to(
                DEVICE,
                non_blocking=True
            )

            outputs = model(images)

            loss = criterion(
                outputs,
                labels
            )

            losses.append(
                loss.item()
            )

            predictions = torch.argmax(
                outputs,
                dim=1
            )

            y_true.extend(
                labels.cpu().numpy()
            )

            y_pred.extend(
                predictions.cpu().numpy()
            )

    accuracy = accuracy_score(
        y_true,
        y_pred
    )

    precision, recall, f1, _ = precision_recall_fscore_support(
        y_true,
        y_pred,
        labels=list(range(len(class_names))),
        average="macro",
        zero_division=0,
    )

    return {
        "loss": float(np.mean(losses)),
        "accuracy": float(accuracy),
        "macro_precision": float(precision),
        "macro_recall": float(recall),
        "macro_f1": float(f1),
        "y_true": y_true,
        "y_pred": y_pred,
    }


# ============================================================
# MAIN
# ============================================================

def main():

    set_seed(SEED)

    CHECKPOINT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    EVAL_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    print("=" * 60)
    print("AGRIGUARDIAN V2 CONDITION CLASSIFIER")
    print("=" * 60)

    print()
    print(f"Device : {DEVICE}")

    if torch.cuda.is_available():

        print(
            f"GPU    : {torch.cuda.get_device_name(0)}"
        )

        print(
            f"VRAM   : "
            f"{torch.cuda.get_device_properties(0).total_memory / 1024**3:.2f} GB"
        )

    # --------------------------------------------------------
    # LOAD DATA
    # --------------------------------------------------------

    train_df = pd.read_csv(TRAIN_CSV)
    val_df = pd.read_csv(VAL_CSV)
    test_df = pd.read_csv(TEST_CSV)

    print()
    print("DATASET")
    print("-" * 60)

    print(
        f"Train      : {len(train_df)}"
    )

    print(
        f"Validation : {len(val_df)}"
    )

    print(
        f"Test       : {len(test_df)}"
    )

    # --------------------------------------------------------
    # CLASS MAPPING
    # --------------------------------------------------------

    class_names = sorted(
        train_df["condition"].unique()
    )

    class_to_idx = {
        name: idx
        for idx, name in enumerate(class_names)
    }

    num_classes = len(class_names)

    print(
        f"Classes    : {num_classes}"
    )

    print()

    for idx, name in enumerate(class_names):

        train_count = (
            train_df["condition"] == name
        ).sum()

        val_count = (
            val_df["condition"] == name
        ).sum()

        test_count = (
            test_df["condition"] == name
        ).sum()

        print(
            f"{idx:02d} | "
            f"{name:<30} "
            f"train={train_count:<3} "
            f"val={val_count:<3} "
            f"test={test_count:<3}"
        )

    # --------------------------------------------------------
    # DATASETS
    # --------------------------------------------------------

    train_dataset = ConditionDataset(
        train_df,
        class_to_idx,
        train_transform
    )

    val_dataset = ConditionDataset(
        val_df,
        class_to_idx,
        eval_transform
    )

    test_dataset = ConditionDataset(
        test_df,
        class_to_idx,
        eval_transform
    )

    train_loader = DataLoader(
        train_dataset,
        batch_size=BATCH_SIZE,
        shuffle=True,
        num_workers=NUM_WORKERS,
        pin_memory=torch.cuda.is_available(),
    )

    val_loader = DataLoader(
        val_dataset,
        batch_size=BATCH_SIZE,
        shuffle=False,
        num_workers=NUM_WORKERS,
        pin_memory=torch.cuda.is_available(),
    )

    test_loader = DataLoader(
        test_dataset,
        batch_size=BATCH_SIZE,
        shuffle=False,
        num_workers=NUM_WORKERS,
        pin_memory=torch.cuda.is_available(),
    )

    # --------------------------------------------------------
    # MODEL
    # --------------------------------------------------------

    model = build_model(
        num_classes
    )

    model = model.to(DEVICE)

    # --------------------------------------------------------
    # CLASS WEIGHTS
    # --------------------------------------------------------

    class_weights = calculate_class_weights(
        train_df,
        class_to_idx
    ).to(DEVICE)

    criterion = nn.CrossEntropyLoss(
        weight=class_weights,
        label_smoothing=LABEL_SMOOTHING
    )

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=LEARNING_RATE,
        weight_decay=WEIGHT_DECAY
    )

    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer,
        mode="max",
        factor=0.5,
        patience=LR_PATIENCE
    )

    scaler = torch.amp.GradScaler(
        "cuda",
        enabled=torch.cuda.is_available()
    )

    # --------------------------------------------------------
    # TRAINING
    # --------------------------------------------------------

    best_val_f1 = -1.0
    best_epoch = 0
    epochs_without_improvement = 0

    history = []

    print()
    print("=" * 60)
    print("TRAINING")
    print("=" * 60)

    for epoch in range(
        1,
        EPOCHS + 1
    ):

        model.train()

        train_losses = []

        train_true = []
        train_pred = []

        for images, labels in train_loader:

            images = images.to(
                DEVICE,
                non_blocking=True
            )

            labels = labels.to(
                DEVICE,
                non_blocking=True
            )

            optimizer.zero_grad(
                set_to_none=True
            )

            with torch.amp.autocast(
                "cuda",
                enabled=torch.cuda.is_available()
            ):

                outputs = model(images)

                loss = criterion(
                    outputs,
                    labels
                )

            scaler.scale(loss).backward()

            scaler.step(
                optimizer
            )

            scaler.update()

            train_losses.append(
                loss.item()
            )

            predictions = torch.argmax(
                outputs,
                dim=1
            )

            train_true.extend(
                labels.detach().cpu().numpy()
            )

            train_pred.extend(
                predictions.detach().cpu().numpy()
            )

        train_precision, train_recall, train_f1, _ = (
            precision_recall_fscore_support(
                train_true,
                train_pred,
                labels=list(range(num_classes)),
                average="macro",
                zero_division=0,
            )
        )

        val_metrics = evaluate_model(
            model,
            val_loader,
            criterion,
            class_names
        )

        scheduler.step(
            val_metrics["macro_f1"]
        )

        current_lr = optimizer.param_groups[0]["lr"]

        epoch_result = {
            "epoch": epoch,
            "train_loss": float(
                np.mean(train_losses)
            ),
            "train_macro_precision": float(
                train_precision
            ),
            "train_macro_recall": float(
                train_recall
            ),
            "train_macro_f1": float(
                train_f1
            ),
            "validation_loss": val_metrics["loss"],
            "validation_accuracy": val_metrics["accuracy"],
            "validation_macro_precision": val_metrics[
                "macro_precision"
            ],
            "validation_macro_recall": val_metrics[
                "macro_recall"
            ],
            "validation_macro_f1": val_metrics[
                "macro_f1"
            ],
            "learning_rate": current_lr,
        }

        history.append(
            epoch_result
        )

        print(
            f"Epoch {epoch:02d}/{EPOCHS} | "
            f"Train F1: {train_f1:.4f} | "
            f"Val Acc: {val_metrics['accuracy']:.4f} | "
            f"Val F1: {val_metrics['macro_f1']:.4f} | "
            f"LR: {current_lr:.2e}"
        )

        # ----------------------------------------------------
        # BEST MODEL
        # ----------------------------------------------------

        if val_metrics["macro_f1"] > best_val_f1:

            best_val_f1 = val_metrics[
                "macro_f1"
            ]

            best_epoch = epoch

            epochs_without_improvement = 0

            checkpoint = {
                "model_state_dict": model.state_dict(),
                "class_to_idx": class_to_idx,
                "class_names": class_names,
                "epoch": epoch,
                "validation_macro_f1": best_val_f1,
                "image_size": IMAGE_SIZE,
            }

            torch.save(
                checkpoint,
                CHECKPOINT_DIR /
                "agriguardian_v2_condition_best.pth"
            )

            print(
                f"  -> BEST MODEL SAVED "
                f"(Val Macro F1={best_val_f1:.4f})"
            )

        else:

            epochs_without_improvement += 1

        if (
            epochs_without_improvement
            >= EARLY_STOPPING_PATIENCE
        ):

            print()
            print(
                f"Early stopping at epoch {epoch}."
            )

            break

    # --------------------------------------------------------
    # FINAL MODEL
    # --------------------------------------------------------

    torch.save(
        {
            "model_state_dict": model.state_dict(),
            "class_to_idx": class_to_idx,
            "class_names": class_names,
            "epoch": len(history),
            "image_size": IMAGE_SIZE,
        },
        CHECKPOINT_DIR /
        "agriguardian_v2_condition_final.pth"
    )

    # --------------------------------------------------------
    # LOAD BEST MODEL
    # --------------------------------------------------------

    best_checkpoint = torch.load(
        CHECKPOINT_DIR /
        "agriguardian_v2_condition_best.pth",
        map_location=DEVICE,
        weights_only=False,
    )

    model.load_state_dict(
        best_checkpoint["model_state_dict"]
    )

    # --------------------------------------------------------
    # TEST EVALUATION
    # --------------------------------------------------------

    test_metrics = evaluate_model(
        model,
        test_loader,
        criterion,
        class_names
    )

    y_true = test_metrics["y_true"]
    y_pred = test_metrics["y_pred"]

    print()
    print("=" * 60)
    print("FINAL TEST RESULTS")
    print("=" * 60)

    print(
        f"Test Accuracy          : "
        f"{test_metrics['accuracy']:.4f}"
    )

    print(
        f"Test Macro Precision   : "
        f"{test_metrics['macro_precision']:.4f}"
    )

    print(
        f"Test Macro Recall      : "
        f"{test_metrics['macro_recall']:.4f}"
    )

    print(
        f"Test Macro F1          : "
        f"{test_metrics['macro_f1']:.4f}"
    )

    print(
        f"Best Epoch             : "
        f"{best_epoch}"
    )

    print(
        f"Best Validation F1     : "
        f"{best_val_f1:.4f}"
    )

    # --------------------------------------------------------
    # CLASSIFICATION REPORT
    # --------------------------------------------------------

    report = classification_report(
        y_true,
        y_pred,
        labels=list(range(num_classes)),
        target_names=class_names,
        output_dict=True,
        zero_division=0,
    )

    report_df = pd.DataFrame(
        report
    ).transpose()

    report_df.to_csv(
        EVAL_DIR /
        "classification_report.csv"
    )

    # --------------------------------------------------------
    # CONFUSION MATRIX
    # --------------------------------------------------------

    cm = confusion_matrix(
        y_true,
        y_pred,
        labels=list(range(num_classes))
    )

    cm_df = pd.DataFrame(
        cm,
        index=class_names,
        columns=class_names
    )

    cm_df.to_csv(
        EVAL_DIR /
        "confusion_matrix.csv"
    )

    # --------------------------------------------------------
    # TRAINING HISTORY
    # --------------------------------------------------------

    with open(
        OUTPUT_DIR /
        "training_history.json",
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            history,
            f,
            indent=2
        )

    # --------------------------------------------------------
    # TRAINING CONFIG
    # --------------------------------------------------------

    config = {
        "model": "EfficientNet-B0",
        "dataset": "AgriGuardian V2 Condition Classifier",
        "train_samples": len(train_df),
        "validation_samples": len(val_df),
        "test_samples": len(test_df),
        "num_classes": num_classes,
        "image_size": IMAGE_SIZE,
        "batch_size": BATCH_SIZE,
        "epochs": EPOCHS,
        "learning_rate": LEARNING_RATE,
        "weight_decay": WEIGHT_DECAY,
        "label_smoothing": LABEL_SMOOTHING,
        "early_stopping_patience": EARLY_STOPPING_PATIENCE,
        "seed": SEED,
        "device": str(DEVICE),
    }

    with open(
        OUTPUT_DIR /
        "training_config.json",
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            config,
            f,
            indent=2
        )

    # --------------------------------------------------------
    # SUMMARY
    # --------------------------------------------------------

    summary = f"""
AGRIGUARDIAN V2 CONDITION CLASSIFIER
=====================================

Model:
EfficientNet-B0

Dataset:
Train       : {len(train_df)}
Validation  : {len(val_df)}
Test        : {len(test_df)}

Classes:
{num_classes}

Best epoch:
{best_epoch}

Best validation Macro F1:
{best_val_f1:.4f}

Test Accuracy:
{test_metrics['accuracy']:.4f}

Test Macro Precision:
{test_metrics['macro_precision']:.4f}

Test Macro Recall:
{test_metrics['macro_recall']:.4f}

Test Macro F1:
{test_metrics['macro_f1']:.4f}

STATUS:
TRAINING COMPLETE
"""

    with open(
        EVAL_DIR /
        "evaluation_summary.txt",
        "w",
        encoding="utf-8"
    ) as f:

        f.write(
            summary.strip() + "\n"
        )

    print()
    print(summary)


if __name__ == "__main__":
    main()