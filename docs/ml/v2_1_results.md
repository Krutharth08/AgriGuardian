# AgriGuardian V2.1 experiment results

## Decision

The best fixed-test result is **Experiment D (pretrained ConvNeXt-Tiny)**: test Macro F1 **61.65%**, up from the V2 flat-classifier baseline of **57.58%**, an absolute gain of **4.07 percentage points**. Keep D as the best experimental candidate. It is not ready to replace the production model: the test set has only 172 images, several classes have 2–8 test examples, and training reached 100% Macro F1 while validation stayed at 66.83%.

The combined E run did not improve on the baseline. Crop-aware A, source-balanced B, and minority-loss C also failed to beat it. No external dataset was downloaded. The Health Gate remains unchanged.

## Fixed evaluation protocol

- Original V2 split rows were copied to the V2.1 namespace without resplitting: 760 train, 178 validation, 172 test.
- The builder recomputed every image SHA256 from its bytes, verified it against the V2 manifest, and found zero cross-split SHA256 groups across 1,090 unique image groups.
- Each run selected its checkpoint by validation Macro F1 and evaluated the fixed test once with deterministic resize/normalization only.
- All 24 classes were retained. No test augmentation or test-driven parameter selection was used.
- All requested per-run artifacts are saved under `models/vision/v2_1/{A..E}/`: configuration, training history, classification report, per-class metrics, confusion matrix, and aggregate test metrics. Checkpoints are local ignored weights and are not included in source control.

## Comparison against the V2 test baseline

| Run | Intervention | Accuracy | Macro precision | Macro recall | Macro F1 | Weighted F1 | Δ Macro F1 vs V2 |
|---|---|---:|---:|---:|---:|---:|---:|
| V2 | EfficientNet-B0, 24 classes | 66.28% | 58.93% | 59.06% | **57.58%** | 66.29% | — |
| A | EfficientNet-B0 with crop and condition-category auxiliary heads | 65.70% | 60.67% | 57.71% | 56.95% | 65.68% | −0.63 pp |
| B | EfficientNet-B0 with source-balanced sampling within class | 61.05% | 57.42% | 53.66% | 52.60% | 60.86% | −4.98 pp |
| C | EfficientNet-B0 with effective-number focal loss | 64.53% | 58.56% | 56.11% | 55.30% | 64.67% | −2.28 pp |
| D | Pretrained ConvNeXt-Tiny | **70.93%** | **62.64%** | **61.85%** | **61.65%** | **71.20%** | **+4.07 pp** |
| E | ConvNeXt-Tiny + crop/category heads + source balancing + focal loss | 65.70% | 58.70% | 57.12% | 56.61% | 65.41% | −0.97 pp |

The V2.1 runs share the fixed split, 224-pixel inputs, train augmentation, seed, optimizer family, and validation selection rule. The historical V2 run used a different optimizer schedule and budget (30 epochs, learning rate 1e-3, ReduceLROnPlateau; V2.1 used 25 maximum epochs, learning rate 3e-4 and cosine scheduling). Therefore the measured D gain is real on the fixed test protocol, but it cannot be attributed solely to changing the backbone. Treat it as an experimental improvement that should be reproduced with a matched historical training schedule before deployment.

## D per-class F1 changes

The following values compare the fixed 172-image test report. The test support is unchanged between rows.

