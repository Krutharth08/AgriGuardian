from pathlib import Path
import json
import random
import numpy as np
import pandas as pd
from PIL import Image

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader, WeightedRandomSampler
from torchvision import transforms, models
from sklearn.metrics import (
    accuracy_score,
    precision_recall_fscore_support,
    confusion_matrix,
    classification_report,
)

# ============================================================
# AGRIGUARDIAN V2 — HEALTH GATE TRAINING
# ============================================================

ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = (
    ROOT
    / "datasets"
    / "processed"
    / "agri_guardian_v2"
    / "health_gate"
)

MODEL_DIR = (
    ROOT
    / "models"
    / "vision"
    / "v2"
    / "health_gate"
)

CHECKPOINT_DIR = MODEL_DIR / "checkpoints"
EVAL_DIR = MODEL_DIR / "evaluation"

CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
EVAL_DIR.mkdir(parents=True, exist_ok=True)

TRAIN_CSV = DATA_DIR / "train.csv"
VAL_CSV = DATA_DIR / "validation.csv"
TEST_CSV = DATA_DIR / "test.csv"

SEED = 42
IMAGE_SIZE = 224
BATCH_SIZE = 32
EPOCHS = 25
LR = 3e-4
WEIGHT_DECAY = 1e-4
LABEL_SMOOTHING = 0.05
PATIENCE = 6
NUM_WORKERS = 0

DEVICE = torch.device(
    "cuda" if torch.cuda.is_available() else "cpu"
)

# ============================================================
# REPRODUCIBILITY
# ============================================================

random.seed(SEED)
np.random.seed(SEED)
torch.manual_seed(SEED)

if torch.cuda.is_available():
    torch.cuda.manual_seed_all(SEED)

torch.backends.cudnn.benchmark = True

print("=" * 70)
print("AGRIGUARDIAN V2 — HEALTH GATE")
print("=" * 70)

print(f"Device: {DEVICE}")

if torch.cuda.is_available():
    print(f"GPU: {torch.cuda.get_device_name(0)}")
    print(
        f"VRAM: "
        f"{torch.cuda.get_device_properties(0).total_memory / 1024**3:.2f} GB"
    )

# ============================================================
# LOAD DATA
# ============================================================

train_df = pd.read_csv(TRAIN_CSV)
val_df = pd.read_csv(VAL_CSV)
test_df = pd.read_csv(TEST_CSV)

print()
print("DATASET")
print("-" * 70)
print(f"Train:      {len(train_df)}")
print(f"Validation: {len(val_df)}")
print(f"Test:       {len(test_df)}")

print()
print("TRAIN CLASS DISTRIBUTION")
print(
    train_df["health_label"]
    .value_counts()
    .to_string()
)

# ============================================================
# LABEL MAP
# ============================================================

classes = ["Healthy", "Unhealthy"]

class_to_idx = {
    name: idx
    for idx, name in enumerate(classes)
}

idx_to_class = {
    idx: name
    for name, idx in class_to_idx.items()
}

for frame in [train_df, val_df, test_df]:

    unknown = set(frame["health_label"]) - set(classes)

    if unknown:
        raise RuntimeError(
            f"Unknown labels detected: {unknown}"
        )

# ============================================================
# DATASET
# ============================================================

class AgriGuardianDataset(Dataset):

    def __init__(
        self,
        dataframe,
        transform=None,
    ):

        self.df = dataframe.reset_index(drop=True)
        self.transform = transform

    def __len__(self):

        return len(self.df)

    def __getitem__(self, index):

        row = self.df.iloc[index]

        image_path = Path(row["image_path"])

        image = Image.open(
            image_path
        ).convert("RGB")

        if self.transform:
            image = self.transform(image)

        label = class_to_idx[
            row["health_label"]
        ]

        return (
            image,
            label,
        )


# ============================================================
# AUGMENTATION
# ============================================================

imagenet_mean = [
    0.485,
    0.456,
    0.406,
]

imagenet_std = [
    0.229,
    0.224,
    0.225,
]


