from __future__ import annotations

import csv
import hashlib
from collections import Counter
from pathlib import Path

from PIL import Image, UnidentifiedImageError


PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATASET_ROOT = (
    PROJECT_ROOT
    / "datasets"
    / "raw"
    / "icAR"
)

OUTPUT_DIR = (
    PROJECT_ROOT
    / "datasets"
    / "metadata"
)

MANIFEST_PATH = (
    OUTPUT_DIR
    / "icar_image_manifest.csv"
)

SUMMARY_PATH = (
    OUTPUT_DIR
    / "icar_audit_summary.txt"
)

IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
}


def sha256_file(path: Path) -> str:
    """Calculate SHA-256 hash of a file."""

    digest = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(
            lambda: file.read(1024 * 1024),
            b"",
        ):
            digest.update(chunk)

    return digest.hexdigest()


def get_dataset_labels(
    relative_path: Path,
) -> tuple[str, str, str]:
    """
    Extract crop, category, and class from the ICAR directory structure.

    Disease / pest structure:
        Crop / Category / Class / Image

    Healthy structure:
        Crop / Healthy / Image
    """

    parts = relative_path.parts

    crop = parts[0] if len(parts) >= 1 else ""
    category = parts[1] if len(parts) >= 2 else ""

    if category == "Healthy":
        class_name = "Healthy"

    elif len(parts) >= 4:
        class_name = parts[2]

    else:
        class_name = ""

    return crop, category, class_name


