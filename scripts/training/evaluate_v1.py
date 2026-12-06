import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from PIL import Image

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
from torchvision import models, transforms


# ============================================================
# AGRIGUARDIAN VISION V1 — MODEL EVALUATION
# ============================================================

PROJECT_ROOT = Path.cwd()

DATASET_DIR = (
    PROJECT_ROOT
    / "datasets"
    / "processed"
    / "agri_guardian_v1"
)

TEST_FILE = DATASET_DIR / "v1_test.csv"

MODEL_DIR = (
    PROJECT_ROOT
    / "models"
    / "vision"
    / "v1"
)

CHECKPOINT_FILE = (
    MODEL_DIR
    / "checkpoints"
    / "agriguardian_v1_best.pth"
)

CLASS_MAPPING_FILE = (
    MODEL_DIR
    / "class_mapping.json"
)

EVALUATION_DIR = (
    MODEL_DIR
    / "evaluation"
)

PER_CLASS_FILE = (
    EVALUATION_DIR
    / "per_class_metrics.csv"
)

CONFUSION_FILE = (
    EVALUATION_DIR
    / "confusion_matrix.csv"
)

REPORT_FILE = (
    EVALUATION_DIR
    / "classification_report.csv"
)

SUMMARY_FILE = (
    EVALUATION_DIR
    / "evaluation_summary.txt"
)

IMAGE_SIZE = 224
BATCH_SIZE = 32
NUM_WORKERS = 0

DEVICE = (
    torch.device("cuda")
    if torch.cuda.is_available()
    else torch.device("cpu")
)


# ============================================================
# DATASET
# ============================================================

class AgriGuardianTestDataset(Dataset):

    def __init__(
        self,
        rows,
        class_to_index,
        transform
    ):

        self.rows = rows
        self.class_to_index = class_to_index
        self.transform = transform

    def resolve_path(self, row):

        raw = row[
            "image_path"
        ].strip()

        path = Path(raw)

        if path.is_absolute() and path.exists():
            return path

        candidate = (
            PROJECT_ROOT / path
        )

        if candidate.exists():
            return candidate

        candidate = (
            PROJECT_ROOT
            / "datasets"
            / "processed"
            / "agri_guardian"
            / path
        )

        if candidate.exists():
            return candidate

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

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):

        row = self.rows[index]

        path = self.resolve_path(row)

        image = (
            Image.open(path)
            .convert("RGB")
        )

        label = row[
            "normalized_label"
        ].strip()

        target = self.class_to_index[
            label
        ]

        image = self.transform(image)

        return image, target


# ============================================================
# CSV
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
# MODEL
# ============================================================

def build_model(
    num_classes
):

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
# METRICS
# ============================================================

def calculate_metrics(
    confusion,
    class_names
):

    results = []

    total_correct = 0
    total_samples = int(
        confusion.sum()
    )

    for i, class_name in enumerate(
        class_names
    ):

        true_positive = int(
            confusion[i, i]
        )

        false_positive = int(
            confusion[:, i].sum()
            - true_positive
        )

        false_negative = int(
            confusion[i, :].sum()
            - true_positive
        )

        support = int(
            confusion[i, :].sum()
        )

        precision = (
            true_positive
            / (
                true_positive
                + false_positive
            )
            if (
                true_positive
                + false_positive
            ) > 0
            else 0.0
        )

        recall = (
            true_positive
            / (
                true_positive
                + false_negative
            )
            if (
                true_positive
                + false_negative
            ) > 0
            else 0.0
        )

        if (
            precision + recall
        ) > 0:

            f1 = (
                2
                * precision
                * recall
                / (
                    precision
                    + recall
                )
            )

        else:

            f1 = 0.0

        total_correct += true_positive

        results.append({

            "class": class_name,

            "precision": precision,

            "recall": recall,

            "f1": f1,

            "support": support,

            "true_positive": true_positive,

            "false_positive": false_positive,

            "false_negative": false_negative
        })

    accuracy = (
        total_correct
        / total_samples
        if total_samples > 0
        else 0.0
    )

    macro_precision = np.mean([
        x["precision"]
        for x in results
    ])

    macro_recall = np.mean([
        x["recall"]
        for x in results
    ])

    macro_f1 = np.mean([
        x["f1"]
        for x in results
    ])

    return (
        results,
        accuracy,
        macro_precision,
        macro_recall,
        macro_f1
    )


# ============================================================
# TOP CONFUSIONS
# ============================================================

