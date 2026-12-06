from __future__ import annotations

import csv
import hashlib
import random
from collections import Counter, defaultdict
from pathlib import Path


# ============================================================
# PATHS
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DIGITAL_GREEN_DIR = (
    PROJECT_ROOT
    / "datasets"
    / "raw"
    / "digital_green"
)

DIGITAL_GREEN_IMAGES_DIR = (
    DIGITAL_GREEN_DIR
    / "images"
)

ICAR_DIR = (
    PROJECT_ROOT
    / "datasets"
    / "raw"
    / "icAR"
)

DIGITAL_GREEN_TAXONOMY = (
    PROJECT_ROOT
    / "datasets"
    / "metadata"
    / "diagnosis_taxonomy.csv"
)

ICAR_TAXONOMY = (
    PROJECT_ROOT
    / "datasets"
    / "metadata"
    / "icar_taxonomy.csv"
)

OUTPUT_DIR = (
    PROJECT_ROOT
    / "datasets"
    / "processed"
    / "agri_guardian"
)

MANIFEST_PATH = OUTPUT_DIR / "manifest.csv"
TRAIN_PATH = OUTPUT_DIR / "train.csv"
VALIDATION_PATH = OUTPUT_DIR / "validation.csv"
TEST_PATH = OUTPUT_DIR / "test.csv"
AUDIT_PATH = OUTPUT_DIR / "curation_audit.txt"

IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}

RANDOM_SEED = 42


# ============================================================
# FILE HASH
# ============================================================

def sha256_file(path: Path) -> str:

    sha = hashlib.sha256()

    with path.open("rb") as file:

        while True:

            chunk = file.read(1024 * 1024)

            if not chunk:
                break

            sha.update(chunk)

    return sha.hexdigest()


# ============================================================
# DIGITAL GREEN TAXONOMY
# ============================================================

def load_digital_green_taxonomy() -> dict:

    taxonomy = {}

    with DIGITAL_GREEN_TAXONOMY.open(
        "r",
        encoding="utf-8-sig",
        newline="",
    ) as file:

        reader = csv.DictReader(file)

        expected = {
            "original_diagnosis",
            "normalized_label",
            "category",
        }

        actual = set(
            reader.fieldnames or []
        )

        missing = expected - actual

        if missing:

            raise ValueError(
                "Digital Green taxonomy is missing columns: "
                + ", ".join(sorted(missing))
            )

        for row in reader:

            original = (
                row["original_diagnosis"]
                .strip()
            )

            taxonomy[original] = {
                "normalized_label": (
                    row["normalized_label"]
                    .strip()
                ),
                "category": (
                    row["category"]
                    .strip()
                ),
            }

    return taxonomy


# ============================================================
# ICAR TAXONOMY
# ============================================================

def load_icar_taxonomy() -> dict:

    taxonomy = {}

    with ICAR_TAXONOMY.open(
        "r",
        encoding="utf-8-sig",
        newline="",
    ) as file:

        reader = csv.DictReader(file)

        expected = {
            "original_label",
            "normalized_label",
            "category",
            "crop",
        }

        actual = set(
            reader.fieldnames or []
        )

        missing = expected - actual

        if missing:

            raise ValueError(
                "ICAR taxonomy is missing columns: "
                + ", ".join(sorted(missing))
            )

        for row in reader:

            original = (
                row["original_label"]
                .strip()
            )

            taxonomy[original] = {
                "normalized_label": (
                    row["normalized_label"]
                    .strip()
                ),
                "category": (
                    row["category"]
                    .strip()
                ),
                "crop": (
                    row["crop"]
                    .strip()
                ),
            }

    return taxonomy


# ============================================================
# DIAGNOSIS PARSER
# ============================================================

def split_diagnoses(value: str) -> list[str]:

    if not value:
        return []

    return [
        item.strip()
        for item in value.split(";")
        if item.strip()
    ]


def primary_category(
    categories: list[str],
) -> str:

    unique = sorted(
        set(categories)
    )

    if len(unique) == 1:

        return unique[0]

    return "Multi-condition"


# ============================================================
# DIGITAL GREEN IMAGE PATH NORMALIZATION
# ============================================================