def main() -> None:

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    if not DATASET_ROOT.exists():
        raise FileNotFoundError(
            f"Dataset directory does not exist:\n{DATASET_ROOT}"
        )

    image_paths = sorted(
        path
        for path in DATASET_ROOT.rglob("*")
        if (
            path.is_file()
            and path.suffix.lower() in IMAGE_EXTENSIONS
        )
    )

    print("=" * 70)
    print("AGRIGUARDIAN - ICAR DATASET AUDIT")
    print("=" * 70)

    print(f"Dataset root : {DATASET_ROOT}")
    print(f"Images found : {len(image_paths)}")
    print()

    crop_counts = Counter()
    category_counts = Counter()
    class_counts = Counter()
    extension_counts = Counter()
    dimension_counts = Counter()
    hash_counts = Counter()

    corrupt_files = []

    records = []

    for index, image_path in enumerate(
        image_paths,
        start=1,
    ):

        relative = image_path.relative_to(
            DATASET_ROOT
        )

        crop, category, class_name = (
            get_dataset_labels(relative)
        )

        extension = image_path.suffix.lower()

        crop_counts[crop] += 1
        category_counts[category] += 1
        class_counts[class_name] += 1
        extension_counts[extension] += 1

        width = ""
        height = ""
        image_format = ""
        image_mode = ""
        file_hash = ""

        status = "ok"
        error = ""

        try:

            # First verify the complete image.
            with Image.open(image_path) as image:
                image.verify()

            # Reopen after verify() because verify()
            # invalidates the image object.
            with Image.open(image_path) as image:

                width, height = image.size

                image_format = (
                    image.format or ""
                )

                image_mode = (
                    image.mode or ""
                )

            file_hash = sha256_file(
                image_path
            )

            hash_counts[file_hash] += 1

            dimension_counts[
                (width, height)
            ] += 1

        except (
            UnidentifiedImageError,
            OSError,
            ValueError,
        ) as exc:

            status = "corrupt_or_unreadable"

            error = str(exc)

            corrupt_files.append(
                str(relative)
            )

        records.append(
            {
                "relative_path": str(relative),
                "crop": crop,
                "category": category,
                "class_name": class_name,
                "filename": image_path.name,
                "extension": extension,
                "width": width,
                "height": height,
                "image_format": image_format,
                "image_mode": image_mode,
                "sha256": file_hash,
                "status": status,
                "error": error,
            }
        )

        if (
            index % 100 == 0
            or index == len(image_paths)
        ):

            print(
                f"Processed "
                f"{index}/{len(image_paths)}"
            )

    duplicate_groups = {
        image_hash: count
        for image_hash, count
        in hash_counts.items()
        if count > 1
    }

    duplicate_files = sum(
        count - 1
        for count in duplicate_groups.values()
    )

    # ---------------------------------------------------------
    # WRITE MANIFEST
    # ---------------------------------------------------------

    with MANIFEST_PATH.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=[
                "relative_path",
                "crop",
                "category",
                "class_name",
                "filename",
                "extension",
                "width",
                "height",
                "image_format",
                "image_mode",
                "sha256",
                "status",
                "error",
            ],
        )

        writer.writeheader()

        writer.writerows(records)

    # ---------------------------------------------------------
    # WRITE SUMMARY
    # ---------------------------------------------------------

    with SUMMARY_PATH.open(
        "w",
        encoding="utf-8",
    ) as file:

        file.write(
            "AGRIGUARDIAN - ICAR DATASET AUDIT\n"
        )

        file.write(
            "=" * 60 + "\n\n"
        )

        file.write(
            f"Dataset root: {DATASET_ROOT}\n"
        )

        file.write(
            f"Total images: "
            f"{len(image_paths)}\n"
        )

        file.write(
            f"Corrupt/unreadable: "
            f"{len(corrupt_files)}\n"
        )

        file.write(
            f"Duplicate files beyond "
            f"first copy: {duplicate_files}\n\n"
        )

        # -----------------------------------------------------
        # CROP COUNTS
        # -----------------------------------------------------

        file.write("CROP COUNTS\n")
        file.write("-" * 40 + "\n")

        for name, count in sorted(
            crop_counts.items()
        ):

            file.write(
                f"{name}: {count}\n"
            )

        # -----------------------------------------------------
        # CATEGORY COUNTS
        # -----------------------------------------------------

        file.write(
            "\nCATEGORY COUNTS\n"
        )

        file.write(
            "-" * 40 + "\n"
        )

        for name, count in sorted(
            category_counts.items()
        ):

            file.write(
                f"{name}: {count}\n"
            )

        # -----------------------------------------------------
        # CLASS COUNTS
        # -----------------------------------------------------

        file.write(
            "\nCLASS COUNTS\n"
        )

        file.write(
            "-" * 40 + "\n"
        )

        for name, count in sorted(
            class_counts.items()
        ):

            file.write(
                f"{name}: {count}\n"
            )

        # -----------------------------------------------------
        # FILE EXTENSIONS
        # -----------------------------------------------------

        file.write(
            "\nFILE EXTENSIONS\n"
        )

        file.write(
            "-" * 40 + "\n"
        )

        for name, count in sorted(
            extension_counts.items()
        ):

            file.write(
                f"{name}: {count}\n"
            )

        # -----------------------------------------------------
        # IMAGE DIMENSIONS
        # -----------------------------------------------------

        file.write(
            "\nIMAGE DIMENSIONS\n"
        )

        file.write(
            "-" * 40 + "\n"
        )

        for dimensions, count in sorted(
            dimension_counts.items()
        ):

            file.write(
                f"{dimensions[0]}x"
                f"{dimensions[1]}: "
                f"{count}\n"
            )

        # -----------------------------------------------------
        # DUPLICATES
        # -----------------------------------------------------

        file.write(
            "\nDUPLICATE HASH GROUPS\n"
        )

        file.write(
            "-" * 40 + "\n"
        )

        file.write(
            f"Duplicate groups: "
            f"{len(duplicate_groups)}\n"
        )

        file.write(
            f"Duplicate files beyond "
            f"first copy: "
            f"{duplicate_files}\n"
        )

        # -----------------------------------------------------
        # CORRUPT FILES
        # -----------------------------------------------------

        file.write(
            "\nCORRUPT / UNREADABLE FILES\n"
        )

        file.write(
            "-" * 40 + "\n"
        )

        if corrupt_files:

            for path in corrupt_files:

                file.write(
                    f"{path}\n"
                )

        else:

            file.write(
                "None\n"
            )

    # ---------------------------------------------------------
    # TERMINAL SUMMARY
    # ---------------------------------------------------------

    print()

    print("=" * 70)
    print("AUDIT COMPLETE")
    print("=" * 70)

    print(
        f"Total images             : "
        f"{len(image_paths)}"
    )

    print(
        f"Corrupt/unreadable       : "
        f"{len(corrupt_files)}"
    )

    print(
        f"Duplicate files          : "
        f"{duplicate_files}"
    )

    print(
        f"Manifest                 : "
        f"{MANIFEST_PATH}"
    )

    print(
        f"Summary                  : "
        f"{SUMMARY_PATH}"
    )

    print()

    # ---------------------------------------------------------
    # CROP COUNTS
    # ---------------------------------------------------------

    print("CROP COUNTS")

    for name, count in sorted(
        crop_counts.items()
    ):

        print(
            f"  {name}: {count}"
        )

    print()

    # ---------------------------------------------------------
    # CATEGORY COUNTS
    # ---------------------------------------------------------

    print("CATEGORY COUNTS")

    for name, count in sorted(
        category_counts.items()
    ):

        print(
            f"  {name}: {count}"
        )

    print()

    # ---------------------------------------------------------
    # CLASS COUNTS
    # ---------------------------------------------------------

    print("CLASS COUNTS")

    for name, count in sorted(
        class_counts.items()
    ):

        print(
            f"  {name}: {count}"
        )

    print()

    # ---------------------------------------------------------
    # IMAGE DIMENSIONS
    # ---------------------------------------------------------

    print("TOP IMAGE DIMENSIONS")

    for dimensions, count in (
        dimension_counts.most_common(15)
    ):

        print(
            f"  {dimensions[0]}x"
            f"{dimensions[1]}: "
            f"{count}"
        )

    print()

    # ---------------------------------------------------------
    # DUPLICATE GROUPS
    # ---------------------------------------------------------

    print("DUPLICATE HASH GROUPS")

    if duplicate_groups:

        for image_hash, count in sorted(
            duplicate_groups.items(),
            key=lambda item: item[1],
            reverse=True,
        ):

            print(
                f"  {image_hash}: "
                f"{count} files"
            )

    else:

        print("  None")

    print()

    print("=" * 70)
    print("ICAR AUDIT FINISHED SUCCESSFULLY")
    print("=" * 70)


if __name__ == "__main__":
    main()