| Condition | V2 F1 | D F1 | Δ F1 (pp) | Support |
|---|---:|---:|---:|---:|
| Anthracnose | 20.00% | 18.18% | −1.82 | 4 |
| Aphid | 78.26% | 74.07% | −4.19 | 14 |
| Bacterial Leaf Blight | 75.00% | 93.33% | +18.33 | 8 |
| Brown Spot | 82.35% | 77.78% | −4.58 | 8 |
| Curvularia Leaf Spot | 53.33% | 75.00% | +21.67 | 8 |
| Fall Armyworm | 92.31% | 96.30% | +3.99 | 14 |
| Fall Armyworm Symptoms | 94.12% | 100.00% | +5.88 | 8 |
| False Smut | 70.59% | 77.78% | +7.19 | 8 |
| Leaf Curl Virus | 33.33% | 40.00% | +6.67 | 8 |
| Leaf Folder | 61.54% | 87.50% | +25.96 | 8 |
| Leaf Miner | 28.57% | 0.00% | −28.57 | 2 |
| Leaf Sheath Blight | 82.35% | 80.00% | −2.35 | 8 |
| Maydis Leaf Blight | 57.14% | 62.50% | +5.36 | 8 |
| Mites | 66.67% | 25.00% | **−41.67** | 5 |
| Mosaic Virus | 0.00% | 0.00% | 0.00 | 3 |
| Papaya Ring Spot Virus | 0.00% | 40.00% | **+40.00** | 2 |
| Powdery Mildew | 46.15% | 40.00% | −6.15 | 6 |
| Rice Skipper | 84.21% | 87.50% | +3.29 | 8 |
| Shoot and Fruit Borer | 33.33% | 28.57% | −4.76 | 4 |
| Sorghum Downy Mildew | 85.71% | 93.33% | +7.62 | 8 |
| Thrips | 0.00% | 15.38% | +15.38 | 6 |
| Turcicum Leaf Blight | 57.14% | 87.50% | **+30.36** | 8 |
| White Stem Borer | 94.12% | 94.12% | 0.00 | 8 |
| Yellow Stem Borer | 85.71% | 85.71% | 0.00 | 8 |

D improves 13 classes, leaves 3 unchanged, and lowers 8. The largest gains are Papaya Ring Spot Virus, Turcicum Leaf Blight, Leaf Folder, Curvularia Leaf Spot and Bacterial Leaf Blight. The largest losses are Mites and Leaf Miner; Mosaic Virus remains at zero. Small supports make several of these deltas unstable.

## Remaining weaknesses and data need

The source/crop imbalance remains severe. In the 760-row train set, ICAR contributes 512 examples and Digital Green 248. Eleven conditions have ICAR-only training examples and nine have Digital-Green-only examples. Rice and maize account for 554/760 training rows; many Digital Green labels are tied to a distinct crop, source, or both. Sampling and larger backbones cannot invent new field domains for classes that currently have none. The inference module reports raw softmax values only; confidence calibration was not measured, so these values are not calibrated probabilities.

**More real data is required** before production use. Target independently captured Indian field/smartphone images for Mosaic Virus, Leaf Miner, Mites, Anthracnose, Papaya Ring Spot Virus, Thrips, Shoot and Fruit Borer, Powdery Mildew and cross-source versions of the ICAR-only diagnoses. Preserve agronomist verification, crop/source/site metadata and global SHA256 grouping. The pre-acquisition audit and candidate sources are in [`dataset_expansion_plan.md`](dataset_expansion_plan.md). No external data was acquired for these runs.

## Reproduction commands

From the AgriGuardian repository root, using its existing Windows environment:

```powershell
.venv\Scripts\python.exe scripts\dataset\v2_1\build_v2_1_dataset.py
.venv\Scripts\python.exe scripts\training\v2_1\run_v2_1_experiments.py --experiment A
.venv\Scripts\python.exe scripts\training\v2_1\run_v2_1_experiments.py --experiment B
.venv\Scripts\python.exe scripts\training\v2_1\run_v2_1_experiments.py --experiment C
.venv\Scripts\python.exe scripts\training\v2_1\run_v2_1_experiments.py --experiment D
.venv\Scripts\python.exe scripts\training\v2_1\run_v2_1_experiments.py --experiment E
.venv\Scripts\python.exe scripts\training\v2_1\summarize_v2_1_results.py
```

The pretrained ConvNeXt-Tiny weights are fetched by torchvision if they are not cached. `models/vision/v2_1/inference.py` loads the local D checkpoint and returns top-k condition predictions with raw, uncalibrated softmax confidence. Checkpoint weights are intentionally excluded from the repository; rerun D locally to produce `models/vision/v2_1/D/convnext_tiny/best.pth`.
