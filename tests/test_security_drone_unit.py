"""Security regression tests for the drone feature that need no database (docs/drone/SECURITY_REVIEW.md).

Covers: the request-body cap middleware with a chunked (no Content-Length) body (S-04), the forced
FFmpeg demuxer in the video probe (S-05), the SITL runner refusing superseded plans (S-15),
push endpoint SSRF allow-list edge cases (§I.7), CSV formula escaping (§I.6) and the new rate
limit entries (S-08, S-09).
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.app.core import body_limit
from backend.app.core.rate_limit import LIMITS
from backend.app.services import csv_export
from backend.app.services.push import endpoint_allowed

ROOT = Path(__file__).resolve().parents[1]


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(body_limit.BodySizeLimitMiddleware)

    @app.post("/api/v1/missions/{mission_id}/log")
    async def log(mission_id: str, request: Request):
        return {"read": len(await request.body())}

    @app.post("/api/v1/other")
    async def other(request: Request):
        return {"read": len(await request.body())}

    return app


class BodyLimitTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(_app())

    def test_declared_content_length_over_cap_is_refused_without_reading(self):
        with patch.object(body_limit, "_log_cap", return_value=1000):
            response = self.client.post("/api/v1/missions/x/log", content=b"\0" * 5000)
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["detail"]["code"], "too_large")

    def test_chunked_body_is_counted_while_streaming(self):
        def chunks():
            for _ in range(10):
                yield b"\0" * 1000

        with patch.object(body_limit, "_log_cap", return_value=2500):
            response = self.client.post("/api/v1/missions/x/log", content=chunks())
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["detail"]["code"], "too_large")

    def test_under_cap_and_unlisted_routes_pass_through(self):
        with patch.object(body_limit, "_log_cap", return_value=10_000):
            self.assertEqual(self.client.post("/api/v1/missions/x/log", content=b"\0" * 5000).json(), {"read": 5000})
        self.assertEqual(self.client.post("/api/v1/other", content=b"\0" * 50_000).json(), {"read": 50_000})

    def test_caps_follow_the_route_limits(self):
        from backend.app.api.v1 import missions

        self.assertEqual(body_limit.cap_for("POST", "/api/v1/missions/abc/log"), missions.MAX_TELEMETRY_BYTES + body_limit.MB)
        self.assertEqual(body_limit.cap_for("POST", "/api/v1/missions/abc/survey-images"),
                         missions.MAX_IMAGES_PER_REQUEST * missions.MAX_SURVEY_IMAGE_BYTES + 2 * body_limit.MB)
        self.assertIsNotNone(body_limit.cap_for("POST", "/api/v1/video-analyses"))
        self.assertIsNone(body_limit.cap_for("GET", "/api/v1/video-analyses"))
        self.assertIsNone(body_limit.cap_for("POST", "/api/v1/orders"))


class VideoProbeDemuxerTests(unittest.TestCase):
    def test_probe_forces_the_demuxer_from_magic_bytes(self):
        from backend.app.services import video_analysis as va

        with tempfile.TemporaryDirectory() as tmp:
            mp4 = Path(tmp) / "a.mp4"
            mp4.write_bytes(b"\0\0\0\x18ftypisom" + b"\0" * 64)
            webm = Path(tmp) / "b.webm"
            webm.write_bytes(b"\x1a\x45\xdf\xa3" + b"\0" * 8 + b"webm" + b"\0" * 64)
            import av

            with patch.object(av, "open", side_effect=RuntimeError("stop")) as opened:
                self.assertFalse(va.probe_video(mp4)["ok"])
                self.assertEqual(opened.call_args.kwargs.get("format"), "mov")
                self.assertFalse(va.probe_video(webm)["ok"])
                self.assertEqual(opened.call_args.kwargs.get("format"), "matroska")


class RunnerTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("sitl_run_mission", ROOT / "scripts/drone/sitl_run_mission.py")
        self.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runner)
        self.tmp = tempfile.TemporaryDirectory()
        self.plan = {"fileType": "Plan", "version": 1, "mission": {"items": []}}
        self.plan_path = Path(self.tmp.name) / "x.plan"
        self.plan_path.write_text(json.dumps(self.plan))

    def tearDown(self):
        self.tmp.cleanup()

    def meta(self, **extra):
        path = Path(self.tmp.name) / "meta.json"
        path.write_text(json.dumps({"plan_sha256": self.runner.canonical_sha256(self.plan), "approved_at": "2026-12-02T00:00:00+00:00",
                                    **extra}))
        return path

    def test_superseded_or_finished_plan_is_refused(self):
        for status in ("SUPERSEDED", "COMPLETED", "ABORTED", "DRAFT"):
            with self.subTest(status=status), self.assertRaises(self.runner.RunnerError):
                self.runner.verify_plan(self.plan_path, self.meta(status=status))
        for status in ("APPROVED", "IN_FLIGHT"):
            self.runner.verify_plan(self.plan_path, self.meta(status=status))
        self.runner.verify_plan(self.plan_path, self.meta())  # older meta without status


class PushAllowListTests(unittest.TestCase):
    def test_ssrf_edge_cases(self):
        allowed = ["https://fcm.googleapis.com/fcm/send/abc", "https://updates.push.services.mozilla.com/wpush/v2/x",
                   "https://wns2-par02p.notify.windows.com/w/?token=x", "https://web.push.apple.com/abc"]
        refused = ["http://fcm.googleapis.com/fcm/send/abc", "https://fcm.googleapis.com.evil.example/x",
                   "https://evilfcm.googleapis.com/x", "https://user:pw@fcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x",
                   "https://127.0.0.1/x", "https://169.254.169.254/latest/meta-data", "file:///etc/passwd", "https://[::1]/x", "not a url"]
        for url in allowed:
            self.assertTrue(endpoint_allowed(url), url)
        for url in refused:
            self.assertFalse(endpoint_allowed(url), url)


class CsvAndLimitTests(unittest.TestCase):
    def test_formula_cells_are_escaped_and_quoted(self):
        text = csv_export.render([{"notes": "=cmd|' /C calc'!A0", "village": "+SUM(1)", "store_name": "@x", "operator_name": "-1+1",
                                   "product_name": "\tx", "batch_number": "\rx", "district": "plain"}])
        self.assertTrue(text.startswith("﻿"))
        for cell in ("'=cmd", "'+SUM(1)", "'@x", "'-1+1", "'\tx", "'\rx", '"plain"'):
            self.assertIn(cell, text)

    def test_new_rate_limits_exist(self):
        self.assertIn("drone_registration", LIMITS)
        self.assertIn("spot_map", LIMITS)
