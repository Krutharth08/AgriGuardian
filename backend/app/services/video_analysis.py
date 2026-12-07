"""Short crop videos: probe, deterministic frame sampling and the pre-registered `vote_v1` aggregation.

Pure functions (no DB, no HTTP, no FastAPI). Every sampled frame goes through the SAME loaded
photo model service (`backend.app.services.ai_inference.service.analyze`); nothing here predicts
on its own, and nothing is substituted when a frame or the models are unavailable.

Contract: docs/drone/PRODUCT_SPEC.md §F.2 and §G.2. Deviations: docs/drone/ML_NOTES.md.
"""
from __future__ import annotations

import math
import os
import pathlib
import time
from collections import Counter
from typing import Any

import numpy as np
from PIL import Image

ALLOWED_CONTAINERS = {"mp4", "mov", "webm"}         # detected from bytes, not filename
ALLOWED_CODECS = {"h264", "hevc", "vp8", "vp9", "av1"}
# Decoder names that PyAV/FFmpeg may report for an allowed codec.
_CODEC_ALIASES = {"libdav1d": "av1", "libaom-av1": "av1", "av1_cuvid": "av1", "libvpx": "vp8",
                  "libvpx-vp9": "vp9", "h265": "hevc", "avc": "h264", "avc1": "h264"}

MIN_DURATION_S = 2.0
MAX_WIDTH_LONG, MAX_HEIGHT_SHORT = 3840, 2160         # 4K, either orientation
MAX_FPS = 60.0
FRAME_MAX_SIDE = 1280        # frames are downscaled on decode: at most 16 frames are held in memory
SHARPNESS_WIDTH = 512        # sharpness is measured on a fixed-width grayscale copy (resolution independent)
DECODE_BUDGET_S = 60.0       # wall-clock budget for decoding (§I.4)
SEEK_GAP_S = 2.0             # seek instead of decoding forward when the next sample is this far away
METHOD = "vote_v1"
# Provisional default (variance of Laplacian on a 512-px-wide grayscale frame, 0-255 scale).
# How it was chosen and how to recalibrate it: docs/ml/aerial_model.md §"Video sharpness threshold".
DEFAULT_MIN_SHARPNESS = 4.0

_RESULT_KEYS = ("health_status", "health_confidence", "condition", "confidence", "top_predictions",
                "model_name", "model_version", "inference_ms", "device", "condition_classifier_used",
                "abstained", "crop_check")


class VideoError(ValueError):
    """The file cannot be opened or decoded as a video. Raised by sample_frames only."""


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def limits() -> dict:
    """Upload limits (§D.5, §I.4), read from the environment at call time."""
    return {
        "max_bytes": int(_env_float("AGRIGUARDIAN_VIDEO_MAX_MB", 50) * 1024 * 1024),
        "min_seconds": MIN_DURATION_S,
        "max_seconds": _env_float("AGRIGUARDIAN_VIDEO_MAX_SECONDS", 30),
        "max_frames": int(_env_float("AGRIGUARDIAN_VIDEO_MAX_FRAMES", 16)),
        "max_long_side": MAX_WIDTH_LONG,
        "max_short_side": MAX_HEIGHT_SHORT,
        "max_fps": MAX_FPS,
        "min_sharpness": _env_float("AGRIGUARDIAN_VIDEO_MIN_SHARPNESS", DEFAULT_MIN_SHARPNESS),
    }


# --------------------------------------------------------------------------- probe

def sniff_container(head: bytes) -> str | None:
    """Container from magic bytes: ISO-BMFF `ftyp` (MP4/MOV) or EBML with DocType webm."""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mov" if head[8:12] == b"qt  " else "mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm" if b"webm" in head[:64] else None   # plain Matroska (.mkv) is not allowed
    return None


# Security (docs/drone/SECURITY_REVIEW.md S-05): the demuxer is forced from the sniffed magic bytes so
# FFmpeg never auto-probes an untrusted upload into another demuxer (playlist/concat/image2 etc.).
DEMUXER = {"mp4": "mov", "mov": "mov", "webm": "matroska"}


def _empty_probe(reason: str, container: str | None = None) -> dict:
    return {"ok": False, "container": container, "codec": None, "duration_s": None, "width": None,
            "height": None, "fps": None, "reason": reason}


