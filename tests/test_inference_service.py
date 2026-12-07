"""In-process checks of the real V2 Health Gate + V2.1 Condition Classifier.

These load the existing checkpoints (no retraining, no mocks of model
outputs). Threshold patches only change the abstention rule applied to the
real probabilities; they never fabricate a prediction.
"""
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from backend.app.services import ai_inference
from backend.app.services.ai_inference import AIInferenceService, CONDITION_CHECKPOINT, HEALTH_CHECKPOINT

ROOT = Path(__file__).resolve().parents[1]
REAL_CROP_IMAGE = ROOT / "datasets/raw/icAR/Rice/Insect-pests/08_Yellow_stem_borer/9e9eab8e-f20f-4032-b14d-31d8bace0c2a.Jpg"
EXPECTED_KEYS = {
    "health_status", "health_confidence", "condition", "confidence", "top_predictions", "model_name",
    "model_version", "inference_ms", "device", "condition_classifier_used", "abstained", "crop_check",
}


_V4_OFF = patch.object(ai_inference, "V4_ENABLED", False)


def setUpModule():
    # This file checks the V2 / V2.1 / V3 models on their own; the v4 model is covered in test_learning_loop.py.
    _V4_OFF.start()


def tearDownModule():
    _V4_OFF.stop()


class MissingCheckpointTests(unittest.TestCase):
    def test_missing_checkpoints_report_unavailable_and_refuse_inference(self):
        missing = ROOT / "tests/does-not-exist.pth"
        with patch.object(ai_inference, "HEALTH_CHECKPOINT", missing), patch.object(ai_inference, "CONDITION_CHECKPOINT", missing):
            service = AIInferenceService()
            service.load()
        self.assertEqual(service.readiness()["models"], {"health_gate": "unavailable", "condition_classifier": "unavailable"})
        with self.assertRaises(RuntimeError):
            service.analyze(Image.new("RGB", (32, 32)))


@unittest.skipUnless(HEALTH_CHECKPOINT.is_file() and CONDITION_CHECKPOINT.is_file(), "Existing V2/V2.1 checkpoints are not present.")
class RealModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = AIInferenceService()
        cls.service.load()
        if cls.service.status.health_gate != "ready" or cls.service.status.condition_classifier != "ready":
            raise RuntimeError(f"Checkpoints present but failed to load: {cls.service.status}")
        cls.image = Image.open(REAL_CROP_IMAGE).convert("RGB") if REAL_CROP_IMAGE.is_file() else Image.new("RGB", (224, 224), (90, 140, 60))

    def test_checkpoints_match_expected_architectures_and_classes(self):
        self.assertEqual(self.service.health_classes, ["Healthy", "Unhealthy"])
        self.assertEqual(len(self.service.condition_classifier.class_names), 24)

    def test_output_shape_and_probability_ranges(self):
        result = self.service.analyze(self.image)
        self.assertEqual(set(result), EXPECTED_KEYS)
        self.assertIn(result["health_status"], {"healthy", "unhealthy", "uncertain"})
        self.assertTrue(0.5 <= result["health_confidence"] <= 1.0)  # max of a 2-class softmax
        self.assertGreater(result["inference_ms"], 0)
        self.assertEqual(result["device"], str(self.service.device))
        if result["condition_classifier_used"]:
            self.assertEqual(result["model_version"], "V2 + V2.1")
            self.assertEqual(len(result["top_predictions"]), 3)
            for item in result["top_predictions"]:
                self.assertIn(item["condition"], self.service.condition_classifier.class_names)
                self.assertTrue(0.0 <= item["confidence"] <= 1.0)
        else:
            self.assertEqual(result["model_version"], "V2")
            self.assertEqual(result["top_predictions"], [])
            self.assertIsNone(result["condition"])

    def test_inference_is_deterministic(self):
        first, second = self.service.analyze(self.image), self.service.analyze(self.image)
        for key in ("health_status", "health_confidence", "condition", "top_predictions"):
            self.assertEqual(first[key], second[key])

    def test_health_gate_below_threshold_abstains_without_condition(self):
        with patch.object(ai_inference, "HEALTH_MIN_CONFIDENCE", 1.01):
            result = self.service.analyze(self.image)
        self.assertEqual(result["health_status"], "uncertain")
        self.assertTrue(result["abstained"])
        self.assertFalse(result["condition_classifier_used"])
        self.assertIsNone(result["condition"])
        self.assertIsNone(result["confidence"])

    def test_condition_below_threshold_abstains_but_keeps_real_scores(self):
        with patch.object(ai_inference, "HEALTH_MIN_CONFIDENCE", 0.0), patch.object(ai_inference, "CONDITION_MIN_CONFIDENCE", 1.01):
            result = self.service.analyze(self.image)
        if result["health_status"] != "unhealthy":
            self.skipTest("The Health Gate classified this image as healthy; the condition model is not run.")
        self.assertTrue(result["abstained"])
        self.assertIsNone(result["condition"])
        self.assertEqual(len(result["top_predictions"]), 3)


