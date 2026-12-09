"""Hugging Face model source: checkpoints are streamed from the Hub and must match their SHA-256 pin."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.app.services import storage


class HuggingFaceModelSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {
            "AGRIGUARDIAN_MODEL_SOURCE": "hf",
            "AGRIGUARDIAN_HF_MODEL_REPO": "owner/models",
            "AGRIGUARDIAN_MODEL_CACHE_DIR": self.tmp.name,
        })
        self.env.start()
        self.path = storage.ROOT / "models" / "vision" / "unit_test_only" / "m.pth"

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_source_is_hf(self):
        self.assertEqual(storage.model_source(), storage.HF)

    def test_url_for_model_and_dataset_repos(self):
        self.assertEqual(storage.hf_model_url("vision/a.pth"),
                         "https://huggingface.co/owner/models/resolve/main/models/vision/a.pth")
        with mock.patch.dict(os.environ, {"AGRIGUARDIAN_HF_MODEL_REPO_TYPE": "dataset"}):
            self.assertIn("/datasets/owner/models/resolve/main/", storage.hf_model_url("vision/a.pth"))

    def test_missing_repo_is_an_error(self):
        with mock.patch.dict(os.environ, {"AGRIGUARDIAN_HF_MODEL_REPO": ""}):
            with self.assertRaises(ValueError):
                storage.hf_model_url("vision/a.pth")

    def test_download_is_cached_and_pinned(self):
        data = b"weights" * 1000
        pin = hashlib.sha256(data).hexdigest()
        with mock.patch.dict(os.environ, {"AGRIGUARDIAN_MODEL_SHA256": f"vision/unit_test_only/m.pth={pin}"}), \
                mock.patch.object(storage, "_stream_hf", return_value=iter([data])) as stream:
            target = storage.ensure_model_file(self.path)
            self.assertEqual(Path(target).read_bytes(), data)
            storage.ensure_model_file(self.path)
        self.assertEqual(stream.call_count, 1)

    def test_wrong_hash_is_rejected_and_not_cached(self):
        with mock.patch.dict(os.environ, {"AGRIGUARDIAN_MODEL_SHA256": "vision/unit_test_only/m.pth=" + "0" * 64}), \
                mock.patch.object(storage, "_stream_hf", return_value=iter([b"tampered"])):
            with self.assertRaises(storage.ModelIntegrityError):
                storage.ensure_model_file(self.path)
        self.assertFalse((Path(self.tmp.name) / "vision/unit_test_only/m.pth").exists())


if __name__ == "__main__":
    unittest.main()
