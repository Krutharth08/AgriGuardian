"""v4 crop identification + learning loop: feedback crop labels, consent, admin photo, export, promotion gate,
and the v4 inference path (crop-aware condition restriction)."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import torch
from PIL import Image
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "v4"))

from backend.app.schemas.feedback import FeedbackCreate, FeedbackReview  # noqa: E402
from backend.app.services.ai_inference import AIInferenceService  # noqa: E402
from backend.app.services.video_analysis import _crop_check  # noqa: E402

DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")


def jpeg_bytes(color=(40, 120, 40)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (64, 64), color=color).save(buffer, format="JPEG")
    return buffer.getvalue()


class FeedbackSchemaTests(unittest.TestCase):
    def test_incorrect_feedback_accepts_crop_only(self):
        payload = FeedbackCreate(analysis_id=uuid4(), verdict="INCORRECT", expected_crop="Rice")
        self.assertEqual(payload.expected_crop, "Rice")
        self.assertFalse(payload.training_consent)  # opt-in: never assumed

    def test_incorrect_feedback_still_needs_some_correction(self):
        with self.assertRaises(ValidationError):
            FeedbackCreate(analysis_id=uuid4(), verdict="INCORRECT", expected_crop="  ")

    def test_corrected_review_accepts_verified_crop(self):
        self.assertEqual(FeedbackReview(decision="CORRECTED", verified_crop="Maize").verified_crop, "Maize")
        with self.assertRaises(ValidationError):
            FeedbackReview(decision="CORRECTED")


CLASSES = {"crop": ["Rice", "Tomato", "Other"], "health": ["Healthy", "Unhealthy"],
           "condition": ["Blast", "Brown Spot", "Late Blight"],
           "crop_conditions": {"Rice": ["Blast", "Brown Spot"], "Tomato": ["Late Blight"]}}


class ExportTests(unittest.TestCase):
    def setUp(self):
        import export_feedback_v4 as export
        self.export = export
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pair(self, status, *, verified_condition=None, verified_crop=None, expected_crop=None, disease=None, health="unhealthy"):
        photo = self.tmp / f"{uuid4()}.jpg"
        photo.write_bytes(jpeg_bytes(color=(len(str(photo)) % 255, 90, 30)))
        feedback = SimpleNamespace(review_status=status, verified_condition=verified_condition, verified_crop=verified_crop,
                                   expected_crop=expected_crop, reviewed_at=datetime.now(timezone.utc))
        analysis = SimpleNamespace(id=uuid4(), disease_name=disease, health_status=health, image_path=str(photo))
        return (feedback, analysis), photo

    def test_labels_come_only_from_reviewed_answers_and_known_classes(self):
        good, _ = self.pair("CORRECTED", verified_condition="brown spot", verified_crop="rice")
        confirmed, _ = self.pair("CONFIRMED", expected_crop="Tomato", disease=None, health="healthy")
        unknown, _ = self.pair("CORRECTED", verified_condition="Moon Rot", verified_crop="Dragonfruit")
        rows, unmatched = self.export.build_rows([good, confirmed, unknown], CLASSES, fetch=lambda a: Path(a.image_path))
        self.assertEqual([(r["crop"], r["condition"], r["health_label"]) for r in rows],
                         [("Rice", "Brown Spot", "Unhealthy"), ("Tomato", "", "Healthy")])
        self.assertEqual({u["reason"] for u in unmatched}, {"crop not in the v4 crop list", "condition not in the v4 classes"})
        self.assertTrue(all(r["origin"] == "field" and r["split"] in {"train", "feedback_holdout"} for r in rows))

    def test_missing_photo_is_reported_not_guessed(self):
        item, _ = self.pair("CORRECTED", verified_crop="Rice")
        rows, unmatched = self.export.build_rows([item], CLASSES, fetch=lambda a: None)
        self.assertEqual(rows, [])
        self.assertEqual(unmatched[0]["reason"], "photo unavailable")


class PromotionGateTests(unittest.TestCase):
    def test_benchmark_drop_blocks_released_heads_only(self):
        import learn_from_feedback as learn
        champion = {"release": {"crop": True, "health": False, "condition": False},
                    "test_v2_frozen": {"v4": {"crop_named_only": {"accuracy": 0.90, "macro_f1": 0.80},
                                              "health": {"accuracy": 0.9, "macro_f1": 0.9}}},
                    "test_external": {"v4": {"crop_named_only": {"accuracy": 0.95, "macro_f1": 0.85}}}}
        same = json.loads(json.dumps(champion))
        same["test_v2_frozen"]["v4"]["health"] = {"accuracy": 0.1, "macro_f1": 0.1}  # unreleased head: ignored
        self.assertEqual(learn.benchmark_drops(champion, same), [])
        worse = json.loads(json.dumps(champion))
        worse["test_external"]["v4"]["crop_named_only"]["accuracy"] = 0.90
        self.assertEqual(len(learn.benchmark_drops(champion, worse)), 1)


def tiny_v4(crop_bias: int, condition_bias: int, quick_gelu=False):
    """A real AgriGuardianV4 whose heads are forced to fixed answers (random encoder)."""
    import open_clip
    from models.vision.v4.model import AgriGuardianV4
    clip = open_clip.create_model("ViT-B-16", pretrained=None, force_quick_gelu=quick_gelu)
    model = AgriGuardianV4(clip.visual, clip.visual.output_dim, len(CLASSES["crop"]), len(CLASSES["condition"])).eval()
    with torch.no_grad():
        for head, index in ((model.crop_head, crop_bias), (model.condition_head, condition_bias), (model.health_head, 1)):
            head.fc.weight.zero_(); head.fc.bias.fill_(-5.0); head.fc.bias[index] = 5.0
    return model


class V4InferenceTests(unittest.TestCase):
    def service_with(self, model, heads):
        from models.vision.v4.model import eval_transform
        service = AIInferenceService()
        service.v4_model, service.v4_transform = model, eval_transform()
        service.v4_info = {"classes": CLASSES, "heads": heads, "version": "V4",
                           "calibration": {"crop": {"temperature": 1.0, "min_confidence": 0.6},
                                           "condition": {"temperature": 1.0, "min_confidence": 0.5}}}
        service.health_model = torch.nn.Identity()  # never called when the health head is released
        service.health_classes = ["Healthy", "Unhealthy"]
        return service

    def test_crop_identified_and_condition_restricted_to_that_crop(self):
        # crop head says Rice; condition head prefers Late Blight, which never occurs on rice in training
        service = self.service_with(tiny_v4(crop_bias=0, condition_bias=2), ("crop", "health", "condition"))
        with torch.inference_mode():
            result = service.analyze(Image.new("RGB", (300, 300), (30, 140, 30)), expected_crop="Tomato")
        check = result["crop_check"]
        self.assertTrue(check["identified"])
        self.assertEqual(check["predicted_crop"], "Rice")
        self.assertFalse(check["matches"])  # the crop record says Tomato
        self.assertEqual(result["health_status"], "unhealthy")
        self.assertIn(result["top_predictions"][0]["condition"], {"Blast", "Brown Spot"})
        self.assertNotIn("Late Blight", [p["condition"] for p in result["top_predictions"] if p["confidence"] > 0])
        self.assertIn("BioCLIP v4", result["model_name"])

    def test_unreleased_heads_keep_production_answers(self):
        service = self.service_with(tiny_v4(crop_bias=1, condition_bias=2), ("crop",))
        service.condition_classifier = SimpleNamespace(predict_image_topk=lambda image, k=3: [{"condition": "Aphid", "confidence": 0.91}])
        service.health_model = lambda tensor: torch.tensor([[-3.0, 3.0]])
        with torch.inference_mode():
            result = service.analyze(Image.new("RGB", (300, 300), (30, 140, 30)))
        self.assertEqual(result["condition"], "Aphid")  # production condition classifier
        self.assertEqual(result["crop_check"]["predicted_crop"], "Tomato")
        self.assertIn("ConvNeXt-Tiny", result["model_name"])

    def test_checkpoint_round_trip_keeps_activation(self):
        from models.vision.v4 import model as v4
        model = tiny_v4(0, 0, quick_gelu=True)
        path = Path(tempfile.mkdtemp()) / "m.pth"
        v4.save(model, path, CLASSES, {}, half=False)
        loaded, checkpoint = v4.load(path)
        x = torch.randn(1, 3, 224, 224)
        with torch.no_grad():
            self.assertTrue(torch.allclose(model(x)["condition"], loaded(x)["condition"]))
        self.assertTrue(checkpoint["quick_gelu"])
        shutil.rmtree(path.parent, ignore_errors=True)


class VideoCropTests(unittest.TestCase):
    def test_video_crop_identified_only_when_most_frames_agree(self):
        frames = [{"crop_check": {"predicted_crop": "Rice", "confidence": 0.9, "identified": True, "matches": None}}] * 3 + \
                 [{"crop_check": {"predicted_crop": "Maize", "confidence": 0.5, "identified": False, "matches": None}}]
        result = _crop_check(frames, None)
        self.assertEqual(result["predicted_crop"], "Rice")
        self.assertTrue(result["identified"])
        self.assertEqual(result["top_crops"][0]["crop"], "Rice")
        split = _crop_check(frames[:1] + frames[3:] * 2, None)
        self.assertFalse(split["identified"])


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class FeedbackApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from alembic import command
        from alembic.config import Config
        from fastapi.testclient import TestClient

        from backend.app.api.v1 import analysis as analysis_api
        from backend.app.main import app
        from backend.app.services import job_runner
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.app = app
        cls.upload_dir = Path(tempfile.mkdtemp(prefix="learning-test-uploads-", dir=ROOT / "tests"))
        cls.patches = [patch.object(analysis_api, "UPLOAD_DIR", cls.upload_dir), patch.object(job_runner, "UPLOAD_DIR", cls.upload_dir),
                       patch.dict(os.environ, {"AGRIGUARDIAN_UPLOAD_DIR": str(cls.upload_dir)})]
        for item in cls.patches:
            item.start()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        for item in cls.patches:
            item.stop()
        cls.app.dependency_overrides.clear()
        shutil.rmtree(cls.upload_dir, ignore_errors=True)

    def setUp(self):
        from database.models import User
        from database.session import SessionLocal
        now = datetime.now(timezone.utc)
        self.owner, self.admin = uuid4(), uuid4()
        with SessionLocal() as db:
            db.add_all([User(id=self.owner, email=f"{self.owner}@example.test", role="farmer", language="en", created_at=now, updated_at=now),
                        User(id=self.admin, email=f"{self.admin}@example.test", role="admin", language="en", created_at=now, updated_at=now)])
            db.commit()
        self.act_as(self.owner)

    def act_as(self, user_id):
        from backend.app.core.auth import AuthenticatedUser, get_current_user
        principal = AuthenticatedUser(user_id, f"{user_id}@example.test", None, None, None)
        self.app.dependency_overrides[get_current_user] = lambda: principal

    def analysed(self):
        from backend.app.services.ai_inference import service
        with patch.object(service, "analyze", return_value={
            "health_status": "unhealthy", "health_confidence": 0.95, "condition": "Brown Spot", "confidence": 0.8,
            "top_predictions": [{"condition": "Brown Spot", "confidence": 0.8}], "model_name": "x", "model_version": "V4",
            "inference_ms": 5.0, "device": "cpu", "condition_classifier_used": True, "abstained": False,
            "crop_check": {"predicted_crop": "Rice", "confidence": 0.93, "identified": True, "top_crops": [], "model_version": "V4"}}):
            return self.client.post("/api/v1/analyses", files={"image": ("leaf.jpg", jpeg_bytes(), "image/jpeg")}).json()

    def test_crop_feedback_consent_review_and_admin_photo(self):
        queued = self.analysed()
        record = self.client.get(f"/api/v1/analyses/{queued['analysis_id']}").json()
        self.assertEqual(record["crop_check"]["predicted_crop"], "Rice")
        created = self.client.post("/api/v1/feedback", json={"analysis_id": queued["analysis_id"], "verdict": "INCORRECT",
                                                             "expected_crop": "Maize", "training_consent": True})
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertEqual((body["expected_crop"], body["training_consent"]), ("Maize", True))
        # a farmer cannot fetch review photos
        self.assertEqual(self.client.get(f"/api/v1/admin/reviews/{body['id']}/image").status_code, 403)
        self.act_as(self.admin)
        photo = self.client.get(f"/api/v1/admin/reviews/{body['id']}/image")
        self.assertEqual(photo.status_code, 200, photo.text)
        self.assertTrue(photo.headers["content-type"].startswith("image/"))
        self.assertEqual(photo.headers.get("cache-control"), "no-store")
        reviewed = self.client.patch(f"/api/v1/admin/reviews/{body['id']}", json={"decision": "CORRECTED", "verified_crop": "Maize"})
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        self.assertEqual(reviewed.json()["verified_crop"], "Maize")

    def test_feedback_without_consent_defaults_to_false(self):
        queued = self.analysed()
        created = self.client.post("/api/v1/feedback", json={"analysis_id": queued["analysis_id"], "verdict": "CORRECT"})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertFalse(created.json()["training_consent"])


if __name__ == "__main__":
    unittest.main()


class TreatmentKbTests(unittest.TestCase):
    def test_repository_kb_is_valid_and_pending_entries_are_sourced(self):
        from backend.app.services.treatment_kb import TreatmentKB
        kb = TreatmentKB(ROOT / "data" / "treatments")
        state = kb.state()
        self.assertEqual(state.invalid, [])
        for entry in state.entries.values():
            self.assertTrue(entry.data["sources"])
            if entry.data["review"]["status"] != "verified":
                self.assertFalse(entry.data["approved_for_drone"])  # never orderable before review
        self.assertTrue(kb.sourced_for("Maize", "Turcicum Leaf Blight"))
        self.assertEqual(kb.verified_for("Maize", "Turcicum Leaf Blight"), [])

    def test_crop_aliases_and_unknown_crop(self):
        from backend.app.services.treatment_kb import TreatmentKB, chemical_view
        kb = TreatmentKB(ROOT / "data" / "treatments")
        self.assertTrue(kb.sourced_for("Urad", "Powdery Mildew"))  # crop cycle name for black gram
        crops = {chemical_view(e)["crop"] for e in kb.sourced_for(None, "Powdery Mildew") if e.data["type"] == "chemical"}
        self.assertTrue({"Black gram", "Chilli", "Mango"} <= crops)
