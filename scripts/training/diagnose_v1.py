"""
AgriGuardian V1 Prediction Diagnostic

Uses the EXISTING V1:
- EfficientNet-B0
- 26-class mapping
- V1 test set
- Best checkpoint

Does not modify the dataset or model.
"""

from pathlib import Path
import json
import sys
from collections import Counter

import pandas as pd
from PIL import Image, UnidentifiedImageError

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
from torchvision import models, transforms


# ============================================================
# PATHS
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]

TEST_CSV = (
    PROJECT_ROOT
    / "datasets"
    / "processed"
    / "agri_guardian_v1"
    / "v1_test.csv"
)

CHECKPOINT = (
    PROJECT_ROOT
    / "models"
    / "vision"
    / "v1"
    / "checkpoints"
    / "agriguardian_v1_best.pth"
)

CLASS_MAPPING = (
    PROJECT_ROOT
    / "models"
    / "vision"
    / "v1"
    / "class_mapping.json"
)

OUTPUT_DIR = (
    PROJECT_ROOT
    / "models"
    / "vision"
    / "v1"
    / "evaluation"
)

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

DIAGNOSTIC_CSV = (
    OUTPUT_DIR / "prediction_diagnostics.csv"
)

TOP3_CSV = (
    OUTPUT_DIR / "top3_predictions.csv"
)

CONFIDENCE_CSV = (
    OUTPUT_DIR / "confidence_distribution.csv"
)

SUMMARY_TXT = (
    OUTPUT_DIR / "diagnostic_summary.txt"
)


# ============================================================
# CONFIG
# ============================================================

IMAGE_SIZE = 224
BATCH_SIZE = 32
NUM_WORKERS = 0

DEVICE = torch.device(
    "cuda" if torch.cuda.is_available() else "cpu"
)


print("=" * 70)
print("AGRIGUARDIAN V1 PREDICTION DIAGNOSTIC")
print("=" * 70)

print(f"Project root : {PROJECT_ROOT}")
print(f"Test CSV     : {TEST_CSV}")
print(f"Checkpoint   : {CHECKPOINT}")
print(f"Class mapping: {CLASS_MAPPING}")
print(f"Device       : {DEVICE}")

if torch.cuda.is_available():
    print(
        f"GPU          : "
        f"{torch.cuda.get_device_name(0)}"
    )

print()


# ============================================================
# CHECK FILES
# ============================================================

for required_file in [
    TEST_CSV,
    CHECKPOINT,
    CLASS_MAPPING,
]:

    if not required_file.exists():

        print(
            f"ERROR: Required file not found:\n"
            f"{required_file}"
        )

        sys.exit(1)


# ============================================================
# LOAD CLASS MAPPING
# ============================================================

with open(
    CLASS_MAPPING,
    "r",
    encoding="utf-8",
) as f:

    mapping = json.load(f)


if "index_to_class" not in mapping:

    print(
        "ERROR: index_to_class not found "
        "in class_mapping.json"
    )

    sys.exit(1)


index_to_class = mapping["index_to_class"]

CLASS_NAMES = [
    index_to_class[str(i)]
    for i in range(len(index_to_class))
]

NUM_CLASSES = len(CLASS_NAMES)


print(f"Number of classes: {NUM_CLASSES}")
print()

for index, class_name in enumerate(CLASS_NAMES):

    print(
        f"  {index:02d}: {class_name}"
    )

print()


# ============================================================
# LOAD TEST CSV
# ============================================================

test_df = pd.read_csv(TEST_CSV)

print(
    f"Test records: {len(test_df)}"
)

print(
    f"CSV columns: {list(test_df.columns)}"
)

print()


# ============================================================
# DETECT COLUMNS
# ============================================================

def find_column(df, candidates):

    columns_lower = {
        str(column).lower(): column
        for column in df.columns
    }

    for candidate in candidates:

        if candidate.lower() in columns_lower:

            return columns_lower[
                candidate.lower()
            ]

    for column in df.columns:

        column_lower = str(column).lower()

        for candidate in candidates:

            if candidate.lower() in column_lower:

                return column

    return None