def resolve_digital_green_image(
    image_file: str,
) -> tuple[str, Path]:

    """
    Handles all expected Digital Green annotation forms.

    Examples:

        00195.jpg
        images/00195.jpg
        images\\00195.jpg
    """

    raw = image_file.strip()

    normalized = raw.replace(
        "\\",
        "/",
    )

    while normalized.startswith("./"):

        normalized = normalized[2:]

    if normalized.startswith("images/"):

        relative_name = normalized[
            len("images/"):
        ]

    else:

        relative_name = normalized

    relative_name = relative_name.lstrip(
        "/"
    )

    path = (
        DIGITAL_GREEN_IMAGES_DIR
        / Path(relative_name)
    )

    return (
        relative_name,
        path,
    )


# ============================================================
# DIGITAL GREEN CURATION
# ============================================================

def curate_digital_green(
    taxonomy: dict,
) -> list[dict]:

    annotation_path = (
        DIGITAL_GREEN_DIR
        / "annotations.csv"
    )

    if not annotation_path.exists():

        raise FileNotFoundError(
            f"Missing Digital Green annotations: "
            f"{annotation_path}"
        )

    if not DIGITAL_GREEN_IMAGES_DIR.exists():

        raise FileNotFoundError(
            f"Missing Digital Green images directory: "
            f"{DIGITAL_GREEN_IMAGES_DIR}"
        )

    rows_by_image = defaultdict(list)

    with annotation_path.open(
        "r",
        encoding="utf-8-sig",
        newline="",
    ) as file:

        reader = csv.DictReader(file)

        expected = {
            "image_file",
            "crop",
            "diagnosis",
            "details",
            "country",
            "state",
        }

        actual = set(
            reader.fieldnames or []
        )

        missing = expected - actual

        if missing:

            raise ValueError(
                "Digital Green annotations.csv "
                "is missing columns: "
                + ", ".join(sorted(missing))
            )

        for row in reader:

            country = (
                row["country"]
                .strip()
                .lower()
            )

            # India-only policy.
            if country != "india":
                continue

            original_path = (
                row["image_file"]
                .strip()
            )

            relative_name, image_path = (
                resolve_digital_green_image(
                    original_path
                )
            )

            rows_by_image[
                relative_name
            ].append(
                row
            )

    records = []

    missing_images = []

    for relative_name, rows in (
        rows_by_image.items()
    ):

        image_path = (
            DIGITAL_GREEN_IMAGES_DIR
            / relative_name
        )

        if not image_path.exists():

            missing_images.append(
                str(image_path)
            )

            continue

        diagnoses_original = []
        normalized_labels = []
        categories = []

        crops = []
        states = []
        details = []

        for row in rows:

            crop = row["crop"].strip()
            state = row["state"].strip()
            diagnosis = (
                row["diagnosis"]
                .strip()
            )
            detail = (
                row["details"]
                .strip()
            )

            if crop:
                crops.append(crop)

            if state:
                states.append(state)

            if detail:
                details.append(detail)

            atomic = split_diagnoses(
                diagnosis
            )

            for diagnosis_name in atomic:

                diagnoses_original.append(
                    diagnosis_name
                )

                mapped = taxonomy.get(
                    diagnosis_name
                )

                if mapped is None:

                    raise ValueError(
                        "Digital Green diagnosis "
                        "not found in taxonomy: "
                        f"{diagnosis_name}"
                    )

                normalized_labels.append(
                    mapped[
                        "normalized_label"
                    ]
                )

                categories.append(
                    mapped["category"]
                )

        if not normalized_labels:

            raise ValueError(
                "No diagnosis found for image: "
                f"{relative_name}"
            )

        records.append(
            {
                "source": "DigitalGreen",
                "image_path": str(
                    image_path.relative_to(
                        PROJECT_ROOT
                    )
                ),
                "image_file": Path(
                    relative_name
                ).name,
                "sha256": sha256_file(
                    image_path
                ),
                "crop": (
                    sorted(set(crops))[0]
                    if crops
                    else ""
                ),
                "state": (
                    sorted(set(states))[0]
                    if states
                    else ""
                ),
                "original_label": "; ".join(
                    sorted(
                        set(
                            diagnoses_original
                        )
                    )
                ),
                "normalized_label": "; ".join(
                    sorted(
                        set(
                            normalized_labels
                        )
                    )
                ),
                "category": "; ".join(
                    sorted(
                        set(categories)
                    )
                ),
                "primary_category": (
                    primary_category(
                        categories
                    )
                ),
                "details": " | ".join(
                    sorted(
                        set(details)
                    )
                ),
            }
        )

    if missing_images:

        preview = "\n".join(
            missing_images[:10]
        )

        raise FileNotFoundError(
            "Digital Green image files are missing.\n"
            f"Missing count: {len(missing_images)}\n"
            "First missing files:\n"
            f"{preview}"
        )

    return records


