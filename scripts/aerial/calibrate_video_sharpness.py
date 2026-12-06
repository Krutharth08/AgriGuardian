"""Calibrate AGRIGUARDIAN_VIDEO_MIN_SHARPNESS (video vote_v1 usable-frame threshold) on your own clips.

    .\\.venv\\Scripts\\python.exe scripts\\aerial\\calibrate_video_sharpness.py --clear D:\\clips\\clear [--blurry D:\\clips\\blurry]

Use clips that will NEVER be used to evaluate vote_v1. `--clear`: clips you consider sharp enough to
judge by eye; `--blurry` (optional): clips that are too blurred/shaky. The script samples frames exactly
like the app (1 fps, max 16, frames downscaled, sharpness on a 512-px-wide grayscale copy) and suggests:
  with --blurry: the midpoint between the 90th percentile of blurry frames and the 10th percentile of clear frames
  without:       0.5 x the 10th percentile of clear frames
Writes sharpness_calibration.csv next to the --clear folder. Set the result as AGRIGUARDIAN_VIDEO_MIN_SHARPNESS
and record it in docs/ml/aerial_model.md.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app.services.video_analysis import VideoError, sample_frames  # noqa: E402

VIDEO_SUFFIXES = {".mp4", ".mov", ".webm"}


def frame_scores(folder: Path, label: str, rows: list) -> list[float]:
    scores = []
    for clip in sorted(p for p in folder.rglob("*") if p.suffix.lower() in VIDEO_SUFFIXES):
        try:
            frames = sample_frames(clip, max_frames=16, target_fps=1.0, min_sharpness=None)
        except VideoError as exc:
            print(f"skip {clip.name}: {exc}")
            continue
        for f in frames:
            scores.append(f["sharpness"])
            rows.append([label, clip.name, f["timestamp_s"], f["sharpness"]])
    return scores


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clear", type=Path, required=True)
    parser.add_argument("--blurry", type=Path)
    args = parser.parse_args(argv)
    rows: list = []
    clear = frame_scores(args.clear, "clear", rows)
    blurry = frame_scores(args.blurry, "blurry", rows) if args.blurry else []
    if len(clear) < 10:
        print("need at least 10 clear frames"); return 1
    c10 = float(np.percentile(clear, 10))
    if blurry:
        b90 = float(np.percentile(blurry, 90))
        suggestion = (c10 + b90) / 2
        print(f"clear p10={c10:.2f}  blurry p90={b90:.2f}" + ("  WARNING: overlap, frames are not separable by sharpness alone" if b90 >= c10 else ""))
    else:
        suggestion = 0.5 * c10
        print(f"clear p10={c10:.2f}")
    out = args.clear.parent / "sharpness_calibration.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([["set", "clip", "timestamp_s", "sharpness"], *rows])
    print(f"suggested AGRIGUARDIAN_VIDEO_MIN_SHARPNESS={suggestion:.2f} (frames: clear={len(clear)}, blurry={len(blurry)}); details: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
