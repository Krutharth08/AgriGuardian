from pathlib import Path
import hashlib
import shutil
import pandas as pd
from PIL import Image


# ============================================================
# AGRIGUARDIAN V2 DATASET BUILDER
# ============================================================

ROOT = Path(__file__).resolve().parents[3]

SOURCE_MANIFEST = (
    ROOT
    / "datasets"
    / "processed"
    / "agri_guardian"
    / "manifest.csv"
)

ONTOLOGY = (
    ROOT
    / "datasets"
    / "metadata"
    / "agriguardian_v2_ontology.csv"
)

OUT = (
    ROOT
    / "datasets"
    / "processed"
    / "agri_guardian_v2"
)

AUDIT_DIR = OUT / "audits"

OUT.mkdir(parents=True, exist_ok=True)
AUDIT_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# CONFIG
# ============================================================

RANDOM_SEED = 42

# Minimum production support was established by ontology audit.
PRODUCTION_MIN = 15


# ============================================================
# LOAD
# ============================================================

if not SOURCE_MANIFEST.exists():
    raise FileNotFoundError(SOURCE_MANIFEST)

if not ONTOLOGY.exists():
    raise FileNotFoundError(ONTOLOGY)

df = pd.read_csv(SOURCE_MANIFEST)
ontology = pd.read_csv(ONTOLOGY)


# ============================================================
# BASIC VALIDATION
# ============================================================

required_manifest = {
    "source",
    "image_path",
    "image_file",
    "sha256",
    "crop",
    "normalized_label",
    "category",
}

missing = required_manifest - set(df.columns)

if missing:
    raise RuntimeError(
        f"Manifest missing columns: {sorted(missing)}"
    )


# ============================================================
# HELPERS
# ============================================================

def split_conditions(label):
    return [
        x.strip()
        for x in str(label).split(";")
        if x.strip()
    ]


def canonical_condition(label):
    condition_map = {
        "Aphids": "Aphid",
        "Spider Mites": "Mites",
    }

    return condition_map.get(label, label)


def canonical_crop(crop):
    crop_map = {
        "Chili": "Chilli",
        "Paddy": "Rice",
        "Pea": "Peas",
        "Gram": "Chickpea",
        "Green gram": "Moong",
        "Arhar": "Pigeon Pea",
        "Red gram": "Pigeon Pea",
        "Kidney bean": "Bean",
        "Broad bean": "Bean",
        "Okra": "Bhindi",
    }

    return crop_map.get(crop, crop)


# ============================================================
# NORMALIZE
# ============================================================

df["canonical_crop"] = df["crop"].map(canonical_crop)

df["conditions"] = df[
    "normalized_label"
].map(split_conditions)

df["canonical_conditions"] = df[
    "conditions"
].map(
    lambda labels: [
        canonical_condition(x)
        for x in labels
    ]
)

df["is_multilabel"] = df[
    "canonical_conditions"
].map(len) > 1


# ============================================================
# PRODUCTION CONDITIONS
# ============================================================

production_ontology = ontology[
    ontology["eligibility"] == "production"
].copy()

production_conditions = set(
    production_ontology[
        production_ontology["training_role"]
        == "condition_classifier"
    ]["canonical_condition"]
)

health_condition = "Healthy"


# ============================================================
# IMAGE VALIDATION
# ============================================================

print()
print("=" * 70)
print("VALIDATING SOURCE IMAGES")
print("=" * 70)

valid_records = []
invalid_records = []

for idx, row in df.iterrows():

    path = Path(row["image_path"])

    if not path.exists():

        invalid_records.append({
            "index": idx,
            "image_path": str(path),
            "reason": "missing_file",
        })

        continue

    try:

        with Image.open(path) as img:

            img.verify()

        # Re-open to ensure actual decoding works.
        with Image.open(path) as img:

            img.convert("RGB")

        valid_records.append(idx)

    except Exception as exc:

        invalid_records.append({
            "index": idx,
            "image_path": str(path),
            "reason": f"invalid_image:{exc}",
        })


print(f"Total source records : {len(df)}")
print(f"Valid images         : {len(valid_records)}")
print(f"Invalid images       : {len(invalid_records)}")


if invalid_records:

    invalid_df = pd.DataFrame(invalid_records)

    invalid_df.to_csv(
        AUDIT_DIR / "invalid_images.csv",
        index=False
    )

    raise RuntimeError(
        f"{len(invalid_records)} invalid images found. "
        f"Fix audit before training."
    )


df = df.loc[valid_records].reset_index(drop=True)


# ============================================================
# GLOBAL SHA256 GROUPING
# ============================================================

print()
print("=" * 70)
print("CHECKING GLOBAL DUPLICATE GROUPS")
print("=" * 70)