def probe_video(path: pathlib.Path) -> dict:
    """Header-level probe; never decodes all frames. Never raises for bad input."""
    path = pathlib.Path(path)
    try:
        with path.open("rb") as handle:
            head = handle.read(64)
    except OSError as exc:
        return _empty_probe(f"unreadable file: {type(exc).__name__}")
    container = sniff_container(head)
    if container is None:
        return _empty_probe("unsupported container (allowed: MP4, MOV, WebM)")
    try:
        import av  # PyAV; imported lazily so the API imports without it
    except ImportError:
        return _empty_probe("video support not installed (PyAV)", container)
    try:
        with av.open(str(path), format=DEMUXER[container]) as handle:
            format_names = set((handle.format.name or "").split(","))
            expected = DEMUXER[container]
            if expected not in format_names:
                return _empty_probe(f"container mismatch: bytes say {container}, demuxer says {handle.format.name}", container)
            if not handle.streams.video:
                return _empty_probe("no video stream", container)
            stream = handle.streams.video[0]
            raw_codec = (stream.codec_context.name or "").lower()
            codec = _CODEC_ALIASES.get(raw_codec, raw_codec)
            fps_rate = stream.average_rate or stream.guessed_rate
            fps = float(fps_rate) if fps_rate else None
            duration = None
            if handle.duration:
                duration = handle.duration / 1_000_000
            elif stream.duration and stream.time_base:
                duration = float(stream.duration * stream.time_base)
            elif stream.frames and fps:
                duration = stream.frames / fps
            width, height = stream.codec_context.width or None, stream.codec_context.height or None
    except Exception as exc:   # any demuxer error is a bad file, never a crash
        return _empty_probe(f"cannot read video header: {type(exc).__name__}", container)
    result = {"ok": True, "container": container, "codec": codec, "duration_s": duration, "width": width,
              "height": height, "fps": fps, "reason": None}
    if codec not in ALLOWED_CODECS:
        result.update(ok=False, reason=f"unsupported codec {codec or 'unknown'} (allowed: {', '.join(sorted(ALLOWED_CODECS))})")
    elif duration is None or not width or not height:
        result.update(ok=False, reason="duration or frame size missing from the header")
    return result


def check_limits(probe: dict, size_bytes: int | None = None) -> dict:
    """Map a probe to the API's rejection (413/415/422) or ok. Helper for the backend route."""
    lim = limits()
    if size_bytes is not None and size_bytes > lim["max_bytes"]:
        return {"ok": False, "http_status": 413, "code": "too_large", "message": f"Video is larger than {lim['max_bytes'] // (1024 * 1024)} MB."}
    if probe.get("container") not in ALLOWED_CONTAINERS or (probe.get("codec") and probe["codec"] not in ALLOWED_CODECS):
        return {"ok": False, "http_status": 415, "code": "unsupported_media", "message": probe.get("reason") or "Unsupported video format."}
    if not probe.get("ok"):
        return {"ok": False, "http_status": 415, "code": "unsupported_media", "message": probe.get("reason") or "Unreadable video."}
    duration, fps = probe["duration_s"], probe.get("fps")
    if duration < lim["min_seconds"] or duration > lim["max_seconds"]:
        return {"ok": False, "http_status": 422, "code": "invalid_duration",
                "message": f"Video must be {lim['min_seconds']:g}-{lim['max_seconds']:g} s long (got {duration:.1f} s)."}
    long_side, short_side = max(probe["width"], probe["height"]), min(probe["width"], probe["height"])
    if long_side > lim["max_long_side"] or short_side > lim["max_short_side"]:
        return {"ok": False, "http_status": 422, "code": "resolution_too_high", "message": "Video resolution is above 3840x2160."}
    if fps is not None and fps > lim["max_fps"] + 0.5:
        return {"ok": False, "http_status": 422, "code": "fps_too_high", "message": "Video frame rate is above 60 fps."}
    return {"ok": True, "http_status": 200, "code": None, "message": None}


# --------------------------------------------------------------------------- frames

def sharpness(image: Image.Image) -> float:
    """Variance of the 4-neighbour Laplacian of a 512-px-wide grayscale copy (0-255 scale)."""
    gray = image.convert("L")
    if gray.width != SHARPNESS_WIDTH:
        height = max(3, round(gray.height * SHARPNESS_WIDTH / gray.width))
        gray = gray.resize((SHARPNESS_WIDTH, height), Image.BILINEAR)
    a = np.asarray(gray, dtype=np.float32)
    lap = a[1:-1, :-2] + a[1:-1, 2:] + a[:-2, 1:-1] + a[2:, 1:-1] - 4.0 * a[1:-1, 1:-1]
    return float(lap.var())