IMAGE_COLUMN = find_column(
    test_df,
    [
        "image_path",
        "image_file",
        "filepath",
        "file_path",
        "path",
        "image",
        "file",
    ],
)

LABEL_COLUMN = find_column(
    test_df,
    [
        "label",
        "normalized_label",
        "class",
        "condition",
        "diagnosis",
        "target",
    ],
)

SOURCE_COLUMN = find_column(
    test_df,
    [
        "source_dataset",
        "source",
        "dataset",
    ],
)

CROP_COLUMN = find_column(
    test_df,
    [
        "crop",
        "crop_name",
    ],
)


if IMAGE_COLUMN is None:

    print(
        "ERROR: Could not find image-path column."
    )

    sys.exit(1)


if LABEL_COLUMN is None:

    print(
        "ERROR: Could not find label column."
    )

    sys.exit(1)


print(f"Image column : {IMAGE_COLUMN}")
print(f"Label column : {LABEL_COLUMN}")
print(f"Source column: {SOURCE_COLUMN}")
print(f"Crop column  : {CROP_COLUMN}")
print()


# ============================================================
# RESOLVE IMAGE PATH
# ============================================================

def resolve_image_path(raw_path):

    raw_path = str(raw_path).strip()

    path = Path(raw_path)

    if path.is_absolute():
        return path

    candidates = [

        PROJECT_ROOT / path,

        PROJECT_ROOT
        / "datasets"
        / "processed"
        / path,

        PROJECT_ROOT
        / "datasets"
        / "raw"
        / path,
    ]

    for candidate in candidates:

        if candidate.exists():

            return candidate

    return PROJECT_ROOT / path


# ============================================================
# DATASET
# ============================================================

class DiagnosticDataset(Dataset):

    def __init__(self, dataframe):

        self.df = dataframe.reset_index(
            drop=True
        )

        self.transform = transforms.Compose([

            transforms.Resize(
                (IMAGE_SIZE, IMAGE_SIZE)
            ),

            transforms.ToTensor(),

            transforms.Normalize(
                mean=[
                    0.485,
                    0.456,
                    0.406,
                ],

                std=[
                    0.229,
                    0.224,
                    0.225,
                ],
            ),
        ])

    def __len__(self):

        return len(self.df)

    def __getitem__(self, index):

        row = self.df.iloc[index]

        image_path = resolve_image_path(
            row[IMAGE_COLUMN]
        )

        try:

            image = Image.open(
                image_path
            ).convert("RGB")

        except (
            FileNotFoundError,
            UnidentifiedImageError,
            OSError,
        ) as error:

            raise RuntimeError(
                f"Could not load image:\n"
                f"{image_path}\n"
                f"{error}"
            )

        image = self.transform(image)

        label_name = str(
            row[LABEL_COLUMN]
        )

        if label_name not in CLASS_NAMES:

            raise RuntimeError(
                f"Label '{label_name}' "
                f"is not present in "
                f"class_mapping.json.\n"
                f"Image: {image_path}"
            )

        label_index = CLASS_NAMES.index(
            label_name
        )

        return (
            image,
            label_index,
            str(image_path),
            label_name,
        )


# ============================================================
# DATA LOADER
# ============================================================

dataset = DiagnosticDataset(
    test_df
)

loader = DataLoader(
    dataset,
    batch_size=BATCH_SIZE,
    shuffle=False,
    num_workers=NUM_WORKERS,
    pin_memory=torch.cuda.is_available(),
)


# ============================================================
# BUILD MODEL
# ============================================================

print(
    "Building EfficientNet-B0..."
)

model = models.efficientnet_b0(
    weights=None
)

model.classifier[1] = nn.Linear(
    model.classifier[1].in_features,
    NUM_CLASSES,
)

model = model.to(DEVICE)


# ============================================================
# LOAD CHECKPOINT
# ============================================================

print(
    "Loading V1 checkpoint..."
)

