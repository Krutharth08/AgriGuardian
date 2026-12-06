# Aerial spot model checkpoints (`aerial_spot_detector`)

One folder per trained version (`v1/`, `v2/`, …). Each folder is written by `scripts/aerial/` and is never overwritten once `evaluation.json` has `status: "evaluated"`.

| File | Meaning |
|---|---|
| `best.pth` | LR-ASPP MobileNetV3-Large (torchvision, BSD-3), 1 output channel. Keys: `model_state_dict`, `arch`, `detects`, `cell_m`, `agriguardian_version`, `recipe`. |
| `evaluation.json` | Pre-registered operating point and release bar, test metrics, per-dataset metrics, dataset licences, `test_split_sha256`, `checkpoint_sha256`, `releasable`. |
| `test_per_image.csv`, `train_log.txt`, `pipeline_log.txt`, `pipeline_state.json`, `last.pth`, `train_done.json` | Reports, logs and resume state. |

The app (`backend/app/services/aerial_inference.py`) loads `AGRIGUARDIAN_AERIAL_CHECKPOINT` (default `models/vision/aerial/v1/best.pth`) **only** if the evaluation file next to it says `releasable: true`, its metrics pass the bar when re-checked, and its `checkpoint_sha256` matches. Otherwise the spot map reports the model as unavailable, and spraying falls back to the operator's manual cell selection or the full field.

No checkpoint is committed here yet. See `docs/ml/aerial_model.md` for datasets, licences, commands and the labelling loop.
