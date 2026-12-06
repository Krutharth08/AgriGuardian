import csv
from collections import Counter, defaultdict

MANIFEST = r"datasets\processed\agri_guardian\manifest.csv"

with open(
    MANIFEST,
    "r",
    encoding="utf-8-sig",
    newline="",
) as file:
    rows = list(csv.DictReader(file))

distribution = defaultdict(Counter)

for row in rows:
    label = row["normalized_label"]
    split = row["split"]
    distribution[label][split] += 1

print()
print("=" * 80)
print("AGRIGUARDIAN CLASS / SPLIT AUDIT")
print("=" * 80)

print()
print("TOTAL RECORDS:", len(rows))
print("TOTAL LABELS:", len(distribution))

print()
print(
    f"{'LABEL':<35}"
    f"{'TOTAL':>8}"
    f"{'TRAIN':>8}"
    f"{'VAL':>8}"
    f"{'TEST':>8}"
)

print("-" * 80)

for label, counts in sorted(
    distribution.items(),
    key=lambda item: (
        -sum(item[1].values()),
        item[0].lower(),
    ),
):

    total = sum(counts.values())

    print(
        f"{label:<35}"
        f"{total:>8}"
        f"{counts['train']:>8}"
        f"{counts['validation']:>8}"
        f"{counts['test']:>8}"
    )

print()
print("=" * 80)
print("CLASSES WITHOUT VALIDATION OR TEST EXAMPLES")
print("=" * 80)

problem_classes = []

for label, counts in sorted(
    distribution.items()
):

    if (
        counts["validation"] == 0
        or counts["test"] == 0
    ):

        problem_classes.append(
            (
                label,
                sum(counts.values()),
                counts["train"],
                counts["validation"],
                counts["test"],
            )
        )

if not problem_classes:

    print("NONE")

else:

    for (
        label,
        total,
        train,
        validation,
        test,
    ) in problem_classes:

        print(
            f"{label}: "
            f"total={total}, "
            f"train={train}, "
            f"val={validation}, "
            f"test={test}"
        )

print()
print("=" * 80)
print("LEAKAGE CHECK")
print("=" * 80)

split_hashes = {}

for split in (
    "train",
    "validation",
    "test",
):

    split_hashes[split] = {
        row["sha256"]
        for row in rows
        if row["split"] == split
    }

train_validation = (
    split_hashes["train"]
    & split_hashes["validation"]
)

train_test = (
    split_hashes["train"]
    & split_hashes["test"]
)

validation_test = (
    split_hashes["validation"]
    & split_hashes["test"]
)

print(
    "Train / Validation overlap:",
    len(train_validation),
)

print(
    "Train / Test overlap:",
    len(train_test),
)

print(
    "Validation / Test overlap:",
    len(validation_test),
)

print()
print("=" * 80)
print("AUDIT COMPLETE")
print("=" * 80)