"""Local integration checks; start Uvicorn and the frontend server first."""
from __future__ import annotations

import json
import os
import unittest
from time import sleep
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image

from backend.app.services.ai_inference import CONDITION_CHECKPOINT, HEALTH_CHECKPOINT, service
from database.models import Analysis
from database.session import SessionLocal


ROOT = Path(__file__).resolve().parents[1]
API = os.getenv("AGRIGUARDIAN_TEST_API", "http://127.0.0.1:8000").rstrip("/")
FRONTEND = os.getenv("AGRIGUARDIAN_TEST_FRONTEND", "http://127.0.0.1:4173").rstrip("/")
ACCESS_TOKEN = os.getenv("AGRIGUARDIAN_TEST_ACCESS_TOKEN")
REAL_CROP_IMAGE = ROOT / "datasets/raw/icAR/Rice/Insect-pests/08_Yellow_stem_borer/9e9eab8e-f20f-4032-b14d-31d8bace0c2a.Jpg"
MAX_BYTES = 10 * 1024 * 1024


def http_request(url: str, method: str = "GET", body: bytes | None = None, headers=None):
    request = Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urlopen(request, timeout=90) as response:
            return response.status, response.read(), dict(response.headers)
    except HTTPError as response:
        payload = response.read()
        headers = dict(response.headers)
        code = response.code
        response.close()
        return code, payload, headers


def multipart_image(content: bytes, content_type="image/jpeg") -> tuple[bytes, str]:
    boundary = "----AgriGuardianLiveIntegrationBoundary"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"crop.jpg\"\r\n"
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


class LiveAIIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HEALTH_CHECKPOINT.is_file() or not CONDITION_CHECKPOINT.is_file():
            raise unittest.SkipTest("The existing V2/V2.1 model checkpoints are unavailable.")
        if not REAL_CROP_IMAGE.is_file():
            raise unittest.SkipTest("The repository crop image fixture is unavailable.")
        service.load()
        if service.status.health_gate != "ready" or service.status.condition_classifier != "ready":
            raise RuntimeError(f"Could not load real model checkpoints: {service.readiness()}")
        try:
            urlopen(f"{API}/api/v1/health/ready", timeout=10).close()
        except (URLError, TimeoutError) as exc:
            raise RuntimeError("Start the local API and PostgreSQL before running these integration tests.") from exc

    def test_model_service_loads_existing_checkpoints(self):
        self.assertTrue(HEALTH_CHECKPOINT.is_file())
        self.assertTrue(CONDITION_CHECKPOINT.is_file())
        self.assertEqual(service.status.health_gate, "ready")
        self.assertEqual(service.status.condition_classifier, "ready")
        self.assertIn(service.status.device, {"cuda", "cpu"})

    def test_health_gate_and_condition_model_inference(self):
        with Image.open(REAL_CROP_IMAGE) as image:
            result = service.analyze(image)
        self.assertIn(result["health_status"], {"healthy", "unhealthy", "uncertain"})
        self.assertGreater(result["inference_ms"], 0)
        if result["health_status"] == "unhealthy":
            self.assertEqual(len(result["top_predictions"]), 3)
        else:
            self.assertEqual(result["top_predictions"], [])

    def test_invalid_image_rejected(self):
        if not ACCESS_TOKEN:
            self.skipTest("Set AGRIGUARDIAN_TEST_ACCESS_TOKEN to a real Supabase session token for protected API tests.")
        body, content_type = multipart_image(b"not an image")
        code, payload, _ = http_request(
            f"{API}/api/v1/analyses", "POST", body, {"Content-Type": content_type, "Authorization": f"Bearer {ACCESS_TOKEN}"}
        )
        self.assertEqual(code, 400, payload)
        self.assertIn(b"decodable", payload)

    def test_oversized_image_rejected(self):
        if not ACCESS_TOKEN:
            self.skipTest("Set AGRIGUARDIAN_TEST_ACCESS_TOKEN to a real Supabase session token for protected API tests.")
        body, content_type = multipart_image(b"x" * (MAX_BYTES + 1), "image/png")
        code, payload, _ = http_request(
            f"{API}/api/v1/analyses", "POST", body, {"Content-Type": content_type, "Authorization": f"Bearer {ACCESS_TOKEN}"}
        )
        self.assertEqual(code, 413, payload)

    def test_api_endpoint_and_postgres_persistence_with_real_image(self):
        if not ACCESS_TOKEN:
            self.skipTest("Set AGRIGUARDIAN_TEST_ACCESS_TOKEN to a real Supabase session token for protected API tests.")
        # Simulate browser multipart metadata that says PNG for valid JPEG bytes.
        # The server must validate the decoded image format and store it as JPEG.
        body, content_type = multipart_image(REAL_CROP_IMAGE.read_bytes(), "image/png")
        code, raw, _ = http_request(
            f"{API}/api/v1/analyses", "POST", body, {"Content-Type": content_type, "Authorization": f"Bearer {ACCESS_TOKEN}"}
        )
        self.assertEqual(code, 202, raw)
        queued = json.loads(raw)
        self.assertEqual(queued["status"], "QUEUED")
        self.assertTrue(queued["job_id"])
        payload = None
        for _ in range(120):
            job_code, job_raw, _ = http_request(
                f"{API}/api/v1/jobs/{queued['job_id']}",
                headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            )
            self.assertEqual(job_code, 200, job_raw)
            job = json.loads(job_raw)
            if job["status"] == "COMPLETED":
                payload = job["result"]
                break
            if job["status"] == "FAILED":
                self.fail(f"Inference job failed: {job['error']}")
            sleep(0.5)
        self.assertIsNotNone(payload, "Inference job did not complete within one minute")
        self.assertEqual(payload["analysis_id"], queued["analysis_id"])
        self.assertEqual(payload["status"], "completed")
        self.assertIn(payload["health_status"], {"healthy", "unhealthy", "uncertain"})
        self.assertIn(payload["model"]["version"], {"V2", "V2 + V2.1"})
        self.assertGreater(payload["inference_ms"], 0)
        if payload["health_status"] == "unhealthy":
            self.assertEqual(len(payload["top_predictions"]), 3)
        else:
            self.assertEqual(payload["top_predictions"], [])

        db = SessionLocal()
        try:
            record = db.get(Analysis, payload["analysis_id"])
            self.assertIsNotNone(record)
            self.assertEqual(record.status, "completed")
            self.assertEqual(record.health_status, payload["health_status"])
            self.assertEqual(record.disease_name, payload["condition"])
            self.assertEqual(record.top_predictions, payload["top_predictions"])
            self.assertEqual(record.model_version, payload["model"]["version"])
            self.assertEqual(record.inference_ms, payload["inference_ms"])
            self.assertTrue(record.image_path and Path(record.image_path).is_file())
            self.assertTrue(record.image_path.lower().endswith(".jpg"))
            self.assertIsNotNone(record.created_at)
            self.assertIsNotNone(record.updated_at)
        finally:
            db.close()

    def test_readiness_reports_database_models_and_cuda(self):
        code, raw, _ = http_request(f"{API}/api/v1/health/ready")
        self.assertEqual(code, 200, raw)
        body = json.loads(raw)
        self.assertEqual(body["status"], "ready")
        self.assertEqual(body["database"], "ok")
        self.assertEqual(body["models"]["health_gate"], "ready")
        self.assertEqual(body["models"]["condition_classifier"], "ready")
        self.assertIn("cuda_available", body)

    def test_user_data_routes_require_authentication(self):
        for path in ("/api/v1/users/me", "/api/v1/farms", "/api/v1/crops", "/api/v1/analyses"):
            with self.subTest(path=path):
                code, payload, _ = http_request(f"{API}{path}")
                self.assertEqual(code, 401, payload)

    def test_cors_allows_local_frontend_without_credentials(self):
        code, _, headers = http_request(
            f"{API}/api/v1/analyses",
            "OPTIONS",
            headers={
                "Origin": "http://127.0.0.1:4173",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("access-control-allow-origin"), "http://127.0.0.1:4173")
        self.assertNotIn("access-control-allow-credentials", headers)

    def test_frontend_has_live_api_call(self):
        code, page, _ = http_request(f"{FRONTEND}/?mode=live&api={API}")
        self.assertEqual(code, 200)
        self.assertIn(b"app.js", page)
        code, app_js, _ = http_request(f"{FRONTEND}/app.js?v=auth2")
        self.assertEqual(code, 200)
        self.assertIn(b"Uploading image", app_js)
        code, api_js, _ = http_request(f"{FRONTEND}/api.js?v=auth2")
        self.assertEqual(code, 200)
        self.assertIn(b"/api/v1/analyses", api_js)
        self.assertIn(b"body.append('image', file, file.name)", api_js)
        self.assertIn(b"/auth/v1/authorize", api_js)


if __name__ == "__main__":
    unittest.main()
