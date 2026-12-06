# AgriGuardian V2.1 condition-classifier diagnosis

## Evidence and fixed baselines

This diagnosis uses the actual local AgriGuardian checkout, current V2 split CSVs, V2 condition report/confusion matrix, ontology, dataset builder and training scripts. Dataset rows remain untouched. V2 uses 760 train, 178 validation and 172 test images; global SHA256 split leakage is reported as zero.

| Model | Test accuracy | Macro precision | Macro recall | Macro F1 | Weighted F1 |
|---|---:|---:|---:|---:|---:|
| V2 Health Gate, EfficientNet-B0 | 84.00% | 76.30% | 75.65% | 75.97% | not recorded in committed summary |
| V2 flat condition classifier, EfficientNet-B0, 24 classes | 66.28% | 58.93% | 59.06% | **57.58%** | 66.29% |

The Health Gate code, data and checkpoint are out of scope and remain unchanged.

## Failure modes visible in the fixed test report

The weighted F1 is 8.71 percentage points above Macro F1, showing that performance is carried by some stronger classes while minority-class performance is poor. Best reported F1s include Fall Armyworm Symptoms 94.12%, White Stem Borer 94.12%, Fall Armyworm 92.31%, Sorghum Downy Mildew 85.71%, Yellow Stem Borer 85.71%, Rice Skipper 84.21%, Brown Spot 82.35%, and Leaf Sheath Blight 82.35%. Weak classes are Mosaic Virus 0%, Papaya Ring Spot Virus 0%, Thrips 0%, Anthracnose 20%, Leaf Miner 28.57%, Leaf Curl Virus 33.33%, Shoot and Fruit Borer 33.33%, and Powdery Mildew 46.15%. Their test supports are tiny: 3, 2, 6, 4, 2, 8, 4, and 6, respectively; consequently their F1 estimates are noisy.

The condition/source cross-tab in the 760-row training split shows a severe shortcut risk. ICAR contributes 512 rows and Digital Green 248. There are 11 ICAR-only conditions: Bacterial Leaf Blight, Curvularia Leaf Spot, Fall Armyworm Symptoms, False Smut, Leaf Folder, Leaf Sheath Blight, Maydis Leaf Blight, Rice Skipper, Sorghum Downy Mildew, White Stem Borer, Yellow Stem Borer. Nine are Digital-Green-only: Anthracnose, Leaf Curl Virus, Leaf Miner, Mites, Mosaic Virus, Papaya Ring Spot Virus, Powdery Mildew, Shoot and Fruit Borer, Thrips. Reweighting can adjust exposure, but it cannot create missing within-class domain variation.

Crop is confounded with both condition and source. ICAR is concentrated in rice and maize (the training split has 275 rice and 279 maize images, 554/760 combined); Digital Green contributes most other crops. The next largest crop counts are chilli 58, brinjal 30, mango 21, bean 17, papaya 15, potato 13, and tomato 11; all remaining individual crops have at most 6 examples each. For example, Papaya Ring Spot Virus is papaya-only, Shoot and Fruit Borer is brinjal-only, Leaf Curl Virus is mainly chilli plus a smaller tomato component, and Anthracnose is mango/chilli/papaya. The flat head does not use crop context. However, source-exclusive conditions mean a crop-aware head alone cannot identify whether the original source shortcut is being replaced by another shortcut.

The fixed confusion matrix shows Curvularia Leaf Spot confused with Turcicum Leaf Blight (3 of 8) and Maydis Leaf Blight (1); Maydis is also confused with Curvularia/Turcicum (2 each). Anthracnose is predicted as Leaf Curl Virus twice and Papaya Ring Spot Virus once (only one correct of four). Mosaic Virus has zero correct of three and is predicted as Leaf Miner, Mites and Powdery Mildew. Thrips has zero correct of six. These failures suggest both data scarcity and visual overlap.

## Controlled experiment implications

1. Reuse the exact V2 split rows and fixed test set. No resplitting, test augmentation or test-driven tuning.
2. Test crop/category auxiliary supervision independently first; condition Macro F1 remains the primary endpoint.
3. Test source-balanced sampling independently. It may help shared-source classes but cannot fix source-exclusive classes.
4. Test minority-class handling independently, then a combined model and a stronger pretrained model sized for approximately 8 GB VRAM.
5. Select checkpoints only by validation Macro F1. Record all requested aggregate and per-class metrics, confusion matrices, configs and histories.
6. Keep all 24 classes, even if difficult. Prioritize new independently captured field/smartphone examples for weak classes and source-exclusive class/domain gaps.

## Data integrity and reproducibility

The V2 builder already groups records by SHA256 globally. V2.1 derives from the frozen V2 train/validation/test manifests and must revalidate that each digest occurs in exactly one split. It writes only under `datasets/processed/agri_guardian_v2_1/` and `models/vision/v2_1/`; it never rewrites V2 files. Exact script commands and per-experiment outcomes are tracked in `docs/ml/v2_1_results.md`.