train_transform = transforms.Compose([

    transforms.RandomResizedCrop(
        IMAGE_SIZE,
        scale=(0.70, 1.0),
        ratio=(0.80, 1.25),
    ),

    transforms.RandomHorizontalFlip(
        p=0.5
    ),

    transforms.RandomVerticalFlip(
        p=0.15
    ),

    transforms.RandomRotation(
        degrees=20
    ),

    transforms.ColorJitter(
        brightness=0.25,
        contrast=0.25,
        saturation=0.20,
        hue=0.04,
    ),

    transforms.RandomApply(
        [
            transforms.GaussianBlur(
                kernel_size=3
            )
        ],
        p=0.10,
    ),

    transforms.ToTensor(),

    transforms.Normalize(
        imagenet_mean,
        imagenet_std,
    ),
])


eval_transform = transforms.Compose([

    transforms.Resize(
        256
    ),

    transforms.CenterCrop(
        IMAGE_SIZE
    ),

    transforms.ToTensor(),

    transforms.Normalize(
        imagenet_mean,
        imagenet_std,
    ),
])


# ============================================================
# DATASETS
# ============================================================

train_dataset = AgriGuardianDataset(
    train_df,
    train_transform,
)

val_dataset = AgriGuardianDataset(
    val_df,
    eval_transform,
)

test_dataset = AgriGuardianDataset(
    test_df,
    eval_transform,
)


# ============================================================
# SOURCE-AWARE SAMPLING
# ============================================================
#
# Digital Green is intentionally upweighted because V1 showed
# a large domain gap between ICAR and Digital Green.
#
# We do NOT discard ICAR.
# ============================================================

source_weights = {
    "ICAR": 1.0,
    "DigitalGreen": 2.0,
}

class_counts = (
    train_df["health_label"]
    .value_counts()
    .to_dict()
)

class_weights = {
    cls: 1.0 / count
    for cls, count in class_counts.items()
}

sample_weights = []

for _, row in train_df.iterrows():

    source = str(row.get("source", ""))

    source_weight = source_weights.get(
        source,
        1.0
    )

    label = row["health_label"]

    class_weight = class_weights[
        label
    ]

    sample_weights.append(
        source_weight * class_weight
    )

sampler = WeightedRandomSampler(
    weights=torch.DoubleTensor(
        sample_weights
    ),
    num_samples=len(
        sample_weights
    ),
    replacement=True,
)


# ============================================================
# DATALOADERS
# ============================================================

train_loader = DataLoader(
    train_dataset,
    batch_size=BATCH_SIZE,
    sampler=sampler,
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


# ============================================================
# MODEL
# ============================================================

print()
print("MODEL")
print("-" * 70)

weights = (
    models.EfficientNet_B0_Weights.DEFAULT
)

model = models.efficientnet_b0(
    weights=weights
)

in_features = (
    model.classifier[1].in_features
)

model.classifier[1] = nn.Linear(
    in_features,
    len(classes),
)

model = model.to(DEVICE)

print(
    "Backbone: EfficientNet-B0"
)

print(
    f"Classes: {classes}"
)


# ============================================================
# CLASS-WEIGHTED LOSS
# ============================================================

counts = np.array([
    class_counts.get(
        cls,
        1
    )
    for cls in classes
], dtype=np.float32)

weights_np = (
    counts.sum()
    /
    (len(classes) * counts)
)

weights_tensor = torch.tensor(
    weights_np,
    dtype=torch.float32,
    device=DEVICE,
)

criterion = nn.CrossEntropyLoss(
    weight=weights_tensor,
    label_smoothing=LABEL_SMOOTHING,
)


# ============================================================
# OPTIMIZER
# ============================================================

optimizer = torch.optim.AdamW(
    model.parameters(),
    lr=LR,
    weight_decay=WEIGHT_DECAY,
)

scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
    optimizer,
    T_max=EPOCHS,
    eta_min=1e-6,
)


# ============================================================
# AMP
# ============================================================

use_amp = (
    DEVICE.type == "cuda"
)

scaler = torch.amp.GradScaler(
    "cuda",
    enabled=use_amp,
)


# ============================================================
# METRICS
# ============================================================

def calculate_metrics(
    y_true,
    y_pred,
):

    accuracy = accuracy_score(
        y_true,
        y_pred,
    )

    precision, recall, f1, _ = (
        precision_recall_fscore_support(
            y_true,
            y_pred,
            average="macro",
            zero_division=0,
        )
    )

    return {
        "accuracy": float(accuracy),
        "macro_precision": float(
            precision
        ),
        "macro_recall": float(
            recall
        ),
        "macro_f1": float(
            f1
        ),
    }


