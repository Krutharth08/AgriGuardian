from pathlib import Path
import pandas as pd


# ============================================================
# AGRIGUARDIAN V2 — CORRECTED ONTOLOGY BUILDER
# ============================================================

ROOT = Path(__file__).resolve().parents[3]

MANIFEST = ROOT / "datasets" / "processed" / "agri_guardian" / "manifest.csv"
OUT_DIR = ROOT / "datasets" / "metadata"

OUT_DIR.mkdir(parents=True, exist_ok=True)

OUTPUT_CSV = OUT_DIR / "agriguardian_v2_ontology.csv"
OUTPUT_AUDIT = OUT_DIR / "agriguardian_v2_ontology_audit.txt"

PRODUCTION_MIN = 15
RESEARCH_MIN = 5


# ============================================================
# CROP NORMALIZATION
# ============================================================

CROP_MAP = {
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


# ============================================================
# CONDITION NORMALIZATION
# ============================================================

CONDITION_MAP = {
    "Aphids": "Aphid",
    "Spider Mites": "Mites",
}


VALID_CATEGORIES = {
    "Healthy",
    "Disease",
    "Pest",
    "Nutrient Deficiency",
}


def split_values(value):
    if pd.isna(value):
        return []

    return [
        x.strip()
        for x in str(value).split(";")
        if x.strip()
    ]


def atomic_conditions(label):
    return split_values(label)


# ============================================================
# LOAD
# ============================================================

if not MANIFEST.exists():
    raise FileNotFoundError(
        f"Manifest not found: {MANIFEST}"
    )

df = pd.read_csv(MANIFEST)

required = {
    "source",
    "image_path",
    "sha256",
    "crop",
    "normalized_label",
    "category",
}

missing = required - set(df.columns)

if missing:
    raise RuntimeError(
        f"Missing required columns: {sorted(missing)}"
    )


# ============================================================
# NORMALIZE RAW FIELDS
# ============================================================

for column in [
    "source",
    "image_path",
    "sha256",
    "crop",
    "normalized_label",
    "category",
]:
    df[column] = (
        df[column]
        .fillna("")
        .astype(str)
        .str.strip()
    )


# ============================================================
# VALIDATE CATEGORY VALUES
# ============================================================

invalid_categories = []

for index, value in enumerate(df["category"]):

    categories = split_values(value)

    for category in categories:

        if category not in VALID_CATEGORIES:

            invalid_categories.append(
                (index, category, value)
            )


if invalid_categories:

    print("\nINVALID CATEGORY VALUES\n")

    for item in invalid_categories[:50]:
        print(item)

    raise RuntimeError(
        f"Found {len(invalid_categories)} invalid category values."
    )


# ============================================================
# CANONICAL CROP
# ============================================================

df["canonical_crop"] = df["crop"].map(
    lambda x: CROP_MAP.get(x, x)
)


# ============================================================
# LABEL STRUCTURE
# ============================================================

df["atomic_conditions"] = df[
    "normalized_label"
].map(atomic_conditions)

df["condition_count"] = df[
    "atomic_conditions"
].map(len)

df["is_multilabel"] = (
    df["condition_count"] > 1
)


if (df["condition_count"] == 0).any():

    raise RuntimeError(
        "Found records with empty normalized_label."
    )


# ============================================================
# BUILD ATOMIC RECORD TABLE
# ============================================================

atomic_rows = []

for _, row in df.iterrows():

    conditions = row["atomic_conditions"]

    for original_condition in conditions:

        canonical_condition = CONDITION_MAP.get(
            original_condition,
            original_condition
        )

        atomic_rows.append({

            "source":
                row["source"],

            "image_path":
                row["image_path"],

            "sha256":
                row["sha256"],

            "original_condition":
                original_condition,

            "canonical_condition":
                canonical_condition,

            "crop":
                row["canonical_crop"],

            "record_category":
                row["category"],

            "is_multilabel":
                row["is_multilabel"],
        })


atomic_df = pd.DataFrame(
    atomic_rows
)


# ============================================================
# ALL CANONICAL CONDITIONS
# ============================================================

conditions = sorted(
    atomic_df[
        "canonical_condition"
    ].unique()
)


ontology_rows = []


# ============================================================
# BUILD ONTOLOGY
# ============================================================

for condition in conditions:

    subset = atomic_df[
        atomic_df[
            "canonical_condition"
        ] == condition
    ]

    single = subset[
        subset["is_multilabel"] == False
    ]

    multi = subset[
        subset["is_multilabel"] == True
    ]

    single_count = len(single)
    multi_count = len(multi)
    total_count = len(subset)

    # --------------------------------------------------------
    # CATEGORY
    # --------------------------------------------------------
    #
    # CRITICAL:
    # Category is determined ONLY from clean single-condition
    # records.
    #
    # Multi-label records NEVER redefine the canonical class
    # category.
    # --------------------------------------------------------

    single_categories = set()

    for value in single[
        "record_category"
    ]:

        for category in split_values(value):

            single_categories.add(category)

    if condition == "Healthy":

        canonical_category = "Healthy"

    elif len(single_categories) == 1:

        canonical_category = (
            next(iter(single_categories))
        )

    elif len(single_categories) == 0:

        canonical_category = "Unresolved"

    else:

        canonical_category = "; ".join(
            sorted(single_categories)
        )

    # --------------------------------------------------------
    # SOURCE COVERAGE
    # --------------------------------------------------------

    sources = sorted(
        subset[
            "source"
        ].unique().tolist()
    )

    # --------------------------------------------------------
    # CROP COVERAGE
    # --------------------------------------------------------

    crops = sorted(
        subset[
            "crop"
        ].unique().tolist()
    )

    # --------------------------------------------------------
    # ORIGINAL LABELS
    # --------------------------------------------------------

    original_labels = sorted(
        subset[
            "original_condition"
        ].unique().tolist()
    )

    # --------------------------------------------------------
    # TRAINING ROLE
    # --------------------------------------------------------

    if condition == "Healthy":

        training_role = "health_gate"
        eligibility = "production"

        reason = (
            "Core Healthy/Unhealthy health-gate class."
        )

    elif single_count >= PRODUCTION_MIN:

        training_role = "condition_classifier"
        eligibility = "production"

        reason = (
            f"{single_count} clean single-condition "
            f"images meet production threshold "
            f"{PRODUCTION_MIN}."
        )

    elif single_count >= RESEARCH_MIN:

        training_role = "auxiliary"
        eligibility = "research"

        reason = (
            f"{single_count} clean single-condition "
            f"images are below production threshold."
        )

    else:

        training_role = "future_data_collection"
        eligibility = "insufficient_data"

        reason = (
            f"Only {single_count} clean "
            f"single-condition images."
        )

    # --------------------------------------------------------
    # MULTI-LABEL ROLE
    # --------------------------------------------------------

    if multi_count > 0:

        multilabel_role = (
            "available_for_multilabel_model"
        )

    else:

        multilabel_role = "none"

    # --------------------------------------------------------
    # CATEGORY SAFETY CHECK
    # --------------------------------------------------------

    if canonical_category == "Unresolved":

        eligibility = "review_required"

        training_role = "manual_review"

        reason = (
            "Single-condition records contain "
            "conflicting categories."
        )

    ontology_rows.append({

        "canonical_condition":
            condition,

        "canonical_category":
            canonical_category,

        "original_labels":
            "; ".join(original_labels),

        "single_condition_images":
            single_count,

        "multi_condition_occurrences":
            multi_count,

        "total_occurrences":
            total_count,

        "crop_count":
            len(crops),

        "source_count":
            len(sources),

        "sources":
            "; ".join(sources),

        "training_role":
            training_role,

        "multilabel_role":
            multilabel_role,

        "eligibility":
            eligibility,

        "reason":
            reason,
    })


ontology = pd.DataFrame(
    ontology_rows
)


# ============================================================
# SORT
# ============================================================

order = {
    "production": 0,
    "research": 1,
    "insufficient_data": 2,
    "review_required": 3,
}

ontology["_order"] = ontology[
    "eligibility"
].map(order)

ontology = ontology.sort_values(
    [
        "_order",
        "single_condition_images",
        "canonical_condition",
    ],
    ascending=[
        True,
        False,
        True,
    ]
)

ontology = ontology.drop(
    columns=["_order"]
)


# ============================================================
# SAVE
# ============================================================

ontology.to_csv(
    OUTPUT_CSV,
    index=False,
    encoding="utf-8"
)


# ============================================================
# COUNTS
# ============================================================

production = ontology[
    ontology["eligibility"] == "production"
]

research = ontology[
    ontology["eligibility"] == "research"
]

insufficient = ontology[
    ontology["eligibility"] == "insufficient_data"
]

review = ontology[
    ontology["eligibility"] == "review_required"
]


# ============================================================
# AUDIT REPORT
# ============================================================

with open(
    OUTPUT_AUDIT,
    "w",
    encoding="utf-8"
) as f:

    f.write(
        "AGRIGUARDIAN V2 ONTOLOGY AUDIT\n"
    )

    f.write("=" * 80 + "\n\n")

    f.write(
        f"Manifest records: {len(df)}\n"
    )

    f.write(
        f"Single-condition records: "
        f"{(~df['is_multilabel']).sum()}\n"
    )

    f.write(
        f"Multi-condition records: "
        f"{df['is_multilabel'].sum()}\n"
    )

    f.write(
        f"Canonical conditions: "
        f"{len(ontology)}\n"
    )

    f.write(
        f"Production: {len(production)}\n"
    )

    f.write(
        f"Research: {len(research)}\n"
    )

    f.write(
        f"Insufficient: {len(insufficient)}\n"
    )

    f.write(
        f"Review required: {len(review)}\n\n"
    )

    # --------------------------------------------------------
    # NORMALIZATION
    # --------------------------------------------------------

    f.write(
        "CROP NORMALIZATION\n"
    )

    f.write("-" * 80 + "\n")

    for raw, canonical in sorted(
        CROP_MAP.items()
    ):

        f.write(
            f"{raw} -> {canonical}\n"
        )

    f.write(
        "\nCONDITION NORMALIZATION\n"
    )

    f.write("-" * 80 + "\n")

    for raw, canonical in sorted(
        CONDITION_MAP.items()
    ):

        f.write(
            f"{raw} -> {canonical}\n"
        )

    # --------------------------------------------------------
    # PRODUCTION
    # --------------------------------------------------------

    f.write(
        "\nPRODUCTION CONDITIONS\n"
    )

    f.write("-" * 80 + "\n")

    for _, row in production.iterrows():

        f.write(
            f"{row['canonical_condition']} | "
            f"{row['canonical_category']} | "
            f"single={row['single_condition_images']} | "
            f"multi={row['multi_condition_occurrences']} | "
            f"crops={row['crop_count']} | "
            f"sources={row['sources']}\n"
        )

    # --------------------------------------------------------
    # RESEARCH
    # --------------------------------------------------------

    f.write(
        "\nRESEARCH CONDITIONS\n"
    )

    f.write("-" * 80 + "\n")

    for _, row in research.iterrows():

        f.write(
            f"{row['canonical_condition']} | "
            f"{row['canonical_category']} | "
            f"single={row['single_condition_images']} | "
            f"multi={row['multi_condition_occurrences']}\n"
        )

    # --------------------------------------------------------
    # REVIEW
    # --------------------------------------------------------

    f.write(
        "\nREVIEW REQUIRED\n"
    )

    f.write("-" * 80 + "\n")

    for _, row in review.iterrows():

        f.write(
            f"{row['canonical_condition']} | "
            f"{row['canonical_category']} | "
            f"single={row['single_condition_images']} | "
            f"{row['reason']}\n"
        )

    f.write(
        "\nSTATUS: COMPLETE\n"
    )


# ============================================================
# CONSOLE
# ============================================================

print()
print("=" * 70)
print("AGRIGUARDIAN V2 ONTOLOGY — CORRECTED")
print("=" * 70)

print(
    f"Manifest records       : {len(df)}"
)

print(
    f"Single-condition       : "
    f"{(~df['is_multilabel']).sum()}"
)

print(
    f"Multi-condition        : "
    f"{df['is_multilabel'].sum()}"
)

print(
    f"Canonical conditions   : "
    f"{len(ontology)}"
)

print(
    f"Production conditions  : "
    f"{len(production)}"
)

print(
    f"Research conditions    : "
    f"{len(research)}"
)

print(
    f"Insufficient conditions: "
    f"{len(insufficient)}"
)

print(
    f"Review required        : "
    f"{len(review)}"
)

print()
print(f"Ontology: {OUTPUT_CSV}")
print(f"Audit:    {OUTPUT_AUDIT}")

print()
print("STATUS: PASS")
print("=" * 70)