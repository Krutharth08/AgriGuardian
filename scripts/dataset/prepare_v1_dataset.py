import csv
import hashlib
import random
from collections import Counter, defaultdict
from pathlib import Path

# ============================================================
# AGRIGUARDIAN MODEL V1 DATASET PREPARATION
# GLOBAL GROUP-AWARE + STRATIFIED SPLIT
# ============================================================

SOURCE_MANIFEST = Path(
    r"datasets\processed\agri_guardian\manifest.csv"
)

OUTPUT_DIR = Path(
    r"datasets\processed\agri_guardian_v1"
)

V1_MANIFEST = OUTPUT_DIR / "v1_manifest.csv"
TRAIN_FILE = OUTPUT_DIR / "v1_train.csv"
VAL_FILE = OUTPUT_DIR / "v1_validation.csv"
TEST_FILE = OUTPUT_DIR / "v1_test.csv"
AUDIT_FILE = OUTPUT_DIR / "v1_dataset_audit.txt"

MIN_IMAGES_PER_CLASS = 15

TRAIN_RATIO = 0.70
VAL_RATIO = 0.15
TEST_RATIO = 0.15

RANDOM_SEED = 42


# ============================================================
# CSV HELPERS
# ============================================================

def read_csv(path):
    with open(
        path,
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fieldnames):
    with open(
        path,
        "w",
        encoding="utf-8",
        newline=""
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames,
            extrasaction="ignore"
        )

        writer.writeheader()
        writer.writerows(rows)


# ============================================================
# GLOBAL IMAGE GROUP
# ============================================================

def group_key(row):
    """
    Every exact duplicate image must remain in exactly
    one dataset split.

    SHA256 is therefore the global grouping key.
    """

    sha = row.get("sha256", "").strip()

    if sha:
        return f"sha256:{sha}"

    image_path = row.get(
        "image_path",
        ""
    ).strip()

    return f"path:{image_path}"