df["sha256"] = (
    df["sha256"]
    .fillna("")
    .astype(str)
    .str.strip()
)

if (df["sha256"] == "").any():

    raise RuntimeError(
        "Missing SHA256 values detected."
    )

group_sizes = (
    df.groupby("sha256")
    .size()
)

duplicate_groups = group_sizes[
    group_sizes > 1
]

print(
    f"Unique SHA256 groups : "
    f"{df['sha256'].nunique()}"
)

print(
    f"Duplicate groups     : "
    f"{len(duplicate_groups)}"
)

print(
    f"Records in duplicates: "
    f"{int(duplicate_groups.sum())}"
)


# ============================================================
# HEALTH GATE DATA
# ============================================================
#
# Healthy vs Unhealthy.
#
# Multi-condition records are considered Unhealthy unless
# they contain Healthy plus another condition. Those ambiguous
# records are excluded from the health-gate training set.
# ============================================================

health_rows = []

for _, row in df.iterrows():

    labels = row["canonical_conditions"]

    if len(labels) == 1:

        if labels[0] == "Healthy":

            health_rows.append({
                "source": row["source"],
                "image_path": row["image_path"],
                "image_file": row["image_file"],
                "sha256": row["sha256"],
                "crop": row["canonical_crop"],
                "condition": "Healthy",
                "health_label": "Healthy",
                "original_label": row["normalized_label"],
            })

        else:

            health_rows.append({
                "source": row["source"],
                "image_path": row["image_path"],
                "image_file": row["image_file"],
                "sha256": row["sha256"],
                "crop": row["canonical_crop"],
                "condition": labels[0],
                "health_label": "Unhealthy",
                "original_label": row["normalized_label"],
            })

    else:

        # Ambiguous Healthy + condition combinations are excluded.
        if "Healthy" not in labels:

            health_rows.append({
                "source": row["source"],
                "image_path": row["image_path"],
                "image_file": row["image_file"],
                "sha256": row["sha256"],
                "crop": row["canonical_crop"],
                "condition": ";".join(labels),
                "health_label": "Unhealthy",
                "original_label": row["normalized_label"],
            })


health_df = pd.DataFrame(health_rows)


# ============================================================
# CONDITION CLASSIFIER DATA
# ============================================================
#
# Only:
#   - single-condition
#   - production condition
#
# No multi-label records.
# No research classes.
# No insufficient classes.
# ============================================================

condition_rows = []

for _, row in df.iterrows():

    labels = row["canonical_conditions"]

    if len(labels) != 1:
        continue

    condition = labels[0]

    if condition not in production_conditions:
        continue

    if condition == "Healthy":
        continue

    condition_rows.append({
        "source": row["source"],
        "image_path": row["image_path"],
        "image_file": row["image_file"],
        "sha256": row["sha256"],
        "crop": row["canonical_crop"],
        "condition": condition,
        "category": row["category"],
        "original_label": row["normalized_label"],
    })


condition_df = pd.DataFrame(
    condition_rows
)


# ============================================================
# MULTI-LABEL DATA
# ============================================================
#
# Keep multi-condition examples.
#
# Conditions with insufficient standalone data are retained
# here because they can still provide useful multi-label
# supervision.
# ============================================================

multilabel_rows = []

for _, row in df.iterrows():

    labels = row["canonical_conditions"]

    if len(labels) <= 1:
        continue

    # Do not use ambiguous Healthy combinations.
    if "Healthy" in labels:
        continue

    multilabel_rows.append({
        "source": row["source"],
        "image_path": row["image_path"],
        "image_file": row["image_file"],
        "sha256": row["sha256"],
        "crop": row["canonical_crop"],
        "conditions": ";".join(labels),
        "condition_count": len(labels),
        "original_label": row["normalized_label"],
    })


multilabel_df = pd.DataFrame(
    multilabel_rows
)


# ============================================================
# GROUP-AWARE SPLIT
# ============================================================
#
# We split SHA256 groups, NEVER individual images.
#
# Approximate:
#   70% train
#   15% validation
#   15% test
#
# For each dataset independently.
# ============================================================

import random