# ============================================================
# TRAIN / VALIDATE
# ============================================================

def run_epoch(
    model,
    loader,
    training,
):

    if training:
        model.train()
    else:
        model.eval()

    running_loss = 0.0

    y_true = []
    y_pred = []

    for images, labels in loader:

        images = images.to(
            DEVICE,
            non_blocking=True,
        )

        labels = labels.to(
            DEVICE,
            non_blocking=True,
        )

        if training:
            optimizer.zero_grad(
                set_to_none=True
            )

        with torch.set_grad_enabled(
            training
        ):

            with torch.autocast(
                device_type=DEVICE.type,
                dtype=torch.float16,
                enabled=use_amp,
            ):

                outputs = model(
                    images
                )

                loss = criterion(
                    outputs,
                    labels,
                )

            if training:

                scaler.scale(
                    loss
                ).backward()

                scaler.unscale_(
                    optimizer
                )

                torch.nn.utils.clip_grad_norm_(
                    model.parameters(),
                    max_norm=1.0,
                )

                scaler.step(
                    optimizer
                )

                scaler.update()

        running_loss += (
            loss.item()
            * images.size(0)
        )

        predictions = (
            outputs.argmax(
                dim=1
            )
        )

        y_true.extend(
            labels.detach()
            .cpu()
            .numpy()
            .tolist()
        )

        y_pred.extend(
            predictions.detach()
            .cpu()
            .numpy()
            .tolist()
        )

    epoch_loss = (
        running_loss
        /
        len(loader.dataset)
    )

    metrics = calculate_metrics(
        y_true,
        y_pred,
    )

    return (
        epoch_loss,
        metrics,
        y_true,
        y_pred,
    )


# ============================================================
# TRAINING LOOP
# ============================================================

best_f1 = -1.0
best_epoch = 0
epochs_without_improvement = 0

history = []

print()
print("=" * 70)
print("TRAINING")
print("=" * 70)

for epoch in range(
    1,
    EPOCHS + 1
):

    train_loss, train_metrics, _, _ = (
        run_epoch(
            model,
            train_loader,
            True,
        )
    )

    val_loss, val_metrics, _, _ = (
        run_epoch(
            model,
            val_loader,
            False,
        )
    )

    scheduler.step()

    current_lr = optimizer.param_groups[0][
        "lr"
    ]

    record = {
        "epoch": epoch,
        "learning_rate": current_lr,
        "train_loss": train_loss,
        "train_accuracy": train_metrics[
            "accuracy"
        ],
        "train_macro_f1": train_metrics[
            "macro_f1"
        ],
        "val_loss": val_loss,
        "val_accuracy": val_metrics[
            "accuracy"
        ],
        "val_macro_f1": val_metrics[
            "macro_f1"
        ],
    }

    history.append(record)

    print(
        f"Epoch {epoch:02d}/{EPOCHS} | "
        f"LR {current_lr:.7f} | "
        f"Train Loss {train_loss:.4f} | "
        f"Train Acc {train_metrics['accuracy']:.4f} | "
        f"Train F1 {train_metrics['macro_f1']:.4f} | "
        f"Val Loss {val_loss:.4f} | "
        f"Val Acc {val_metrics['accuracy']:.4f} | "
        f"Val F1 {val_metrics['macro_f1']:.4f}"
    )

    # --------------------------------------------------------
    # BEST CHECKPOINT
    # --------------------------------------------------------

    if val_metrics["macro_f1"] > best_f1:

        best_f1 = val_metrics[
            "macro_f1"
        ]

        best_epoch = epoch
        epochs_without_improvement = 0

        torch.save(
            {
                "epoch": epoch,
                "model_state_dict": model.state_dict(),
                "optimizer_state_dict": optimizer.state_dict(),
                "scheduler_state_dict": scheduler.state_dict(),
                "best_val_macro_f1": best_f1,
                "classes": classes,
            },
            CHECKPOINT_DIR
            / "agriguardian_v2_health_gate_best.pth",
        )

        print(
            f"  -> BEST CHECKPOINT "
            f"(Val Macro F1={best_f1:.4f})"
        )

    else:

        epochs_without_improvement += 1

    if (
        epochs_without_improvement
        >= PATIENCE
    ):

        print()
        print(
            f"Early stopping at epoch "
            f"{epoch}."
        )

        break


