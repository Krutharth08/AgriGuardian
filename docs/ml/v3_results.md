# AgriGuardian v3 training results (24 November 2026)

## Decision

**Production stays on V2 Health Gate + V2.1 D condition classifier.** The fine-tuned v3 condition classifier is kept as an opt-in alternative:

```text
AGRIGUARDIAN_CONDITION_CHECKPOINT=models/vision/v3_finetuned/condition_classifier/best.pth
```

It met the pre-agreed rule (higher Macro F1 than production on both test sets), but on the frozen V2 field-photo test its Macro F1 gain (+0.36 points) is smaller than one image's effect and its accuracy is lower (68.6% vs 70.9%), so the owner chose to keep V2.1 as the default.

## What was trained

| Stage | Data | Selection |
|---|---|---|
| v3 (stage 1) | V2 train + external CC BY 4.0 images (PlantDoc, Mendeley papaya), capped per source and label | Validation Macro F1 on V2 + external validation |
| v3_finetuned (stage 2) | Initialised from stage 1; fine-tuned on V2 field photos only (ICAR, Digital Green), lr 1e-4 | Validation Macro F1 on V2 field-photo validation only |

Architectures and preprocessing are unchanged from production (EfficientNet-B0 Health Gate; ConvNeXt-Tiny condition classifier, 224×224). No test split was used for training or checkpoint selection. Hardware: NVIDIA GeForce RTX 5060 Laptop GPU (8 GB), torch 2.14.1+cu132.

Dataset build (`scripts/v3/build_v3_dataset.py`, audit in `datasets/processed/agri_guardian_v3/build_audit.txt`): 6,204 external images found, 0 byte-identical to V2 images, 187 exact duplicates grouped, no SHA256 overlap between splits. The Ghana crop-pest dataset was not used: the Mendeley API did not return its folder listing.

## Results

Production and candidates were scored by the same code (`scripts/v3/train_v3.py`) with production preprocessing.

**Frozen V2 field-photo test** (the original benchmark; ICAR + Digital Green):

| Model | Health Gate acc / Macro F1 (n=275) | Condition acc / Macro F1 (n=172) |
|---|---|---|
| Production (V2 / V2.1 D) | **83.64% / 75.57%** | **70.93%** / 61.65% |
| v3 stage 1 | 77.45% / 70.84% | 63.95% / 55.50% |
| v3 fine-tuned | 79.27% / 73.31% | 68.60% / **62.01%** |

**External test** (PlantDoc + Mendeley papaya images held out by hash):

| Model | Health Gate acc / Macro F1 (n=260) | Condition acc (n=240) |
|---|---|---|
| Production | 67.69% / 66.83% | 28.75% |
| v3 fine-tuned | **91.15% / 91.12%** | **90.42%** |

The external condition Macro F1 (9.3% vs 26.8%) averages over all 24 classes although only a few occur in that split, so accuracy is the more meaningful external number. External scores may be optimistic: exact duplicates were removed, but near-duplicate photos (for example the same leaf saved as PNG and JPG) were not.

Per-class F1 on the frozen test, v3 fine-tuned vs production: gains on Mosaic Virus (0.00→0.67, 3 images), Mites (0.25→0.46), Powdery Mildew, Papaya Ring Spot Virus, Brown Spot; losses on Bacterial Leaf Blight (0.93→0.71), Leaf Folder, Turcicum Leaf Blight, Aphid; Thrips and Anthracnose fell to 0. Full reports: `models/vision/v3_finetuned/condition_classifier/test_v2_frozen_*_classification_report.csv`.

## Conclusion

Adding public images from other countries and photo styles did not make the models meaningfully better on Indian field photos. The limiting factor is the small number of field photos for rare conditions (2–8 test images for several classes). The most useful next step is collecting reviewed field photos for Thrips, Mosaic Virus, Papaya Ring Spot Virus, Leaf Miner and Anthracnose, for example from admin-confirmed analysis feedback.

## Reproduce

```powershell
.\.venv\Scripts\python.exe scripts\v3\run_v3_pipeline.py      # download, build, stage-1 training, comparison
.\.venv\Scripts\python.exe scripts\v3\train_v3.py --finetune   # stage 2
```

## Data attribution (CC BY 4.0)

- PlantDoc: D. Singh, N. Jain, P. Jain, P. Kayal, S. Kumawat, N. Batra. *PlantDoc: A Dataset for Visual Plant Disease Detection.* CoDS-COMAD 2020. https://github.com/pratikkayal/PlantDoc-Dataset (file names shortened on extraction; mapping in `datasets/raw/plantdoc/extracted_short/name_map.csv`).
- Papaya Leaf Disease Image Dataset, Mendeley Data, V1, doi:10.17632/3kwgxg4stb.1.

Existing V1, V2 and V2.1 checkpoints, datasets and evaluation files were not modified.

## Crop Validator v1 (24 November 2026): not released

Purpose: identify the crop in a photo and flag a confident mismatch with the selected crop cycle. EfficientNet-B0, Health Gate preprocessing, classes = crops with at least 30 field training photos (Brinjal, Chilli, Maize, Mango, Papaya, Potato, Rice, Tomato) plus "Other". Selection on field-photo validation only. Pre-registered release bar: frozen field-photo test accuracy ≥ 85% and Macro F1 ≥ 75%.

| Test split | Accuracy | Macro F1 |
|---|---|---|
| Frozen V2 field photos (n=275) | 81.45% | 70.19% |
| External (n=260) | 88.85% | 44.85% |

**Result: below the bar, so the app keeps the crop check off** (`optional_models.crop_validator = disabled_below_release_bar`). Rice (F1 0.94) and Maize (0.95) are reliable; the failure is the "Other" class (recall 0.48), which pools about 50 crops with few photos each, so many non-listed crops were assigned to a listed crop and would have produced false mismatch warnings. Tomato has only 5 test photos.

The frozen test has now informed this diagnosis, so a redesigned validator (for example fewer classes) must be judged on newly collected field photos rather than on this split. Collecting reviewed photos of the commonly grown "Other" crops (wheat, mustard, onion, groundnut, bean, chickpea) is the way to make the crop check usable.