def group_split(
    data,
    label_column,
    seed=42,
):

    if len(data) == 0:
        return data.copy(), data.copy(), data.copy()

    rng = random.Random(seed)

    groups = {}

    for _, row in data.iterrows():

        groups.setdefault(
            row["sha256"],
            []
        ).append(row)

    group_items = list(groups.items())

    rng.shuffle(group_items)

    # --------------------------------------------------------
    # Stratified greedy assignment.
    # --------------------------------------------------------

    label_totals = (
        data[label_column]
        .value_counts()
        .to_dict()
    )

    target_train = {
        label: count * 0.70
        for label, count in label_totals.items()
    }

    target_val = {
        label: count * 0.15
        for label, count in label_totals.items()
    }

    train_groups = []
    val_groups = []
    test_groups = []

    train_counts = {}
    val_counts = {}
    test_counts = {}

    def score(
        group_rows,
        destination_counts,
        target_counts,
    ):

        score_value = 0.0

        for row in group_rows:

            label = row[label_column]

            current = destination_counts.get(
                label,
                0
            )

            target = target_counts.get(
                label,
                0
            )

            if target > 0:

                score_value += (
                    current / target
                )

        return score_value

    for sha, group_rows in group_items:

        candidates = [
            (
                "train",
                score(
                    group_rows,
                    train_counts,
                    target_train,
                ),
            ),
            (
                "val",
                score(
                    group_rows,
                    val_counts,
                    target_val,
                ),
            ),
            (
                "test",
                score(
                    group_rows,
                    test_counts,
                    {
                        k: v * 0.15
                        for k, v in label_totals.items()
                    },
                ),
            ),
        ]

        # Prefer train for early balancing.
        candidates.sort(
            key=lambda x: x[1]
        )

        destination = candidates[0][0]

        if destination == "train":

            train_groups.append(
                (sha, group_rows)
            )

            for row in group_rows:

                label = row[label_column]

                train_counts[label] = (
                    train_counts.get(label, 0) + 1
                )

        elif destination == "val":

            val_groups.append(
                (sha, group_rows)
            )

            for row in group_rows:

                label = row[label_column]

                val_counts[label] = (
                    val_counts.get(label, 0) + 1
                )

        else:

            test_groups.append(
                (sha, group_rows)
            )

            for row in group_rows:

                label = row[label_column]

                test_counts[label] = (
                    test_counts.get(label, 0) + 1
                )

    def flatten(group_list):

        rows = []

        for _, group_rows in group_list:
            rows.extend(group_rows)

        if not rows:
            return pd.DataFrame(
                columns=data.columns
            )

        return pd.DataFrame(rows)

    train = flatten(train_groups)
    val = flatten(val_groups)
    test = flatten(test_groups)

    return train, val, test


# ============================================================
# SPLIT DATASETS
# ============================================================

print()
print("=" * 70)
print("CREATING GROUP-AWARE SPLITS")
print("=" * 70)


health_train, health_val, health_test = group_split(
    health_df,
    "health_label",
    RANDOM_SEED,
)


condition_train, condition_val, condition_test = group_split(
    condition_df,
    "condition",
    RANDOM_SEED,
)


multilabel_train, multilabel_val, multilabel_test = group_split(
    multilabel_df,
    "conditions",
    RANDOM_SEED,
)


# ============================================================
# SAVE DATASET FILES
# ============================================================

def save_dataset(
    name,
    train,
    val,
    test,
):

    directory = OUT / name
    directory.mkdir(
        parents=True,
        exist_ok=True
    )

    train.to_csv(
        directory / "train.csv",
        index=False
    )

    val.to_csv(
        directory / "validation.csv",
        index=False
    )

    test.to_csv(
        directory / "test.csv",
        index=False
    )

    # Combined manifest.
    combined = pd.concat(
        [
            train.assign(split="train"),
            val.assign(split="validation"),
            test.assign(split="test"),
        ],
        ignore_index=True
    )

    combined.to_csv(
        directory / "manifest.csv",
        index=False
    )


save_dataset(
    "health_gate",
    health_train,
    health_val,
    health_test,
)

save_dataset(
    "condition_classifier",
    condition_train,
    condition_val,
    condition_test,
)

save_dataset(
    "multilabel",
    multilabel_train,
    multilabel_val,
    multilabel_test,
)


# ============================================================
# LEAKAGE VALIDATION
# ============================================================

def validate_leakage(
    name,
    train,
    val,
    test,
):

    train_hash = set(train["sha256"])
    val_hash = set(val["sha256"])
    test_hash = set(test["sha256"])

    train_val = train_hash & val_hash
    train_test = train_hash & test_hash
    val_test = val_hash & test_hash

    print()
    print(name)

    print(
        f"  train={len(train)} "
        f"val={len(val)} "
        f"test={len(test)}"
    )

    print(
        f"  train/val leakage  : "
        f"{len(train_val)}"
    )

    print(
        f"  train/test leakage : "
        f"{len(train_test)}"
    )

    print(
        f"  val/test leakage   : "
        f"{len(val_test)}"
    )

    if (
        train_val
        or train_test
        or val_test
    ):

        raise RuntimeError(
            f"LEAKAGE DETECTED in {name}"
        )

    return {
        "train": len(train_hash),
        "validation": len(val_hash),
        "test": len(test_hash),
    }


