# Aerial spot model (`aerial_spot_detector`) and video aggregation: ML notes

Status (2026-12-02): **code complete, no real model trained yet.** Nothing in this document is a measured result on real data. Training runs on the owner's PC (`run_aerial_pipeline.py`). With the data that can be licensed today, the model is expected to finish **not releasable** (see "Why v1 will not be released"). The app then uses the operator-manual or full-field fallback (spec §G.3), which is the intended safe behaviour.

## 1. What the model does

- Input: one nadir RGB survey image and its ground sampling distance (`gsd_cm`, computed by the backend from altitude and camera HFOV).
- Output: per-patch probability that the patch needs treatment for the declared class `detects` (v1: `weed`). Each patch is one grid cell of `cell_m` = 5 m at the image's GSD. Row 0 is the image top. A patch is `None` when its score lies in the abstain band.
- Whole-image `rejected_input` when the GSD is missing or outside ×0.5–×2 of the training GSD, or the image is blurred, under-/over-exposed or more than 30% clipped.
- `status()` is `ready` only when `models/vision/aerial/<version>/evaluation.json` has `releasable: true`, the recorded metrics really meet the bar (re-checked at load), and the checkpoint SHA-256 matches the evaluated file. Otherwise the state is `unavailable`, `disabled_below_release_bar` or `error`, and no prediction is ever made.
- Compatibility (spec §G.3): a `weed` model is used only for KB entries with `target_type: weed`. It never places fungicide or insecticide spots.

## 2. Model choice and licences

