# ML agent notes: deviations and additions to the spec contract (§F.2, §G)

Author: ML agent · 2026-12-02. Everything below is additive unless marked **DEVIATION**.

## video_analysis.py
1. **DEVIATION (error handling):** `analyze_video` raises `RuntimeError` only when the models are unavailable, as specified. For a file that is unreadable, or that breaks the §I.4 limits, it does **not** raise. It returns an abstained result (`abstained=true`, `health_status="uncertain"`, `condition=None`, no frame analysed) whose `aggregation.reason` starts with `"video rejected: "` or `"video unreadable: "`. Suggested backend handling: validate at upload with `probe_video()` + `check_limits()`. In the worker, a result whose reason starts with one of those prefixes may be stored as a FAILED job instead of a completed analysis.
2. Additions: `check_limits(probe, size_bytes=None) -> {"ok","http_status","code","message"}` maps a probe to 413/415/422 with codes `too_large`, `unsupported_media`, `invalid_duration`, `resolution_too_high`, `fps_too_high`. `limits()` reads the env vars at call time. `VideoError(ValueError)` is raised by `sample_frames` only. `sample_frames(..., time_budget_s=60.0)` adds a keyword-only argument. `aggregate_vote_v1(frames)` is pure and testable. `sample_times(...)` and `sharpness(image)` are also exposed.
3. Extra result fields: `media` also has `container, codec, width, height, fps, min_sharpness, decode_ms`. Each `frames[]` item also has `usable, sharpness`. `aggregation` also has `top_predictions_note` ("uncalibrated") and `validated_on_videos: false`. `top_predictions` items keep the photo shape `{"condition","confidence"}`. The "uncalibrated" label lives in `aggregation` so that the existing `dict[str, str|float]` schema is not broken.
4. `health_confidence` is `None` when fewer than 3 clear frames were analysed. Otherwise it is the mean over the frames supporting the decision. The DB column is nullable.
5. Resolution limit: `max(w,h) ≤ 3840` and `min(w,h) ≤ 2160`, so portrait 4K phone video is accepted. fps is allowed up to 60.5 (59.94 passes).
6. **New env var for `.env.example` (backend agent):** `AGRIGUARDIAN_VIDEO_MIN_SHARPNESS=4.0`. This is a provisional value: no field videos existed to calibrate it (see docs/ml/aerial_model.md §9; calibration script `scripts/aerial/calibrate_video_sharpness.py`).
7. Condition tie (two labels each at the required count) → `condition=None`, `abstained=true`.
8. Representative frame: the most confident frame supporting the decision, else the sharpest usable frame, else the sharpest frame. `None` if nothing was decoded.

## aerial_inference.py
9. `analyze_aerial_image(image, gsd_cm=None)` returns `rejected_input` when `gsd_cm` is missing. The GSD range check (spec §G.3) cannot be applied without it, and the survey requires camera info (§E.7), so the backend can always compute it.
10. Patch size = `cell_m` (5 m, stored in evaluation.json) at the given GSD, with partial patches at the right and bottom edges. `status="abstained"` when more than 25% of patches are `None`. The grid is still returned in that case.
11. `status()` calls `load()` lazily on first use. `reset()` was added for tests and for after a new release is reviewed. Shared helpers (`build_model`, `predict_prob`, `patch_scores`, `patch_truth`, `check_release`, …) are used by `scripts/aerial`, so evaluation and inference are identical.
12. **Release bar additions** (stricter than §G.3; pre-registered in `RELEASE_BAR`): ≥ 30 positive and ≥ 30 negative test patches; every training dataset commercial-ok; training GSD known; at load, the checkpoint SHA-256 must equal `evaluation.json → checkpoint_sha256`, and the bar is re-checked from the recorded metrics (a hand-edited `releasable: true` is not enough).
13. `AGRIGUARDIAN_AERIAL_CHECKPOINT` default: `models/vision/aerial/v1/best.pth` (for `.env.example`).
14. v1 `detects` = `weed` only (the only class with commercially licensed aerial data). Disease/pest orders therefore always fall back to manual or full-field spraying.

## Data / release outcome
15. The Indian dataset arXiv 2601.01084 exists (CC BY 4.0, IEEE DataPort) but needs a subscription and has **no** disease/pest/weed labels. No Indian labelled aerial data is available, so the aerial model **cannot be released** for the app until the owner labels his own footage (labelling loop in docs/ml/aerial_model.md §8). `run_aerial_pipeline.py` is expected to end with `PIPELINE_DONE releasable=false`.

## Requirements for the PM
- `requirements.txt` (runtime, owned by backend): `av==19.0.2` (PyAV, BSD-3-Clause; abi3 wheels for cp312+, so it works on Python 3.14 Windows and Linux). This is the pin the ML code and tests were verified with. No other runtime additions: the aerial code uses torch/torchvision/numpy/Pillow, which are already present or planned.
- `requirements-dev.txt` (ML): no new training packages. The scripts use only the standard library, torch, torchvision, numpy and Pillow.