checkpoint = torch.load(
    CHECKPOINT,
    map_location=DEVICE,
)


state_dict = None


if isinstance(checkpoint, dict):

    possible_keys = [
        "model_state_dict",
        "state_dict",
        "model",
        "weights",
    ]

    for key in possible_keys:

        if key in checkpoint:

            if isinstance(
                checkpoint[key],
                dict,
            ):

                state_dict = checkpoint[key]

                break


    if state_dict is None:

        state_dict = checkpoint


else:

    print(
        "ERROR: Unsupported checkpoint format."
    )

    sys.exit(1)


# Remove DataParallel prefix

clean_state_dict = {}

for key, value in state_dict.items():

    clean_key = key

    if clean_key.startswith(
        "module."
    ):

        clean_key = clean_key[
            len("module.") :
        ]

    clean_state_dict[
        clean_key
    ] = value


try:

    missing, unexpected = (
        model.load_state_dict(
            clean_state_dict,
            strict=False,
        )
    )

except RuntimeError as error:

    print(
        "\nERROR loading checkpoint:\n"
    )

    print(error)

    sys.exit(1)


if missing:

    print(
        "WARNING: Missing keys:"
    )

    for key in missing[:20]:

        print(
            f"  {key}"
        )


if unexpected:

    print(
        "WARNING: Unexpected keys:"
    )

    for key in unexpected[:20]:

        print(
            f"  {key}"
        )


print(
    "Checkpoint loaded successfully."
)

print()


# ============================================================
# RUN DIAGNOSTIC
# ============================================================

model.eval()

results = []

total = 0
correct = 0


print(
    "Running predictions..."
)

print()


with torch.no_grad():

    for batch_index, batch in enumerate(
        loader
    ):

        images = batch[0]

        labels = batch[1]

        paths = batch[2]

        images = images.to(
            DEVICE,
            non_blocking=True,
        )

        labels = labels.to(
            DEVICE,
            non_blocking=True,
        )

        outputs = model(
            images
        )

        probabilities = torch.softmax(
            outputs,
            dim=1,
        )

        top_k = min(
            3,
            NUM_CLASSES,
        )

        top_probs, top_indices = (
            torch.topk(
                probabilities,
                k=top_k,
                dim=1,
            )
        )

        predictions = (
            top_indices[:, 0]
        )

        correct += (
            predictions == labels
        ).sum().item()

        total += labels.size(0)


        for i in range(
            len(paths)
        ):

            actual_index = (
                labels[i].item()
            )

            predicted_index = (
                top_indices[
                    i,
                    0
                ].item()
            )

            actual_class = (
                CLASS_NAMES[
                    actual_index
                ]
            )

            predicted_class = (
                CLASS_NAMES[
                    predicted_index
                ]
            )

            confidence = (
                top_probs[
                    i,
                    0
                ].item()
            )


            row_number = (
                batch_index
                * BATCH_SIZE
                + i
            )

            original_row = (
                test_df.iloc[
                    row_number
                ]
            )


            source = ""

            crop = ""


            if SOURCE_COLUMN:

                source = str(
                    original_row[
                        SOURCE_COLUMN
                    ]
                )


            if CROP_COLUMN:

                crop = str(
                    original_row[
                        CROP_COLUMN
                    ]
                )


            if not source:

                lower_path = (
                    paths[i].lower()
                )

                if "icar" in lower_path:

                    source = "ICAR"

                elif (
                    "digital_green"
                    in lower_path
                ):

                    source = (
                        "Digital Green"
                    )

                else:

                    source = "Unknown"


            result = {

                "image_path":
                    paths[i],

                "actual_class":
                    actual_class,

                "predicted_class":
                    predicted_class,

                "confidence":
                    round(
                        confidence,
                        6,
                    ),

                "top1_correct":
                    (
                        actual_index
                        == predicted_index
                    ),

                "top2_class":
                    "",

                "top2_confidence":
                    "",

                "top3_class":
                    "",

                "top3_confidence":
                    "",

                "source_dataset":
                    source,

                "crop":
                    crop,
            }


            if top_k >= 2:

                index2 = (
                    top_indices[
                        i,
                        1
                    ].item()
                )

                probability2 = (
                    top_probs[
                        i,
                        1
                    ].item()
                )

                result[
                    "top2_class"
                ] = CLASS_NAMES[
                    index2
                ]

                result[
                    "top2_confidence"
                ] = round(
                    probability2,
                    6,
                )


            if top_k >= 3:

                index3 = (
                    top_indices[
                        i,
                        2
                    ].item()
                )

                probability3 = (
                    top_probs[
                        i,
                        2
                    ].item()
                )

                result[
                    "top3_class"
                ] = CLASS_NAMES[
                    index3
                ]

                result[
                    "top3_confidence"
                ] = round(
                    probability3,
                    6,
                )


            results.append(
                result
            )


        processed = min(
            total + (
                len(results) - total
            ),
            len(dataset),
        )

        processed = min(
            (batch_index + 1)
            * BATCH_SIZE,
            len(dataset),
        )

        print(
            f"Processed "
            f"{processed}/"
            f"{len(dataset)}"
        )