def sample_times(duration_s: float, *, max_frames: int, target_fps: float) -> list[float]:
    """Deterministic sample times: n = min(max_frames, floor(duration*fps)) centres of equal slices."""
    if not duration_s or duration_s <= 0:
        return []
    count = max(1, min(int(max_frames), int(math.floor(duration_s * target_fps))))
    return [round((i + 0.5) * duration_s / count, 4) for i in range(count)]


def _to_image(frame) -> Image.Image:
    image = frame.to_image().convert("RGB")
    rotation = int(getattr(frame, "rotation", 0) or 0) % 360   # phone portrait videos carry a display matrix
    if rotation:
        image = image.rotate(rotation, expand=True)
    if max(image.size) > FRAME_MAX_SIDE:
        scale = FRAME_MAX_SIDE / max(image.size)
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.BILINEAR)
    return image


def sample_frames(path, *, max_frames: int = 16, target_fps: float = 1.0,
                  min_sharpness: float | None = None, time_budget_s: float = DECODE_BUDGET_S) -> list[dict]:
    """[{"index", "timestamp_s", "image" (PIL RGB), "sharpness", "usable"}] in time order.

    One frame per sample time (the first decoded frame at or after it). Raises VideoError when the
    file cannot be opened or decoded at all; a stream that breaks part-way returns what was decoded.
    """
    probe = probe_video(pathlib.Path(path))
    if probe["container"] is None or probe["duration_s"] is None:
        raise VideoError(probe["reason"] or "unreadable video")
    max_frames = max(1, min(int(max_frames), limits()["max_frames"]))
    targets = sample_times(probe["duration_s"], max_frames=max_frames, target_fps=target_fps)
    import av
    started = time.monotonic()
    picked: list[dict] = []
    try:
        with av.open(str(path), format=DEMUXER[probe["container"]]) as handle:
            stream = handle.streams.video[0]
            stream.thread_type = "AUTO"
            base = float(stream.start_time * stream.time_base) if stream.start_time is not None and stream.time_base else 0.0
            fps = probe["fps"] or 30.0
            position = -1.0         # time of the last decoded frame
            last_index = -1
            decoder = None
            for target in targets:
                if time.monotonic() - started > time_budget_s:
                    break
                if decoder is None or target - position > SEEK_GAP_S:
                    try:
                        handle.seek(int((target + base) / stream.time_base), stream=stream, backward=True, any_frame=False)
                    except Exception:
                        if decoder is None:
                            handle.seek(0)
                    decoder = handle.decode(stream)
                chosen = None
                for frame in decoder:
                    if time.monotonic() - started > time_budget_s:
                        break
                    t = (float(frame.time) - base) if frame.time is not None else position + 1.0 / fps
                    position = t
                    if t + 0.5 / fps >= target:
                        chosen = (frame, t)
                        break
                if chosen is None:
                    break           # end of stream or budget
                frame, t = chosen
                index = int(round(t * fps))
                if index <= last_index:
                    continue        # very short clip: two sample times hit the same frame
                last_index = index
                image = _to_image(frame)
                score = sharpness(image)
                picked.append({"index": index, "timestamp_s": round(t, 3), "image": image, "sharpness": round(score, 3),
                               "usable": True if min_sharpness is None else score >= min_sharpness})
    except VideoError:
        raise
    except Exception as exc:
        if not picked:
            raise VideoError(f"cannot decode video: {type(exc).__name__}") from exc
    if not picked:
        raise VideoError("no decodable frames")
    return picked


# --------------------------------------------------------------------------- aggregation

def _mean(values: list[float]) -> float | None:
    return round(float(sum(values) / len(values)), 6) if values else None


