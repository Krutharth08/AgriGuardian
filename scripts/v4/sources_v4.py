"""Data sources and label mappings for AgriGuardian v4 (crop identification + health + condition).

Everything here is declarative. A label that is not listed is never guessed: the fetch/build
scripts stop or report it. Only openly licensed sets are used (see ALLOWED_LICENSES); the
cc-by-nc sets on the Hub (cotton, eggplant) are deliberately excluded.
"""
from __future__ import annotations

ALLOWED_LICENSES = {"cc-by-4.0", "cc0-1.0", "apache-2.0", "mit", "cc-by-sa-4.0"}

# ------------------------------------------------------------------ crop identification
# iNatAg-mini (Apache-2.0, iNaturalist field photos, <=200 images per species).
# canonical crop name -> species archives in hf://datasets/Project-AgML/iNatAg-mini
INAT_CROPS: dict[str, list[str]] = {
    "Rice": ["oryza_sativa"],
    "Wheat": ["triticum_aestivum", "triticum_durum"],
    "Maize": ["zea_mays"],
    "Sorghum": ["sorghum_bicolor"],
    "Pearl millet": ["pennisetum_glaucum"],
    "Barley": ["hordeum_vulgare"],
    "Cotton": ["gossypium_hirsutum", "gossypium_herbaceum", "gossypium_barbadense"],
    "Sugarcane": ["saccharum_officinarum"],
    "Chickpea": ["cicer_arietinum"],
    "Pigeon pea": ["cajanus_cajan"],
    "Green gram": ["vigna_radiata"],
    "Cowpea": ["vigna_unguiculata"],
    "Lentil": ["lens_culinaris"],
    "Pea": ["pisum_sativum"],
    "Soybean": ["glycine_max"],
    "Groundnut": ["arachis_hypogaea"],
    "Mustard": ["brassica_juncea", "brassica_nigra", "brassica_campestris"],
    "Sesame": ["sesamum_indicum"],
    "Sunflower": ["helianthus_annuus"],
    "Tomato": ["lycopersicon_esculentum"],
    "Potato": ["solanum_tuberosum"],
    "Brinjal": ["solanum_melongena"],
    "Chilli": ["capsicum_annuum", "capsicum_frutescens"],
    "Okra": ["abelmoschus_esculentus"],
    "Onion": ["allium_cepa"],
    "Garlic": ["allium_sativum"],
    "Bitter gourd": ["momordica_charantia"],
    "Bottle gourd": ["lagenaria_siceraria"],
    "Pumpkin": ["cucurbita_maxima", "cucurbita_moschata", "cucurbita_pepo"],
    "Cucumber": ["cucumis_sativus"],
    "Ridge gourd": ["luffa_acutangula", "luffa_cylindrica"],
    "Spinach": ["spinacia_oleracea"],
    "Radish": ["raphanus_sativus"],
    "Carrot": ["daucus_carota"],
    "Coriander": ["coriandrum_sativum"],
    "Fenugreek": ["trigonella_foenum-graecum"],
    "Banana": ["musa_acuminata", "musa_balbisiana", "musa_acuminata_×_balbisiana"],
    "Mango": ["mangifera_indica"],
    "Papaya": ["carica_papaya"],
    "Guava": ["psidium_guajava"],
    "Pomegranate": ["punica_granatum"],
    "Citrus": ["citrus_limon", "citrus_aurantifolia", "citrus_reticulata", "citrus_sinensis"],
    "Grape": ["vitis_vinifera"],
    "Coconut": ["cocos_nucifera"],
    "Cashew": ["anacardium_occidentale"],
    "Tea": ["camellia_sinensis"],
    "Coffee": ["coffea_arabica", "coffea_canephora"],
    "Turmeric": ["curcuma_longa"],
    "Ginger": ["zingiber_officinale"],
    "Black pepper": ["piper_nigrum"],
    "Cassava": ["manihot_esculenta"],
    "Sweet potato": ["ipomoea_batatas"],
    "Jackfruit": ["artocarpus_heterophyllus"],
    "Pineapple": ["ananas_comosus"],
    "Colocasia": ["colocasia_esculenta"],
}
# Common field weeds and look-alikes: they teach the model what is *not* one of the crops.
INAT_OTHER: list[str] = [
    "eleusine_indica", "solanum_nigrum", "abutilon_theophrasti", "avena_fatua", "sorghum_halepense",
    "ipomoea_hederifolia", "raphanus_raphanistrum", "brassica_tournefortii", "cenchrus_echinatus",
    "saccharum_spontaneum", "cenchrus_ciliaris", "solanum_torvum",
]
INAT_PER_SPECIES_CAP = 200