# ============================================================
# ICAR CURATION
# ============================================================

def curate_icar(
    taxonomy: dict,
) -> list[dict]:

    if not ICAR_DIR.exists():
        raise FileNotFoundError(
            f"Missing ICAR directory: {ICAR_DIR}"
        )

    records = []

    for crop_dir in sorted(ICAR_DIR.iterdir()):

        if not crop_dir.is_dir():
            continue

        crop_name = crop_dir.name

        for category_dir in sorted(crop_dir.iterdir()):

            if not category_dir.is_dir():
                continue

            # ------------------------------------------------
            # Special ICAR structure:
            #
            # Maize/Healthy/*.jpg
            # Rice/Healthy/*.jpg
            #
            # Healthy images are directly inside the
            # Healthy directory and have no class folder.
            # ------------------------------------------------
            if category_dir.name == "Healthy":

                original_label = "Healthy"

                if original_label not in taxonomy:
                    raise ValueError(
                        "ICAR taxonomy is missing "
                        "'Healthy'."
                    )

                mapped = taxonomy[
                    original_label
                ]

                expected_crop = mapped["crop"]

                if (
                    expected_crop != "Maize|Rice"
                    and expected_crop != crop_name
                ):
                    raise ValueError(
                        "ICAR Healthy crop mismatch: "
                        f"taxonomy expects "
                        f"{expected_crop}, "
                        f"found under {crop_name}"
                    )

                for image_path in sorted(
                    category_dir.iterdir()
                ):

                    if not image_path.is_file():
                        continue

                    if (
                        image_path.suffix.lower()
                        not in IMAGE_EXTENSIONS
                    ):
                        continue

                    records.append(
                        {
                            "source": "ICAR",
                            "image_path": str(
                                image_path.relative_to(
                                    PROJECT_ROOT
                                )
                            ),
                            "image_file": image_path.name,
                            "sha256": sha256_file(
                                image_path
                            ),
                            "crop": crop_name,
                            "state": "",
                            "original_label": original_label,
                            "normalized_label": (
                                mapped["normalized_label"]
                            ),
                            "category": mapped["category"],
                            "primary_category": (
                                mapped["category"]
                            ),
                            "details": "",
                        }
                    )

                continue

            # ------------------------------------------------
            # Disease / Insect-pests structure:
            #
            # Crop/
            #   Disease/
            #       class_folder/
            #           images
            #
            #   Insect-pests/
            #       class_folder/
            #           images
            # ------------------------------------------------

            for class_dir in sorted(
                category_dir.iterdir()
            ):

                if not class_dir.is_dir():
                    continue

                original_label = class_dir.name

                if original_label not in taxonomy:
                    raise ValueError(
                        "ICAR folder is not "
                        "present in taxonomy: "
                        f"{original_label}"
                    )

                mapped = taxonomy[
                    original_label
                ]

                expected_crop = mapped["crop"]

                if (
                    expected_crop != "Maize|Rice"
                    and expected_crop != crop_name
                ):
                    raise ValueError(
                        "ICAR crop mismatch: "
                        f"{original_label} "
                        f"expects {expected_crop}, "
                        f"found under {crop_name}"
                    )

                for image_path in sorted(
                    class_dir.rglob("*")
                ):

                    if not image_path.is_file():
                        continue

                    if (
                        image_path.suffix.lower()
                        not in IMAGE_EXTENSIONS
                    ):
                        continue

                    category = mapped["category"]

                    records.append(
                        {
                            "source": "ICAR",
                            "image_path": str(
                                image_path.relative_to(
                                    PROJECT_ROOT
                                )
                            ),
                            "image_file": image_path.name,
                            "sha256": sha256_file(
                                image_path
                            ),
                            "crop": crop_name,
                            "state": "",
                            "original_label": (
                                original_label
                            ),
                            "normalized_label": (
                                mapped["normalized_label"]
                            ),
                            "category": category,
                            "primary_category": category,
                            "details": "",
                        }
                    )

    return records

# ============================================================
# DUPLICATE GROUPS
# ============================================================

def assign_duplicate_groups(
    records: list[dict],
) -> None:

    by_hash = defaultdict(list)

    for index, record in enumerate(
        records
    ):

        by_hash[
            record["sha256"]
        ].append(index)

    counter = 0

    for sha256, indices in (
        by_hash.items()
    ):

        if len(indices) > 1:

            counter += 1

            group_id = (
                f"DUP-{counter:04d}"
            )

            for index in indices:

                records[index][
                    "duplicate_group"
                ] = group_id

        else:

            records[
                indices[0]
            ][
                "duplicate_group"
            ] = ""