# ============================================================
# RESULTS DATAFRAME
# ============================================================

results_df = pd.DataFrame(
    results
)


# ============================================================
# SAVE MAIN DIAGNOSTIC
# ============================================================

results_df.to_csv(
    DIAGNOSTIC_CSV,
    index=False,
    encoding="utf-8",
)


# ============================================================
# SAVE TOP-3
# ============================================================

results_df[
    [
        "image_path",
        "actual_class",
        "predicted_class",
        "confidence",
        "top2_class",
        "top2_confidence",
        "top3_class",
        "top3_confidence",
        "source_dataset",
        "crop",
    ]
].to_csv(
    TOP3_CSV,
    index=False,
    encoding="utf-8",
)


# ============================================================
# TOP-1 / TOP-2 / TOP-3 ACCURACY
# ============================================================

top1_correct = 0
top2_correct = 0
top3_correct = 0


for _, row in results_df.iterrows():

    actual = row[
        "actual_class"
    ]

    top1 = row[
        "predicted_class"
    ]

    top2 = row[
        "top2_class"
    ]

    top3 = row[
        "top3_class"
    ]


    if top1 == actual:

        top1_correct += 1


    if (
        top1 == actual
        or top2 == actual
    ):

        top2_correct += 1


    if (
        top1 == actual
        or top2 == actual
        or top3 == actual
    ):

        top3_correct += 1


top1_accuracy = (
    top1_correct / total
)

top2_accuracy = (
    top2_correct / total
)

top3_accuracy = (
    top3_correct / total
)


# ============================================================
# CONFIDENCE DISTRIBUTION
# ============================================================

bins = [
    0.0,
    0.1,
    0.2,
    0.3,
    0.4,
    0.5,
    0.6,
    0.7,
    0.8,
    0.9,
    1.01,
]

labels = [
    "0.00-0.09",
    "0.10-0.19",
    "0.20-0.29",
    "0.30-0.39",
    "0.40-0.49",
    "0.50-0.59",
    "0.60-0.69",
    "0.70-0.79",
    "0.80-0.89",
    "0.90-1.00",
]


confidence_groups = pd.cut(
    results_df["confidence"],
    bins=bins,
    labels=labels,
    right=False,
)


confidence_counts = (
    confidence_groups
    .value_counts()
    .sort_index()
)


confidence_df = pd.DataFrame({

    "confidence_range":
        confidence_counts.index.astype(
            str
        ),

    "image_count":
        confidence_counts.values,

})


confidence_df[
    "percentage"
] = (
    confidence_df[
        "image_count"
    ]
    / total
    * 100
).round(2)


confidence_df.to_csv(
    CONFIDENCE_CSV,
    index=False,
    encoding="utf-8",
)


# ============================================================
# CLASS PERFORMANCE
# ============================================================