# Crop names used in the existing V2/V3 data -> canonical crop (None = "Other").
CROP_ALIASES: dict[str, str | None] = {
    "Bhindi": "Okra", "Lady finger": "Okra", "Moong": "Green gram", "Pigeon Pea": "Pigeon pea",
    "Peas": "Pea", "Lemon": "Citrus", "Sponge gourd": "Ridge gourd", "Canola": "Mustard",
    "Bell Pepper": "Chilli", "Squash": "Pumpkin", "Watermelon": None, "Bean": None, "Tobacco": None,
    "Rose": None, "Crossandra": None, "Chikoo": None, "Moringa": None, "Strawberry": None, "Pepper": None,
    "Cauliflower": None, "Cabbage": None, "Apple": None, "Blueberry": None, "Cherry": None, "Peach": None,
    "Raspberry": None,
}

# ------------------------------------------------------------------ leaf-disease sets
# Project-AgML parquet / image-folder sets. Each label maps to (condition or None, health).
# condition None = the image teaches crop + Healthy/Unhealthy only (label too broad or ambiguous).
# A condition name not in the V2 ontology becomes a new v4 class if it has enough images.
AGML_SETS: list[dict] = [
    {"repo": "Project-AgML/rice_leaf_disease_classification_india", "config_dir": None, "crop": "Rice", "cap": 400,
     "labels": {"Bacterialblight": ("Bacterial Leaf Blight", "Unhealthy"), "Blast": ("Blast", "Unhealthy"),
                "Brownspot": ("Brown Spot", "Unhealthy"), "Tungro": ("Tungro", "Unhealthy")}},
    {"repo": "Project-AgML/COLD_chili_leaf_disease_classification", "config_dir": "raw", "crop": "Chilli", "cap": 300,
     # this set's parquet has no label-name metadata, so labels arrive as numbers in the README order
     "label_names": ["cercospora", "healthy", "mites_and_trips", "nutritional", "powdery mildew"],
     "labels": {"cercospora": ("Cercospora Leaf Spot", "Unhealthy"), "healthy": (None, "Healthy"),
                "mites_and_trips": (None, "Unhealthy"), "nutritional": (None, "Unhealthy"),
                "powdery mildew": ("Powdery Mildew", "Unhealthy")}},
    {"repo": "Project-AgML/COLD_onion_leaf_disease_classification", "config_dir": "raw", "crop": "Onion", "cap": 300,
     "labels": {"Iris yellow virus": ("Iris Yellow Spot Virus", "Unhealthy"),
                "Stemphylium leaf blight and collectrichum leaf blight": (None, "Unhealthy"),
                "healthy": (None, "Healthy"), "purple blotch": (None, "Unhealthy")}},
    {"repo": "Project-AgML/groundnut_leaf_disease_classification", "config_dir": None, "crop": "Groundnut", "cap": 300,
     "label_names": ["ALTERNARIA LEAF SPOT", "HEALTHY", "LEAF SPOT", "ROSETTE", "RUST"],  # numeric labels, README order
     "labels": {"ALTERNARIA LEAF SPOT": (None, "Unhealthy"), "HEALTHY": (None, "Healthy"),
                "LEAF SPOT": ("Tikka Leaf Spot", "Unhealthy"), "ROSETTE": ("Rosette Virus", "Unhealthy"),
                "RUST": ("Rust", "Unhealthy")}},
    {"repo": "Project-AgML/blackgram_plant_leaf_disease_classification", "config_dir": None, "crop": "Black gram", "cap": 300,
     "labels": {"anthracnose": ("Anthracnose", "Unhealthy"), "healthy": (None, "Healthy"),
                "leaf_crinckle": ("Leaf Crinkle Virus", "Unhealthy"), "powdery_mildew": ("Powdery Mildew", "Unhealthy"),
                "yellow_mosaic": ("Mosaic Virus", "Unhealthy")}},
    {"repo": "Project-AgML/potato_leaf_disease_classification", "config_dir": None, "crop": "Potato", "cap": 300,
     "labels": {"Bacteria": (None, "Unhealthy"), "Fungi": (None, "Unhealthy"), "Healthy": (None, "Healthy"),
                "Nematode": (None, "Unhealthy"), "Pest": (None, "Unhealthy"), "Phytopthora": ("Late Blight", "Unhealthy"),
                "Virus": (None, "Unhealthy")}},
    {"repo": "Project-AgML/banana_leaf_disease_classification", "config_dir": None, "crop": "Banana", "cap": 300,
     "labels": {"healthy": (None, "Healthy"), "segatoka": ("Sigatoka Leaf Spot", "Unhealthy"),
                "xamthomonas": (None, "Unhealthy")}},
    # TOM2024 (Cameroon): tomato, onion and maize field photos; crop comes from the crop_type column.
    {"repo": "Project-AgML/TOM2024_disease_classification", "config_dir": "raw", "crop": None, "cap": 300,
     "crop_column": "crop_type", "crop_values": {"tomato": "Tomato", "onion": "Onion", "maize": "Maize"},
     # alternaria on tomato is early blight; on onion it is purple blotch, so it only names a condition for tomato.
     "labels": {"abiotic-disease-d": (None, "Unhealthy"),
                "alternaria-d": {"Tomato": ("Early Blight", "Unhealthy"), "*": (None, "Unhealthy")},
                "alternaria-mite-d": (None, "Unhealthy"), "aphids-p": ("Aphid", "Unhealthy"),
                "bacterial-floundering-d": (None, "Unhealthy"), "blossom-end-rot-d": (None, "Unhealthy"),
                "bulb-blight-d": (None, "Unhealthy"), "caterpillar-p": (None, "Unhealthy"),
                "curvulariosis-d": ("Curvularia Leaf Spot", "Unhealthy"), "excess-nitrogen-d": (None, "Unhealthy"),
                "fusarium-d": (None, "Unhealthy"), "healthy-fruit": (None, None), "healthy-leaf": (None, "Healthy"),
                "helicoverpa-armigera-p": (None, "Unhealthy"), "helminthosporiosis-d": (None, "Unhealthy"),
                "mite-d": ("Mites", "Unhealthy"), "rust-d": ("Rust", "Unhealthy"), "spodoptera-frugiperda-a": (None, None),
                "spodoptera-frugiperda-p": ("Fall Armyworm", "Unhealthy"), "stripe-d": (None, "Unhealthy"),
                "sunburn-d": (None, "Unhealthy"), "tomato-late-blight-d": ("Late Blight", "Unhealthy"),
                "tuta-absoluta-p": ("Leaf Miner", "Unhealthy"), "virosis-d": (None, "Unhealthy")}},
]
# Crops that only appear through the disease sets (no iNatAg archive) still become crop classes.
EXTRA_CROPS = ["Black gram"]

# A new (non-V2) condition becomes a v4 class only with at least this many training images.
MIN_NEW_CONDITION_TRAIN = 80