def get_top_confusions(
    confusion,
    class_names,
    limit=20
):

    entries = []

    for actual in range(
        len(class_names)
    ):

        for predicted in range(
            len(class_names)
        ):

            if actual == predicted:
                continue

            count = int(
                confusion[
                    actual,
                    predicted
                ]
            )

            if count > 0:

                entries.append({

                    "actual":
                        class_names[actual],

                    "predicted":
                        class_names[predicted],

                    "count":
                        count
                })

    entries.sort(
        key=lambda x: x["count"],
        reverse=True
    )

    return entries[:limit]


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 80)
    print("AGRIGUARDIAN VISION V1 — MODEL EVALUATION")
    print("=" * 80)

    EVALUATION_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    # --------------------------------------------------------
    # CHECK FILES
    # --------------------------------------------------------

    required = [
        TEST_FILE,
        CHECKPOINT_FILE,
        CLASS_MAPPING_FILE
    ]

    for path in required:

        if not path.exists():

            raise FileNotFoundError(
                f"Required file not found:\n{path}"
            )

    # --------------------------------------------------------
    # LOAD CLASS MAPPING
    # --------------------------------------------------------

    with open(
        CLASS_MAPPING_FILE,
        "r",
        encoding="utf-8"
    ) as f:

        mapping = json.load(f)

    class_to_index = {
        key: int(value)
        for key, value
        in mapping[
            "class_to_index"
        ].items()
    }

    index_to_class = {
        int(key): value
        for key, value
        in mapping[
            "index_to_class"
        ].items()
    }

    class_names = [
        index_to_class[i]
        for i in range(
            len(index_to_class)
        )
    ]

    num_classes = len(
        class_names
    )

    print(
        f"\nClasses: {num_classes}"
    )

    # --------------------------------------------------------
    # LOAD TEST DATA
    # --------------------------------------------------------

    test_rows = read_csv(
        TEST_FILE
    )

    print(
        f"Test images: "
        f"{len(test_rows)}"
    )

    # --------------------------------------------------------
    # TRANSFORM
    # --------------------------------------------------------

    transform = transforms.Compose([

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
        )
    ])

    # --------------------------------------------------------
    # DATASET
    # --------------------------------------------------------

    dataset = (
        AgriGuardianTestDataset(
            test_rows,
            class_to_index,
            transform
        )
    )

    loader = DataLoader(
        dataset,
        batch_size=BATCH_SIZE,
        shuffle=False,
        num_workers=NUM_WORKERS,
        pin_memory=(
            DEVICE.type == "cuda"
        )
    )

    # --------------------------------------------------------
    # LOAD MODEL
    # --------------------------------------------------------

    print(
        "\nLoading best V1 checkpoint..."
    )

    model = build_model(
        num_classes
    )

    checkpoint = torch.load(
        CHECKPOINT_FILE,
        map_location=DEVICE
    )

    model.load_state_dict(
        checkpoint[
            "model_state_dict"
        ]
    )

    model = model.to(
        DEVICE
    )

    model.eval()

    print(
        "Checkpoint loaded successfully."
    )

    print(
        f"Best validation Macro F1: "
        f"{checkpoint.get('best_validation_macro_f1', 'N/A')}"
    )

    # --------------------------------------------------------
    # CONFUSION MATRIX
    # --------------------------------------------------------

    confusion = np.zeros(
        (
            num_classes,
            num_classes
        ),
        dtype=np.int64
    )

    total = 0

    correct = 0

    print(
        "\nRunning inference on test set..."
    )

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

            outputs = model(
                images
            )

            predictions = (
                outputs.argmax(
                    dim=1
                )
            )

            total += labels.size(0)

            correct += int(
                (
                    predictions
                    == labels
                ).sum().item()
            )

            for actual, predicted in zip(
                labels.cpu().numpy(),
                predictions.cpu().numpy()
            ):

                confusion[
                    int(actual),
                    int(predicted)
                ] += 1

    # --------------------------------------------------------
    # METRICS
    # --------------------------------------------------------

    (
        per_class,
        accuracy,
        macro_precision,
        macro_recall,
        macro_f1
    ) = calculate_metrics(
        confusion,
        class_names
    )

    # --------------------------------------------------------
    # SAVE PER CLASS CSV
    # --------------------------------------------------------

    with open(
        PER_CLASS_FILE,
        "w",
        encoding="utf-8",
        newline=""
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=[
                "class",
                "precision",
                "recall",
                "f1",
                "support",
                "true_positive",
                "false_positive",
                "false_negative"
            ]
        )

        writer.writeheader()

        for row in per_class:

            writer.writerow(row)

    # --------------------------------------------------------
    # SAVE CONFUSION MATRIX CSV
    # --------------------------------------------------------

    with open(
        CONFUSION_FILE,
        "w",
        encoding="utf-8",
        newline=""
    ) as f:

        writer = csv.writer(f)

        writer.writerow(
            [
                "actual/predicted"
            ]
            + class_names
        )

        for i, class_name in enumerate(
            class_names
        ):

            writer.writerow(
                [
                    class_name
                ]
                + confusion[
                    i
                ].tolist()
            )

    # --------------------------------------------------------
    # SAVE CLASSIFICATION REPORT
    # --------------------------------------------------------

    with open(
        REPORT_FILE,
        "w",
        encoding="utf-8",
        newline=""
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=[
                "class",
                "precision",
                "recall",
                "f1",
                "support"
            ]
        )

        writer.writeheader()

        for row in per_class:

            writer.writerow({
                "class":
                    row["class"],

                "precision":
                    f"{row['precision']:.6f}",

                "recall":
                    f"{row['recall']:.6f}",

                "f1":
                    f"{row['f1']:.6f}",

                "support":
                    row["support"]
            })

    # --------------------------------------------------------
    # TOP CONFUSIONS
    # --------------------------------------------------------

    top_confusions = get_top_confusions(
        confusion,
        class_names
    )

    # --------------------------------------------------------
    # BEST / WORST CLASSES
    # --------------------------------------------------------

    sorted_classes = sorted(
        per_class,
        key=lambda x: x["f1"],
        reverse=True
    )

    best_classes = (
        sorted_classes[:10]
    )

    worst_classes = (
        sorted_classes[-10:]
    )

    # --------------------------------------------------------
    # SUMMARY
    # --------------------------------------------------------

    with open(
        SUMMARY_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        f.write(
            "AGRIGUARDIAN VISION V1 "
            "EVALUATION SUMMARY\n"
        )

        f.write(
            "=" * 80 + "\n\n"
        )

        f.write(
            "MODEL\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        f.write(
            "Architecture: EfficientNet-B0\n"
        )

        f.write(
            "Checkpoint: "
            f"{CHECKPOINT_FILE}\n"
        )

        f.write(
            f"Device: {DEVICE}\n"
        )

        f.write(
            f"Test samples: {total}\n\n"
        )

        f.write(
            "OVERALL METRICS\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        f.write(
            f"Accuracy: "
            f"{accuracy:.6f}\n"
        )

        f.write(
            f"Macro Precision: "
            f"{macro_precision:.6f}\n"
        )

        f.write(
            f"Macro Recall: "
            f"{macro_recall:.6f}\n"
        )

        f.write(
            f"Macro F1: "
            f"{macro_f1:.6f}\n\n"
        )

        f.write(
            "BEST CLASSES BY F1\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        for row in best_classes:

            f.write(
                f"{row['class']}: "
                f"F1={row['f1']:.4f}, "
                f"Precision={row['precision']:.4f}, "
                f"Recall={row['recall']:.4f}, "
                f"Support={row['support']}\n"
            )

        f.write("\n")

        f.write(
            "LOWEST CLASSES BY F1\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        for row in reversed(
            worst_classes
        ):

            f.write(
                f"{row['class']}: "
                f"F1={row['f1']:.4f}, "
                f"Precision={row['precision']:.4f}, "
                f"Recall={row['recall']:.4f}, "
                f"Support={row['support']}\n"
            )

        f.write("\n")

        f.write(
            "TOP CONFUSIONS\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        if top_confusions:

            for item in top_confusions:

                f.write(
                    f"Actual: "
                    f"{item['actual']} "
                    f"-> Predicted: "
                    f"{item['predicted']} "
                    f"({item['count']})\n"
                )

        else:

            f.write(
                "No incorrect predictions.\n"
            )

    # --------------------------------------------------------
    # TERMINAL OUTPUT
    # --------------------------------------------------------

    print(
        "\n" + "=" * 80
    )

    print(
        "FINAL V1 EVALUATION"
    )

    print(
        "=" * 80
    )

    print(
        f"\nTest samples: "
        f"{total}"
    )

    print(
        f"Correct: "
        f"{correct}"
    )

    print(
        f"Accuracy: "
        f"{accuracy:.4f}"
    )

    print(
        f"Macro Precision: "
        f"{macro_precision:.4f}"
    )

    print(
        f"Macro Recall: "
        f"{macro_recall:.4f}"
    )

    print(
        f"Macro F1: "
        f"{macro_f1:.4f}"
    )

    print(
        "\nBEST CLASSES"
    )

    print(
        "-" * 80
    )

    for row in best_classes:

        print(
            f"{row['class']:<40}"
            f"F1={row['f1']:.4f} "
            f"P={row['precision']:.4f} "
            f"R={row['recall']:.4f} "
            f"N={row['support']}"
        )

    print(
        "\nLOWEST CLASSES"
    )

    print(
        "-" * 80
    )

    for row in reversed(
        worst_classes
    ):

        print(
            f"{row['class']:<40}"
            f"F1={row['f1']:.4f} "
            f"P={row['precision']:.4f} "
            f"R={row['recall']:.4f} "
            f"N={row['support']}"
        )

    print(
        "\nTOP CONFUSIONS"
    )

    print(
        "-" * 80
    )

    for item in top_confusions:

        print(
            f"{item['actual']}"
            f" -> "
            f"{item['predicted']}"
            f" : "
            f"{item['count']}"
        )

    print(
        "\nOUTPUT FILES"
    )

    print(
        f"Per-class metrics:\n"
        f"{PER_CLASS_FILE}"
    )

    print(
        f"\nConfusion matrix:\n"
        f"{CONFUSION_FILE}"
    )

    print(
        f"\nClassification report:\n"
        f"{REPORT_FILE}"
    )

    print(
        f"\nSummary:\n"
        f"{SUMMARY_FILE}"
    )

    print(
        "\n" + "=" * 80
    )

    print(
        "EVALUATION COMPLETE"
    )

    print(
        "=" * 80
    )


if __name__ == "__main__":
    main()