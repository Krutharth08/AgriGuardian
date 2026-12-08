"""GET /api/v1/admin/models reports the models that actually answer in production (QA Q1, 2026-12-09).

No database and no checkpoints are needed: the route runs in a minimal FastAPI app with the admin check and the
DB session replaced, and the runtime status of the inference service is set explicitly. Every v4 number the
tests expect is read from models/vision/v4/evaluation.json, the same file the API reads.
"""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api.v1 import admin_models
from backend.app.api.v1.admin_reviews import require_admin
from backend.app.database import get_db
from backend.app.services import ai_inference, storage
from backend.app.services.ai_inference import ModelStatus
from database.models import ModelRegistryEntry

ROOT = Path(__file__).resolve().parents[1]
EVALUATION = json.loads((ROOT / "models/vision/v4/evaluation.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)
# The fields frontend/app.js describeModel() and the registry panel read.
RENDERER_KEYS = {"model_key", "display_name", "status", "version", "artifact_present", "runtime_ready", "runtime_error",
                 "device", "offline_evaluation", "metadata"}


def registry_rows():
    """The rows the migrations seed (status values as stored in production)."""
    def row(key, name, status, metadata=None):
        return ModelRegistryEntry(model_key=key, display_name=name, status=status, version=None, artifact_path=None,
                                  metadata_json=metadata or {}, created_at=NOW, updated_at=NOW)
    return [
        row("condition_classifier", "Condition Classifier", "NOT_DEPLOYED"),
        row("crop_validator", "Crop Validator", "PLANNED"),
        row("health_gate", "Health Gate", "NOT_DEPLOYED"),
        row("pest_detector", "Pest Detector", "BLOCKED_NO_DATA", {"blocked_reason": "Needs bounding-box annotations of pests."}),
        row("yield_prediction", "Yield Prediction", "BLOCKED_NO_DATA", {"blocked_reason": "Needs recorded harvest yields."}),
    ]


class FakeScalars:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class FakeSession:
    def scalars(self, _statement):
        return FakeScalars(registry_rows())


def status(**overrides):
    values = {"health_gate": "ready", "condition_classifier": "ready", "crop_validator": "unavailable",
              "v4": "ready", "v4_heads": ("health", "condition"), "device": "cpu"}
    values.update(overrides)
    return ModelStatus(**values)


class AdminModelRegistryV4Tests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(admin_models.router, prefix="/api/v1")
        app.dependency_overrides[require_admin] = lambda: None
        app.dependency_overrides[get_db] = lambda: FakeSession()
        self.client = TestClient(app)
        self.patches = [
            patch.object(admin_models.runtime, "is_vercel", return_value=False),
            patch.object(ai_inference.service, "health_version", "V2"),
            patch.object(ai_inference.service, "condition_version", "V2.1"),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def registry(self, model_status):
        with patch.object(ai_inference.service, "status", model_status):
            response = self.client.get("/api/v1/admin/models")
        self.assertEqual(response.status_code, 200, response.text)
        entries = response.json()
        for entry in entries:
            self.assertTrue(RENDERER_KEYS <= entry.keys(), entry)
        return {entry["model_key"]: entry for entry in entries}, entries

    def test_v4_health_and_condition_are_reported_as_serving_with_file_metrics(self):
        models, entries = self.registry(status())
        for key, head, metric in (("health_gate", "health", "health"), ("condition_classifier", "condition", "condition_all_classes")):
            with self.subTest(key=key):
                entry = models[key]
                self.assertEqual(entry["status"], "AVAILABLE")
                self.assertEqual(entry["version"], "V4")
                self.assertIn("BioCLIP v4 (ViT-B/16 multi-head)", entry["display_name"])
                self.assertTrue(entry["artifact_present"])
                self.assertTrue(entry["runtime_ready"])
                self.assertEqual(entry["artifact_path"], "models/vision/v4/agriguardian_v4.pth")
                evaluation = entry["offline_evaluation"]
                self.assertEqual(evaluation["source"], "models/vision/v4/evaluation.json")
                self.assertTrue(evaluation["confidence_calibrated"])
                self.assertIn("Temperature-calibrated; abstains below threshold.", evaluation["note"])
                self.assertIn("Not production accuracy.", evaluation["note"])
                for split in ("test_v2_frozen", "test_external"):
                    expected = EVALUATION[split]["v4"][metric]
                    self.assertAlmostEqual(evaluation["splits"][split]["accuracy"], expected["accuracy"], places=4)
                    self.assertAlmostEqual(evaluation["splits"][split]["macro_f1"], expected["macro_f1"], places=4)
                    self.assertEqual(evaluation["splits"][split]["n"], expected["n"])
                self.assertAlmostEqual(evaluation["test_accuracy"], EVALUATION["test_v2_frozen"]["v4"][metric]["accuracy"], places=4)
                self.assertAlmostEqual(evaluation["test_macro_f1"], EVALUATION["test_v2_frozen"]["v4"][metric]["macro_f1"], places=4)
        # Nothing says the AI is down, and the stale seed status never leaks through.
        self.assertFalse([entry for entry in entries if entry["status"] == "NOT_DEPLOYED"])
        self.assertNotIn("bioclip_v4", models)
        self.assertFalse([entry for entry in entries if str(entry["artifact_path"] or "").startswith("/")])  # no server paths

    def test_old_v2_models_are_legacy_fallbacks_not_missing(self):
        models, _ = self.registry(status())
        health, condition = models["health_gate_v2"], models["condition_classifier_v2_1"]
        for entry, version in ((health, "V2"), (condition, "V2.1")):
            self.assertEqual(entry["status"], "FALLBACK")
            self.assertEqual(entry["version"], version)
            self.assertTrue(entry["artifact_present"])
            self.assertTrue(entry["runtime_ready"])
            self.assertIn("legacy fallback", entry["display_name"])
            self.assertFalse(entry["serving"])
        self.assertIn("required before any analysis runs", health["metadata"]["role"])
        # Legacy offline numbers (when their files exist) stay marked uncalibrated.
        for entry in (health, condition):
            if entry["offline_evaluation"] is not None:
                self.assertFalse(entry["offline_evaluation"]["confidence_calibrated"])

    def test_crop_head_is_reported_honestly_as_not_released(self):
        models, _ = self.registry(status())
        crop = models["crop_id_v4"]
        f1 = EVALUATION["test_v2_frozen"]["v4"]["crop_named_only"]["macro_f1"]
        bar = EVALUATION["release_rules"]["crop_macro_f1"]
        self.assertFalse(EVALUATION["release"]["crop"])
        expected = f"v4 crop head below release bar (macro-F1 {f1:.2f} < {bar:.2f}); farmer's crop record used"
        self.assertEqual(expected, "v4 crop head below release bar (macro-F1 0.62 < 0.75); farmer's crop record used")
        self.assertEqual(crop["status"], "NOT_RELEASED")
        self.assertFalse(crop["runtime_ready"])
        self.assertEqual(crop["runtime_error"], expected)
        self.assertIn(expected, crop["offline_evaluation"]["note"])
        self.assertNotIn("57 crops", json.dumps(crop))  # never claim it recognises 57 crops

    def test_planned_and_blocked_entries_stay_truthful(self):
        models, _ = self.registry(status())
        self.assertEqual(models["pest_detector"]["status"], "BLOCKED_NO_DATA")
        self.assertIn("bounding-box", models["pest_detector"]["metadata"]["blocked_reason"])
        self.assertEqual(models["yield_prediction"]["status"], "BLOCKED_NO_DATA")
        self.assertEqual(models["crop_validator"]["status"], "PLANNED")
        self.assertFalse(models["crop_validator"]["runtime_ready"])

    def test_missing_evaluation_file_shows_no_numbers(self):
        with patch.object(admin_models, "V4_EVALUATION", ROOT / "tests/does-not-exist/evaluation.json"):
            models, _ = self.registry(status())
        self.assertEqual(models["health_gate"]["version"], "V4")
        self.assertIsNone(models["health_gate"]["offline_evaluation"])
        self.assertIsNone(models["condition_classifier"]["offline_evaluation"])
        self.assertNotIn("crop_id_v4", models)

    def test_malformed_evaluation_file_shows_no_numbers(self):
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "evaluation.json"
            broken.write_text("{not json", encoding="utf-8")
            with patch.object(admin_models, "V4_EVALUATION", broken):
                models, _ = self.registry(status())
        self.assertIsNone(models["health_gate"]["offline_evaluation"])

    def test_without_v4_the_v2_models_answer_and_v4_state_is_explained(self):
        models, entries = self.registry(status(v4="unavailable", v4_heads=()))
        self.assertEqual(entries[0]["model_key"], "bioclip_v4")
        self.assertEqual(models["bioclip_v4"]["status"], "NOT_LOADED")
        self.assertEqual(models["health_gate"]["version"], "V2")
        self.assertEqual(models["health_gate"]["status"], "AVAILABLE")
        self.assertEqual(models["condition_classifier"]["version"], "V2.1")
        self.assertNotIn("health_gate_v2", models)
        models, _ = self.registry(status(v4="disabled", v4_heads=()))
        self.assertEqual(models["bioclip_v4"]["status"], "DISABLED")

    def test_unloaded_runtime_says_not_loaded_instead_of_not_deployed(self):
        models, entries = self.registry(status(health_gate="unavailable", condition_classifier="unavailable", v4="unavailable", v4_heads=()))
        self.assertEqual(models["health_gate"]["status"], "NOT_LOADED")
        self.assertIn("Not loaded", models["health_gate"]["runtime_error"])
        self.assertFalse([entry for entry in entries if entry["status"] == "NOT_DEPLOYED"])

    def test_v4_without_the_required_v2_health_gate_is_not_ready(self):
        models, _ = self.registry(status(health_gate="unavailable"))
        self.assertEqual(models["health_gate"]["status"], "NOT_LOADED")
        self.assertFalse(models["health_gate"]["runtime_ready"])
        self.assertIn("V2 Health Gate", models["health_gate"]["runtime_error"])

    def test_vercel_loads_models_lazily_like_readiness(self):
        with patch.object(admin_models.runtime, "is_vercel", return_value=True), \
                patch.object(ai_inference.service, "load") as load:
            self.registry(status())
        load.assert_called_once_with()

    def test_monitoring_reports_v4_heads(self):
        class MonitoringSession:
            def execute(self, _statement):
                class Result:
                    def one(self):
                        return (0, 0, 0, None, 0)

                    def all(self):
                        return []
                return Result()
        self.client.app.dependency_overrides[get_db] = lambda: MonitoringSession()
        with patch.object(ai_inference.service, "status", status()):
            body = self.client.get("/api/v1/admin/monitoring").json()
        self.assertEqual(body["model_health"]["v4"], "ready")
        self.assertEqual(body["model_health"]["v4_active_heads"], ["health", "condition"])


class ArtifactPresenceTests(unittest.TestCase):
    def test_blob_cache_counts_as_present(self):
        with tempfile.TemporaryDirectory() as cache:
            checkpoint = ROOT / "models/vision/v4/agriguardian_v4.pth"
            with patch.object(storage, "model_source", return_value=storage.BLOB), \
                    patch.object(storage, "model_cache_dir", return_value=Path(cache)):
                self.assertFalse(admin_models._artifact_present(checkpoint, False))
                cached = Path(cache) / "vision/v4/agriguardian_v4.pth"
                cached.parent.mkdir(parents=True)
                cached.write_bytes(b"x")
                self.assertTrue(admin_models._artifact_present(checkpoint, False))
        self.assertTrue(admin_models._artifact_present(ROOT / "tests/does-not-exist.pth", True))


if __name__ == "__main__":
    unittest.main()
