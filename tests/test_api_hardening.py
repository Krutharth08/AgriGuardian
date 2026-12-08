"""API-level checks against a real PostgreSQL/PostGIS database.

What is real here: FastAPI routing, request validation, ownership queries,
PostGIS geometry/area, SQLAlchemy persistence, image validation, the durable
job runner, and (when the checkpoints are present) the V2 Health Gate and
V2.1 Condition Classifier.

What is replaced: only the Supabase token lookup. `get_current_user` is
overridden with a fixed test principal so ownership can be exercised for two
accounts without live Supabase sessions. Real token verification is covered
by tests/test_auth.py (mocked provider) and the token-gated cases in
tests/test_live_ai_inference.py. Nothing in this file proves end-to-end
Supabase sign-in.

Safety: runs only when AGRIGUARDIAN_DB_TESTS=1 and POSTGRES_DB contains
"test", so it can never write into a real AgriGuardian database.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")
REAL_CROP_IMAGE = ROOT / "datasets/raw/icAR/Rice/Insect-pests/08_Yellow_stem_borer/9e9eab8e-f20f-4032-b14d-31d8bace0c2a.Jpg"

if DB_TESTS_ENABLED:
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import select, text

    from backend.app.api.v1 import analysis as analysis_api
    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.database import get_db
    from backend.app.main import app
    from backend.app.services import job_runner
    from backend.app.services.ai_inference import CONDITION_CHECKPOINT, HEALTH_CHECKPOINT, service
    from database.models import Analysis, BackgroundJob, CropCatalog, User
    from database.session import SessionLocal

SQUARE = {"type": "Polygon", "coordinates": [[[75.1, 30.2], [75.101, 30.2], [75.101, 30.201], [75.1, 30.201], [75.1, 30.2]]]}
BOWTIE = {"type": "Polygon", "coordinates": [[[75.1, 30.2], [75.101, 30.201], [75.101, 30.2], [75.1, 30.201], [75.1, 30.2]]]}


def jpeg_bytes(size=(64, 64), color=(40, 120, 40)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color=color).save(buffer, format="JPEG")
    return buffer.getvalue()


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class ApiHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.models_available = HEALTH_CHECKPOINT.is_file() and CONDITION_CHECKPOINT.is_file()
        if cls.models_available:
            service.load()
        cls.upload_dir = Path(tempfile.mkdtemp(prefix="api-test-uploads-", dir=ROOT / "tests"))
        cls.patches = [
            patch.object(analysis_api, "UPLOAD_DIR", cls.upload_dir),
            patch.object(job_runner, "UPLOAD_DIR", cls.upload_dir),
        ]
        for item in cls.patches:
            item.start()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        for item in cls.patches:
            item.stop()
        app.dependency_overrides.clear()
        shutil.rmtree(cls.upload_dir, ignore_errors=True)

    def setUp(self):
        now = datetime.now(timezone.utc)
        self.owner, self.other, self.admin = uuid4(), uuid4(), uuid4()
        with SessionLocal() as db:
            db.add_all([
                User(id=self.owner, email=f"{self.owner}@example.test", role="farmer", language="en", created_at=now, updated_at=now),
                User(id=self.other, email=f"{self.other}@example.test", role="farmer", language="en", created_at=now, updated_at=now),
                User(id=self.admin, email=f"{self.admin}@example.test", role="admin", language="en", created_at=now, updated_at=now),
            ])
            db.commit()
            crop = db.scalar(select(CropCatalog).where(CropCatalog.active.is_(True)).order_by(CropCatalog.name))
            self.crop_name, self.crop_stages = crop.name, list(crop.growth_stages)
        self.act_as(self.owner)

    def tearDown(self):
        app.dependency_overrides.pop(get_current_user, None)

    def act_as(self, user_id):
        principal = AuthenticatedUser(user_id, f"{user_id}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal

    # ---------- helpers ----------
    def make_farm(self, **overrides):
        body = {"name": "Test farm", "owner_name": "Owner", "state": "Punjab", "district": "Ludhiana", **overrides}
        response = self.client.post("/api/v1/farms", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def make_field(self, farm_id, **overrides):
        body = {"farm_id": farm_id, "name": "Plot", "area_hectares": 1.5, **overrides}
        response = self.client.post("/api/v1/fields", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def make_cycle(self, field_id, **overrides):
        body = {"crop_name": self.crop_name, "growth_stage": self.crop_stages[0], "season": "Kharif 2026", **overrides}
        response = self.client.post(f"/api/v1/fields/{field_id}/crop-cycles", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def upload(self, content: bytes, content_type="image/jpeg", **form):
        return self.client.post("/api/v1/analyses", files={"image": ("crop.jpg", content, content_type)}, data=form)

    # ---------- authentication ----------
    def test_user_scoped_routes_reject_missing_token(self):
        app.dependency_overrides.pop(get_current_user, None)
        random_id = uuid4()
        routes = [
            ("GET", "/api/v1/users/me"), ("GET", "/api/v1/farms"), ("GET", f"/api/v1/farms/{random_id}"),
            ("GET", f"/api/v1/farms/{random_id}/fields"), ("GET", f"/api/v1/fields/{random_id}/crop-cycles"),
            ("GET", "/api/v1/analyses"), ("GET", f"/api/v1/jobs/{random_id}"), ("GET", "/api/v1/feedback"),
            ("GET", "/api/v1/actions"), ("GET", "/api/v1/outcomes"), ("GET", "/api/v1/notifications"),
            ("GET", "/api/v1/farm-memory"), ("GET", "/api/v1/recommendations"),
            ("GET", f"/api/v1/weather/fields/{random_id}"), ("GET", f"/api/v1/satellite/fields/{random_id}"),
            ("GET", "/api/v1/admin/models"), ("GET", "/api/v1/admin/audit"), ("POST", "/api/v1/analyses"),
        ]
        for method, path in routes:
            with self.subTest(path=path, method=method):
                response = self.client.request(method, path)
                self.assertEqual(response.status_code, 401, response.text)

    # ---------- ownership ----------
    def test_other_account_cannot_read_change_or_use_owner_records(self):
        farm = self.make_farm()
        field = self.make_field(farm["id"])
        cycle = self.make_cycle(field["id"])
        action = self.client.post("/api/v1/actions", json={"field_id": field["id"], "action_type": "Inspection", "description": "Walked rows", "action_date": "2026-11-01"}).json()
        with patch("backend.app.api.v1.analysis.run_analysis_job"):
            queued = self.upload(jpeg_bytes(), field_id=field["id"]).json()

        self.act_as(self.other)
        not_found = [
            ("GET", f"/api/v1/farms/{farm['id']}", None), ("PATCH", f"/api/v1/farms/{farm['id']}", {"name": "x"}),
            ("DELETE", f"/api/v1/farms/{farm['id']}", None), ("GET", f"/api/v1/farms/{farm['id']}/fields", None),
            ("GET", f"/api/v1/fields/{field['id']}", None), ("PATCH", f"/api/v1/fields/{field['id']}", {"name": "x"}),
            ("DELETE", f"/api/v1/fields/{field['id']}", None),
            ("GET", f"/api/v1/fields/{field['id']}/crop-cycles/{cycle['id']}", None),
            ("POST", f"/api/v1/fields/{field['id']}/crop-cycles", {"crop_name": self.crop_name, "season": "S"}),
            ("GET", f"/api/v1/analyses/{queued['analysis_id']}", None), ("GET", f"/api/v1/jobs/{queued['job_id']}", None),
            ("PATCH", f"/api/v1/actions/{action['id']}", {"status": "COMPLETED"}),
            ("POST", "/api/v1/outcomes", {"action_id": action["id"], "outcome_date": "2026-11-02", "outcome": "ok"}),
            ("POST", "/api/v1/feedback", {"analysis_id": queued["analysis_id"], "verdict": "CORRECT"}),
            ("GET", f"/api/v1/weather/fields/{field['id']}", None), ("GET", f"/api/v1/risk/fields/{field['id']}", None),
            ("POST", "/api/v1/actions", {"field_id": field["id"], "action_type": "Inspection", "description": "d", "action_date": "2026-11-01"}),
            ("POST", "/api/v1/fields", {"farm_id": farm["id"], "name": "x", "area_hectares": 1}),
        ]
        for method, path, body in not_found:
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path, json=body)
                self.assertEqual(response.status_code, 404, response.text)
        response = self.upload(jpeg_bytes(), field_id=field["id"])
        self.assertEqual(response.status_code, 404, response.text)
        response = self.upload(jpeg_bytes(), crop_cycle_id=cycle["id"])
        self.assertEqual(response.status_code, 404, response.text)
        response = self.upload(jpeg_bytes(), previous_analysis_id=queued["analysis_id"])
        self.assertEqual(response.status_code, 404, response.text)
        for path in ("/api/v1/farms", "/api/v1/analyses", "/api/v1/actions", "/api/v1/jobs", "/api/v1/farm-memory", "/api/v1/notifications"):
            with self.subTest(listing=path):
                self.assertEqual(self.client.get(path).json(), [])

        self.act_as(self.owner)
        self.assertEqual(self.client.get(f"/api/v1/farms/{farm['id']}").json()["name"], "Test farm")

    def test_admin_routes_require_admin_role_and_audit_serializes(self):
        self.make_farm()
        for path in ("/api/v1/admin/models", "/api/v1/admin/monitoring", "/api/v1/admin/audit", "/api/v1/admin/reviews"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)
        self.act_as(self.admin)
        audit = self.client.get("/api/v1/admin/audit")
        self.assertEqual(audit.status_code, 200, audit.text)
        self.assertTrue(any(entry["event_type"] == "farm.created" for entry in audit.json()))
        self.assertNotIn("_sa_instance_state", audit.text)

    def test_admin_model_status_reflects_runtime_and_files(self):
        self.act_as(self.admin)
        models = {entry["model_key"]: entry for entry in self.client.get("/api/v1/admin/models").json()}
        for key, head in (("health_gate", "health"), ("condition_classifier", "condition")):
            entry = models[key]
            v4_serving = service.status.v4 == "ready" and head in service.status.v4_heads
            # The v4 entry needs the V2 Health Gate too (analyze() refuses to run without it).
            expected_ready = service.status.health_gate == "ready" if key == "health_gate" or v4_serving else service.status.condition_classifier == "ready"
            self.assertEqual(entry["runtime_ready"], expected_ready)
            self.assertEqual(entry["status"] == "AVAILABLE", entry["artifact_present"] and entry["runtime_ready"])
            self.assertNotEqual(entry["status"], "NOT_DEPLOYED")
            self.assertEqual(entry["version"] == "V4", v4_serving)
            if entry["offline_evaluation"] is not None:
                self.assertEqual(entry["offline_evaluation"]["confidence_calibrated"], v4_serving)
                self.assertIn("Not production accuracy", entry["offline_evaluation"]["note"])
        self.assertEqual(models["pest_detector"]["status"], "BLOCKED_NO_DATA")
        self.assertIn("bounding-box", models["pest_detector"]["metadata"]["blocked_reason"])
        self.assertIn(models["crop_validator"]["status"], {"PLANNED", "AVAILABLE"})
        self.assertEqual(models["crop_validator"]["runtime_ready"], service.status.crop_validator == "ready")
        monitoring = self.client.get("/api/v1/admin/monitoring").json()
        self.assertIsNone(monitoring["verified_performance"])
        self.assertEqual(monitoring["drift"]["status"], "unavailable")

    # ---------- validation that used to return 500 ----------
    def test_invalid_updates_return_422_not_500(self):
        farm = self.make_farm()
        field = self.make_field(farm["id"])
        action = self.client.post("/api/v1/actions", json={"field_id": field["id"], "action_type": "Inspection", "description": "d", "action_date": "2026-11-01"}).json()
        cases = [
            ("PATCH", f"/api/v1/actions/{action['id']}", {"action_type": None}),
            ("PATCH", f"/api/v1/actions/{action['id']}", {"status": None}),
            ("PATCH", f"/api/v1/actions/{action['id']}", {"action_date": None}),
            ("POST", "/api/v1/farms", {"name": "x" * 151, "owner_name": "o", "state": "s", "district": "d"}),
            ("POST", "/api/v1/farms", {"name": "   ", "owner_name": "o", "state": "s", "district": "d"}),
            ("PATCH", f"/api/v1/farms/{farm['id']}", {"name": None}),
            ("POST", "/api/v1/fields", {"farm_id": farm["id"], "name": "x" * 151, "area_hectares": 1}),
            ("POST", "/api/v1/fields", {"farm_id": farm["id"], "name": "Plot", "area_hectares": 1, "soil_type": "s" * 101}),
            ("POST", f"/api/v1/fields/{field['id']}/crop-cycles", {"crop_name": self.crop_name, "season": "s" * 51}),
            ("POST", f"/api/v1/fields/{field['id']}/crop-cycles", {"crop_name": self.crop_name, "season": "S", "sowing_date": "2026-06-10", "expected_harvest_date": "2026-06-01"}),
        ]
        for method, path, body in cases:
            with self.subTest(method=method, path=path, body=str(body)[:60]):
                response = self.client.request(method, path, json=body)
                self.assertEqual(response.status_code, 422, response.text)

    def test_crop_change_revalidates_growth_stage(self):
        farm = self.make_farm()
        field = self.make_field(farm["id"])
        # The seeded catalog shares stages across crops, so add a test-only
        # crop whose single stage no seeded crop has.
        slug = f"test-crop-{uuid4().hex[:8]}"
        with SessionLocal() as db:
            db.add(CropCatalog(slug=slug, name=slug, aliases=[], growth_stages=["test_only_stage"], active=True, created_at=datetime.now(timezone.utc)))
            db.commit()
        try:
            cycle = self.make_cycle(field["id"], crop_name=slug, growth_stage="test_only_stage")
            response = self.client.patch(f"/api/v1/fields/{field['id']}/crop-cycles/{cycle['id']}", json={"crop_name": self.crop_name})
            self.assertEqual(response.status_code, 422, response.text)
            response = self.client.patch(f"/api/v1/fields/{field['id']}/crop-cycles/{cycle['id']}", json={"crop_name": self.crop_name, "growth_stage": self.crop_stages[0]})
            self.assertEqual(response.status_code, 200, response.text)
        finally:
            with SessionLocal() as db:
                db.execute(text("UPDATE crops SET active = false WHERE slug = :slug"), {"slug": slug})
                db.commit()

    # ---------- geometry ----------
    def test_polygon_area_is_computed_by_postgis_and_invalid_geometry_rejected(self):
        farm = self.make_farm()
        field = self.make_field(farm["id"], area_hectares=None, boundary=SQUARE)
        # ~0.001 degree square at 30.2N is roughly 96 m x 111 m, about 1.07 ha.
        self.assertGreater(field["area_hectares"], 0.9)
        self.assertLess(field["area_hectares"], 1.2)
        self.assertEqual(field["boundary"]["coordinates"][0][0], [75.1, 30.2])
        manual = self.make_field(farm["id"], area_hectares=99, boundary=SQUARE)
        self.assertAlmostEqual(manual["area_hectares"], field["area_hectares"], places=6)
        for boundary in (BOWTIE, {"type": "Polygon", "coordinates": [[[200, 30], [201, 30], [201, 31], [200, 30]]]},
                         {"type": "Polygon", "coordinates": [[[75.1, 30.2], [75.1, 30.2], [75.1, 30.2], [75.1, 30.2]]]}):
            with self.subTest(boundary=boundary["coordinates"][0][:2]):
                response = self.client.post("/api/v1/fields", json={"farm_id": farm["id"], "name": "Bad", "boundary": boundary})
                self.assertEqual(response.status_code, 422, response.text)
        names = [item["name"] for item in self.client.get(f"/api/v1/farms/{farm['id']}/fields").json()]
        self.assertNotIn("Bad", names)

    # ---------- archive instead of destructive delete ----------
    def test_delete_with_history_is_refused_and_archive_preserves_records(self):
        farm = self.make_farm()
        field = self.make_field(farm["id"])
        self.make_cycle(field["id"])
        with patch("backend.app.api.v1.analysis.run_analysis_job"):
            queued = self.upload(jpeg_bytes(), field_id=field["id"]).json()

        for path in (f"/api/v1/fields/{field['id']}", f"/api/v1/farms/{farm['id']}"):
            with self.subTest(path=path):
                response = self.client.delete(path)
                self.assertEqual(response.status_code, 409, response.text)
                self.assertIn("Archive", response.json()["detail"])
        self.assertEqual(self.client.get(f"/api/v1/analyses/{queued['analysis_id']}").status_code, 200)

        archived = self.client.patch(f"/api/v1/fields/{field['id']}", json={"archived": True})
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertIsNotNone(archived.json()["archived_at"])
        self.assertEqual(self.client.get(f"/api/v1/farms/{farm['id']}/fields").json(), [])
        self.assertEqual(len(self.client.get(f"/api/v1/farms/{farm['id']}/fields?include_archived=true").json()), 1)
        blocked = self.client.post(f"/api/v1/fields/{field['id']}/crop-cycles", json={"crop_name": self.crop_name, "season": "S"})
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(self.upload(jpeg_bytes(), field_id=field["id"]).status_code, 409)
        restored = self.client.patch(f"/api/v1/fields/{field['id']}", json={"archived": False})
        self.assertIsNone(restored.json()["archived_at"])

        empty_farm = self.make_farm(name="Empty")
        self.make_field(empty_farm["id"])
        self.assertEqual(self.client.delete(f"/api/v1/farms/{empty_farm['id']}").status_code, 204)

    # ---------- image upload validation ----------
    def test_upload_rejects_non_images_wrong_types_and_oversize(self):
        with patch("backend.app.api.v1.analysis.run_analysis_job") as runner:
            self.assertEqual(self.upload(b"not an image").status_code, 400)
            self.assertEqual(self.upload(b"").status_code, 400)
            self.assertEqual(self.upload(jpeg_bytes(), "text/plain").status_code, 400)
            gif = BytesIO(); Image.new("RGB", (8, 8)).save(gif, format="GIF")
            self.assertEqual(self.upload(gif.getvalue(), "image/gif").status_code, 400)
            self.assertEqual(self.upload(b"x" * (10 * 1024 * 1024 + 1), "image/png").status_code, 413)
            huge = BytesIO(); Image.new("L", (8000, 8000)).save(huge, format="PNG")
            self.assertLess(len(huge.getvalue()), 10 * 1024 * 1024)
            self.assertEqual(self.upload(huge.getvalue(), "image/png").status_code, 413)
            self.assertEqual(self.upload(jpeg_bytes(), notes="n" * 5001).status_code, 422)
            runner.assert_not_called()

    def test_upload_preserves_original_bytes_and_uses_detected_format(self):
        original = jpeg_bytes((97, 53))
        with patch("backend.app.api.v1.analysis.run_analysis_job"):
            response = self.upload(original, "image/png")
        self.assertEqual(response.status_code, 202, response.text)
        with SessionLocal() as db:
            record = db.get(Analysis, UUID(response.json()["analysis_id"]))
            stored = (ROOT / record.image_path) if not Path(record.image_path).is_absolute() else Path(record.image_path)
        self.assertTrue(stored.name.endswith(".jpg"))
        self.assertEqual(hashlib.sha256(stored.read_bytes()).hexdigest(), hashlib.sha256(original).hexdigest())

    # ---------- durable jobs ----------
    def test_real_models_complete_a_durable_job(self):
        if not self.models_available or not REAL_CROP_IMAGE.is_file():
            self.skipTest("Model checkpoints or the repository crop image are unavailable.")
        response = self.upload(REAL_CROP_IMAGE.read_bytes(), notes="Lower leaves affected")
        self.assertEqual(response.status_code, 202, response.text)
        queued = response.json()
        self.assertEqual(queued["status"], "QUEUED")
        job = self.client.get(f"/api/v1/jobs/{queued['job_id']}").json()  # TestClient runs background tasks before returning
        self.assertEqual(job["status"], "COMPLETED", job)
        result = job["result"]
        self.assertIn(result["health_status"], {"healthy", "unhealthy", "uncertain"})
        self.assertIn(result["model"]["device"], {"cpu", "cuda"})
        self.assertGreater(result["inference_ms"], 0)
        if result["condition_classifier_used"]:
            self.assertEqual(len(result["top_predictions"]), 3)
            scores = [item["confidence"] for item in result["top_predictions"]]
            self.assertEqual(scores, sorted(scores, reverse=True))
            self.assertTrue(all(0 <= score <= 1 for score in scores))
        record = self.client.get(f"/api/v1/analyses/{queued['analysis_id']}").json()
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["top_predictions"], result["top_predictions"])
        self.assertEqual(record["abstained"], result["abstained"])
        self.assertEqual(record["notes"], "Lower leaves affected")
        self.assertIsNone(record["failure_reason"])
        notifications = self.client.get("/api/v1/notifications").json()
        self.assertTrue(any(item["resource_id"] == queued["analysis_id"] for item in notifications))
        feedback = self.client.post("/api/v1/feedback", json={"analysis_id": queued["analysis_id"], "verdict": "NOT_SURE"})
        self.assertEqual(feedback.status_code, 201, feedback.text)

    def test_failed_inference_saves_no_prediction_and_hides_internals(self):
        with patch.object(service, "analyze", side_effect=RuntimeError("secret internal path /srv/models")):
            response = self.upload(jpeg_bytes())
        queued = response.json()
        job = self.client.get(f"/api/v1/jobs/{queued['job_id']}").json()
        self.assertEqual(job["status"], "FAILED")
        self.assertIsNone(job["result"])
        self.assertNotIn("secret", job["error"])
        record = self.client.get(f"/api/v1/analyses/{queued['analysis_id']}")
        self.assertNotIn("secret", record.text)
        record = record.json()
        self.assertEqual(record["status"], "failed")
        self.assertIsNone(record["disease_name"]); self.assertIsNone(record["health_status"])
        self.assertIsNone(record["top_predictions"]); self.assertIsNotNone(record["failure_reason"])
        feedback = self.client.post("/api/v1/feedback", json={"analysis_id": queued["analysis_id"], "verdict": "CORRECT"})
        self.assertEqual(feedback.status_code, 409)

    def test_unloaded_health_gate_fails_job_instead_of_guessing(self):
        with patch.object(service, "health_model", None):
            queued = self.upload(jpeg_bytes()).json()
        self.assertEqual(self.client.get(f"/api/v1/jobs/{queued['job_id']}").json()["status"], "FAILED")

    def test_stale_running_jobs_are_requeued_then_failed(self):
        with patch("backend.app.api.v1.analysis.run_analysis_job"):
            first = self.upload(jpeg_bytes()).json()
            second = self.upload(jpeg_bytes()).json()
        long_ago = datetime.now(timezone.utc) - timedelta(hours=2)
        with SessionLocal() as db:
            for job_id, attempts in ((first["job_id"], 1), (second["job_id"], 3)):
                job = db.get(BackgroundJob, UUID(job_id))
                job.status, job.started_at, job.attempts = "RUNNING", long_ago, attempts
            db.commit()
            job_runner.recover_stale_jobs(db)
        with SessionLocal() as db:
            self.assertEqual(db.get(BackgroundJob, UUID(first["job_id"])).status, "QUEUED")
            self.assertEqual(db.get(BackgroundJob, UUID(second["job_id"])).status, "FAILED")
            self.assertEqual(db.get(Analysis, UUID(second["analysis_id"])).status, "failed")

    # ---------- providers and readiness ----------
    def test_weather_and_satellite_report_unavailable_without_data(self):
        field = self.make_field(self.make_farm()["id"])
        for provider in ("weather", "satellite"):
            key = "observations" if provider == "weather" else "acquisitions"
            with self.subTest(provider=provider, configured=False):
                body = self.client.get(f"/api/v1/{provider}/fields/{field['id']}").json()
                self.assertEqual(body["status"], "not_configured")
                self.assertEqual(body[key], [])
            with self.subTest(provider=provider, configured=True), \
                 patch(f"backend.app.api.v1.field_services.settings.{provider}_provider", "example"), \
                 patch(f"backend.app.api.v1.field_services.settings.{provider}_api_key", "set"):
                body = self.client.get(f"/api/v1/{provider}/fields/{field['id']}").json()
                self.assertEqual(body["status"], "provider_adapter_unavailable")
                self.assertEqual(body[key], [])

    def test_readiness_hides_database_error_details(self):
        class BrokenSession:
            def execute(self, *_args, **_kwargs):
                raise RuntimeError("password=hunter2 host=db.internal")

        app.dependency_overrides[get_db] = lambda: BrokenSession()
        try:
            response = self.client.get("/api/v1/health/ready")
        finally:
            app.dependency_overrides.pop(get_db, None)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("hunter2", response.text)
        self.assertEqual(response.json()["detail"]["database"], "unavailable")

    def test_farm_memory_includes_analyses_without_a_field(self):
        with patch("backend.app.api.v1.analysis.run_analysis_job"):
            queued = self.upload(jpeg_bytes()).json()
        events = self.client.get("/api/v1/farm-memory").json()
        self.assertTrue(any(event.get("analysis_id") == queued["analysis_id"] for event in events))

    def test_feedback_review_notifies_owner(self):
        with patch.object(service, "analyze", return_value={
            "health_status": "healthy", "health_confidence": 0.95, "condition": None, "confidence": None,
            "top_predictions": [], "model_name": "EfficientNet-B0 Health Gate", "model_version": "V2",
            "inference_ms": 5.0, "device": "cpu", "condition_classifier_used": False, "abstained": False,
        }):
            queued = self.upload(jpeg_bytes()).json()
        feedback = self.client.post("/api/v1/feedback", json={"analysis_id": queued["analysis_id"], "verdict": "INCORRECT", "expected_condition": "Brown Spot"}).json()
        self.act_as(self.admin)
        reviewed = self.client.patch(f"/api/v1/admin/reviews/{feedback['id']}", json={"decision": "CORRECTED", "verified_condition": "Brown Spot"})
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        self.act_as(self.owner)
        types = [item["notification_type"] for item in self.client.get("/api/v1/notifications").json()]
        self.assertIn("FEEDBACK_REVIEWED", types)


if __name__ == "__main__":
    unittest.main()
