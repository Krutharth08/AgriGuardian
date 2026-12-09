"""Importing the API must not import PyTorch: on Vercel that import alone added ~3 s to every cold start.
The models (and torch) load on first use: an analysis, the readiness check or the admin model status."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ColdStartImportTests(unittest.TestCase):
    def test_app_import_does_not_load_torch(self):
        env = {**os.environ, "AGRIGUARDIAN_RUNTIME": "vercel"}
        code = "import sys, backend.app.main; print('torch' in sys.modules)"
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertEqual(result.stdout.strip().splitlines()[-1], "False")

    def test_lazy_service_forwards_to_real_service(self):
        from backend.app.services import ai_inference
        from backend.app.services.ai_service import service

        self.assertIs(service.status, ai_inference.service.status)
        self.assertEqual(service.readiness(), ai_inference.service.readiness())


if __name__ == "__main__":
    unittest.main()
