from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]

MANIFEST_PATH = (
    PROJECT_ROOT
    / "datasets"
    / "metadata"
    / "icar_image_manifest.csv"
)

OUTPUT_PATH = (
    PROJECT_ROOT
    / "datasets"
    / "metadata"
    / "icar_duplicate_report.csv"
)


def main() -> None:

    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(
            f"Manifest not found:\n{MANIFEST_PATH}\n\n"
            "Run audit_icar.py first."
        )

    hash_groups = defaultdict(list)

    with MANIFEST_PATH.open(
        "r",
        encoding="utf-8",
        newline="",
    ) as file:

        reader = csv.DictReader(file)

        for row in reader:

            file_hash = row["sha256"]

            if not file_hash:
                continue

            hash_groups[file_hash].append(row)

    duplicate_groups = {
        file_hash: rows
        for file_hash, rows in hash_groups.items()
        if len(rows) > 1
    }

    rows_for_report = []

    print("=" * 70)
    print("AGRIGUARDIAN - ICAR DUPLICATE ANALYSIS")
    print("=" * 70)

    print(
        f"Duplicate hash groups: "
        f"{len(duplicate_groups)}"
    )

    print()

    cross_class_duplicates = []
    cross_category_duplicates = []
    cross_crop_duplicates = []

    for group_number, (
        file_hash,
        rows,
    ) in enumerate(
        duplicate_groups.items(),
        start=1,
    ):

        crops = sorted(
            set(row["crop"] for row in rows)
        )

        categories = sorted(
            set(row["category"] for row in rows)
        )

        classes = sorted(
            set(row["class_name"] for row in rows)
        )

        same_class = len(classes) == 1
        same_category = len(categories) == 1
        same_crop = len(crops) == 1

        if not same_class:
            cross_class_duplicates.append(
                (file_hash, rows)
            )

        if not same_category:
            cross_category_duplicates.append(
                (file_hash, rows)
            )

        if not same_crop:
            cross_crop_duplicates.append(
                (file_hash, rows)
            )

        print(
            f"GROUP {group_number}"
        )

        print(
            f"Hash: {file_hash}"
        )

        print(
            f"Files: {len(rows)}"
        )

        for row in rows:

            print(
                f"  {row['relative_path']}"
            )

            print(
                f"    Crop     : "
                f"{row['crop']}"
            )

            print(
                f"    Category : "
                f"{row['category']}"
            )

            print(
                f"    Class    : "
                f"{row['class_name']}"
            )

        print(
            f"Same crop     : "
            f"{'YES' if same_crop else 'NO'}"
        )

        print(
            f"Same category : "
            f"{'YES' if same_category else 'NO'}"
        )

        print(
            f"Same class    : "
            f"{'YES' if same_class else 'NO'}"
        )

        print("-" * 70)

        for row in rows:

            rows_for_report.append(
                {
                    "duplicate_group": group_number,
                    "sha256": file_hash,
                    "relative_path": row[
                        "relative_path"
                    ],
                    "crop": row["crop"],
                    "category": row["category"],
                    "class_name": row[
                        "class_name"
                    ],
                    "same_crop": same_crop,
                    "same_category": same_category,
                    "same_class": same_class,
                }
            )

    with OUTPUT_PATH.open(
        "w",
        encoding="utf-8",
        newline="",
    ) as file:

        fieldnames = [
            "duplicate_group",
            "sha256",
            "relative_path",
            "crop",
            "category",
            "class_name",
            "same_crop",
            "same_category",
            "same_class",
        ]

        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames,
        )

        writer.writeheader()

        writer.writerows(
            rows_for_report
        )

    print()
    print("=" * 70)
    print("DUPLICATE ANALYSIS SUMMARY")
    print("=" * 70)

    print(
        f"Duplicate groups        : "
        f"{len(duplicate_groups)}"
    )

    print(
        f"Cross-class groups      : "
        f"{len(cross_class_duplicates)}"
    )

    print(
        f"Cross-category groups   : "
        f"{len(cross_category_duplicates)}"
    )

    print(
        f"Cross-crop groups       : "
        f"{len(cross_crop_duplicates)}"
    )

    print()

    if cross_class_duplicates:

        print(
            "WARNING: DUPLICATE CONTENT "
            "EXISTS ACROSS DIFFERENT CLASSES."
        )

        print(
            "These groups require manual review "
            "before model splitting."
        )

    else:

        print(
            "No duplicate image content was "
            "found across different classes."
        )

    print()

    print(
        f"Report saved to:\n"
        f"{OUTPUT_PATH}"
    )

    print()
    print("=" * 70)
    print(
        "DUPLICATE ANALYSIS COMPLETE"
    )
    print("=" * 70)


if __name__ == "__main__":
    main()