def deterministic_seed(text):
    digest = hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()

    return int(
        digest[:16],
        16
    )


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 80)
    print("AGRIGUARDIAN MODEL V1 DATASET PREPARATION")
    print("GLOBAL GROUP-AWARE + STRATIFIED SPLIT")
    print("=" * 80)

    if not SOURCE_MANIFEST.exists():
        raise FileNotFoundError(
            f"\nSource manifest not found:\n"
            f"{SOURCE_MANIFEST}"
        )

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    # --------------------------------------------------------
    # LOAD SOURCE MANIFEST
    # --------------------------------------------------------

    rows = read_csv(
        SOURCE_MANIFEST
    )

    print(
        f"\nSOURCE RECORDS: {len(rows)}"
    )

    # --------------------------------------------------------
    # SINGLE-CONDITION FILTER
    # --------------------------------------------------------

    single_condition = []

    for row in rows:

        label = row.get(
            "normalized_label",
            ""
        ).strip()

        if not label:
            continue

        # V1 excludes multi-condition records.
        if ";" in label:
            continue

        single_condition.append(row)

    print(
        "SINGLE-CONDITION RECORDS: "
        f"{len(single_condition)}"
    )

    # --------------------------------------------------------
    # CLASS COUNTS
    # --------------------------------------------------------

    class_counts = Counter(
        row["normalized_label"].strip()
        for row in single_condition
    )

    eligible_classes = sorted(
        label
        for label, count in class_counts.items()
        if count >= MIN_IMAGES_PER_CLASS
    )

    excluded_classes = sorted(
        label
        for label, count in class_counts.items()
        if count < MIN_IMAGES_PER_CLASS
    )

    print(
        "\nMINIMUM CLASS SIZE: "
        f"{MIN_IMAGES_PER_CLASS}"
    )

    print(
        "ELIGIBLE CLASSES: "
        f"{len(eligible_classes)}"
    )

    # --------------------------------------------------------
    # ELIGIBLE RECORDS
    # --------------------------------------------------------

    eligible_rows = [
        row
        for row in single_condition
        if row["normalized_label"].strip()
        in eligible_classes
    ]

    print(
        "ELIGIBLE IMAGES: "
        f"{len(eligible_rows)}"
    )

    # --------------------------------------------------------
    # GLOBAL SHA256 GROUPS
    #
    # IMPORTANT:
    # A duplicate group may contain multiple records.
    # It must receive exactly ONE split.
    # --------------------------------------------------------

    global_groups = defaultdict(list)

    for row in eligible_rows:

        key = group_key(row)

        global_groups[key].append(row)

    print(
        "UNIQUE GLOBAL IMAGE GROUPS: "
        f"{len(global_groups)}"
    )

    duplicate_groups = [
        key
        for key, group in global_groups.items()
        if len(group) > 1
    ]

    duplicate_records = sum(
        len(global_groups[key])
        for key in duplicate_groups
    )

    print(
        "DUPLICATE GROUPS: "
        f"{len(duplicate_groups)}"
    )

    print(
        "RECORDS IN DUPLICATE GROUPS: "
        f"{duplicate_records}"
    )

    # --------------------------------------------------------
    # BUILD CLASS -> GLOBAL GROUPS
    # --------------------------------------------------------

    class_groups = defaultdict(list)

    for key, group in global_groups.items():

        # Determine which eligible classes are represented
        # by this global image group.
        represented_classes = sorted(
            {
                row["normalized_label"].strip()
                for row in group
                if row["normalized_label"].strip()
                in eligible_classes
            }
        )

        for class_name in represented_classes:

            class_groups[class_name].append(
                key
            )

    # --------------------------------------------------------
    # GLOBAL SPLIT ASSIGNMENT
    #
    # Each group is assigned once.
    #
    # We prioritize classes with fewer groups first so
    # minority classes receive validation/test groups.
    # --------------------------------------------------------

    split_assignment = {}

    # Deterministic ordering:
    # smallest classes first.
    ordered_classes = sorted(
        eligible_classes,
        key=lambda label: (
            len(class_groups[label]),
            label
        )
    )

    for class_name in ordered_classes:

        candidate_groups = [
            key
            for key in class_groups[class_name]
            if key not in split_assignment
        ]

        # Deterministic shuffle.
        rng = random.Random(
            RANDOM_SEED
            + deterministic_seed(class_name)
        )

        rng.shuffle(candidate_groups)

        total = len(candidate_groups)

        if total == 0:
            continue

        # Target number of groups for this class.
        desired_train = round(
            total * TRAIN_RATIO
        )

        desired_val = round(
            total * VAL_RATIO
        )

        desired_test = (
            total
            - desired_train
            - desired_val
        )

        # For classes with enough groups, guarantee
        # validation and test representation.
        if total >= 3:

            desired_train = max(
                1,
                desired_train
            )

            desired_val = max(
                1,
                desired_val
            )

            desired_test = max(
                1,
                desired_test
            )

            # Correct total after guarantees.
            while (
                desired_train
                + desired_val
                + desired_test
                > total
            ):
                if desired_train > 1:
                    desired_train -= 1
                elif desired_val > 1:
                    desired_val -= 1
                else:
                    desired_test -= 1

        else:

            # Very small remaining group count.
            desired_train = total
            desired_val = 0
            desired_test = 0

        index = 0

        # Assign training groups.
        for _ in range(desired_train):

            if index >= total:
                break

            key = candidate_groups[index]

            if key not in split_assignment:

                split_assignment[key] = "train"

            index += 1

        # Assign validation groups.
        for _ in range(desired_val):

            if index >= total:
                break

            key = candidate_groups[index]

            if key not in split_assignment:

                split_assignment[key] = "validation"

            index += 1

        # Assign test groups.
        for _ in range(desired_test):

            if index >= total:
                break

            key = candidate_groups[index]

            if key not in split_assignment:

                split_assignment[key] = "test"

            index += 1

    # --------------------------------------------------------
    # ASSIGN ANY REMAINING GROUPS
    # --------------------------------------------------------

    unassigned_groups = [
        key
        for key in global_groups
        if key not in split_assignment
    ]

    rng = random.Random(
        RANDOM_SEED
    )

    rng.shuffle(
        unassigned_groups
    )

    for key in unassigned_groups:

        current_counts = Counter(
            split_assignment.values()
        )

        candidates = [
            "train",
            "validation",
            "test"
        ]

        target = min(
            candidates,
            key=lambda split:
            current_counts[split]
        )

        split_assignment[key] = target

    # --------------------------------------------------------
    # BUILD SPLIT DATASETS
    # --------------------------------------------------------

    train_rows = []
    val_rows = []
    test_rows = []

    for key, group in global_groups.items():

        split = split_assignment[key]

        for row in group:

            new_row = dict(row)

            new_row["split"] = split

            if split == "train":
                train_rows.append(new_row)

            elif split == "validation":
                val_rows.append(new_row)

            elif split == "test":
                test_rows.append(new_row)

    # --------------------------------------------------------
    # SORT
    # --------------------------------------------------------

    def sort_key(row):

        return (
            row["normalized_label"],
            row.get("sha256", ""),
            row.get("image_path", "")
        )

    train_rows.sort(
        key=sort_key
    )

    val_rows.sort(
        key=sort_key
    )

    test_rows.sort(
        key=sort_key
    )

    all_rows = (
        train_rows
        + val_rows
        + test_rows
    )

    # --------------------------------------------------------
    # GLOBAL LEAKAGE CHECK
    # --------------------------------------------------------

    train_groups = {
        group_key(row)
        for row in train_rows
    }

    val_groups = {
        group_key(row)
        for row in val_rows
    }

    test_groups = {
        group_key(row)
        for row in test_rows
    }

    train_val_overlap = (
        train_groups
        & val_groups
    )

    train_test_overlap = (
        train_groups
        & test_groups
    )

    val_test_overlap = (
        val_groups
        & test_groups
    )

    # --------------------------------------------------------
    # CLASS DISTRIBUTION
    # --------------------------------------------------------

    train_counts = Counter(
        row["normalized_label"]
        for row in train_rows
    )

    val_counts = Counter(
        row["normalized_label"]
        for row in val_rows
    )

    test_counts = Counter(
        row["normalized_label"]
        for row in test_rows
    )

    # --------------------------------------------------------
    # WRITE CSV FILES
    # --------------------------------------------------------

    fieldnames = list(
        rows[0].keys()
    )

    if "split" not in fieldnames:
        fieldnames.append("split")

    write_csv(
        V1_MANIFEST,
        all_rows,
        fieldnames
    )

    write_csv(
        TRAIN_FILE,
        train_rows,
        fieldnames
    )

    write_csv(
        VAL_FILE,
        val_rows,
        fieldnames
    )

    write_csv(
        TEST_FILE,
        test_rows,
        fieldnames
    )

    # --------------------------------------------------------
    # WRITE AUDIT REPORT
    # --------------------------------------------------------

    with open(
        AUDIT_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        f.write(
            "AGRIGUARDIAN MODEL V1 DATASET AUDIT\n"
        )

        f.write(
            "=" * 80 + "\n\n"
        )

        f.write(
            "SPLIT STRATEGY\n"
        )

        f.write(
            "Global SHA256 group-aware split\n"
        )

        f.write(
            "Single-condition records only\n"
        )

        f.write(
            f"Minimum class size: "
            f"{MIN_IMAGES_PER_CLASS}\n"
        )

        f.write(
            f"Random seed: "
            f"{RANDOM_SEED}\n\n"
        )

        f.write(
            "RECORD COUNTS\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        f.write(
            f"Source records: "
            f"{len(rows)}\n"
        )

        f.write(
            f"Single-condition records: "
            f"{len(single_condition)}\n"
        )

        f.write(
            f"Eligible records: "
            f"{len(eligible_rows)}\n"
        )

        f.write(
            f"Unique global groups: "
            f"{len(global_groups)}\n"
        )

        f.write(
            f"Duplicate groups: "
            f"{len(duplicate_groups)}\n"
        )

        f.write(
            f"Train records: "
            f"{len(train_rows)}\n"
        )

        f.write(
            f"Validation records: "
            f"{len(val_rows)}\n"
        )

        f.write(
            f"Test records: "
            f"{len(test_rows)}\n\n"
        )

        # ----------------------------------------------------
        # CLASS TABLE
        # ----------------------------------------------------

        f.write(
            "CLASS DISTRIBUTION\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        f.write(
            f"{'CLASS':45}"
            f"{'TOTAL':>8}"
            f"{'TRAIN':>8}"
            f"{'VAL':>8}"
            f"{'TEST':>8}\n"
        )

        for label in eligible_classes:

            f.write(
                f"{label[:45]:45}"
                f"{class_counts[label]:8d}"
                f"{train_counts[label]:8d}"
                f"{val_counts[label]:8d}"
                f"{test_counts[label]:8d}\n"
            )

        f.write("\n")

        # ----------------------------------------------------
        # LEAKAGE
        # ----------------------------------------------------

        f.write(
            "LEAKAGE CHECK\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        f.write(
            f"Train groups: "
            f"{len(train_groups)}\n"
        )

        f.write(
            f"Validation groups: "
            f"{len(val_groups)}\n"
        )

        f.write(
            f"Test groups: "
            f"{len(test_groups)}\n"
        )

        f.write(
            f"Train/Validation overlap: "
            f"{len(train_val_overlap)}\n"
        )

        f.write(
            f"Train/Test overlap: "
            f"{len(train_test_overlap)}\n"
        )

        f.write(
            f"Validation/Test overlap: "
            f"{len(val_test_overlap)}\n\n"
        )

        # ----------------------------------------------------
        # EXCLUDED CLASSES
        # ----------------------------------------------------

        f.write(
            "EXCLUDED CLASSES\n"
        )

        f.write(
            "-" * 80 + "\n"
        )

        for label in excluded_classes:

            f.write(
                f"{label}: "
                f"{class_counts[label]} images\n"
            )

        f.write("\n")

        # ----------------------------------------------------
        # FINAL STATUS
        # ----------------------------------------------------

        if (
            not train_val_overlap
            and not train_test_overlap
            and not val_test_overlap
        ):

            f.write(
                "STATUS: PASS\n"
            )

            f.write(
                "ZERO GLOBAL SHA256 GROUP LEAKAGE\n"
            )

        else:

            f.write(
                "STATUS: FAIL\n"
            )

            f.write(
                "GLOBAL SHA256 GROUP LEAKAGE DETECTED\n"
            )

    # --------------------------------------------------------
    # TERMINAL REPORT
    # --------------------------------------------------------

    print("\n" + "=" * 80)
    print("V1 DATASET CREATED")
    print("=" * 80)

    print(
        f"\nELIGIBLE CLASSES : "
        f"{len(eligible_classes)}"
    )

    print(
        f"ELIGIBLE IMAGES  : "
        f"{len(eligible_rows)}"
    )

    print(
        f"UNIQUE GROUPS    : "
        f"{len(global_groups)}"
    )

    print(
        f"DUPLICATE GROUPS : "
        f"{len(duplicate_groups)}"
    )

    print(
        f"\nTRAIN            : "
        f"{len(train_rows)}"
    )

    print(
        f"VALIDATION       : "
        f"{len(val_rows)}"
    )

    print(
        f"TEST             : "
        f"{len(test_rows)}"
    )

    print("\nLEAKAGE CHECK")

    print(
        f"Train/Validation : "
        f"{len(train_val_overlap)}"
    )

    print(
        f"Train/Test       : "
        f"{len(train_test_overlap)}"
    )

    print(
        f"Validation/Test  : "
        f"{len(val_test_overlap)}"
    )

    print("\nOUTPUT FILES")

    print(
        f"Manifest : {V1_MANIFEST}"
    )

    print(
        f"Train    : {TRAIN_FILE}"
    )

    print(
        f"Val      : {VAL_FILE}"
    )

    print(
        f"Test     : {TEST_FILE}"
    )

    print(
        f"Audit    : {AUDIT_FILE}"
    )

    if (
        not train_val_overlap
        and not train_test_overlap
        and not val_test_overlap
    ):

        print(
            "\nSTATUS: PASS - "
            "ZERO GLOBAL SHA256 GROUP LEAKAGE"
        )

    else:

        print(
            "\nSTATUS: FAIL - "
            "GLOBAL SHA256 GROUP LEAKAGE DETECTED"
        )

    print(
        "\n" + "=" * 80
    )


if __name__ == "__main__":
    main()