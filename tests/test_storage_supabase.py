"""Uploads in a private Supabase Storage bucket (AGRIGUARDIAN_STORAGE=supabase). HTTP is faked; no network."""
import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.services import storage  # noqa: E402


@contextlib.contextmanager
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


class FakeResponse:
    def __init__(self, status=200, body=b""):
        self.status_code = status
        self.body = body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_bytes(self, size):
        yield self.body[:3]
        yield self.body[3:]


class FakeSupabase:
    """Records requests and keeps objects in memory, like the Storage REST API."""

    def __init__(self):
        self.objects, self.requests = {}, []

    def _name(self, url):
        prefix = "https://demo.supabase.co/storage/v1/object/agriguardian-uploads/"
        assert url.startswith(prefix), url
        return url[len(prefix):]

    def post(self, url, content, headers, timeout):
        self.requests.append(("POST", url, dict(headers)))
        self.objects[self._name(url)] = content
        return FakeResponse(200)

    @contextlib.contextmanager
    def stream(self, method, url, headers, timeout):
        self.requests.append((method, url, dict(headers)))
        name = self._name(url)
        yield FakeResponse(200, self.objects[name]) if name in self.objects else FakeResponse(404)

    def delete(self, url, headers, timeout):
        self.requests.append(("DELETE", url, dict(headers)))
        return FakeResponse(200 if self.objects.pop(self._name(url), None) is not None else 404)


class SupabaseStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.analyses = Path(self.tmp.name) / "uploads" / "analyses"
        self.env = env(AGRIGUARDIAN_UPLOAD_DIR=str(self.analyses), AGRIGUARDIAN_DRONE_UPLOAD_DIR=str(Path(self.tmp.name) / "drone"),
                       AGRIGUARDIAN_STORAGE="supabase", SUPABASE_URL="https://demo.supabase.co",
                       SUPABASE_SECRET_KEY="sb_secret_test", SUPABASE_SERVICE_ROLE_KEY=None, SUPABASE_STORAGE_BUCKET=None)
        self.env.__enter__()
        self.fake = FakeSupabase()
        self.patches = [patch("httpx.post", self.fake.post), patch("httpx.stream", self.fake.stream),
                        patch("httpx.delete", self.fake.delete)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.env.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_round_trip_through_private_bucket(self):
        self.assertEqual(storage.mode(), storage.BLOB)
        self.assertEqual(storage.remote_backend(), storage.SUPABASE)
        path = self.analyses / "a1.jpg"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"jpeg-bytes")
        storage.persist(path, "image/jpeg")
        self.assertEqual(self.fake.objects, {"analyses/a1.jpg": b"jpeg-bytes"})
        method, _, headers = self.fake.requests[0]
        self.assertEqual(method, "POST")
        self.assertEqual(headers["apikey"], "sb_secret_test")
        self.assertNotIn("Authorization", headers)  # new secret keys are not JWTs
        self.assertEqual(headers["x-upsert"], "true")
        self.assertEqual(headers["Content-Type"], "image/jpeg")
        path.unlink()  # another serverless instance: no local copy
        self.assertEqual(storage.ensure_local(path).read_bytes(), b"jpeg-bytes")
        storage.discard(path)
        self.assertEqual(self.fake.objects, {})
        self.assertFalse(path.exists())

    def test_missing_object_leaves_no_partial_file(self):
        path = self.analyses / "missing.jpg"
        with self.assertRaises(RuntimeError):
            storage.ensure_local(path)
        self.assertFalse(path.exists())
        self.assertEqual(list(self.analyses.glob(".download-*")), [])

    def test_traversal_refused_before_any_request(self):
        with self.assertRaises(ValueError):
            storage.persist(Path(self.tmp.name) / "elsewhere.jpg")
        self.assertEqual(self.fake.requests, [])

    def test_legacy_jwt_key_also_sent_as_bearer(self):
        with env(SUPABASE_SECRET_KEY=None, SUPABASE_SERVICE_ROLE_KEY="aaa.bbb.ccc"):
            self.assertEqual(storage.SupabaseStorage().headers["Authorization"], "Bearer aaa.bbb.ccc")

    def test_missing_configuration_is_an_error(self):
        with env(SUPABASE_SECRET_KEY=None, SUPABASE_SERVICE_ROLE_KEY=None):
            with self.assertRaises(RuntimeError):
                storage.SupabaseStorage()


if __name__ == "__main__":
    unittest.main()