# ============================================================
# LEAKAGE-SAFE SPLIT
# ============================================================

def split_records(
    records: list[dict],
):

    groups = defaultdict(list)

    for record in records:

        group = (
            record["duplicate_group"]
        )

        if not group:

            group = (
                "UNIQUE-"
                + record["sha256"]
            )

        groups[group].append(
            record
        )

    group_list = list(
        groups.values()
    )

    random.Random(
        RANDOM_SEED
    ).shuffle(
        group_list
    )

    total = len(records)

    train_target = (
        total * 0.70
    )

    validation_target = (
        total * 0.15
    )

    train = []
    validation = []
    test = []

    for group in group_list:

        if (
            len(train)
            < train_target
        ):

            train.extend(group)

        elif (
            len(validation)
            < validation_target
        ):

            validation.extend(
                group
            )

        else:

            test.extend(group)

    return (
        train,
        validation,
        test,
    )


# ============================================================
# CSV OUTPUT
# ============================================================

FIELDNAMES = [
    "source",
    "image_path",
    "image_file",
    "sha256",
    "duplicate_group",
    "crop",
    "state",
    "original_label",
    "normalized_label",
    "category",
    "primary_category",
    "details",
    "split",
]


def write_csv(
    path: Path,
    records: list[dict],
) -> None:

    with path.open(
        "w",
        encoding="utf-8",
        newline="",
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=FIELDNAMES,
        )

        writer.writeheader()

        for record in records:

            writer.writerow(
                {
                    field: record.get(
                        field,
                        "",
                    )
                    for field in FIELDNAMES
                }
            )


# ============================================================
# AUDIT
# ============================================================

def write_audit(
    records: list[dict],
    train: list[dict],
    validation: list[dict],
    test: list[dict],
) -> None:

    lines = []

    lines.append(
        "AgriGuardian Dataset Curation Audit"
    )

    lines.append(
        "=" * 60
    )

    lines.append("")

    lines.append(
        f"TOTAL RECORDS: {len(records)}"
    )

    lines.append("")

    lines.append(
        "SOURCE COUNTS"
    )

    lines.append(
        "-" * 30
    )

    source_counts = Counter(
        r["source"]
        for r in records
    )

    for name, count in sorted(
        source_counts.items()
    ):

        lines.append(
            f"{name}: {count}"
        )

    lines.append("")

    lines.append(
        "PRIMARY CATEGORY"
    )

    lines.append(
        "-" * 30
    )

    category_counts = Counter(
        r["primary_category"]
        for r in records
    )

    for name, count in sorted(
        category_counts.items()
    ):

        lines.append(
            f"{name}: {count}"
        )

    lines.append("")

    lines.append(
        "NORMALIZED LABEL COUNTS"
    )

    lines.append(
        "-" * 30
    )

    label_counts = Counter()

    for record in records:

        for label in split_diagnoses(
            record[
                "normalized_label"
            ]
        ):

            label_counts[label] += 1

    for label, count in sorted(
        label_counts.items(),
        key=lambda item: (
            -item[1],
            item[0].lower(),
        ),
    ):

        lines.append(
            f"{label}: {count}"
        )

    lines.append("")

    lines.append(
        "SPLIT COUNTS"
    )

    lines.append(
        "-" * 30
    )

    lines.append(
        f"Train: {len(train)}"
    )

    lines.append(
        f"Validation: {len(validation)}"
    )

    lines.append(
        f"Test: {len(test)}"
    )

    lines.append("")

    duplicate_groups = {
        r["duplicate_group"]
        for r in records
        if r["duplicate_group"]
    }

    lines.append(
        f"Duplicate groups: "
        f"{len(duplicate_groups)}"
    )

    train_hashes = {
        r["sha256"]
        for r in train
    }

    validation_hashes = {
        r["sha256"]
        for r in validation
    }

    test_hashes = {
        r["sha256"]
        for r in test
    }

    lines.append(
        "Train/Validation SHA-256 overlap: "
        f"{len(train_hashes & validation_hashes)}"
    )

    lines.append(
        "Train/Test SHA-256 overlap: "
        f"{len(train_hashes & test_hashes)}"
    )

    lines.append(
        "Validation/Test SHA-256 overlap: "
        f"{len(validation_hashes & test_hashes)}"
    )

    lines.append("")

    lines.append(
        "Digital Green policy: India-only."
    )

    lines.append(
        "Raw datasets were not modified."
    )

    lines.append(
        "ICAR labels were normalized using "
        "icar_taxonomy.csv."
    )

    lines.append(
        "Duplicate images remain in the source "
        "datasets but are grouped during splitting."
    )

    with AUDIT_PATH.open(
        "w",
        encoding="utf-8",
    ) as file:

        file.write(
            "\n".join(lines)
        )


