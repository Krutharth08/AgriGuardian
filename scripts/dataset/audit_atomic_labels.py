import csv
from collections import Counter

MANIFEST = r"datasets\processed\agri_guardian\manifest.csv"

with open(
    MANIFEST,
    "r",
    encoding="utf-8-sig",
    newline="",
) as file:
    rows = list(csv.DictReader(file))


atomic_counts = Counter()
multi_condition_records = 0
single_condition_records = 0


for row in rows:

    label = row["normalized_label"].strip()

    if ";" in label:
        multi_condition_records += 1
    else:
        single_condition_records += 1
        atomic_counts[label] += 1


print()
print("=" * 80)
print("AGRIGUARDIAN ATOMIC LABEL AUDIT")
print("=" * 80)

print()
print("TOTAL RECORDS:", len(rows))
print(
    "SINGLE-CONDITION RECORDS:",
    single_condition_records,
)
print(
    "MULTI-CONDITION RECORDS:",
    multi_condition_records,
)

print()
print("=" * 80)
print("ATOMIC CLASS DISTRIBUTION")
print("=" * 80)

print()
print(
    f"{'CLASS':<40}"
    f"{'TOTAL':>8}"
)

print("-" * 50)

for label, count in sorted(
    atomic_counts.items(),
    key=lambda item: (
        -item[1],
        item[0].lower(),
    ),
):

    print(
        f"{label:<40}"
        f"{count:>8}"
    )


print()
print("=" * 80)
print("MODEL V1 ELIGIBILITY")
print("=" * 80)

for threshold in [5, 10, 15, 20, 30]:

    eligible = sum(
        1
        for count in atomic_counts.values()
        if count >= threshold
    )

    images = sum(
        count
        for count in atomic_counts.values()
        if count >= threshold
    )

    print(
        f"Classes with >= {threshold:2d} images: "
        f"{eligible:3d} | "
        f"Images: {images:4d}"
    )


print()
print("=" * 80)
print("AUDIT COMPLETE")
print("=" * 80)