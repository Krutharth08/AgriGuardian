import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import Mock, patch

from PIL import Image

from pydantic import ValidationError

from backend.app.api.v1.actions import _safety_note
from backend.app.schemas.action import ActionCreate
from backend.app.schemas.feedback import FeedbackCreate, FeedbackReview
from backend.app.schemas.field import BoundaryPolygon, FieldCreate
from backend.app.schemas.outcome import OutcomeCreate
from backend.app.services.job_runner import run_analysis_job
from database.geometry import Polygon4326


class ProductWorkflowSchemaTests(unittest.TestCase):
    def test_incorrect_feedback_requires_expected_condition(self):
        with self.assertRaises(ValidationError):
            FeedbackCreate(analysis_id=uuid4(), verdict="INCORRECT")

    def test_corrected_review_requires_verified_condition(self):
        with self.assertRaises(ValidationError):
            FeedbackReview(decision="CORRECTED")

    def test_chemical_action_always_carries_safety_guidance(self):
        note = _safety_note("Chemical application")
        self.assertIn("approved product label", note)
        self.assertIn("protective equipment", note)

    def test_action_requires_real_date_and_description(self):
        with self.assertRaises(ValidationError):
            ActionCreate(action_type="Inspection", description="", action_date="2026-10-07")

    def test_field_boundary_requires_closed_wgs84_polygon_and_postgis_area(self):
        boundary = BoundaryPolygon.model_validate({
            "type": "Polygon",
            "coordinates": [[[75.1, 30.2], [75.11, 30.2], [75.11, 30.21], [75.1, 30.21], [75.1, 30.2]]],
        })
        wkt = Polygon4326().bind_processor(None)(boundary.model_dump())
        self.assertTrue(wkt.startswith("POLYGON ((75.1 30.2"))
        with self.assertRaises(ValidationError):
            BoundaryPolygon.model_validate({"type": "Polygon", "coordinates": [[[75.1, 30.2], [75.11, 30.2], [75.1, 30.21]]]})

    def test_polygon_field_can_omit_manual_area(self):
        field = FieldCreate(farm_id=uuid4(), name="Plot", boundary={
            "type": "Polygon", "coordinates": [[[75.1, 30.2], [75.11, 30.2], [75.11, 30.21], [75.1, 30.21], [75.1, 30.2]]],
        })
        self.assertIsNone(field.area_hectares)

    def test_outcome_requires_action_date_and_observation(self):
        with self.assertRaises(ValidationError):
            OutcomeCreate(action_id=uuid4(), outcome_date="2026-10-07", outcome=" ")

    def test_queued_inference_job_persists_real_model_output(self):
        owner_id, analysis_id, job_id = uuid4(), uuid4(), uuid4()
        prediction = {
            "health_status": "unhealthy", "health_confidence": 0.91,
            "condition": "Rice blast", "confidence": 0.82,
            "top_predictions": [{"condition": "Rice blast", "confidence": 0.82}],
            "model_name": "EfficientNet-B0 + ConvNeXt-Tiny", "model_version": "V2 + V2.1",
            "inference_ms": 123.4, "device": "cpu", "condition_classifier_used": True, "abstained": False,
        }
        job = SimpleNamespace(id=job_id, status="QUEUED", payload={"analysis_id": str(analysis_id)}, attempts=0)
        analysis = SimpleNamespace(id=analysis_id, owner_id=owner_id, image_path="uploads/analyses/job-fixture.png", crop_name=None)
        db = Mock(); db.scalar.return_value = job; db.get.return_value = analysis

        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temporary:
            root = Path(temporary)
            image_path = root / "uploads" / "analyses" / "job-fixture.png"
            image_path.parent.mkdir(parents=True)
            Image.new("RGB", (8, 8), color=(10, 20, 30)).save(image_path)
            with patch("backend.app.services.job_runner.SessionLocal", return_value=db), \
                 patch("backend.app.services.job_runner.ROOT", root), \
                 patch("backend.app.services.job_runner.UPLOAD_DIR", image_path.parent), \
                 patch("backend.app.services.job_runner.ai_inference_service.analyze", return_value=prediction), \
                 patch("backend.app.services.job_runner.notify_user"), \
                 patch("backend.app.services.job_runner.write_audit"):
                run_analysis_job(job_id)

        self.assertEqual(job.status, "COMPLETED")
        self.assertEqual(analysis.health_confidence, 0.91)
        self.assertEqual(analysis.disease_name, "Rice blast")
        self.assertEqual(job.result["analysis_id"], str(analysis_id))
        self.assertTrue(analysis.abstained is False)
        db.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