class_rows = []


for class_name in CLASS_NAMES:

    subset = results_df[
        results_df[
            "actual_class"
        ]
        == class_name
    ]


    if len(subset) == 0:

        continue


    class_rows.append({

        "class":
            class_name,

        "test_images":
            len(subset),

        "correct":
            int(
                subset[
                    "top1_correct"
                ].sum()
            ),

        "accuracy":
            round(
                subset[
                    "top1_correct"
                ].mean(),
                4,
            ),

        "average_confidence":
            round(
                subset[
                    "confidence"
                ].mean(),
                4,
            ),
    })


class_stats = pd.DataFrame(
    class_rows
)


# ============================================================
# CONFUSION PAIRS
# ============================================================

incorrect = results_df[
    results_df[
        "top1_correct"
    ]
    == False
]


confusions = Counter()


for _, row in incorrect.iterrows():

    confusions[
        (
            row["actual_class"],
            row["predicted_class"],
        )
    ] += 1


# ============================================================
# SOURCE PERFORMANCE
# ============================================================

source_rows = []


for source, subset in (
    results_df.groupby(
        "source_dataset"
    )
):

    source_rows.append({

        "source":
            source,

        "images":
            len(subset),

        "correct":
            int(
                subset[
                    "top1_correct"
                ].sum()
            ),

        "accuracy":
            round(
                subset[
                    "top1_correct"
                ].mean(),
                4,
            ),

        "average_confidence":
            round(
                subset[
                    "confidence"
                ].mean(),
                4,
            ),
    })


# ============================================================
# WRITE SUMMARY
# ============================================================

