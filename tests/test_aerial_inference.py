"""Release gate and probability-grid contract of backend/app/services/aerial_inference.py.

TEST-ONLY: checkpoints here are RANDOMLY INITIALISED networks and the evaluation.json files are
hand-written fixtures in a temp dir, used only to exercise the gate logic. They say nothing about
accuracy, and no file is written outside the temp dir.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from backend.app.services import aerial_inference as ai

GRID_KEYS = {"status", "model_name", "model_version", "detects", "grid", "image_score", "threshold", "abstain_reason",
             "inference_ms", "device"}
STATUS_KEYS = {"state", "model_name", "model_version", "detects", "operating_threshold", "abstain_band", "gsd_cm_range",
               "release_bar", "metrics", "reason"}


def passing_evaluation(checkpoint_sha: str) -> dict:
    """Fixture shaped like evaluate_aerial.py output whose numbers satisfy the bar (FAKE, test-only)."""
    return {"model_name": ai.MODEL_NAME, "model_version": "TEST-FIXTURE", "detects": "weed", "cell_m": 5.0, "status": "evaluated",
            "releasable": True, "release_bar": ai.RELEASE_BAR, "operating_threshold": 0.5, "abstain_band": [0.45, 0.55],
            "gsd_cm_range": [0.5, 2.0], "input_checks": {"min_sharpness": 1.0}, "checkpoint_sha256": checkpoint_sha,
            "dataset_licences": {"own:test": {"commercial_ok": True, "used_for_training": True}},
            "metrics": {"test": {"patch_recall": 0.9, "patch_precision": 0.7, "pixel_iou_positive": 0.6, "abstention_rate": 0.1,
                                 "patches": 200, "positive_patches": 60}},
            "per_dataset": {"test:own:test": {"split": "test", "indian": True, "positive_patches": 40, "patch_recall": 0.85}}}


def textured(width=400, height=300, seed=0):
    rng = np.random.default_rng(seed)
    blocks = rng.integers(30, 220, (height // 10 + 1, width // 10 + 1, 3), dtype=np.uint8)
    return Image.fromarray(np.kron(blocks, np.ones((10, 10, 1), np.uint8))[:height, :width])


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ckpt = self.dir / "best.pth"
        self.env = patch.dict(os.environ, {"AGRIGUARDIAN_AERIAL_CHECKPOINT": str(self.ckpt)})
        self.env.start()
        ai.reset()

    def tearDown(self):
        ai.reset()
        self.env.stop()
        self.tmp.cleanup()

    def write_checkpoint(self):
        import torch
        torch.manual_seed(0)
        model = ai.build_model(False)   # random weights: test-only
        torch.save({"model_state_dict": model.state_dict(), "arch": ai.ARCH, "detects": "weed"}, self.ckpt)
        return ai.file_sha256(self.ckpt)

    def write_eval(self, data):
        (self.dir / "evaluation.json").write_text(json.dumps(data), encoding="utf-8")

    def assert_unavailable_result(self):
        r = ai.analyze_aerial_image(textured(), gsd_cm=1.0)
        self.assertEqual(r["status"], "unavailable"); self.assertIsNone(r["grid"]); self.assertIsNone(r["image_score"])
        self.assertEqual(set(r), GRID_KEYS)
        return r

    def test_missing_checkpoint_is_unavailable(self):
        ai.load()
        s = ai.status()
        self.assertEqual(set(s), STATUS_KEYS); self.assertEqual(s["state"], "unavailable")
        self.assertIsNone(s["operating_threshold"])
        self.assert_unavailable_result()

    def test_not_releasable_is_disabled_below_release_bar(self):
        sha = self.write_checkpoint()
        data = passing_evaluation(sha); data.update(releasable=False, not_releasable_reason="below bar")
        self.write_eval(data)
        ai.load()
        self.assertEqual(ai.status()["state"], "disabled_below_release_bar")
        self.assertIsNone(ai.status()["abstain_band"])
        self.assert_unavailable_result()

    def test_releasable_flag_without_metrics_meeting_bar_is_disabled(self):
        sha = self.write_checkpoint()
        data = passing_evaluation(sha); data["metrics"]["test"]["patch_recall"] = 0.70
        self.write_eval(data)
        ai.load()
        self.assertEqual(ai.status()["state"], "disabled_below_release_bar"); self.assertIn("patch_recall", ai.status()["reason"])

    def test_releasable_without_indian_test_set_is_disabled(self):
        sha = self.write_checkpoint()
        data = passing_evaluation(sha); data["per_dataset"]["test:own:test"]["indian"] = False
        self.write_eval(data)
        ai.load()
        self.assertEqual(ai.status()["state"], "disabled_below_release_bar"); self.assertIn("Indian", ai.status()["reason"])

    def test_non_commercial_training_data_is_disabled(self):
        sha = self.write_checkpoint()
        data = passing_evaluation(sha)
        data["dataset_licences"]["agriculture_vision"] = {"commercial_ok": False, "used_for_training": True}
        self.write_eval(data)
        ai.load()
        self.assertEqual(ai.status()["state"], "disabled_below_release_bar")

    def test_checkpoint_hash_mismatch_is_error(self):
        self.write_checkpoint()
        self.write_eval(passing_evaluation("0" * 64))
        ai.load()
        self.assertEqual(ai.status()["state"], "error")
        self.assert_unavailable_result()

    def test_ready_model_returns_grid_contract(self):
        sha = self.write_checkpoint()
        self.write_eval(passing_evaluation(sha))
        ai.load(); ai.load()   # idempotent
        s = ai.status()
        self.assertEqual(s["state"], "ready"); self.assertEqual(s["detects"], "weed"); self.assertEqual(s["gsd_cm_range"], [0.5, 2.0])
        # 400x300 px at 1 cm/px with 5 m cells -> 500-px patches -> 1x1 grid; at 0.5 cm -> 1000-px -> 1x1; use 2 cm? out of range.
        r = ai.analyze_aerial_image(textured(1200, 600), gsd_cm=1.0)   # 500-px patches -> rows 2, cols 3
        self.assertIn(r["status"], {"ok", "abstained"})
        self.assertEqual((r["grid"]["rows"], r["grid"]["cols"]), (2, 3))
        self.assertEqual(len(r["grid"]["prob"]), 2); self.assertEqual(len(r["grid"]["prob"][0]), 3)
        for v in (v for row in r["grid"]["prob"] for v in row):
            self.assertTrue(v is None or (0.0 <= v <= 1.0 and not 0.45 <= v <= 0.55))
        self.assertEqual(r["threshold"], 0.5); self.assertEqual(r["detects"], "weed"); self.assertGreater(r["inference_ms"], 0)

    def test_ready_model_rejects_bad_inputs(self):
        sha = self.write_checkpoint()
        self.write_eval(passing_evaluation(sha))
        ai.load()
        self.assertEqual(ai.analyze_aerial_image(textured(), gsd_cm=None)["status"], "rejected_input")
        self.assertEqual(ai.analyze_aerial_image(textured(), gsd_cm=5.0)["status"], "rejected_input")
        self.assertEqual(ai.analyze_aerial_image(Image.new("RGB", (400, 300), (5, 5, 5)), gsd_cm=1.0)["status"], "rejected_input")
        flat = ai.analyze_aerial_image(Image.new("RGB", (400, 300), (100, 140, 80)), gsd_cm=1.0)
        self.assertEqual(flat["status"], "rejected_input"); self.assertIn("blurred", flat["abstain_reason"])
        self.assertIsNone(flat["grid"])


class HelperTests(unittest.TestCase):
    def test_patch_truth_and_scores(self):
        mask = np.zeros((10, 10), np.uint8)
        mask[0, 0] = 1                 # 1 of 25 px in patch (0,0) = 4% >= 1% -> positive
        mask[5:, 5:] = ai.IGNORE       # patch (1,1) unlabelled -> ignored
        truth = ai.patch_truth(mask, 5)
        self.assertEqual(truth.tolist(), [[1, 0], [0, -1]])
        prob = np.zeros((10, 10), np.float32); prob[:5, :5] = 0.9
        np.testing.assert_allclose(ai.patch_scores(prob, 5), [[0.9, 0.0], [0.0, 0.0]], atol=1e-6)
        self.assertEqual(ai.patch_scores(prob, 4).shape, (3, 3))   # partial edge patches

    def test_apply_abstain(self):
        self.assertEqual(ai.apply_abstain(np.array([[0.1, 0.5, 0.9]]), [0.4, 0.6]), [[0.1, None, 0.9]])
        self.assertEqual(ai.apply_abstain(np.array([[0.5]]), None), [[0.5]])

    def test_check_release_requires_negative_patches(self):
        data = passing_evaluation("x"); data["metrics"]["test"]["patches"] = 60   # all positive: degenerate test
        ok, reasons = ai.check_release(data)
        self.assertFalse(ok); self.assertTrue(any("negative" in r for r in reasons))

    def test_check_release_requires_test_metrics(self):
        ok, reasons = ai.check_release({"release_bar": ai.RELEASE_BAR})
        self.assertFalse(ok); self.assertTrue(reasons)
        ok, _ = ai.check_release(passing_evaluation("x"))
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
