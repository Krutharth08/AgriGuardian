import csv
import json
import random
import time
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageFile

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
from torchvision import models, transforms


# ============================================================
# AGRIGUARDIAN VISION V1
# 26-CLASS AGRICULTURAL CONDITION CLASSIFIER
# ============================================================

PROJECT_ROOT = Path.cwd()

DATASET_DIR = (
    PROJECT_ROOT
    / "datasets"
    / "processed"
    / "agri_guardian_v1"
)

TRAIN_FILE = DATASET_DIR / "v1_train.csv"
VAL_FILE = DATASET_DIR / "v1_validation.csv"
TEST_FILE = DATASET_DIR / "v1_test.csv"

OUTPUT_DIR = (
    PROJECT_ROOT
    / "models"
    / "vision"
    / "v1"
)

CHECKPOINT_DIR = OUTPUT_DIR / "checkpoints"

METRICS_FILE = OUTPUT_DIR / "training_metrics.json"
CLASS_MAPPING_FILE = OUTPUT_DIR / "class_mapping.json"
CONFIG_FILE = OUTPUT_DIR / "training_config.json"

BEST_MODEL_FILE = (
    CHECKPOINT_DIR
    / "agriguardian_v1_best.pth"
)

FINAL_MODEL_FILE = (
    CHECKPOINT_DIR
    / "agriguardian_v1_final.pth"
)


# ============================================================
# TRAINING CONFIGURATION
# ============================================================

SEED = 42

IMAGE_SIZE = 224

BATCH_SIZE = 32

NUM_WORKERS = 0

EPOCHS = 20

LEARNING_RATE = 1e-3

WEIGHT_DECAY = 1e-4

LABEL_SMOOTHING = 0.1

EARLY_STOPPING_PATIENCE = 5

DEVICE = (
    torch.device("cuda")
    if torch.cuda.is_available()
    else torch.device("cpu")
)


# ============================================================
# REPRODUCIBILITY
# ============================================================

def set_seed(seed):
    random.seed(seed)

    np.random.seed(seed)

    torch.manual_seed(seed)

    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


set_seed(SEED)


# ============================================================
# IMAGE LOADING SAFETY
# ============================================================

ImageFile.LOAD_TRUNCATED_IMAGES = False


# ============================================================
# PATH RESOLUTION
# ============================================================

def resolve_image_path(row):

    raw = row.get(
        "image_path",
        ""
    ).strip()

    if not raw:
        raise FileNotFoundError(
            "Empty image_path in dataset."
        )

    path = Path(raw)

    # Absolute path.
    if path.is_absolute():

        if path.exists():
            return path

    # Project-relative path.
    candidate = (
        PROJECT_ROOT
        / path
    )

    if candidate.exists():
        return candidate

    # Curated dataset-relative path.
    candidate = (
        PROJECT_ROOT
        / "datasets"
        / "processed"
        / "agri_guardian"
        / path
    )

    if candidate.exists():
        return candidate

    # Filename fallback.
    candidate = (
        PROJECT_ROOT
        / "datasets"
        / "processed"
        / "agri_guardian"
        / "images"
        / path.name
    )

    if candidate.exists():
        return candidate

    raise FileNotFoundError(
        f"Image not found: {raw}"
    )


# ============================================================
# CSV LOADING
# ============================================================