with open(
    SUMMARY_TXT,
    "w",
    encoding="utf-8",
) as report:

    report.write(
        "=" * 70
        + "\n"
    )

    report.write(
        "AGRIGUARDIAN V1 "
        "PREDICTION DIAGNOSTIC\n"
    )

    report.write(
        "=" * 70
        + "\n\n"
    )


    report.write(
        "MODEL\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )

    report.write(
        "Architecture: EfficientNet-B0\n"
    )

    report.write(
        f"Checkpoint: {CHECKPOINT}\n"
    )

    report.write(
        f"Device: {DEVICE}\n"
    )

    report.write(
        f"Classes: {NUM_CLASSES}\n\n"
    )


    report.write(
        "DATASET\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )

    report.write(
        f"Test images: {total}\n\n"
    )


    report.write(
        "ACCURACY\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )

    report.write(
        f"Top-1 Accuracy: "
        f"{top1_accuracy:.4f} "
        f"({top1_accuracy * 100:.2f}%)\n"
    )

    report.write(
        f"Top-2 Accuracy: "
        f"{top2_accuracy:.4f} "
        f"({top2_accuracy * 100:.2f}%)\n"
    )

    report.write(
        f"Top-3 Accuracy: "
        f"{top3_accuracy:.4f} "
        f"({top3_accuracy * 100:.2f}%)\n\n"
    )


    report.write(
        "CONFIDENCE\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )

    report.write(
        f"Mean: "
        f"{results_df['confidence'].mean():.4f}\n"
    )

    report.write(
        f"Median: "
        f"{results_df['confidence'].median():.4f}\n"
    )

    report.write(
        f"Minimum: "
        f"{results_df['confidence'].min():.4f}\n"
    )

    report.write(
        f"Maximum: "
        f"{results_df['confidence'].max():.4f}\n\n"
    )


    report.write(
        "CONFIDENCE DISTRIBUTION\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )

    for _, row in confidence_df.iterrows():

        report.write(
            f"{row['confidence_range']}: "
            f"{int(row['image_count'])} "
            f"images "
            f"({row['percentage']:.2f}%)\n"
        )


    report.write("\n")


    report.write(
        "CLASS PERFORMANCE\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )


    for _, row in (
        class_stats
        .sort_values(
            "accuracy"
        )
        .iterrows()
    ):

        report.write(
            f"{row['class']}: "
            f"N={int(row['test_images'])}, "
            f"Correct={int(row['correct'])}, "
            f"Accuracy={row['accuracy']:.4f}, "
            f"AvgConfidence="
            f"{row['average_confidence']:.4f}\n"
        )


    report.write("\n")


    report.write(
        "SOURCE PERFORMANCE\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )


    for row in source_rows:

        report.write(
            f"{row['source']}: "
            f"N={row['images']}, "
            f"Correct={row['correct']}, "
            f"Accuracy={row['accuracy']:.4f}, "
            f"AvgConfidence="
            f"{row['average_confidence']:.4f}\n"
        )


    report.write("\n")


    report.write(
        "TOP CONFUSION PAIRS\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )


    for (
        actual,
        predicted,
    ), count in (
        confusions.most_common(30)
    ):

        report.write(
            f"{actual} -> "
            f"{predicted}: "
            f"{count}\n"
        )


    report.write("\n")


    report.write(
        "LOW-CONFIDENCE WRONG "
        "PREDICTIONS\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )


    low_conf_wrong = (
        incorrect
        .sort_values(
            "confidence"
        )
        .head(30)
    )


    for _, row in (
        low_conf_wrong.iterrows()
    ):

        report.write(
            f"Actual={row['actual_class']} | "
            f"Predicted={row['predicted_class']} | "
            f"Confidence={row['confidence']:.4f} | "
            f"Image={row['image_path']}\n"
        )


    report.write("\n")


    report.write(
        "HIGH-CONFIDENCE WRONG "
        "PREDICTIONS\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )


    high_conf_wrong = (
        incorrect
        .sort_values(
            "confidence",
            ascending=False,
        )
        .head(30)
    )


    for _, row in (
        high_conf_wrong.iterrows()
    ):

        report.write(
            f"Actual={row['actual_class']} | "
            f"Predicted={row['predicted_class']} | "
            f"Confidence={row['confidence']:.4f} | "
            f"Image={row['image_path']}\n"
        )


    report.write("\n")


    report.write(
        "INTERPRETATION FLAGS\n"
    )

    report.write(
        "-" * 70
        + "\n"
    )


    high_conf_wrong_count = len(
        incorrect[
            incorrect[
                "confidence"
            ] >= 0.80
        ]
    )


    low_conf_wrong_count = len(
        incorrect[
            incorrect[
                "confidence"
            ] < 0.50
        ]
    )


    report.write(
        "Wrong predictions >=80% confidence: "
        f"{high_conf_wrong_count}\n"
    )

    report.write(
        "Wrong predictions <50% confidence: "
        f"{low_conf_wrong_count}\n"
    )


# ============================================================
# FINAL CONSOLE OUTPUT
# ============================================================

print()
print("=" * 70)
print("DIAGNOSTIC COMPLETE")
print("=" * 70)

print(
    f"Test samples       : {total}"
)

print(
    f"Top-1 Accuracy     : "
    f"{top1_accuracy * 100:.2f}%"
)

print(
    f"Top-2 Accuracy     : "
    f"{top2_accuracy * 100:.2f}%"
)

print(
    f"Top-3 Accuracy     : "
    f"{top3_accuracy * 100:.2f}%"
)

print(
    f"Mean confidence    : "
    f"{results_df['confidence'].mean():.4f}"
)

print(
    f"Incorrect samples  : "
    f"{len(incorrect)}"
)

print()
print("TOP CONFUSION PAIRS")
print("-" * 70)

for (
    actual,
    predicted,
), count in (
    confusions.most_common(15)
):

    print(
        f"{actual} -> "
        f"{predicted}: "
        f"{count}"
    )

print()
print("OUTPUT FILES")
print("-" * 70)

print(
    f"1. {DIAGNOSTIC_CSV}"
)

print(
    f"2. {TOP3_CSV}"
)

print(
    f"3. {CONFIDENCE_CSV}"
)

print(
    f"4. {SUMMARY_TXT}"
)

print()
print(
    "STATUS: PASS"
)

print("=" * 70)