"""Video probe / sampling / vote_v1 aggregation (backend/app/services/video_analysis.py).

TEST-ONLY: clips are generated synthetically in a temp dir, and the per-frame photo model is replaced
by a scripted stub (`ScriptedAnalyzer`). Nothing here measures or claims model accuracy.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

try:
    import av  # noqa: F401
    HAVE_AV = True
except ImportError:
    HAVE_AV = False

from backend.app.services import video_analysis as va

PHOTO_KEYS = {"health_status", "health_confidence", "condition", "confidence", "top_predictions", "model_name",
              "model_version", "inference_ms", "device", "condition_classifier_used", "abstained", "crop_check"}


def write_clip(path: Path, *, seconds: float, fps: int = 10, size=(320, 240), codec="libx264", fmt="mp4", sharp=True):
    import av
    rng = np.random.default_rng(0)
    with av.open(str(path), "w", format=fmt) as out:
        stream = out.add_stream(codec, rate=fps)
        stream.width, stream.height, stream.pix_fmt = size[0], size[1], "yuv420p"
        for i in range(int(seconds * fps)):
            if sharp:   # high-frequency texture: 8-px random blocks
                blocks = rng.integers(0, 255, (size[1] // 8, size[0] // 8, 3), dtype=np.uint8)
                frame = np.kron(blocks, np.ones((8, 8, 1), dtype=np.uint8))
            else:       # flat colour: no edges at all
                frame = np.full((size[1], size[0], 3), (90, 140 + i % 5, 60), dtype=np.uint8)
            for packet in stream.encode(av.VideoFrame.from_ndarray(frame, format="rgb24")):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)


def photo(status, hconf=0.9, condition=None, conf=None, top=None):
    used = status == "unhealthy"
    return {"health_status": status, "health_confidence": hconf, "condition": condition, "confidence": conf,
            "top_predictions": top or ([{"condition": condition or "Brown Spot", "confidence": conf or 0.5}] if used else []),
            "model_name": "stub", "model_version": "stub", "inference_ms": 1.0, "device": "cpu",
            "condition_classifier_used": used, "abstained": status == "uncertain" or (used and condition is None), "crop_check": None}


class ScriptedAnalyzer:
    """Test stub: returns the next scripted per-frame result. Not a model."""
    device = "cpu"

    def __init__(self, script):
        self.script, self.calls = list(script), 0

    def analyze(self, image, expected_crop=None):
        assert isinstance(image, Image.Image) and image.mode == "RGB"
        result = self.script[self.calls % len(self.script)]
        self.calls += 1
        return dict(result)


def frames(*results):
    return [{"usable": True, **r} for r in results]


class VoteV1Tests(unittest.TestCase):
    def test_too_few_usable_frames_abstains(self):
        d = va.aggregate_vote_v1(frames(photo("unhealthy", condition="Blast", conf=0.9)) + [{"usable": False, "health_status": None}] * 5)
        self.assertTrue(d["abstained"]); self.assertEqual(d["health_status"], "uncertain"); self.assertEqual(d["reason"], "too few clear frames")

    def test_too_few_confident_frames(self):
        d = va.aggregate_vote_v1(frames(photo("uncertain", 0.6), photo("uncertain", 0.6), photo("healthy"), photo("healthy")))
        self.assertEqual(d["health_status"], "uncertain"); self.assertTrue(d["abstained"])

    def test_all_healthy(self):
        d = va.aggregate_vote_v1(frames(*[photo("healthy", 0.8)] * 4))
        self.assertEqual(d["health_status"], "healthy"); self.assertFalse(d["abstained"]); self.assertIsNone(d["condition"])
        self.assertAlmostEqual(d["health_confidence"], 0.8)

    def test_majority_condition(self):
        d = va.aggregate_vote_v1(frames(photo("unhealthy", condition="Blast", conf=0.9), photo("unhealthy", condition="Blast", conf=0.8),
                                        photo("unhealthy", condition="Brown Spot", conf=0.75), photo("healthy"), photo("healthy")))
        self.assertEqual(d["health_status"], "unhealthy"); self.assertEqual(d["condition"], "Blast")
        self.assertAlmostEqual(d["confidence"], 0.85); self.assertFalse(d["abstained"])
        self.assertEqual((d["agreeing_frames"], d["required_frames"]), (2, 2))

    def test_one_unhealthy_frame_is_mixed(self):
        # |H| = 7 -> needs max(2, ceil(2.1)) = 3 unhealthy; 1 unhealthy -> uncertain (mixed)
        d = va.aggregate_vote_v1(frames(photo("unhealthy", condition="Blast", conf=0.9), *[photo("healthy")] * 6))
        self.assertEqual(d["health_status"], "uncertain"); self.assertTrue(d["abstained"]); self.assertIn("mixed", d["reason"])

    def test_condition_tie_abstains(self):
        d = va.aggregate_vote_v1(frames(photo("unhealthy", condition="Blast", conf=0.9), photo("unhealthy", condition="Blast", conf=0.9),
                                        photo("unhealthy", condition="Brown Spot", conf=0.9), photo("unhealthy", condition="Brown Spot", conf=0.9)))
        self.assertEqual(d["health_status"], "unhealthy"); self.assertIsNone(d["condition"]); self.assertTrue(d["abstained"])

    def test_condition_below_majority_abstains(self):
        # 5 classified frames -> needs max(2, ceil(2.5)) = 3 agreeing
        d = va.aggregate_vote_v1(frames(photo("unhealthy", condition="Blast", conf=0.9), photo("unhealthy", condition="Blast", conf=0.9),
                                        photo("unhealthy", condition=None), photo("unhealthy", condition=None), photo("unhealthy", condition="Brown Spot", conf=0.8)))
        self.assertIsNone(d["condition"]); self.assertTrue(d["abstained"]); self.assertEqual(d["required_frames"], 3)

    def test_top_predictions_mean_with_missing_as_zero(self):
        d = va.aggregate_vote_v1(frames(
            photo("unhealthy", condition="Blast", conf=0.8, top=[{"condition": "Blast", "confidence": 0.8}, {"condition": "Brown Spot", "confidence": 0.1}]),
            photo("unhealthy", condition="Blast", conf=0.6, top=[{"condition": "Blast", "confidence": 0.6}, {"condition": "Sheath Blight", "confidence": 0.3}]),
            photo("healthy")))
        tops = {t["condition"]: t["confidence"] for t in d["top_predictions"]}
        self.assertAlmostEqual(tops["Blast"], 0.7); self.assertAlmostEqual(tops["Sheath Blight"], 0.15); self.assertAlmostEqual(tops["Brown Spot"], 0.05)
        self.assertEqual(d["top_predictions"][0]["condition"], "Blast")


class SharpnessAndTimesTests(unittest.TestCase):
    def test_sample_times_deterministic_and_capped(self):
        self.assertEqual(va.sample_times(10.0, max_frames=16, target_fps=1.0), [0.5 + i for i in range(10)])
        times = va.sample_times(30.0, max_frames=16, target_fps=1.0)
        self.assertEqual(len(times), 16); self.assertEqual(times, va.sample_times(30.0, max_frames=16, target_fps=1.0))

    def test_sharpness_orders_textured_above_flat(self):
        rng = np.random.default_rng(1)
        textured = Image.fromarray(np.kron(rng.integers(0, 255, (60, 80, 3), dtype=np.uint8), np.ones((8, 8, 1), np.uint8)))
        flat = Image.new("RGB", (640, 480), (90, 140, 60))
        self.assertGreater(va.sharpness(textured), 100 * (va.sharpness(flat) + 1e-3))

    def test_sniff_container(self):
        self.assertEqual(va.sniff_container(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 8), "mp4")
        self.assertEqual(va.sniff_container(b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 8), "mov")
        self.assertEqual(va.sniff_container(b"\x1a\x45\xdf\xa3" + b"\x00" * 20 + b"webm"), "webm")
        self.assertIsNone(va.sniff_container(b"\x1a\x45\xdf\xa3" + b"\x00" * 20 + b"matroska"))
        self.assertIsNone(va.sniff_container(b"RIFF\x00\x00\x00\x00AVI LIST"))
        self.assertIsNone(va.sniff_container(b"GIF89a" + b"\x00" * 10))


@unittest.skipUnless(HAVE_AV, "PyAV (av) is not installed")
class VideoFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.sharp = cls.dir / "sharp.mp4"; write_clip(cls.sharp, seconds=5)
        cls.blurry = cls.dir / "flat.mp4"; write_clip(cls.blurry, seconds=5, sharp=False)
        cls.short = cls.dir / "short.mp4"; write_clip(cls.short, seconds=1)
        cls.webm = cls.dir / "clip.webm"; write_clip(cls.webm, seconds=3, codec="libvpx-vp9", fmt="webm")
        cls.avi = cls.dir / "clip.avi"; write_clip(cls.avi, seconds=3, codec="mpeg4", fmt="avi")
        cls.txt = cls.dir / "renamed.mp4"; cls.txt.write_text("not a video at all " * 10)
        cls.gif = cls.dir / "anim.gif"
        Image.new("RGB", (32, 32)).save(cls.gif, save_all=True, append_images=[Image.new("RGB", (32, 32), (255, 0, 0))])
        data = cls.sharp.read_bytes()
        cls.truncated = cls.dir / "truncated.mp4"; cls.truncated.write_bytes(data[: len(data) // 3])
        cls.garbage_ftyp = cls.dir / "garbage.mp4"; cls.garbage_ftyp.write_bytes(data[:32] + os.urandom(4000))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_probe_valid_containers(self):
        p = va.probe_video(self.sharp)
        self.assertTrue(p["ok"], p); self.assertEqual((p["container"], p["codec"], p["width"], p["height"]), ("mp4", "h264", 320, 240))
        self.assertAlmostEqual(p["duration_s"], 5.0, delta=0.2); self.assertAlmostEqual(p["fps"], 10.0)
        w = va.probe_video(self.webm)
        self.assertTrue(w["ok"], w); self.assertEqual((w["container"], w["codec"]), ("webm", "vp9"))

    def test_probe_rejects_without_raising(self):
        for path in (self.avi, self.txt, self.gif, self.garbage_ftyp, self.dir / "missing.mp4"):
            p = va.probe_video(path)
            self.assertFalse(p["ok"], path); self.assertTrue(p["reason"])
            self.assertEqual(set(p), {"ok", "container", "codec", "duration_s", "width", "height", "fps", "reason"})

    def test_check_limits_status_codes(self):
        self.assertTrue(va.check_limits(va.probe_video(self.sharp), self.sharp.stat().st_size)["ok"])
        self.assertEqual(va.check_limits(va.probe_video(self.avi))["http_status"], 415)
        self.assertEqual(va.check_limits(va.probe_video(self.txt))["http_status"], 415)
        self.assertEqual(va.check_limits(va.probe_video(self.short))["http_status"], 422)
        self.assertEqual(va.check_limits(va.probe_video(self.sharp), 60 * 1024 * 1024)["http_status"], 413)
        with patch.dict(os.environ, {"AGRIGUARDIAN_VIDEO_MAX_SECONDS": "3"}):
            self.assertEqual(va.check_limits(va.probe_video(self.sharp))["code"], "invalid_duration")
        fake = {"ok": True, "container": "mp4", "codec": "h264", "duration_s": 5.0, "width": 4096, "height": 2160, "fps": 30.0}
        self.assertEqual(va.check_limits(fake)["code"], "resolution_too_high")
        portrait_4k = dict(fake, width=2160, height=3840)
        self.assertTrue(va.check_limits(portrait_4k)["ok"])
        self.assertEqual(va.check_limits(dict(fake, width=1920, height=1080, fps=120.0))["code"], "fps_too_high")

    def test_sample_frames_deterministic(self):
        a = va.sample_frames(self.sharp, max_frames=16, min_sharpness=1.0)
        b = va.sample_frames(self.sharp, max_frames=16, min_sharpness=1.0)
        self.assertEqual([f["timestamp_s"] for f in a], [f["timestamp_s"] for f in b])
        self.assertEqual(len(a), 5)
        self.assertEqual([f["timestamp_s"] for f in a], sorted({f["timestamp_s"] for f in a}))
        for f, target in zip(a, va.sample_times(5.0, max_frames=16, target_fps=1.0)):
            self.assertAlmostEqual(f["timestamp_s"], target, delta=0.11)
            self.assertIsInstance(f["image"], Image.Image); self.assertEqual(f["image"].mode, "RGB"); self.assertTrue(f["usable"])
        self.assertEqual(len(va.sample_frames(self.sharp, max_frames=3)), 3)

    def test_sample_frames_corrupt_raises_videoerror(self):
        with self.assertRaises(va.VideoError):
            va.sample_frames(self.txt)

    def test_analyze_video_unhealthy_majority(self):
        stub = ScriptedAnalyzer([photo("unhealthy", condition="Blast", conf=0.9), photo("unhealthy", condition="Blast", conf=0.8),
                                 photo("healthy"), photo("unhealthy", condition="Blast", conf=0.7), photo("healthy")])
        r = va.analyze_video(self.sharp, analyzer=stub, expected_crop="Rice")
        self.assertTrue(PHOTO_KEYS <= set(r))
        self.assertEqual(set(r) - PHOTO_KEYS, {"media", "frames", "aggregation", "representative_frame"})
        self.assertEqual(stub.calls, 5)
        self.assertEqual((r["health_status"], r["condition"], r["abstained"]), ("unhealthy", "Blast", False))
        self.assertAlmostEqual(r["confidence"], 0.8)
        self.assertEqual(r["media"]["type"], "video"); self.assertEqual(r["media"]["frames_sampled"], 5); self.assertLessEqual(r["media"]["frames_sampled"], 16)
        self.assertEqual(r["aggregation"]["method"], "vote_v1")
        self.assertEqual(len(r["frames"]), 5)
        self.assertTrue({"timestamp_s", "health_status", "health_confidence", "condition", "confidence", "abstained"} <= set(r["frames"][0]))
        self.assertIsInstance(r["representative_frame"], Image.Image)
        self.assertTrue(r["condition_classifier_used"])

    def test_blurred_clip_abstains_without_calling_model(self):
        stub = ScriptedAnalyzer([photo("unhealthy", condition="Blast", conf=0.99)])
        r = va.analyze_video(self.blurry, analyzer=stub)
        self.assertEqual(stub.calls, 0)
        self.assertTrue(r["abstained"]); self.assertIsNone(r["condition"]); self.assertEqual(r["health_status"], "uncertain")
        self.assertEqual(r["aggregation"]["reason"], "too few clear frames"); self.assertEqual(r["media"]["frames_usable"], 0)

    def test_all_frames_abstaining_gives_abstained(self):
        r = va.analyze_video(self.sharp, analyzer=ScriptedAnalyzer([photo("uncertain", 0.55)]))
        self.assertTrue(r["abstained"]); self.assertIsNone(r["condition"])

    def test_corrupt_and_rejected_files_return_clean_abstention(self):
        for path, prefix in ((self.txt, "video rejected"), (self.avi, "video rejected"), (self.short, "video rejected"), (self.truncated, "video")):
            stub = ScriptedAnalyzer([photo("unhealthy", condition="Blast", conf=0.99)])
            r = va.analyze_video(path, analyzer=stub)
            self.assertTrue(r["abstained"], path); self.assertIsNone(r["condition"]); self.assertTrue(PHOTO_KEYS <= set(r))
            if path is not self.truncated:
                self.assertEqual(stub.calls, 0)
                self.assertTrue(r["aggregation"]["reason"].startswith(prefix), r["aggregation"]["reason"])

    def test_model_runtime_error_propagates(self):
        class Broken:
            device = "cpu"
            def analyze(self, image, expected_crop=None):
                raise RuntimeError("Health Gate unavailable: not loaded")
        with self.assertRaises(RuntimeError):
            va.analyze_video(self.sharp, analyzer=Broken())

    def test_default_analyzer_unavailable_raises_runtime_error(self):
        from backend.app.services import ai_inference

        class Unloaded:
            health_model = None
            status = ai_inference.ModelStatus(health_error="missing checkpoint")
            def load(self):
                pass
        with patch.object(ai_inference, "service", Unloaded()):
            with self.assertRaises(RuntimeError):
                va.analyze_video(self.sharp)


if __name__ == "__main__":
    unittest.main()