health_groups = validate_leakage(
    "HEALTH GATE",
    health_train,
    health_val,
    health_test,
)

condition_groups = validate_leakage(
    "CONDITION CLASSIFIER",
    condition_train,
    condition_val,
    condition_test,
)

multilabel_groups = validate_leakage(
    "MULTI-LABEL",
    multilabel_train,
    multilabel_val,
    multilabel_test,
)


# ============================================================
# CLASS VALIDATION
# ============================================================

def validate_classes(
    name,
    train,
    val,
    test,
    label_column,
):

    train_classes = set(
        train[label_column]
    )

    val_classes = set(
        val[label_column]
    )

    test_classes = set(
        test[label_column]
    )

    missing_val = (
        train_classes - val_classes
    )

    missing_test = (
        train_classes - test_classes
    )

    print()
    print(f"{name} CLASS COVERAGE")

    print(
        f"  train classes: {len(train_classes)}"
    )

    print(
        f"  val classes  : {len(val_classes)}"
    )

    print(
        f"  test classes : {len(test_classes)}"
    )

    if missing_val:
        print(
            "  WARNING: classes absent from validation:"
        )
        print(
            sorted(missing_val)
        )

    if missing_test:
        print(
            "  WARNING: classes absent from test:"
        )
        print(
            sorted(missing_test)
        )


validate_classes(
    "HEALTH GATE",
    health_train,
    health_val,
    health_test,
    "health_label",
)

validate_classes(
    "CONDITION CLASSIFIER",
    condition_train,
    condition_val,
    condition_test,
    "condition",
)


# ============================================================
# DATASET AUDIT
# ============================================================

audit_path = (
    AUDIT_DIR
    / "v2_dataset_audit.txt"
)

with open(
    audit_path,
    "w",
    encoding="utf-8"
) as f:

    f.write(
        "AGRIGUARDIAN V2 DATASET AUDIT\n"
    )

    f.write("=" * 80 + "\n\n")

    f.write(
        f"Source manifest records: "
        f"{len(df)}\n"
    )

    f.write(
        f"Health gate records: "
        f"{len(health_df)}\n"
    )

    f.write(
        f"Condition classifier records: "
        f"{len(condition_df)}\n"
    )

    f.write(
        f"Multi-label records: "
        f"{len(multilabel_df)}\n\n"
    )

    f.write(
        "HEALTH GATE\n"
    )

    f.write("-" * 80 + "\n")

    f.write(
        f"Train: {len(health_train)}\n"
    )

    f.write(
        f"Validation: {len(health_val)}\n"
    )

    f.write(
        f"Test: {len(health_test)}\n"
    )

    f.write(
        f"Train groups: {health_groups['train']}\n"
    )

    f.write(
        f"Validation groups: "
        f"{health_groups['validation']}\n"
    )

    f.write(
        f"Test groups: "
        f"{health_groups['test']}\n\n"
    )

    f.write(
        "CONDITION CLASSIFIER\n"
    )

    f.write("-" * 80 + "\n")

    f.write(
        f"Train: {len(condition_train)}\n"
    )

    f.write(
        f"Validation: {len(condition_val)}\n"
    )

    f.write(
        f"Test: {len(condition_test)}\n"
    )

    f.write(
        f"Train groups: {condition_groups['train']}\n"
    )

    f.write(
        f"Validation groups: "
        f"{condition_groups['validation']}\n"
    )

    f.write(
        f"Test groups: "
        f"{condition_groups['test']}\n\n"
    )

    f.write(
        "MULTI-LABEL\n"
    )

    f.write("-" * 80 + "\n")

    f.write(
        f"Train: {len(multilabel_train)}\n"
    )

    f.write(
        f"Validation: {len(multilabel_val)}\n"
    )

    f.write(
        f"Test: {len(multilabel_test)}\n\n"
    )

    f.write(
        "STATUS: DATASET BUILD COMPLETE\n"
    )


# ============================================================
# FINAL
# ============================================================

print()
print("=" * 70)
print("AGRIGUARDIAN V2 DATASET BUILD COMPLETE")
print("=" * 70)

print(
    f"Health gate        : "
    f"{len(health_df)}"
)

print(
    f"Condition model    : "
    f"{len(condition_df)}"
)

print(
    f"Multi-label model  : "
    f"{len(multilabel_df)}"
)

print()
print(
    f"Audit: {audit_path}"
)

print()
print(
    "STATUS: PASS — ZERO CROSS-SPLIT SHA256 LEAKAGE"
)

print("=" * 70)