if __name__ == "__main__":
    unittest.main()


V3_CONDITION = ROOT / "models/vision/v3_finetuned/condition_classifier/best.pth"


@unittest.skipUnless(HEALTH_CHECKPOINT.is_file() and CONDITION_CHECKPOINT.is_file(), "Existing V2/V2.1 checkpoints are not present.")
class ModelVersionTests(unittest.TestCase):
    def test_default_checkpoints_report_production_versions(self):
        service = AIInferenceService()
        service.load()
        self.assertEqual((service.health_version, service.condition_version), ("V2", "V2.1"))

    @unittest.skipUnless(V3_CONDITION.is_file(), "Fine-tuned v3 condition checkpoint is not present.")
    def test_v3_condition_checkpoint_is_opt_in_and_reports_its_version(self):
        with patch.object(ai_inference, "CONDITION_CHECKPOINT", V3_CONDITION), patch.object(ai_inference, "HEALTH_MIN_CONFIDENCE", 0.0):
            service = AIInferenceService()
            service.load()
            self.assertEqual(service.status.condition_classifier, "ready")
            self.assertEqual(service.condition_version, "V3")
            self.assertEqual(len(service.condition_classifier.class_names), 24)
            image = Image.open(REAL_CROP_IMAGE).convert("RGB") if REAL_CROP_IMAGE.is_file() else Image.new("RGB", (224, 224))
            result = service.analyze(image)
        if result["condition_classifier_used"]:
            self.assertEqual(result["model_version"], "V2 + V3")
            self.assertEqual(len(result["top_predictions"]), 3)

    def test_relative_checkpoint_override_resolves_from_repository_root(self):
        with patch.dict("os.environ", {"AGRIGUARDIAN_CONDITION_CHECKPOINT": "models/vision/v2_1/D/convnext_tiny/best.pth"}):
            self.assertEqual(ai_inference._checkpoint_path("AGRIGUARDIAN_CONDITION_CHECKPOINT", "unused"), CONDITION_CHECKPOINT)


class AdminOfflineEvaluationTests(unittest.TestCase):
    def test_offline_metrics_follow_the_configured_condition_checkpoint(self):
        from backend.app.api.v1 import admin_models
        default = admin_models._offline_evaluation("condition_classifier")
        if default is not None:
            self.assertIn("v2_1/D", default["source"])
        if V3_CONDITION.is_file() and admin_models.V3_FINETUNED_COMPARISON.is_file():
            with patch.object(admin_models, "CONDITION_CHECKPOINT", V3_CONDITION):
                v3 = admin_models._offline_evaluation("condition_classifier")
            self.assertIn("v3_finetuned/comparison.json", v3["source"])
            self.assertFalse(v3["confidence_calibrated"])
        with patch.object(admin_models, "CONDITION_CHECKPOINT", ROOT / "models/unknown.pth"):
            self.assertIsNone(admin_models._offline_evaluation("condition_classifier"))


class CropCheckTests(unittest.TestCase):
    """Crop-check rules with a stand-in classifier head (the real model is optional and trained separately)."""

    def _service(self, probabilities):
        import torch
        service = AIInferenceService()
        service.crop_classes = ["Maize", "Rice", "Other"]
        service.crop_version = "CV1"
        logits = torch.log(torch.tensor([probabilities]))
        service.crop_model = lambda tensor: logits
        return service

    def test_confident_mismatch_is_flagged(self):
        check = self._service([0.9, 0.05, 0.05])._crop_check(None, "Rice")
        self.assertEqual((check["predicted_crop"], check["matches"]), ("Maize", False))

    def test_match_and_case_insensitive_expected_crop(self):
        self.assertTrue(self._service([0.05, 0.9, 0.05])._crop_check(None, "rice")["matches"])

    def test_low_confidence_or_no_expected_crop_is_not_compared(self):
        self.assertIsNone(self._service([0.5, 0.4, 0.1])._crop_check(None, "Rice")["matches"])
        self.assertIsNone(self._service([0.9, 0.05, 0.05])._crop_check(None, None)["matches"])

    def test_unknown_expected_crop_maps_to_other(self):
        self.assertTrue(self._service([0.05, 0.05, 0.9])._crop_check(None, "Wheat")["matches"])

    def test_missing_crop_validator_does_not_block_and_reports_status(self):
        with patch.object(ai_inference, "CROP_VALIDATOR_CHECKPOINT", ROOT / "tests/missing/best.pth"):
            service = AIInferenceService()
            service._load_crop_validator()
        self.assertEqual(service.status.crop_validator, "unavailable")
        self.assertIsNone(service._crop_check(None, "Rice"))

    def test_below_release_bar_stays_disabled(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "best.pth"
            path.write_bytes(b"not loaded")
            (Path(folder) / "evaluation.json").write_text(json.dumps({"releasable": False}))
            with patch.object(ai_inference, "CROP_VALIDATOR_CHECKPOINT", path):
                service = AIInferenceService()
                service._load_crop_validator()
        self.assertEqual(service.status.crop_validator, "disabled_below_release_bar")
