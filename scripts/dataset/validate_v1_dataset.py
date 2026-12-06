import csv
from collections import Counter
from pathlib import Path

# ============================================================
# AGRIGUARDIAN MODEL V1 DATASET VALIDATOR
# ============================================================

BASE_DIR = Path(
    r"datasets\processed\agri_guardian_v1"
)

MANIFEST_FILE = BASE_DIR / "v1_manifest.csv"
TRAIN_FILE = BASE_DIR / "v1_train.csv"
VAL_FILE = BASE_DIR / "v1_validation.csv"
TEST_FILE = BASE_DIR / "v1_test.csv"

REPORT_FILE = BASE_DIR / "v1_validation_report.txt"


# ============================================================
# HELPERS
# ============================================================

def read_csv(path):
    with open(
        path,
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as f:
        return list(csv.DictReader(f))


def resolve_image_path(row):
    """
    Resolve the image path stored in the curated manifest.

    The manifest may contain either:
      - absolute paths
      - paths relative to the project root
      - paths relative to datasets/processed/agri_guardian
    """

    raw = row.get(
        "image_path",
        ""
    ).strip()

    if not raw:
        return None

    raw_path = Path(raw)

    # Absolute path
    if raw_path.is_absolute():

        if raw_path.exists():
            return raw_path

        return None

    # Project-root relative path
    project_root = Path.cwd()

    candidate = (
        project_root / raw_path
    )

    if candidate.exists():
        return candidate

    # Curated dataset relative path
    candidate = (
        project_root
        / "datasets"
        / "processed"
        / "agri_guardian"
        / raw_path
    )

    if candidate.exists():
        return candidate

    # Filename-only fallback
    candidate = (
        project_root
        / "datasets"
        / "processed"
        / "agri_guardian"
        / "images"
        / raw_path.name
    )

    if candidate.exists():
        return candidate

    return None


def group_key(row):
    sha = row.get(
        "sha256",
        ""
    ).strip()

    if sha:
        return f"sha256:{sha}"

    return (
        "path:"
        + row.get(
            "image_path",
            ""
        ).strip()
    )


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 80)
    print("AGRIGUARDIAN MODEL V1 DATASET VALIDATION")
    print("=" * 80)

    errors = []
    warnings = []

    # --------------------------------------------------------
    # CHECK FILES
    # --------------------------------------------------------

    required_files = [
        MANIFEST_FILE,
        TRAIN_FILE,
        VAL_FILE,
        TEST_FILE,
    ]

    for file_path in required_files:

        if not file_path.exists():

            errors.append(
                f"Missing required file: {file_path}"
            )

    if errors:

        print("\nVALIDATION FAILED")

        for error in errors:
            print(f"ERROR: {error}")

        raise SystemExit(1)

    # --------------------------------------------------------
    # LOAD DATA
    # --------------------------------------------------------

    manifest = read_csv(
        MANIFEST_FILE
    )

    train = read_csv(
        TRAIN_FILE
    )

    validation = read_csv(
        VAL_FILE
    )

    test = read_csv(
        TEST_FILE
    )

    print(
        f"\nManifest records : "
        f"{len(manifest)}"
    )

    print(
        f"Train records    : "
        f"{len(train)}"
    )

    print(
        f"Validation records: "
        f"{len(validation)}"
    )

    print(
        f"Test records     : "
        f"{len(test)}"
    )

    # --------------------------------------------------------
    # BASIC COUNT CHECK
    # --------------------------------------------------------

    if (
        len(train)
        + len(validation)
        + len(test)
        != len(manifest)
    ):

        errors.append(
            "Train + validation + test "
            "does not equal manifest."
        )

    # --------------------------------------------------------
    # REQUIRED COLUMNS
    # --------------------------------------------------------

    required_columns = {
        "image_path",
        "normalized_label",
        "sha256",
        "split",
    }

    for name, rows in [
        ("manifest", manifest),
        ("train", train),
        ("validation", validation),
        ("test", test),
    ]:

        if not rows:
            errors.append(
                f"{name} dataset is empty."
            )
            continue

        missing = (
            required_columns
            - set(rows[0].keys())
        )

        if missing:

            errors.append(
                f"{name} is missing columns: "
                f"{sorted(missing)}"
            )

    # --------------------------------------------------------
    # SPLIT FIELD CHECK
    # --------------------------------------------------------

    expected_splits = {
        "train": "train",
        "validation": "validation",
        "test": "test",
    }

    for split_name, rows in [
        ("train", train),
        ("validation", validation),
        ("test", test),
    ]:

        for index, row in enumerate(rows):

            actual = row.get(
                "split",
                ""
            ).strip()

            if actual != split_name:

                errors.append(
                    f"{split_name}: row {index + 1} "
                    f"has split='{actual}'"
                )

    # --------------------------------------------------------
    # SINGLE-CONDITION CHECK
    # --------------------------------------------------------

    for name, rows in [
        ("manifest", manifest),
        ("train", train),
        ("validation", validation),
        ("test", test),
    ]:

        for index, row in enumerate(rows):

            label = row.get(
                "normalized_label",
                ""
            ).strip()

            if ";" in label:

                errors.append(
                    f"{name}: row {index + 1} "
                    f"contains multi-condition label: "
                    f"{label}"
                )

    # --------------------------------------------------------
    # IMAGE EXISTENCE CHECK
    # --------------------------------------------------------

    all_rows = (
        train
        + validation
        + test
    )

    missing_images = []

    for index, row in enumerate(all_rows):

        image_path = resolve_image_path(
            row
        )

        if image_path is None:

            missing_images.append(
                row.get(
                    "image_path",
                    ""
                )
            )

    if missing_images:

        errors.append(
            f"Missing image files: "
            f"{len(missing_images)}"
        )

    # --------------------------------------------------------
    # CLASS DISTRIBUTION
    # --------------------------------------------------------

    manifest_classes = Counter(
        row["normalized_label"].strip()
        for row in manifest
    )

    train_classes = Counter(
        row["normalized_label"].strip()
        for row in train
    )

    validation_classes = Counter(
        row["normalized_label"].strip()
        for row in validation
    )

    test_classes = Counter(
        row["normalized_label"].strip()
        for row in test
    )

    classes = sorted(
        manifest_classes.keys()
    )

    print(
        f"\nTOTAL CLASSES: "
        f"{len(classes)}"
    )

    print("\nCLASS DISTRIBUTION")

    print("-" * 80)

    print(
        f"{'CLASS':45}"
        f"{'TOTAL':>8}"
        f"{'TRAIN':>8}"
        f"{'VAL':>8}"
        f"{'TEST':>8}"
    )

    print("-" * 80)

    for label in classes:

        total = manifest_classes[label]
        tr = train_classes[label]
        va = validation_classes[label]
        te = test_classes[label]

        print(
            f"{label[:45]:45}"
            f"{total:8d}"
            f"{tr:8d}"
            f"{va:8d}"
            f"{te:8d}"
        )

        # For a valid evaluation split, every class should
        # ideally appear in validation and test.
        if va == 0:
            warnings.append(
                f"Class has zero validation images: "
                f"{label}"
            )

        if te == 0:
            warnings.append(
                f"Class has zero test images: "
                f"{label}"
            )

    # --------------------------------------------------------
    # GLOBAL SHA256 LEAKAGE
    # --------------------------------------------------------

    train_groups = {
        group_key(row)
        for row in train
    }

    validation_groups = {
        group_key(row)
        for row in validation
    }

    test_groups = {
        group_key(row)
        for row in test
    }

    train_validation_overlap = (
        train_groups
        & validation_groups
    )

    train_test_overlap = (
        train_groups
        & test_groups
    )

    validation_test_overlap = (
        validation_groups
        & test_groups
    )

    print("\nLEAKAGE CHECK")

    print("-" * 80)

    print(
        f"Train groups       : "
        f"{len(train_groups)}"
    )

    print(
        f"Validation groups  : "
        f"{len(validation_groups)}"
    )

    print(
        f"Test groups        : "
        f"{len(test_groups)}"
    )

    print(
        f"Train/Validation   : "
        f"{len(train_validation_overlap)}"
    )

    print(
        f"Train/Test         : "
        f"{len(train_test_overlap)}"
    )

    print(
        f"Validation/Test    : "
        f"{len(validation_test_overlap)}"
    )

    if train_validation_overlap:
        errors.append(
            "SHA256 leakage between train and validation."
        )

    if train_test_overlap:
        errors.append(
            "SHA256 leakage between train and test."
        )

    if validation_test_overlap:
        errors.append(
            "SHA256 leakage between validation and test."
        )

    # --------------------------------------------------------
    # DUPLICATE GROUP CHECK
    # --------------------------------------------------------

    global_group_counts = Counter(
        group_key(row)
        for row in manifest
    )

    duplicate_groups = {
        key: count
        for key, count
        in global_group_counts.items()
        if count > 1
    }

    print(
        f"\nDuplicate groups in V1: "
        f"{len(duplicate_groups)}"
    )

    # --------------------------------------------------------
    # MANIFEST / SPLIT IMAGE SET CHECK
    # --------------------------------------------------------

    manifest_paths = {
        row.get(
            "image_path",
            ""
        ).strip()
        for row in manifest
    }

    split_paths = {
        row.get(
            "image_path",
            ""
        ).strip()
        for row in all_rows
    }

    missing_from_splits = (
        manifest_paths
        - split_paths
    )

    unexpected_in_splits = (
        split_paths
        - manifest_paths
    )

    if missing_from_splits:

        errors.append(
            f"{len(missing_from_splits)} "
            "manifest images missing from splits."
        )

    if unexpected_in_splits:

        errors.append(
            f"{len(unexpected_in_splits)} "
            "unexpected images found in splits."
        )

    # --------------------------------------------------------
    # SHA256 UNIQUENESS CHECK
    # --------------------------------------------------------

    blank_sha256 = 0

    for row in manifest:

        sha = row.get(
            "sha256",
            ""
        ).strip()

        if not sha:
            blank_sha256 += 1

    if blank_sha256:

        warnings.append(
            f"{blank_sha256} records have blank SHA256."
        )

    # --------------------------------------------------------
    # REPORT
    # --------------------------------------------------------

    status = (
        "PASS"
        if not errors
        else "FAIL"
    )

    with open(
        REPORT_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        f.write(
            "AGRIGUARDIAN MODEL V1 DATASET "
            "VALIDATION REPORT\n"
        )

        f.write(
            "=" * 80 + "\n\n"
        )

        f.write(
            f"STATUS: {status}\n\n"
        )

        f.write(
            "RECORD COUNTS\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        f.write(
            f"Manifest: {len(manifest)}\n"
        )

        f.write(
            f"Train: {len(train)}\n"
        )

        f.write(
            f"Validation: {len(validation)}\n"
        )

        f.write(
            f"Test: {len(test)}\n\n"
        )

        f.write(
            "CLASS DISTRIBUTION\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        for label in classes:

            f.write(
                f"{label}: "
                f"total={manifest_classes[label]}, "
                f"train={train_classes[label]}, "
                f"validation={validation_classes[label]}, "
                f"test={test_classes[label]}\n"
            )

        f.write("\n")

        f.write(
            "LEAKAGE CHECK\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        f.write(
            f"Train/Validation: "
            f"{len(train_validation_overlap)}\n"
        )

        f.write(
            f"Train/Test: "
            f"{len(train_test_overlap)}\n"
        )

        f.write(
            f"Validation/Test: "
            f"{len(validation_test_overlap)}\n"
        )

        f.write("\n")

        f.write(
            "ERRORS\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        if errors:

            for error in errors:
                f.write(
                    f"- {error}\n"
                )

        else:

            f.write(
                "None\n"
            )

        f.write("\n")

        f.write(
            "WARNINGS\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        if warnings:

            for warning in warnings:
                f.write(
                    f"- {warning}\n"
                )

        else:

            f.write(
                "None\n"
            )

        f.write("\n")

        f.write(
            f"FINAL STATUS: {status}\n"
        )

    # --------------------------------------------------------
    # TERMINAL SUMMARY
    # --------------------------------------------------------

    print("\n" + "=" * 80)

    if errors:

        print(
            "VALIDATION STATUS: FAIL"
        )

        print(
            f"\nERROR COUNT: "
            f"{len(errors)}"
        )

        for error in errors:

            print(
                f"ERROR: {error}"
            )

    else:

        print(
            "VALIDATION STATUS: PASS"
        )

        print(
            "\nAll V1 dataset integrity checks passed."
        )

    if warnings:

        print(
            f"\nWARNINGS: "
            f"{len(warnings)}"
        )

        for warning in warnings:

            print(
                f"WARNING: {warning}"
            )

    else:

        print(
            "\nWARNINGS: 0"
        )

    print(
        f"\nValidation report:"
        f"\n{REPORT_FILE}"
    )

    print(
        "\n" + "=" * 80
    )

    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()