| Part | Choice | Licence |
|---|---|---|
| Architecture | torchvision `lraspp_mobilenet_v3_large`, 1 output channel (sigmoid) | BSD-3-Clause (torchvision code) |
| Backbone init | `MobileNet_V3_Large_Weights.IMAGENET1K_V1` (ImageNet). Use `--no-pretrained` to avoid it. | torchvision docs: pre-trained weights "may have their own licenses or terms and conditions … derived from the dataset used for training. It is your responsibility to determine whether you have permission" ([docs.pytorch.org/vision/stable/models.html](https://docs.pytorch.org/vision/stable/models.html)). The production V2/V2.1 models already use ImageNet-initialised torchvision backbones. |
| Not used | Ultralytics YOLO (AGPL-3.0). SegFormer: NVIDIA's original weights are under a non-commercial NVIDIA licence. | – |

Why LR-ASPP: it is small (~3 M parameters), fast on CPU for the API, comfortably inside 8 GB VRAM with AMP, and it is pure torchvision (already a dependency). The output is rasterised to the `grid.prob` contract.

## 3. Datasets and licences (checked 2026-12-02)

| Key | Content | Licence (evidence) | Commercial use | Default pipeline | Link |
|---|---|---|---|---|---|
| `weedsgalore` | Maize field, Germany. 156 labelled UAV images, 5 bands (R,G,B,RE,NIR), GSD 0.25 cm, semantic masks (bg, maize, 4 weed classes), 4 dates | CC BY 4.0 (GFZ/weedsgalore README: "distributed under the Creative Commons Attribution (CC BY) Licence"; GFZ data README: CC BY 4.0). Code Apache-2.0 | yes, with attribution | **yes** (direct HTTPS, 321 MB, no published checksum: SHA-256 recorded on first download) | https://doidata.gfz.de/weedsgalore_e_celikkan_2024/ · paper arXiv:2502.13103 |
| `cofly` | Cotton field. 201 annotated RGB frames (1280×720) at 5 m altitude. Pixel masks: Johnson grass, purslane, field bindweed. GSD not published | CC BY 4.0 (Zenodo record 6697343). The GitHub repo shows GPL-3.0; the Zenodo copy is used | yes, with attribution | **yes** (Zenodo, 1.2 GB, MD5 006db24a62311a9bdf5636b92a8c0da3 verified by the script) | https://zenodo.org/records/6697343 |
| `agriculture_vision` | US farmland, 10 cm GSD, anomaly masks (nutrient deficiency, weed cluster, …) | Agriculture-Vision Dataset Terms of Use: "for the sole purpose of developing non-commercial research applications"; no use "in connection with any commercial product or service" | **no: research only** | no (manual `aws s3 sync --no-sign-request`; `--include-research-only` makes the model non-releasable) | https://agriculture-vision.intelinair.com/Agriculture-Vision+Dataset+Terms+of+Use.pdf · s3://intelinair-data-releases/agriculture-vision/ |
| `weedmap` | Sugar beet, multispectral orthomosaics/tiles, crop/weed labels, ~1 cm GSD | **not stated** on the official page; the ETH Research Collection record could not be opened from the build environment | unknown, so not used | no | https://projects.asl.ethz.ch/datasets/weedmap-2018/ · https://doi.org/10.3929/ethz-c-000788571 |
| `pdt` | Pine trees damaged by red turpentine beetle, 150 m altitude, bounding boxes (China) | CC BY 4.0 (Hugging Face metadata only; paper/GitHub state none) | yes (tag) | no: wrong domain (forest trees, boxes, no GSD) | https://huggingface.co/datasets/qwer0213/PDT_dataset |
| `cwc` | "Common Weed and Crop": compiled close-up images (800×600) | CC BY 4.0 tag, but compiled from third-party sources whose terms are not stated | unclear, so not used | no: not aerial | https://huggingface.co/datasets/qwer0213/CWC_dataset |
| `indian_paddy` | arXiv 2601.01084: 42,430 UAV RGB + multispectral paddy images, Chodavaram, Krishna district, Andhra Pradesh (IIT Tirupati + DroneHub). GSD ~1 cm. **Growth-stage folders only: no disease, pest or weed labels** | CC BY 4.0 (IEEE DataPort page) | yes | no: IEEE DataPort subscription/login, ~327 GB, unlabelled. Usable only after the owner labels a subset (§8) | https://ieee-dataport.org/documents/indian-multi-stage-paddy-crop-tracking-based-uav-multispectral-and-rgb-image-dataset (doi:10.21227/475s-fq42) · https://arxiv.org/abs/2601.01084 |

Attribution (CC BY 4.0) is recorded in each `datasets/raw/aerial/<key>/PROVENANCE.json` and in `evaluation.json → dataset_licences`. Before any public release, add these attributions to the app's credits:
- E. Celikkan et al., *WeedsGalore: A Multispectral and Multitemporal UAV-based Dataset for Crop and Weed Segmentation in Agricultural Maize Fields*, WACV 2025 (arXiv:2502.13103), GFZ Data Services, CC BY 4.0.
- M. Krestenitis et al., *CoFly-WeedDB: A UAV image dataset for weed detection and species identification*, Data in Brief 2022, doi:10.5281/zenodo.6697343, CC BY 4.0.

Limits of this check: the build environment's network proxy blocked direct downloads, so the default URLs were checked through the publishers' pages and not byte-downloaded. Inside the archives, the folder layout is taken from the publishers' code and descriptions (WeedsGalore: `src/datasets/weedsgalore/weedsgalore.py`, `<date>/images/<id>_{R,G,B}.png`, `<date>/semantics/<id>.png`, 0 = background, 1 = maize, >1 = weed; CoFly: `images/`, `labels_1d/` with 0 = background, 1–3 = weeds). If a real archive differs, the build stops with a clear message instead of guessing (unmapped mask values also stop it).

## 4. Splits (leakage-free, frozen)

`scripts/aerial/build_aerial_manifests.py`. The full rules are in its docstring:
- Group = **site (field)**. Test is chosen per site, so no image of a test field or flight is ever in train or validation. With today's data: WeedsGalore (the only site with a published GSD) becomes the **test** site. CoFly is used for train and validation (validation by image hash, about 15%; it can share the field with training, test never does).
- The owner's Indian sites take precedence for test (the lowest-hash one if there are 1–2, otherwise about one third).
- On first build, `split_record.json` freezes the test image ids and `test_split_sha256`. Training refuses to run if `test.csv` changes. A new test split needs `--refreeze` into a **new** data folder.

## 5. Training, operating point and the pre-registered release bar

`train_aerial.py`: BCE (pos_weight) + Dice, random 512-px crops, flips/rot90, mild colour jitter, AdamW, cosine LR, AMP on CUDA, up to 60 epochs with early stopping (patience 12) and a 150-minute budget. The checkpoint is selected on validation pixel IoU. On **validation only** it then picks:
- the operating threshold: the highest-precision threshold with recall ≥ 0.85 (otherwise the best-F1 threshold, recorded as such);
- the abstain band: the widest ±δ (δ ≤ 0.20) abstaining on ≤ 10% of validation patches;
- the blur limit: 0.5 × the 5th percentile of train+val image sharpness;
- the GSD range: ×0.5–×2 of the median training GSD (sources without a published GSD do not count).

It then writes `evaluation.json` with `status: "pre_registered"` **before** any test image is scored. `evaluate_aerial.py` scores the frozen test split once with those fixed values and sets `releasable` through the same `check_release()` the app uses at load time.

Patch definition: score = 95th percentile of pixel probabilities in the patch. Truth = positive if ≥ 1% of its labelled pixels are positive. A patch with < 50% labelled pixels is ignored.

**Release bar** (`aerial_inference.RELEASE_BAR`, copied into evaluation.json). All conditions must hold on the frozen test split:
1. patch recall ≥ 0.85 and patch precision ≥ 0.60 at the validation-chosen threshold, on non-abstained patches;
2. pixel IoU(positive) ≥ 0.50 at that threshold;
3. abstention rate ≤ 20% (patches in the band plus all patches of rejected images);
4. at least 30 positive **and** 30 negative test patches (added so that an all-positive test set cannot pass trivially);
5. at least one **Indian-field** test set with recall ≥ 0.80 and ≥ 30 positive patches;
6. every training dataset cleared for commercial use, and a known training GSD (so that the input GSD range can be enforced);
7. after that, a human reviews `evaluation.json` before the registry row becomes `AVAILABLE` (spec §G.3).

### Why v1 will not be released
With only WeedsGalore and CoFly: (a) there is **no Indian labelled aerial test set** (bar 5); (b) CoFly has no published GSD, so the training GSD range is unknown (bar 6); (c) at 0.25 cm GSD each WeedsGalore image covers about 1.5 m, so every test image is one 5 m patch and almost all contain weeds, leaving too few negative patches (bar 4). The pipeline will therefore end with `PIPELINE_DONE releasable=false`. This is the expected and correct result, not a failure. The trained checkpoint is still useful as a starting point once the owner's own footage exists (§8).

## 6. Commands (Windows PowerShell, from the repository root)

Keep the repository in a short path (for example `C:\ag\AgriGuardian`) because of the 260-character limit. One-time: `.\.venv\Scripts\python.exe -m pip install av==19.0.2` (video only; the aerial scripts need no extra packages).

```powershell
# Everything, unattended and resumable (fetch -> build -> train -> evaluate):
.\.venv\Scripts\python.exe scripts\aerial\run_aerial_pipeline.py

# Watch progress (the last line becomes PIPELINE_DONE releasable=<bool> or PIPELINE_FAILED <reason>):
Get-Content models\vision\aerial\v1\pipeline_log.txt -Wait -Tail 30

# Individual stages:
.\.venv\Scripts\python.exe scripts\aerial\fetch_aerial_datasets.py --list
.\.venv\Scripts\python.exe scripts\aerial\fetch_aerial_datasets.py
.\.venv\Scripts\python.exe scripts\aerial\build_aerial_manifests.py --detects weed
.\.venv\Scripts\python.exe scripts\aerial\train_aerial.py --detects weed --version v1
.\.venv\Scripts\python.exe scripts\aerial\evaluate_aerial.py --version v1
```

Outputs: `datasets/raw/aerial/<key>/` (archives, extracted `x/`, PROVENANCE.json), `datasets/processed/aerial/weed/` (PNGs, `train/val/test.csv`, `split_record.json`, `build_summary.json`), and `models/vision/aerial/v1/` (`best.pth`, `last.pth`, `evaluation.json`, `test_per_image.csv`, `train_log.txt`, `pipeline_log.txt`, `pipeline_state.json`). An evaluated folder is never overwritten. Use `--version v2` for a new run.

**Expected resources (estimates, not measured here; no GPU in the build environment):** downloads ~1.5 GB, plus ~1 GB of processed PNGs. LR-ASPP MobileNetV3 at batch 8 × 512² with fp16 AMP should use well under 4 GB of VRAM on the RTX 5060 Laptop 8 GB. With ~170 training images and 800 random crops per epoch, an epoch should take under a minute, so 60 epochs should take well under 1 hour. The hard cap is `--max-minutes 150`. Windows defaults to `num_workers=0`.

If the ImageNet backbone download fails, training continues from random initialisation and records this in `evaluation.json → training.pretrained_backbone = null`.

## 7. Honest limitations
- The public licensed data is **not Indian**: cotton (CoFly) and German maize (WeedsGalore), with very low-altitude imagery (≤ 5 m, sub-centimetre GSD). Survey flights at about 30 m (~1 cm GSD) are out of range for such a model, and the GSD gate will reject them.
- Only `weed` is covered. No licensed aerial data was found for disease symptoms or crop stress with commercial terms (Agriculture-Vision is research-only), so disease/pest orders always use manual or full-field spraying.
- The georeferencing assumptions (nadir, flat terrain) and the 1-cell dilation are on the backend side (spec §F.2).
- The sandbox tests use random weights on synthetic tensors. They check the code paths, not accuracy.

## 8. Labelling loop: adding your own drone footage

1. **Fly**: nadir camera (gimbal −90°), fixed altitude (for example 30 m), 70–80% overlap, clear light, no motion blur. Record altitude AGL, camera model, sensor width (mm), focal length (mm) and image width (px).
2. **GSD** (cm/px) = sensor_width_mm × altitude_m × 100 / (focal_length_mm × image_width_px). Keep it the same as the altitude you will survey at in production.
3. **Label** with an open-source tool: CVAT (MIT) or Label Studio (Apache-2.0). Draw polygons for areas that **need treatment** for one `detects` class (for example weed patches). Export per-image masks as 8-bit PNG: 0 = no treatment, 1 = needs treatment, 255 = not labelled or unsure. Label whole images where possible, because negative areas matter as much as positive ones. Aim for ≥ 30 positive and ≥ 30 negative 5 m cells per test field.
4. **Place the files** (one folder per field = site, one subfolder per flight/date):
   ```
   datasets\aerial_own\<field-name>\site.json
   datasets\aerial_own\<field-name>\<yyyy-mm-dd>\images\IMG_0001.JPG
   datasets\aerial_own\<field-name>\<yyyy-mm-dd>\masks\IMG_0001.png
   ```
   `site.json`: `{"country": "IN", "crop": "Rice", "detects": "weed", "gsd_cm": 0.9, "commercial_ok": true, "licence": "owner's own data"}`
   Only images that have a mask are used. Get consent from the farmer for field imagery, consistent with the app's consent flag.
5. **Rebuild with a new frozen test split** (a new folder, so the old evaluation stays reproducible) and train a new version:
   ```powershell
   .\.venv\Scripts\python.exe scripts\aerial\run_aerial_pipeline.py --version v2 --data-dir datasets\processed\aerial\weed_v2 --skip-fetch
   ```
   The first build of `weed_v2` puts one Indian field (or about one third of them) into test automatically. Use at least 3 labelled Indian fields so that some remain for training.
6. Review `models\vision\aerial\v2\evaluation.json`. Only if `releasable` is true **and** a human agrees does the admin set the registry row to `AVAILABLE` and `AGRIGUARDIAN_AERIAL_CHECKPOINT` point to `models/vision/aerial/v2/best.pth`.

## 9. Video aggregation (`vote_v1`) and the sharpness threshold

`backend/app/services/video_analysis.py` implements spec §G.2 exactly. The rule is pre-registered, and no parameter was tuned on any test set. Sampling: `n = min(16, floor(duration × 1 fps))` frames at the centres of `n` equal time slices. For each sample, the first decoded frame at or after its time is used, found by seeking when the gap is more than 2 s. Frames are downscaled to ≤ 1280 px, decoding has a 60 s wall-clock budget, and phone rotation metadata is applied. Measured in the sandbox: a 10 s 1080p H.264 clip sampled 10 frames in 3.6 s on CPU.

**Sharpness**: variance of the 4-neighbour Laplacian on a 512-px-wide grayscale copy. The default `AGRIGUARDIAN_VIDEO_MIN_SHARPNESS = 4.0` is **provisional**. No field videos were available. It was set from the only real field photo in the build environment (ICAR rice photo: 12.9 sharp, 7.9 / 3.7 / 2.3 after Gaussian blur of σ = 0.5 / 1 / 1.5 px at 512-px width), placed between the σ = 0.5 and σ = 1 levels. Recalibrate it on 10 or more of your own clips that are **not** used to evaluate `vote_v1`:

```powershell
.\.venv\Scripts\python.exe scripts\aerial\calibrate_video_sharpness.py --clear D:\clips\clear --blurry D:\clips\blurry
```

Then set the suggested value in the environment and record it here. Until `vote_v1` has been evaluated on a held-out set of real field videos, results carry `aggregation.validated_on_videos = false`, and the UI must show "aggregated from N frames; heuristic not yet validated on videos".
