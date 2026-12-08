"""Cloud (Vercel) opt-in behaviour: storage abstraction, scheduled job endpoints, DATABASE_URL handling,
runtime dispatch. Local defaults must stay unchanged. No database or network needed."""
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("POSTGRES_USER", "test")
os.environ.setdefault("POSTGRES_PASSWORD", "test")

from fastapi.testclient import TestClient  # noqa: E402

from backend.app.services import runtime, storage, worker_tasks  # noqa: E402


@contextmanager
def env(**values):
    old = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class FakeDownload:
    def __init__(self, data: bytes):
        self.data = data

    def __enter__(self):
        return iter([self.data[:3], self.data[3:]])

    def __exit__(self, *exc):
        return False


class FakeBlob:
    """In-memory stand-in for vercel.blob.sync (private store)."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.calls: list[tuple] = []

    def put_blob(self, pathname, body, *, access, content_type=None, allow_overwrite=False, add_random_suffix=False):
        self.calls.append(("put", pathname, access, allow_overwrite, add_random_suffix))
        self.objects[pathname] = bytes(body)

    def stream_blob(self, pathname, *, access):
        self.calls.append(("get", pathname, access))
        if pathname not in self.objects:
            raise FileNotFoundError(pathname)
        return FakeDownload(self.objects[pathname])

    def delete_blob(self, pathname):
        self.calls.append(("delete", pathname))
        self.objects.pop(pathname, None)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.analyses = base / "uploads" / "analyses"
        self.drone = base / "uploads" / "drone"
        self.env = env(AGRIGUARDIAN_UPLOAD_DIR=str(self.analyses), AGRIGUARDIAN_DRONE_UPLOAD_DIR=str(self.drone))
        self.env.__enter__()

    def tearDown(self):
        self.env.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_default_is_local_and_noop(self):
        with env(AGRIGUARDIAN_STORAGE=None):
            self.assertEqual(storage.mode(), "local")
            path = self.analyses / "a.jpg"
            with patch.object(storage, "_blob", side_effect=AssertionError("Blob must not be used locally")):
                storage.persist(path)  # file does not even exist: local mode never touches it
                self.assertEqual(storage.ensure_local(path), path)

    def test_blob_keys_follow_upload_roots_and_refuse_other_paths(self):
        self.assertEqual(storage.blob_key(self.analyses / "x.jpg"), "analyses/x.jpg")
        self.assertEqual(storage.blob_key(self.drone / "survey" / "m1" / "y.jpg"), "drone/survey/m1/y.jpg")
        for outside in (self.analyses / ".." / ".." / "secret.txt", Path("/etc/passwd"), self.analyses):
            with self.assertRaises(ValueError):
                storage.blob_key(outside)

    def test_blob_round_trip_restores_missing_local_file(self):
        fake = FakeBlob()
        path = self.drone / "videos" / "v1.mp4"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"video-bytes")
        with env(AGRIGUARDIAN_STORAGE="blob"), patch.object(storage, "_blob", return_value=fake):
            storage.persist(path, "video/mp4")
            self.assertEqual(fake.objects, {"drone/videos/v1.mp4": b"video-bytes"})
            self.assertEqual(fake.calls[0], ("put", "drone/videos/v1.mp4", "private", True, False))
            path.unlink()  # another instance: the local cache is empty
            self.assertEqual(storage.ensure_local(path), path)
            self.assertEqual(path.read_bytes(), b"video-bytes")
            self.assertEqual(list(path.parent.glob(".download-*")), [])
            storage.discard(path)
            self.assertFalse(path.exists())
            self.assertEqual(fake.objects, {})

    def test_failed_download_leaves_no_partial_file(self):
        fake = FakeBlob()
        path = self.analyses / "missing.jpg"
        with env(AGRIGUARDIAN_STORAGE="blob"), patch.object(storage, "_blob", return_value=fake):
            with self.assertRaises(FileNotFoundError):
                storage.ensure_local(path)
        self.assertFalse(path.exists())
        self.assertEqual(list(self.analyses.glob(".download-*")), [])

    def test_blob_mode_refuses_traversal_before_any_request(self):
        fake = FakeBlob()
        with env(AGRIGUARDIAN_STORAGE="blob"), patch.object(storage, "_blob", return_value=fake):
            with self.assertRaises(ValueError):
                storage.ensure_local(self.analyses / ".." / ".." / "outside.jpg")
        self.assertEqual(fake.calls, [])

    def test_model_checkpoints_download_once_from_blob(self):
        fake = FakeBlob()
        checkpoint = storage.ROOT / "models" / "vision" / "zz_test" / "never_on_disk.pth"
        fake.objects["models/vision/zz_test/never_on_disk.pth"] = b"weights"
        cache = Path(self.tmp.name) / "model-cache"
        with env(AGRIGUARDIAN_MODEL_SOURCE=None):
            self.assertEqual(storage.ensure_model_file(checkpoint), checkpoint)  # default: bundle/disk only
        with env(AGRIGUARDIAN_MODEL_SOURCE="blob", AGRIGUARDIAN_MODEL_CACHE_DIR=str(cache)), \
                patch.object(storage, "_blob", return_value=fake):
            first = storage.ensure_model_file(checkpoint)
            second = storage.ensure_model_file(checkpoint)
        self.assertEqual(first, cache / "vision" / "zz_test" / "never_on_disk.pth")
        self.assertEqual(first, second)
        self.assertEqual(first.read_bytes(), b"weights")
        self.assertEqual([c for c in fake.calls if c[0] == "get"], [("get", "models/vision/zz_test/never_on_disk.pth", "private")])


class InternalEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from backend.app.main import app

        cls.client = TestClient(app)

    def test_routes_are_hidden_without_a_secret(self):
        with env(CRON_SECRET=None):
            for path in ("/api/v1/internal/jobs/run", "/api/v1/internal/orders/sweep", "/api/v1/internal/weather-alerts/run"):
                self.assertEqual(self.client.get(path).status_code, 404, path)
        with env(CRON_SECRET="short"):
            self.assertEqual(self.client.get("/api/v1/internal/jobs/run", headers={"Authorization": "Bearer short"}).status_code, 404)

    def test_wrong_or_missing_credentials_are_rejected_without_running_work(self):
        secret = "s" * 32
        with env(CRON_SECRET=secret), patch.object(worker_tasks, "run_queued_jobs", side_effect=AssertionError("must not run")):
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": secret}, {"Authorization": f"Bearer {secret}x"}):
                response = self.client.get("/api/v1/internal/jobs/run", headers=headers)
                self.assertEqual(response.status_code, 401, headers)
                self.assertNotIn(secret, response.text)

    def test_scheduled_runs_call_the_shared_worker_functions(self):
        secret = "t" * 32
        auth = {"Authorization": f"Bearer {secret}"}
        with env(CRON_SECRET=secret, AGRIGUARDIAN_JOB_RUN_BUDGET_S="200", AGRIGUARDIAN_JOB_RESERVE_S="70"), \
                patch.object(worker_tasks, "run_queued_jobs", return_value={"recovered": 0, "analysis": 2, "drone": 1, "stopped": "queue_empty"}) as jobs, \
                patch.object(worker_tasks, "sweep_orders", return_value={"closed": 1}) as sweep, \
                patch.object(worker_tasks, "weather_alerts_once", return_value={"alerts": 3}) as weather:
            response = self.client.get("/api/v1/internal/jobs/run", headers=auth)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["analysis"], 2)
            jobs.assert_called_once_with(200.0, 70.0)
            self.assertEqual(self.client.post("/api/v1/internal/orders/sweep", headers=auth).json()["counts"], {"closed": 1})
            self.assertEqual(self.client.get("/api/v1/internal/weather-alerts/run", headers=auth).json()["counts"], {"alerts": 3})
            sweep.assert_called_once()
            weather.assert_called_once()
        with env(CRON_SECRET=secret), patch.object(worker_tasks, "weather_alerts_once", return_value=None):
            self.assertEqual(self.client.get("/api/v1/internal/weather-alerts/run", headers=auth).status_code, 503)

    def test_internal_routes_are_not_in_the_openapi_document(self):
        self.assertFalse([p for p in self.client.get("/openapi.json").json()["paths"] if "/internal/" in p])


class JobBudgetTests(unittest.TestCase):
    def test_runs_jobs_oldest_first_until_queue_is_empty(self):
        analysis_ids = iter(["a1", "a2", None, None, None])
        drone_results = iter([True, False])
        with patch.object(worker_tasks, "recover_stale", return_value=1), \
                patch.object(worker_tasks, "next_analysis_job_id", side_effect=lambda: next(analysis_ids)), \
                patch.object(worker_tasks, "run_analysis_job") as run_analysis, \
                patch.object(worker_tasks, "run_next_drone_job", side_effect=lambda: next(drone_results)):
            counts = worker_tasks.run_queued_jobs(240, 75, clock=lambda: 0.0)
        self.assertEqual(counts, {"recovered": 1, "analysis": 2, "drone": 1, "stopped": "queue_empty"})
        self.assertEqual([c.args[0] for c in run_analysis.call_args_list], ["a1", "a2"])

    def test_stops_before_a_job_could_overrun_the_budget(self):
        now = [0.0]

        def run(_job_id):
            now[0] += 100.0

        with patch.object(worker_tasks, "recover_stale", return_value=0), \
                patch.object(worker_tasks, "next_analysis_job_id", return_value="always"), \
                patch.object(worker_tasks, "run_analysis_job", side_effect=run):
            counts = worker_tasks.run_queued_jobs(240, 75, clock=lambda: now[0])
        # 0 s: run (->100), 100 s: 140 left >= 75, run (->200), 200 s: 40 left < 75, stop.
        self.assertEqual(counts["analysis"], 2)
        self.assertEqual(counts["stopped"], "time_budget")


class RuntimeDispatchTests(unittest.TestCase):
    def test_local_runtime_uses_background_tasks(self):
        class Tasks:
            def __init__(self):
                self.added = []

            def add_task(self, func, *args):
                self.added.append((func, args))

        tasks = Tasks()
        with env(AGRIGUARDIAN_RUNTIME=None):
            self.assertFalse(runtime.is_vercel())
            runtime.run_after_response(tasks, print, "job-1")
        self.assertEqual(tasks.added, [(print, ("job-1",))])

    def test_vercel_runtime_without_request_context_falls_back_to_background_tasks(self):
        class Tasks:
            added = []

            def add_task(self, func, *args):
                self.added.append(args)

        with env(AGRIGUARDIAN_RUNTIME="vercel"):
            self.assertTrue(runtime.is_vercel())
            runtime.run_after_response(Tasks(), print, "job-2")  # no event loop / no Vercel context here
        self.assertEqual(Tasks.added, [("job-2",)])


class DatabaseUrlTests(unittest.TestCase):
    def test_database_url_and_transaction_pooler_options(self):
        from sqlalchemy import create_engine
        from sqlalchemy.engine import make_url
        from sqlalchemy.pool import QueuePool

        from database import session

        url = make_url("postgresql+psycopg://user:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres")
        self.assertTrue(session.uses_transaction_pooler(url))
        self.assertFalse(session.uses_transaction_pooler(url.set(port=5432)))
        with env(AGRIGUARDIAN_RUNTIME="vercel", AGRIGUARDIAN_DB_TRANSACTION_POOLER=None):
            options = session.engine_options(url)
        self.assertEqual(options["connect_args"], {"prepare_threshold": None})
        self.assertNotIn("poolclass", options)  # a small reused pool, not a new connection per request
        self.assertEqual((options["pool_size"], options["max_overflow"], options["pool_recycle"]), (1, 2, 300))
        self.assertTrue(options["pool_pre_ping"])
        pooled = create_engine(url, **options)
        try:
            self.assertIsInstance(pooled.pool, QueuePool)
            self.assertEqual(pooled.pool.size(), 1)
        finally:
            pooled.dispose()
        with env(AGRIGUARDIAN_RUNTIME=None):
            local = session.engine_options(url.set(port=5432))
        self.assertEqual(local, {"pool_pre_ping": True})

    def test_postgres_scheme_is_normalised_and_settings_validation_is_unchanged_locally(self):
        from pydantic import ValidationError

        from database import config, session

        with patch.object(session, "settings", config.Settings(database_url="postgres://u:p%40ss@h:6543/postgres")):
            url = session.build_database_url()
        self.assertEqual(url.drivername, "postgresql+psycopg")
        self.assertEqual(url.password, "p@ss")
        with env(POSTGRES_USER="", POSTGRES_PASSWORD="", DATABASE_URL=None, AGRIGUARDIAN_RUNTIME=None):
            with self.assertRaises(ValidationError):
                config.Settings(_env_file=None)
        with env(POSTGRES_USER="", POSTGRES_PASSWORD="", DATABASE_URL=None, AGRIGUARDIAN_RUNTIME="vercel"):
            self.assertEqual(config.Settings(_env_file=None).database_url, "")


class DeploymentConfigTests(unittest.TestCase):
    def test_vercel_config_routes_schedules_and_exclusions(self):
        import json

        config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        rewrites = [(r["source"], r["destination"]["service"]) for r in config["rewrites"]]
        self.assertEqual(rewrites[0], ("/api/(.*)", "api"))
        self.assertEqual(rewrites[-1], ("/(.*)", "web"))
        paths = {s["path"] for s in config["schedules"].values()}
        self.assertEqual(paths, {"/api/v1/internal/jobs/run", "/api/v1/internal/orders/sweep", "/api/v1/internal/weather-alerts/run", "/api/v1/internal/workflows/run"})
        for schedule in config["schedules"].values():
            self.assertNotIn("jitter", schedule)  # Hobby: fixed 15-minute jitter
        function = config["services"]["api"]["functions"]["backend/app/main.py"]
        self.assertLessEqual(function["maxDuration"], 300)
        for excluded in ("tests/**", "datasets/**", "uploads/**", "models/**/*.pth"):
            self.assertIn(excluded, function["excludeFiles"])
        ignore = (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
        for entry in (".env", ".venv/", "/datasets/", "/uploads/", "/tests/", "*.pth", "/requirements.txt"):
            self.assertIn(entry, ignore)


if __name__ == "__main__":
    unittest.main()