def read_csv(path):

    with open(
        path,
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as f:

        return list(
            csv.DictReader(f)
        )


# ============================================================
# DATASET
# ============================================================

class AgriGuardianDataset(Dataset):

    def __init__(
        self,
        rows,
        class_to_index,
        transform=None
    ):

        self.rows = rows

        self.class_to_index = (
            class_to_index
        )

        self.transform = transform

    def __len__(self):

        return len(self.rows)

    def __getitem__(self, index):

        row = self.rows[index]

        image_path = resolve_image_path(
            row
        )

        try:

            image = Image.open(
                image_path
            ).convert("RGB")

        except Exception as exc:

            raise RuntimeError(
                f"Failed to load image:\n"
                f"{image_path}\n"
                f"{exc}"
            ) from exc

        label = row[
            "normalized_label"
        ].strip()

        target = self.class_to_index[
            label
        ]

        if self.transform is not None:

            image = self.transform(
                image
            )

        return image, target


# ============================================================
# TRANSFORMS
# ============================================================

train_transform = transforms.Compose([

    transforms.Resize(
        (IMAGE_SIZE, IMAGE_SIZE)
    ),

    transforms.RandomHorizontalFlip(
        p=0.5
    ),

    transforms.RandomVerticalFlip(
        p=0.15
    ),

    transforms.RandomRotation(
        degrees=15
    ),

    transforms.ColorJitter(
        brightness=0.15,
        contrast=0.15,
        saturation=0.15,
        hue=0.03
    ),

    transforms.ToTensor(),

    transforms.Normalize(
        mean=[
            0.485,
            0.456,
            0.406
        ],
        std=[
            0.229,
            0.224,
            0.225
        ]
    ),
])


eval_transform = transforms.Compose([

    transforms.Resize(
        (IMAGE_SIZE, IMAGE_SIZE)
    ),

    transforms.ToTensor(),

    transforms.Normalize(
        mean=[
            0.485,
            0.456,
            0.406
        ],
        std=[
            0.229,
            0.224,
            0.225
        ]
    ),
])


# ============================================================
# MODEL
# ============================================================

def build_model(num_classes):

    weights = (
        models.EfficientNet_B0_Weights.DEFAULT
    )

    model = models.efficientnet_b0(
        weights=weights
    )

    in_features = (
        model.classifier[1].in_features
    )

    model.classifier = nn.Sequential(

        nn.Dropout(
            p=0.30
        ),

        nn.Linear(
            in_features,
            num_classes
        )
    )

    return model


# ============================================================
# PATH / LABEL VALIDATION
# ============================================================

def validate_rows(
    rows,
    class_to_index,
    split_name
):

    if not rows:

        raise RuntimeError(
            f"{split_name} dataset is empty."
        )

    for index, row in enumerate(rows):

        label = row[
            "normalized_label"
        ].strip()

        if ";" in label:

            raise RuntimeError(
                f"{split_name} contains "
                f"multi-condition label at "
                f"row {index + 1}: {label}"
            )

        if label not in class_to_index:

            raise RuntimeError(
                f"{split_name} contains unknown "
                f"class: {label}"
            )

        resolve_image_path(row)


# ============================================================
# ACCURACY
# ============================================================

def calculate_accuracy(
    predictions,
    targets
):

    if not targets:
        return 0.0

    correct = sum(
        int(pred == target)
        for pred, target
        in zip(
            predictions,
            targets
        )
    )

    return (
        correct
        / len(targets)
    )


# ============================================================
# MACRO F1
# ============================================================

def calculate_macro_f1(
    predictions,
    targets,
    num_classes
):

    f1_scores = []

    for class_id in range(
        num_classes
    ):

        tp = 0
        fp = 0
        fn = 0

        for pred, target in zip(
            predictions,
            targets
        ):

            if (
                pred == class_id
                and target == class_id
            ):

                tp += 1

            elif (
                pred == class_id
                and target != class_id
            ):

                fp += 1

            elif (
                pred != class_id
                and target == class_id
            ):

                fn += 1

        precision = (
            tp / (tp + fp)
            if (tp + fp) > 0
            else 0.0
        )

        recall = (
            tp / (tp + fn)
            if (tp + fn) > 0
            else 0.0
        )

        if (
            precision + recall
        ) == 0:

            f1 = 0.0

        else:

            f1 = (
                2
                * precision
                * recall
                / (
                    precision
                    + recall
                )
            )

        f1_scores.append(f1)

    return float(
        sum(f1_scores)
        / len(f1_scores)
    )


# ============================================================
# TRAIN / EVALUATE
# ============================================================

def run_epoch(
    model,
    loader,
    criterion,
    optimizer=None,
    scaler=None
):

    training = (
        optimizer is not None
    )

    if training:

        model.train()

    else:

        model.eval()

    running_loss = 0.0

    predictions = []

    targets = []

    for images, labels in loader:

        images = images.to(
            DEVICE,
            non_blocking=True
        )

        labels = labels.to(
            DEVICE,
            non_blocking=True
        )

        if training:

            optimizer.zero_grad(
                set_to_none=True
            )

        with torch.set_grad_enabled(
            training
        ):

            if (
                DEVICE.type == "cuda"
                and scaler is not None
            ):

                with torch.autocast(
                    device_type="cuda",
                    dtype=torch.float16
                ):

                    outputs = model(
                        images
                    )

                    loss = criterion(
                        outputs,
                        labels
                    )

            else:

                outputs = model(
                    images
                )

                loss = criterion(
                    outputs,
                    labels
                )

            if training:

                if (
                    DEVICE.type == "cuda"
                    and scaler is not None
                ):

                    scaler.scale(
                        loss
                    ).backward()

                    scaler.step(
                        optimizer
                    )

                    scaler.update()

                else:

                    loss.backward()

                    optimizer.step()

        running_loss += (
            loss.item()
            * images.size(0)
        )

        batch_predictions = (
            outputs.argmax(
                dim=1
            )
            .detach()
            .cpu()
            .tolist()
        )

        batch_targets = (
            labels
            .detach()
            .cpu()
            .tolist()
        )

        predictions.extend(
            batch_predictions
        )

        targets.extend(
            batch_targets
        )

    epoch_loss = (
        running_loss
        / len(loader.dataset)
    )

    epoch_accuracy = (
        calculate_accuracy(
            predictions,
            targets
        )
    )

    return (
        epoch_loss,
        epoch_accuracy,
        predictions,
        targets
    )


# ============================================================
# MAIN
# ============================================================

def main():

    start_time = time.time()

    print("=" * 80)
    print("AGRIGUARDIAN VISION V1 TRAINING")
    print("=" * 80)

    print(
        f"\nDevice: {DEVICE}"
    )

    if DEVICE.type == "cuda":

        print(
            "GPU: "
            f"{torch.cuda.get_device_name(0)}"
        )

        print(
            "VRAM: "
            f"{torch.cuda.get_device_properties(0).total_memory / (1024 ** 3):.2f} GB"
        )

    # --------------------------------------------------------
    # DIRECTORIES
    # --------------------------------------------------------

    CHECKPOINT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    # --------------------------------------------------------
    # LOAD DATA
    # --------------------------------------------------------

    train_rows = read_csv(
        TRAIN_FILE
    )

    val_rows = read_csv(
        VAL_FILE
    )

    test_rows = read_csv(
        TEST_FILE
    )

    print(
        f"\nTrain images: "
        f"{len(train_rows)}"
    )

    print(
        f"Validation images: "
        f"{len(val_rows)}"
    )

    print(
        f"Test images: "
        f"{len(test_rows)}"
    )

    # --------------------------------------------------------
    # CLASS MAPPING
    # --------------------------------------------------------

    classes = sorted(
        {
            row[
                "normalized_label"
            ].strip()
            for row in train_rows
        }
    )

    class_to_index = {
        label: index
        for index, label
        in enumerate(classes)
    }

    index_to_class = {
        str(index): label
        for label, index
        in class_to_index.items()
    }

    num_classes = len(classes)

    print(
        f"\nClasses: "
        f"{num_classes}"
    )

    # --------------------------------------------------------
    # VALIDATE DATA
    # --------------------------------------------------------

    print(
        "\nValidating image paths..."
    )

    validate_rows(
        train_rows,
        class_to_index,
        "train"
    )

    validate_rows(
        val_rows,
        class_to_index,
        "validation"
    )

    validate_rows(
        test_rows,
        class_to_index,
        "test"
    )

    print(
        "Image path validation: PASS"
    )

    # --------------------------------------------------------
    # DATASETS
    # --------------------------------------------------------

    train_dataset = (
        AgriGuardianDataset(
            train_rows,
            class_to_index,
            train_transform
        )
    )

    val_dataset = (
        AgriGuardianDataset(
            val_rows,
            class_to_index,
            eval_transform
        )
    )

    test_dataset = (
        AgriGuardianDataset(
            test_rows,
            class_to_index,
            eval_transform
        )
    )

    # --------------------------------------------------------
    # DATALOADERS
    # --------------------------------------------------------

    pin_memory = (
        DEVICE.type == "cuda"
    )

    train_loader = DataLoader(
        train_dataset,
        batch_size=BATCH_SIZE,
        shuffle=True,
        num_workers=NUM_WORKERS,
        pin_memory=pin_memory
    )

    val_loader = DataLoader(
        val_dataset,
        batch_size=BATCH_SIZE,
        shuffle=False,
        num_workers=NUM_WORKERS,
        pin_memory=pin_memory
    )

    test_loader = DataLoader(
        test_dataset,
        batch_size=BATCH_SIZE,
        shuffle=False,
        num_workers=NUM_WORKERS,
        pin_memory=pin_memory
    )

    # --------------------------------------------------------
    # MODEL
    # --------------------------------------------------------

    print(
        "\nLoading pretrained EfficientNet-B0..."
    )

    model = build_model(
        num_classes
    )

    model = model.to(
        DEVICE
    )

    print(
        "Model: EfficientNet-B0"
    )

    print(
        f"Output classes: "
        f"{num_classes}"
    )

    # --------------------------------------------------------
    # CLASS WEIGHTS
    # --------------------------------------------------------

    train_counts = Counter(
        row[
            "normalized_label"
        ].strip()
        for row in train_rows
    )

    total_train = len(
        train_rows
    )

    weights = []

    for class_name in classes:

        count = train_counts[
            class_name
        ]

        weight = (
            total_train
            / (
                num_classes
                * count
            )
        )

        weights.append(weight)

    class_weights = torch.tensor(
        weights,
        dtype=torch.float32,
        device=DEVICE
    )

    criterion = nn.CrossEntropyLoss(
        weight=class_weights,
        label_smoothing=LABEL_SMOOTHING
    )

    # --------------------------------------------------------
    # OPTIMIZER
    # --------------------------------------------------------

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=LEARNING_RATE,
        weight_decay=WEIGHT_DECAY
    )

    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer,
        mode="max",
        factor=0.5,
        patience=2,
        min_lr=1e-6
    )

    scaler = (
        torch.amp.GradScaler("cuda")
        if DEVICE.type == "cuda"
        else None
    )

    # --------------------------------------------------------
    # SAVE CONFIG
    # --------------------------------------------------------

    config = {

        "seed": SEED,

        "image_size": IMAGE_SIZE,

        "batch_size": BATCH_SIZE,

        "epochs": EPOCHS,

        "learning_rate": LEARNING_RATE,

        "weight_decay": WEIGHT_DECAY,

        "label_smoothing": LABEL_SMOOTHING,

        "early_stopping_patience":
            EARLY_STOPPING_PATIENCE,

        "num_classes":
            num_classes,

        "classes":
            classes,

        "device":
            str(DEVICE),

        "model":
            "EfficientNet-B0",

        "dataset":
            "AgriGuardian V1",

        "train_images":
            len(train_rows),

        "validation_images":
            len(val_rows),

        "test_images":
            len(test_rows)
    }

    with open(
        CONFIG_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            config,
            f,
            indent=4
        )

    with open(
        CLASS_MAPPING_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            {
                "class_to_index":
                    class_to_index,
                "index_to_class":
                    index_to_class
            },
            f,
            indent=4,
            ensure_ascii=False
        )

    # --------------------------------------------------------
    # TRAINING LOOP
    # --------------------------------------------------------

    best_val_f1 = -1.0

    epochs_without_improvement = 0

    history = []

    print(
        "\n" + "=" * 80
    )

    print(
        "STARTING TRAINING"
    )

    print(
        "=" * 80
    )

    for epoch in range(
        1,
        EPOCHS + 1
    ):

        epoch_start = time.time()

        train_loss, train_accuracy, _, _ = (
            run_epoch(
                model,
                train_loader,
                criterion,
                optimizer,
                scaler
            )
        )

        val_loss, val_accuracy, val_predictions, val_targets = (
            run_epoch(
                model,
                val_loader,
                criterion
            )
        )

        val_f1 = calculate_macro_f1(
            val_predictions,
            val_targets,
            num_classes
        )

        scheduler.step(
            val_f1
        )

        current_lr = (
            optimizer.param_groups[0]["lr"]
        )

        epoch_time = (
            time.time()
            - epoch_start
        )

        record = {

            "epoch": epoch,

            "train_loss":
                train_loss,

            "train_accuracy":
                train_accuracy,

            "validation_loss":
                val_loss,

            "validation_accuracy":
                val_accuracy,

            "validation_macro_f1":
                val_f1,

            "learning_rate":
                current_lr,

            "epoch_seconds":
                epoch_time
        }

        history.append(
            record
        )

        print(
            f"\nEpoch {epoch:02d}/{EPOCHS}"
        )

        print(
            f"Train Loss: "
            f"{train_loss:.4f}"
        )

        print(
            f"Train Accuracy: "
            f"{train_accuracy:.4f}"
        )

        print(
            f"Val Loss: "
            f"{val_loss:.4f}"
        )

        print(
            f"Val Accuracy: "
            f"{val_accuracy:.4f}"
        )

        print(
            f"Val Macro F1: "
            f"{val_f1:.4f}"
        )

        print(
            f"Learning Rate: "
            f"{current_lr:.7f}"
        )

        print(
            f"Time: "
            f"{epoch_time:.1f}s"
        )

        # ----------------------------------------------------
        # BEST MODEL
        # ----------------------------------------------------

        if val_f1 > best_val_f1:

            best_val_f1 = val_f1

            epochs_without_improvement = 0

            checkpoint = {

                "epoch": epoch,

                "model_state_dict":
                    model.state_dict(),

                "optimizer_state_dict":
                    optimizer.state_dict(),

                "best_validation_macro_f1":
                    best_val_f1,

                "class_to_index":
                    class_to_index,

                "config":
                    config
            }

            torch.save(
                checkpoint,
                BEST_MODEL_FILE
            )

            print(
                "BEST MODEL SAVED"
            )

        else:

            epochs_without_improvement += 1

            print(
                f"No improvement: "
                f"{epochs_without_improvement}/"
                f"{EARLY_STOPPING_PATIENCE}"
            )

        # ----------------------------------------------------
        # EARLY STOPPING
        # ----------------------------------------------------

        if (
            epochs_without_improvement
            >= EARLY_STOPPING_PATIENCE
        ):

            print(
                "\nEarly stopping triggered."
            )

            break

    # --------------------------------------------------------
    # SAVE FINAL MODEL
    # --------------------------------------------------------

    torch.save(
        {
            "model_state_dict":
                model.state_dict(),

            "class_to_index":
                class_to_index,

            "config":
                config
        },
        FINAL_MODEL_FILE
    )

    # --------------------------------------------------------
    # SAVE HISTORY
    # --------------------------------------------------------

    with open(
        METRICS_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            {
                "history":
                    history,

                "best_validation_macro_f1":
                    best_val_f1
            },
            f,
            indent=4
        )

    # --------------------------------------------------------
    # LOAD BEST MODEL
    # --------------------------------------------------------

    print(
        "\nLoading best checkpoint "
        "for final test evaluation..."
    )

    checkpoint = torch.load(
        BEST_MODEL_FILE,
        map_location=DEVICE
    )

    model.load_state_dict(
        checkpoint[
            "model_state_dict"
        ]
    )

    # --------------------------------------------------------
    # FINAL TEST
    # --------------------------------------------------------

    test_loss, test_accuracy, test_predictions, test_targets = (
        run_epoch(
            model,
            test_loader,
            criterion
        )
    )

    test_f1 = calculate_macro_f1(
        test_predictions,
        test_targets,
        num_classes
    )

    print(
        "\n" + "=" * 80
    )

    print(
        "FINAL TEST RESULTS"
    )

    print(
        "=" * 80
    )

    print(
        f"\nTest Loss: "
        f"{test_loss:.4f}"
    )

    print(
        f"Test Accuracy: "
        f"{test_accuracy:.4f}"
    )

    print(
        f"Test Macro F1: "
        f"{test_f1:.4f}"
    )

    print(
        f"\nBest Validation Macro F1: "
        f"{best_val_f1:.4f}"
    )

    # --------------------------------------------------------
    # UPDATE METRICS
    # --------------------------------------------------------

    with open(
        METRICS_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            {
                "history":
                    history,

                "best_validation_macro_f1":
                    best_val_f1,

                "test_loss":
                    test_loss,

                "test_accuracy":
                    test_accuracy,

                "test_macro_f1":
                    test_f1
            },
            f,
            indent=4
        )

    elapsed = (
        time.time()
        - start_time
    )

    print(
        f"\nTotal training time: "
        f"{elapsed / 60:.2f} minutes"
    )

    print(
        "\nModel files:"
    )

    print(
        f"Best:  {BEST_MODEL_FILE}"
    )

    print(
        f"Final: {FINAL_MODEL_FILE}"
    )

    print(
        f"\nMetrics:"
        f"\n{METRICS_FILE}"
    )

    print(
        f"\nClass mapping:"
        f"\n{CLASS_MAPPING_FILE}"
    )

    print(
        "\n" + "=" * 80
    )

    print(
        "TRAINING COMPLETE"
    )

    print(
        "=" * 80
    )


if __name__ == "__main__":
    main()