def aggregate_vote_v1(frames: list[dict]) -> dict:
    """Pre-registered rule `vote_v1` (§G.2). `frames`: per-frame records with `usable` and, for analysed
    frames, the photo-model keys. Returns the aggregate decision (no model calls, deterministic)."""
    usable = [f for f in frames if f.get("usable") and f.get("health_status") is not None]
    out: dict[str, Any] = {"health_status": "uncertain", "health_confidence": None, "condition": None, "confidence": None,
                           "top_predictions": [], "abstained": True, "agreeing_frames": 0, "required_frames": 3,
                           "reason": "", "decisive_frames": []}
    if len(usable) < 3:
        out["agreeing_frames"] = len(usable)
        out["reason"] = "too few clear frames"
        return out
    confident = [f for f in usable if f["health_status"] != "uncertain"]
    out["health_confidence"] = _mean([float(f["health_confidence"]) for f in usable if f.get("health_confidence") is not None])
    if len(confident) < 3:
        out["agreeing_frames"] = len(confident)
        out["reason"] = "too few frames with a confident health result"
        return out
    unhealthy = [f for f in confident if f["health_status"] == "unhealthy"]
    required_unhealthy = max(2, math.ceil(0.3 * len(confident)))
    if not unhealthy:
        out.update(health_status="healthy", abstained=False, agreeing_frames=len(confident), required_frames=3,
                   health_confidence=_mean([float(f["health_confidence"]) for f in confident]),
                   reason="all confident frames healthy", decisive_frames=confident)
        return out
    if len(unhealthy) < required_unhealthy:
        out.update(agreeing_frames=len(unhealthy), required_frames=required_unhealthy,
                   reason=f"mixed: {len(unhealthy)} of {len(confident)} confident frames unhealthy")
        return out
    out.update(health_status="unhealthy", health_confidence=_mean([float(f["health_confidence"]) for f in unhealthy]))
    classified = [f for f in unhealthy if f.get("condition_classifier_used")]
    # top_predictions: mean per-class confidence over classifier frames; a class missing from a frame's top-k counts 0.
    totals: dict[str, float] = {}
    for f in classified:
        for item in f.get("top_predictions") or []:
            totals[str(item["condition"])] = totals.get(str(item["condition"]), 0.0) + float(item["confidence"])
    if classified:
        ranked = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        out["top_predictions"] = [{"condition": name, "confidence": round(total / len(classified), 6)} for name, total in ranked]
    labelled = [f for f in classified if f.get("condition")]
    required_condition = max(2, math.ceil(0.5 * len(classified)))
    counts = Counter(str(f["condition"]) for f in labelled).most_common()
    if counts and counts[0][1] >= required_condition and (len(counts) == 1 or counts[1][1] < counts[0][1]):
        label, count = counts[0]
        winners = [f for f in labelled if f["condition"] == label]
        out.update(condition=label, confidence=_mean([float(f["confidence"]) for f in winners]), abstained=False,
                   agreeing_frames=count, required_frames=required_condition,
                   reason=f"{count} of {len(classified)} classified unhealthy frames agree on the condition",
                   decisive_frames=winners)
    else:
        top = counts[0][1] if counts else 0
        tie = len(counts) > 1 and counts[1][1] == top
        out.update(agreeing_frames=top, required_frames=required_condition, decisive_frames=unhealthy,
                   reason="unhealthy, but frames disagree on the condition" + (" (tie)" if tie else "")
                   if counts else "unhealthy, but no frame had a confident condition")
    return out


def _crop_check(frames: list[dict], expected_crop: str | None) -> dict | None:
    checks = [f["crop_check"] for f in frames if f.get("crop_check")]
    if not checks:
        return None
    votes = Counter(c["predicted_crop"] for c in checks).most_common()
    predicted = votes[0][0]
    agree = [c for c in checks if c["predicted_crop"] == predicted]
    decided = [c["matches"] for c in checks if c.get("matches") is not None]
    matches = None
    if len(decided) >= 2 and all(decided):
        matches = True
    elif len(decided) >= 2 and sum(1 for m in decided if m is False) > len(checks) / 2:
        matches = False
    result = {"predicted_crop": predicted, "confidence": _mean([float(c["confidence"]) for c in agree]),
              "expected_crop": expected_crop, "matches": matches, "model_version": checks[0].get("model_version"),
              "frames": len(checks)}
    if any("identified" in c for c in checks):
        # v4: the crop counts as identified only when most frames identified the same crop.
        result["identified"] = sum(1 for c in agree if c.get("identified")) > len(checks) / 2
        result["top_crops"] = [{"crop": name, "confidence": count / len(checks)} for name, count in votes[:3]]
    return result


def _resolve_analyzer(analyzer):
    if analyzer is not None:
        return analyzer
    from backend.app.services.ai_inference import service
    if getattr(service, "health_model", None) is None:
        service.load()
    if getattr(service, "health_model", None) is None:
        raise RuntimeError(f"Health Gate unavailable: {service.status.health_error or 'not loaded'}")
    return service


def _abstained_result(media: dict, reason: str, device: str | None) -> dict:
    result = {key: None for key in _RESULT_KEYS}
    result.update(health_status="uncertain", top_predictions=[], model_name=None, model_version=None, inference_ms=0.0,
                  device=device, condition_classifier_used=False, abstained=True, crop_check=None,
                  media=media, frames=[], representative_frame=None,
                  aggregation={"method": METHOD, "agreeing_frames": 0, "required_frames": 3, "reason": reason})
    return result