# ============================================================
# MAIN
# ============================================================

def main():

    print("")
    print("=" * 60)
    print(" AGRIGUARDIAN DATASET CURATION")
    print("=" * 60)
    print("")

    # --------------------------------------------------------
    # Validate required files first.
    # --------------------------------------------------------

    required_paths = [
        DIGITAL_GREEN_TAXONOMY,
        ICAR_TAXONOMY,
        DIGITAL_GREEN_DIR,
        DIGITAL_GREEN_IMAGES_DIR,
        ICAR_DIR,
    ]

    for path in required_paths:

        if not path.exists():

            raise FileNotFoundError(
                f"Required path does not exist:\n{path}"
            )

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    # --------------------------------------------------------
    # Load taxonomies.
    # --------------------------------------------------------

    print(
        "[1/7] Loading Digital Green taxonomy..."
    )

    dg_taxonomy = (
        load_digital_green_taxonomy()
    )

    print(
        f"      Entries: {len(dg_taxonomy)}"
    )

    print(
        "[2/7] Loading ICAR taxonomy..."
    )

    icar_taxonomy = (
        load_icar_taxonomy()
    )

    print(
        f"      Entries: {len(icar_taxonomy)}"
    )

    # --------------------------------------------------------
    # Digital Green.
    # --------------------------------------------------------

    print(
        "[3/7] Curating Digital Green..."
    )

    dg_records = curate_digital_green(
        dg_taxonomy
    )

    print(
        f"      Records: {len(dg_records)}"
    )

    # --------------------------------------------------------
    # ICAR.
    # --------------------------------------------------------

    print(
        "[4/7] Curating ICAR..."
    )

    icar_records = curate_icar(
        icar_taxonomy
    )

    print(
        f"      Records: {len(icar_records)}"
    )

    # --------------------------------------------------------
    # Combine.
    # --------------------------------------------------------

    records = (
        dg_records
        + icar_records
    )

    print(
        f"      Combined: {len(records)}"
    )

    # --------------------------------------------------------
    # Duplicate grouping.
    # --------------------------------------------------------

    print(
        "[5/7] Grouping duplicate images..."
    )

    assign_duplicate_groups(
        records
    )

    duplicate_groups = {
        r["duplicate_group"]
        for r in records
        if r["duplicate_group"]
    }

    print(
        f"      Duplicate groups: "
        f"{len(duplicate_groups)}"
    )

    # --------------------------------------------------------
    # Split.
    # --------------------------------------------------------

    print(
        "[6/7] Creating leakage-safe split..."
    )

    train, validation, test = (
        split_records(records)
    )

    for record in train:
        record["split"] = "train"

    for record in validation:
        record["split"] = "validation"

    for record in test:
        record["split"] = "test"

    print(
        f"      Train: {len(train)}"
    )

    print(
        f"      Validation: {len(validation)}"
    )

    print(
        f"      Test: {len(test)}"
    )

    # --------------------------------------------------------
    # Output.
    # --------------------------------------------------------

    print(
        "[7/7] Writing curated dataset..."
    )

    write_csv(
        MANIFEST_PATH,
        records,
    )

    write_csv(
        TRAIN_PATH,
        train,
    )

    write_csv(
        VALIDATION_PATH,
        validation,
    )

    write_csv(
        TEST_PATH,
        test,
    )

    write_audit(
        records,
        train,
        validation,
        test,
    )

    print("")
    print("=" * 60)
    print(" CURATION COMPLETE")
    print("=" * 60)
    print("")

    print(
        f"Manifest:    {MANIFEST_PATH}"
    )

    print(
        f"Train:       {TRAIN_PATH}"
    )

    print(
        f"Validation:  {VALIDATION_PATH}"
    )

    print(
        f"Test:        {TEST_PATH}"
    )

    print(
        f"Audit:       {AUDIT_PATH}"
    )

    print("")


if __name__ == "__main__":
    main()