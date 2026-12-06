"""Deployment security review (docs/deploy/SECURITY_REVIEW_DEPLOYMENT.md): response headers, unauthenticated
exposure, CORS, API docs on Vercel, model checkpoint integrity, /tmp cache bound and the files that must never be
uploaded or committed. No database or network needed."""
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("POSTGRES_USER", "test")
os.environ.setdefault("POSTGRES_PASSWORD", "test")

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import main  # noqa: E402
from backend.app.services import storage  # noqa: E402
from test_vercel_runtime import FakeBlob, env  # noqa: E402

PUBLIC_ROUTES = {("GET", "/"), ("GET", "/health"), ("GET", "/health/db"), ("GET", "/api/v1/health/ready")}
INTERNAL_ROUTES = ("/api/v1/internal/jobs/run", "/api/v1/internal/orders/sweep", "/api/v1/internal/weather-alerts/run")
NIL = "00000000-0000-0000-0000-000000000000"


class ApiExposureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app, raise_server_exceptions=False)

    def test_every_non_public_route_requires_a_token(self):
        spec = self.client.get("/openapi.json").json()
        checked = 0
        for path, operations in spec["paths"].items():
            for method in operations:
                if (method.upper(), path) in PUBLIC_ROUTES:
                    continue
                response = self.client.request(method.upper(), re.sub(r"\{[^}]+\}", NIL, path))
                self.assertEqual(response.status_code, 401, f"{method.upper()} {path}")
                checked += 1
        self.assertGreater(checked, 100)

    def test_internal_routes_hidden_or_rejected(self):
        with env(CRON_SECRET=None):
            for path in INTERNAL_ROUTES:
                self.assertEqual(self.client.get(path).status_code, 404)
        with env(CRON_SECRET="x" * 40):
            for path in INTERNAL_ROUTES:
                for headers in ({}, {"Authorization": "Bearer " + "y" * 40}):
                    self.assertEqual(self.client.get(path, headers=headers).status_code, 401)

    def test_api_security_headers(self):
        for path, expected in (("/health", 200), ("/api/v1/farms", 401), ("/api/v1/no-such-route", 404)):
            response = self.client.get(path)
            self.assertEqual(response.status_code, expected, path)
            self.assertEqual(response.headers["x-content-type-options"], "nosniff")
            self.assertEqual(response.headers["x-frame-options"], "DENY")
            self.assertEqual(response.headers["referrer-policy"], "no-referrer")
            self.assertIn("frame-ancestors 'none'", response.headers["content-security-policy"])
            self.assertIn("default-src 'none'", response.headers["content-security-policy"])
        self.assertEqual(self.client.get("/api/v1/farms").headers["cache-control"], "no-store")
        self.assertNotIn("no-store", self.client.get("/health").headers.get("cache-control", ""))

    def test_docs_page_keeps_working_locally(self):
        response = self.client.get("/docs")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("content-security-policy", response.headers)  # Swagger UI loads its CDN assets

    def test_error_responses_do_not_leak_tracebacks(self):
        response = self.client.get(f"/api/v1/farms/{NIL}", headers={"Authorization": "Bearer x"})
        self.assertNotIn("Traceback", response.text)

    def test_cors_does_not_reflect_arbitrary_origins(self):
        evil = "https://evil.example"
        response = self.client.options("/api/v1/farms", headers={"Origin": evil, "Access-Control-Request-Method": "GET"})
        self.assertNotIn(response.headers.get("access-control-allow-origin"), (evil, "*"))
        self.assertNotEqual(response.headers.get("access-control-allow-credentials"), "true")
        response = self.client.get("/health", headers={"Origin": evil})
        self.assertNotIn(response.headers.get("access-control-allow-origin"), (evil, "*"))


class ApiDocsSwitchTests(unittest.TestCase):
    def test_docs_off_on_vercel_unless_requested(self):
        with env(AGRIGUARDIAN_RUNTIME="vercel", AGRIGUARDIAN_EXPOSE_API_DOCS=None):
            self.assertFalse(main.api_docs_enabled())
        with env(AGRIGUARDIAN_RUNTIME="vercel", AGRIGUARDIAN_EXPOSE_API_DOCS="1"):
            self.assertTrue(main.api_docs_enabled())
        with env(AGRIGUARDIAN_RUNTIME=None, AGRIGUARDIAN_EXPOSE_API_DOCS=None):
            self.assertTrue(main.api_docs_enabled())


class ModelIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "cache"
        self.checkpoint = storage.ROOT / "models" / "vision" / "zz_sec" / "pinned.pth"
        self.key = "vision/zz_sec/pinned.pth"

    def tearDown(self):
        self.tmp.cleanup()

    def _fetch(self, payload: bytes, pin: str):
        fake = FakeBlob()
        fake.objects["models/" + self.key] = payload
        with env(AGRIGUARDIAN_MODEL_SOURCE="blob", AGRIGUARDIAN_MODEL_CACHE_DIR=str(self.cache),
                 AGRIGUARDIAN_MODEL_SHA256=f"{self.key}={pin}"), patch.object(storage, "_blob", return_value=fake):
            return storage.ensure_model_file(self.checkpoint)

    def test_tampered_checkpoint_is_refused_and_not_cached(self):
        import hashlib

        good = hashlib.sha256(b"weights").hexdigest()
        with self.assertRaises(storage.ModelIntegrityError):
            self._fetch(b"tampered", good)
        self.assertFalse((self.cache / "vision" / "zz_sec" / "pinned.pth").exists())
        self.assertEqual([p for p in self.cache.rglob("*") if p.is_file()], [])
        self.assertEqual(self._fetch(b"weights", good).read_bytes(), b"weights")

    def test_released_checkpoints_are_pinned(self):
        pins = storage.model_sha256_pins()
        self.assertIn("vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth", pins)
        self.assertIn("vision/v2_1/D/convnext_tiny/best.pth", pins)
        for relative, digest in storage.MODEL_SHA256.items():
            local = ROOT / "models" / relative
            if local.is_file():  # weights are not in git; check where they exist
                import hashlib

                self.assertEqual(hashlib.sha256(local.read_bytes()).hexdigest(), digest, relative)

    def test_checkpoints_load_without_pickle_code(self):
        for source in ("backend/app/services/ai_inference.py", "models/vision/v2_1/inference.py"):
            text = (ROOT / source).read_text(encoding="utf-8")
            self.assertNotIn("weights_only=False", text, source)
            self.assertIn("weights_only=True", text, source)


class LocalCacheBoundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.analyses = base / "analyses"
        self.drone = base / "drone"
        self.analyses.mkdir()
        self.drone.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _file(self, root: Path, name: str, size: int, age_s: float, now: float) -> Path:
        path = root / name
        path.write_bytes(b"x" * size)
        os.utime(path, (now - age_s, now - age_s))
        return path

    def test_oldest_files_are_evicted_down_to_the_budget(self):
        now = time.time()
        mb = 1024 * 1024
        oldest = self._file(self.analyses, "a.jpg", mb, 3600, now)
        old = self._file(self.drone, "b.jpg", mb, 1800, now)
        young = self._file(self.analyses, "c.jpg", mb, 10, now)
        kept = self._file(self.analyses, "d.jpg", mb, 7200, now)
        with env(AGRIGUARDIAN_STORAGE="blob", AGRIGUARDIAN_UPLOAD_DIR=str(self.analyses),
                 AGRIGUARDIAN_DRONE_UPLOAD_DIR=str(self.drone), AGRIGUARDIAN_LOCAL_CACHE_MB="2"):
            removed = storage.prune_local_cache(keep=kept, now=now)
        self.assertEqual(removed, 2)
        self.assertFalse(oldest.exists())
        self.assertFalse(old.exists())
        self.assertTrue(young.exists())  # a job may still be reading it
        self.assertTrue(kept.exists())

    def test_local_storage_is_never_pruned(self):
        now = time.time()
        path = self._file(self.analyses, "a.jpg", 2048, 99999, now)
        with env(AGRIGUARDIAN_STORAGE=None, AGRIGUARDIAN_UPLOAD_DIR=str(self.analyses), AGRIGUARDIAN_LOCAL_CACHE_MB="0"):
            self.assertEqual(storage.prune_local_cache(now=now), 0)
        self.assertTrue(path.exists())

    def test_persist_prunes_after_upload(self):
        fake = FakeBlob()
        now = time.time()
        stale = self._file(self.analyses, "old.jpg", 4096, 3600, now)
        fresh = self.analyses / "new.jpg"
        fresh.write_bytes(b"y" * 4096)
        with env(AGRIGUARDIAN_STORAGE="blob", AGRIGUARDIAN_UPLOAD_DIR=str(self.analyses),
                 AGRIGUARDIAN_DRONE_UPLOAD_DIR=str(self.drone), AGRIGUARDIAN_LOCAL_CACHE_MB="0"), \
                patch.object(storage, "_blob", return_value=fake):
            storage.persist(fresh, "image/jpeg")
        self.assertIn("analyses/new.jpg", fake.objects)
        self.assertTrue(fresh.exists())
        self.assertFalse(stale.exists())


class DeploymentConfigTests(unittest.TestCase):
    def test_static_site_security_headers(self):
        config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        rules = config["services"]["web"]["headers"]
        headers = {h["key"].lower(): h["value"] for rule in rules if rule["source"] == "/(.*)" for h in rule["headers"]}
        csp = headers["content-security-policy"]
        directives = {part.split()[0]: part.split()[1:] for part in (p.strip() for p in csp.split(";")) if part}
        self.assertEqual(directives["frame-ancestors"], ["'none'"])
        self.assertEqual(directives["object-src"], ["'none'"])
        self.assertNotIn("'unsafe-inline'", directives["script-src"])
        self.assertNotIn("'unsafe-eval'", directives["script-src"])
        self.assertIn("https://tile.openstreetmap.org", directives["img-src"])  # Leaflet tiles
        self.assertIn("https://fonts.googleapis.com", directives["style-src"])
        self.assertIn("https://fonts.gstatic.com", directives["font-src"])
        config_js = (ROOT / "frontend" / "config.js").read_text(encoding="utf-8")
        supabase = re.search(r"supabaseUrl:\s*'([^']+)'", config_js).group(1)
        self.assertIn(supabase, directives["connect-src"])
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertIn("referrer-policy", headers)

    def test_frontend_key_is_the_publishable_key(self):
        config_js = (ROOT / "frontend" / "config.js").read_text(encoding="utf-8")
        key = re.search(r"supabaseAnonKey:\s*'([^']+)'", config_js).group(1)
        self.assertTrue(key.startswith("sb_publishable_"), "only the publishable/anon key may be in the browser")
        self.assertNotIn("service_role", config_js)
        self.assertNotIn("sb_secret_", config_js)

    def test_secrets_are_never_uploaded_or_committed(self):
        ignore = (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
        for pattern in (".env", ".env.*", ".vercel/", "/scripts/", "/docs/", "/tests/", "*.pth"):
            self.assertIn(pattern, ignore)
        gitignore = [line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]
        for pattern in (".env", ".env.*", "!.env.example", ".vercel/"):
            self.assertIn(pattern, gitignore)


if __name__ == "__main__":
    unittest.main()