def analyze_video(path, *, expected_crop: str | None = None, analyzer=None, max_frames: int = 16) -> dict:
    """analyzer defaults to backend.app.services.ai_inference.service. Raises RuntimeError only when models are unavailable.

    An unreadable or out-of-limits file returns an abstained result whose aggregation.reason starts with
    "video rejected:" or "video unreadable:" (no frame is analysed, no prediction is made).
    """
    analyzer = _resolve_analyzer(analyzer)
    device = str(getattr(analyzer, "device", "")) or None
    path = pathlib.Path(path)
    lim = limits()
    probe = probe_video(path)
    try:
        size = path.stat().st_size
    except OSError:
        size = None
    media = {"type": "video", "duration_s": probe.get("duration_s"), "frames_sampled": 0, "frames_usable": 0,
             "container": probe.get("container"), "codec": probe.get("codec"), "width": probe.get("width"),
             "height": probe.get("height"), "fps": probe.get("fps"), "min_sharpness": lim["min_sharpness"]}
    verdict = check_limits(probe, size)
    if not verdict["ok"]:
        return _abstained_result(media, f"video rejected: {verdict['message']}", device)
    started = time.perf_counter()
    try:
        sampled = sample_frames(path, max_frames=max_frames, target_fps=1.0, min_sharpness=lim["min_sharpness"])
    except VideoError as exc:
        return _abstained_result(media, f"video unreadable: {exc}", device)
    media["decode_ms"] = round((time.perf_counter() - started) * 1000, 2)
    media["frames_sampled"] = len(sampled)
    media["frames_usable"] = sum(1 for f in sampled if f["usable"])

    records: list[dict] = []
    inference_ms = 0.0
    names: list[tuple[str, str]] = []
    for item in sampled:
        record = {"timestamp_s": item["timestamp_s"], "index": item["index"], "sharpness": item["sharpness"],
                  "usable": item["usable"], "image": item["image"], "health_status": None, "health_confidence": None,
                  "condition": None, "confidence": None, "abstained": True, "condition_classifier_used": False,
                  "top_predictions": [], "crop_check": None}
        if item["usable"]:
            prediction = analyzer.analyze(item["image"], expected_crop=expected_crop)   # RuntimeError propagates
            record.update({key: prediction.get(key) for key in ("health_status", "health_confidence", "condition", "confidence",
                                                                 "abstained", "condition_classifier_used", "top_predictions", "crop_check")})
            inference_ms += float(prediction.get("inference_ms") or 0.0)
            names.append((prediction.get("model_name"), prediction.get("model_version"), bool(prediction.get("condition_classifier_used"))))
            device = prediction.get("device") or device
        records.append(record)

    decision = aggregate_vote_v1(records)
    classifier_used = any(r["condition_classifier_used"] for r in records)
    with_classifier = [n for n in names if n[2]]
    model_name, model_version = (with_classifier[0][:2] if with_classifier else (names[0][:2] if names else (None, None)))

    # Representative frame: the most confident decisive frame, else the sharpest usable, else the sharpest frame.
    pool = decision["decisive_frames"] or [r for r in records if r["usable"]] or records
    if decision["decisive_frames"]:
        key = (lambda r: (float(r["confidence"] or r["health_confidence"] or 0.0), r["sharpness"]))
    else:
        key = (lambda r: r["sharpness"])
    representative = max(pool, key=key)["image"] if pool else None

    return {
        "health_status": decision["health_status"],
        "health_confidence": decision["health_confidence"],
        "condition": decision["condition"],
        "confidence": decision["confidence"],
        "top_predictions": decision["top_predictions"],
        "model_name": model_name,
        "model_version": model_version,
        "inference_ms": round(inference_ms, 2),
        "device": device,
        "condition_classifier_used": classifier_used,
        "abstained": decision["abstained"],
        "crop_check": _crop_check(records, expected_crop),
        "media": media,
        "frames": [{key: r[key] for key in ("timestamp_s", "health_status", "health_confidence", "condition", "confidence",
                                             "abstained", "usable", "sharpness")} for r in records],
        "aggregation": {"method": METHOD, "agreeing_frames": decision["agreeing_frames"],
                        "required_frames": decision["required_frames"], "reason": decision["reason"],
                        "top_predictions_note": "mean of per-frame top-3 confidences over classifier frames; uncalibrated",
                        "validated_on_videos": False},
        "representative_frame": representative,
    }