# ============================================================
# SAVE FINAL CHECKPOINT
# ============================================================

torch.save(
    {
        "epoch": epoch,
        "model_state_dict": model.state_dict(),
        "optimizer_state_dict": optimizer.state_dict(),
        "scheduler_state_dict": scheduler.state_dict(),
        "classes": classes,
    },
    CHECKPOINT_DIR
    / "agriguardian_v2_health_gate_final.pth",
)


# ============================================================
# LOAD BEST MODEL
# ============================================================

best_checkpoint = torch.load(
    CHECKPOINT_DIR
    / "agriguardian_v2_health_gate_best.pth",
    map_location=DEVICE,
    weights_only=False,
)

model.load_state_dict(
    best_checkpoint[
        "model_state_dict"
    ]
)


# ============================================================
# FINAL TEST
# ============================================================

print()
print("=" * 70)
print("FINAL TEST EVALUATION")
print("=" * 70)

test_loss, test_metrics, y_true, y_pred = (
    run_epoch(
        model,
        test_loader,
        False,
    )
)

print(
    f"Test Loss      : {test_loss:.4f}"
)

print(
    f"Test Accuracy   : "
    f"{test_metrics['accuracy']:.4f}"
)

print(
    f"Macro Precision : "
    f"{test_metrics['macro_precision']:.4f}"
)

print(
    f"Macro Recall    : "
    f"{test_metrics['macro_recall']:.4f}"
)

print(
    f"Macro F1        : "
    f"{test_metrics['macro_f1']:.4f}"
)


# ============================================================
# CLASSIFICATION REPORT
# ============================================================

report = classification_report(
    y_true,
    y_pred,
    labels=list(range(len(classes))),
    target_names=classes,
    output_dict=True,
    zero_division=0,
)

report_df = pd.DataFrame(
    report
).transpose()

report_df.to_csv(
    EVAL_DIR
    / "classification_report.csv"
)


# ============================================================
# CONFUSION MATRIX
# ============================================================

cm = confusion_matrix(
    y_true,
    y_pred,
    labels=list(range(len(classes))),
)

cm_df = pd.DataFrame(
    cm,
    index=classes,
    columns=classes,
)

cm_df.to_csv(
    EVAL_DIR
    / "confusion_matrix.csv"
)


# ============================================================
# SAVE HISTORY
# ============================================================

with open(
    MODEL_DIR
    / "training_history.json",
    "w",
    encoding="utf-8",
) as f:

    json.dump(
        history,
        f,
        indent=2,
    )


# ============================================================
# SAVE CONFIG
# ============================================================

config = {
    "model": "EfficientNet-B0",
    "pretrained": True,
    "image_size": IMAGE_SIZE,
    "batch_size": BATCH_SIZE,
    "epochs_requested": EPOCHS,
    "best_epoch": best_epoch,
    "learning_rate": LR,
    "weight_decay": WEIGHT_DECAY,
    "label_smoothing": LABEL_SMOOTHING,
    "seed": SEED,
    "classes": classes,
    "source_weights": source_weights,
    "device": str(DEVICE),
    "best_validation_macro_f1": best_f1,
    "test_metrics": test_metrics,
}

with open(
    MODEL_DIR
    / "training_config.json",
    "w",
    encoding="utf-8",
) as f:

    json.dump(
        config,
        f,
        indent=2,
    )


# ============================================================
# FINAL SUMMARY
# ============================================================

summary = f"""
AGRIGUARDIAN V2 HEALTH GATE
============================

Model:
EfficientNet-B0

Dataset:
Train       : {len(train_df)}
Validation  : {len(val_df)}
Test        : {len(test_df)}

Best epoch:
{best_epoch}

Best validation Macro F1:
{best_f1:.4f}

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
    EVAL_DIR
    / "evaluation_summary.txt",
    "w",
    encoding="utf-8",
) as f:

    f.write(summary)

print()
print("=" * 70)
print("V2 HEALTH GATE TRAINING COMPLETE")
print("=" * 70)
print(summary)