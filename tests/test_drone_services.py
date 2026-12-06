"""Offline unit tests for drone services: weather (mocked Open-Meteo transport), CSV escaping,
push endpoint allow-list, rate limiter, order transition table, VAPID key script. No DB, no network."""
import csv
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from backend.app.core.rate_limit import SlidingWindowLimiter
from backend.app.services import csv_export, weather
from backend.app.services import orders as order_service
from backend.app.services.push import endpoint_allowed

ROOT = Path(__file__).resolve().parents[1]


def open_meteo_payload(wind=5.0, gust=8.0, precip=0.0, temp=28.0, hourly_precip=(0.0, 0.0, 0.0), prob=(10, 10, 10)):
    return {
        "current": {"time": "2026-12-02T10:00", "wind_speed_10m": wind, "wind_gusts_10m": gust, "precipitation": precip,
                    "temperature_2m": temp, "relative_humidity_2m": 60},
        "hourly": {"time": ["2026-12-02T10:00", "2026-12-02T11:00", "2026-12-02T12:00"], "precipitation": list(hourly_precip),
                   "precipitation_probability": list(prob), "wind_speed_10m": [5, 5, 5], "wind_gusts_10m": [8, 8, 8]},
    }


class WeatherTests(unittest.TestCase):
    def run_with(self, handler):
        requests = []

        def recorder(request):
            requests.append(request)
            return handler(request)

        with patch.object(weather, "_transport", httpx.MockTransport(recorder)):
            record = weather.fetch(30.123456, 75.987654)
        return record, requests

    def test_p1_wind_over_limit_blocks_with_reason(self):
        record, _ = self.run_with(lambda r: httpx.Response(200, json=open_meteo_payload(wind=14)))
        ok, reasons, limits = weather.evaluate(record, "spray")
        self.assertFalse(ok)
        self.assertIn("wind 14 km/h > 10 km/h", reasons)
        self.assertEqual(limits["max_wind_kmh"], 10)

    def test_p1_all_within_limits_passes(self):
        record, _ = self.run_with(lambda r: httpx.Response(200, json=open_meteo_payload()))
        self.assertEqual(weather.evaluate(record, "spray")[:2], (True, []))

    def test_p1_timeout_fails_closed_after_one_retry(self):
        def boom(request):
            raise httpx.ConnectTimeout("timeout", request=request)

        record, requests = self.run_with(boom)
        hosts = [r.url.host for r in requests]
        self.assertEqual(hosts.count("api.open-meteo.com"), 2, "one Open-Meteo retry")
        self.assertEqual(hosts.count("api.met.no"), 1, "then one MET Norway fallback attempt, no retry")
        ok, reasons, _ = weather.evaluate(record, "spray")
        self.assertFalse(ok)
        self.assertEqual(reasons, ["weather unavailable"])

    def test_missing_values_and_http_errors_fail_closed(self):
        payload = open_meteo_payload()
        payload["current"]["wind_gusts_10m"] = None
        record, _ = self.run_with(lambda r: httpx.Response(200, json=payload))
        self.assertEqual(weather.evaluate(record, "spray")[1], ["weather unavailable"])
        record, _ = self.run_with(lambda r: httpx.Response(500))
        self.assertEqual(weather.evaluate(record, "spray")[1], ["weather unavailable"])
        record, _ = self.run_with(lambda r: httpx.Response(200, content=b"not json"))
        self.assertEqual(weather.evaluate(record, "survey")[1], ["weather unavailable"])

    def test_p3_query_coordinates_rounded_to_two_decimals(self):
        _, requests = self.run_with(lambda r: httpx.Response(200, json=open_meteo_payload()))
        params = requests[0].url.params
        self.assertEqual(params["latitude"], "30.12")
        self.assertEqual(params["longitude"], "75.99")
        self.assertEqual(params["wind_speed_unit"], "kmh")
        self.assertEqual(params["forecast_hours"], "3")
        self.assertEqual(params["timezone"], "Asia/Kolkata")
        self.assertNotIn("30.1234", str(requests[0].url))

    def test_spray_rain_gust_temperature_and_survey_thresholds(self):
        record, _ = self.run_with(lambda r: httpx.Response(200, json=open_meteo_payload(gust=20, temp=38, hourly_precip=(0, 0.4, 0), prob=(10, 60, 0))))
        ok, reasons, _ = weather.evaluate(record, "spray")
        self.assertFalse(ok)
        self.assertEqual(len(reasons), 4)
        record, _ = self.run_with(lambda r: httpx.Response(200, json=open_meteo_payload(wind=15, gust=30, temp=38)))
        self.assertTrue(weather.evaluate(record, "survey")[0])


class CsvTests(unittest.TestCase):
    def test_l2_header_matches_spec_and_escaping(self):
        text = csv_export.render([{"log_id": "1", "notes": "=cmd|' /C calc'!A0", "crop": "+1", "village": "@x", "district": "-2",
                                   "state": "\tTab", "product_name": "\rcr", "operator_name": "Plain"}])
        self.assertTrue(text.startswith("\ufeff"))
        rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
        self.assertEqual(",".join(rows[0]), "log_id,order_id,is_simulation,outcome,date_ist,start_time_ist,end_time_ist,state,district,"
                         "village,field_lat,field_lon,crop,target_condition,product_name,active_ingredient,formulation,cib_rc_registration_no,"
                         "batch_number,product_quantity_used,product_quantity_unit,spray_volume_l,area_sprayed_ha,drone_uin,drone_make_model,"
                         "operator_name,rpc_number,store_name,store_licence_number,wind_kmh,gust_kmh,temp_c,preflight_id,reported_at,notes")
        row = dict(zip(rows[0], rows[1]))
        self.assertEqual(row["notes"], "'=cmd|' /C calc'!A0")
        self.assertEqual(row["crop"], "'+1")
        self.assertEqual(row["village"], "'@x")
        self.assertEqual(row["district"], "'-2")
        self.assertEqual(row["state"], "'\tTab")
        self.assertEqual(row["operator_name"], "Plain")
        self.assertTrue(all(line.startswith('"') for line in text.lstrip("\ufeff").split("\r\n") if line))


class PushAllowListTests(unittest.TestCase):
    def test_endpoint_allow_list(self):
        allowed = ["https://fcm.googleapis.com/fcm/send/abc", "https://updates.push.services.mozilla.com/wpush/v2/x",
                   "https://wns2-par02p.notify.windows.com/w/?token=x", "https://web.push.apple.com/abc"]
        refused = ["http://fcm.googleapis.com/fcm/send/abc", "https://evil.com/fcm.googleapis.com", "https://fcm.googleapis.com.evil.com/x",
                   "https://169.254.169.254/latest", "https://localhost/x", "https://user:pw@fcm.googleapis.com/x",
                   "https://fcm.googleapis.com:8443/x", "ftp://push.apple.com/x", "not a url"]
        for url in allowed:
            self.assertTrue(endpoint_allowed(url), url)
        for url in refused:
            self.assertFalse(endpoint_allowed(url), url)


class RateLimiterTests(unittest.TestCase):
    def test_sliding_window_and_retry_after(self):
        now = [1000.0]
        limiter = SlidingWindowLimiter(clock=lambda: now[0])
        for _ in range(3):
            limiter.hit("k", 3, 60)
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            limiter.hit("k", 3, 60)
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertEqual(ctx.exception.detail["code"], "rate_limited")
        self.assertEqual(ctx.exception.headers["Retry-After"], "60")
        limiter.hit("other", 3, 60)
        now[0] += 61
        limiter.hit("k", 3, 60)


class TransitionTableTests(unittest.TestCase):
    def test_table_matches_spec(self):
        allowed = order_service.ALLOWED_TRANSITIONS
        self.assertEqual(allowed[None], {"AWAITING_STORE"})
        self.assertNotIn("CANCELLED", allowed["IN_FLIGHT"])
        self.assertEqual(allowed["IN_FLIGHT"], {"FLIGHT_COMPLETED", "CHEMICAL_LOADED"})
        self.assertNotIn("CLOSED", allowed)
        self.assertNotIn("CANCELLED", allowed)
        for state in ("AWAITING_STORE", "NO_STORE_AVAILABLE", "AWAITING_OPERATOR", "NO_OPERATOR_AVAILABLE", "OPERATOR_ASSIGNED",
                      "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED"):
            self.assertIn("CANCELLED", allowed[state])
            self.assertEqual(order_service.TRANSITION_ROLES[(state, "CANCELLED")], {"farmer", "admin"})
        self.assertEqual(order_service.TRANSITION_ROLES[("SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED")], {"store"})
        self.assertEqual(order_service.TRANSITION_ROLES[("CHEMICAL_LOADED", "IN_FLIGHT")], {"operator"})

    def test_invalid_transition_raises_409_before_writing(self):
        class Recorder:
            def __init__(self):
                self.added = []

            def add(self, obj):
                self.added.append(obj)

        class FakeOrder:
            id, status, version = None, "IN_FLIGHT", 3

        db, order = Recorder(), FakeOrder()
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            order_service.transition(db, order, "CANCELLED", None, "farmer", reason="x")
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.detail["code"], "invalid_transition")
        self.assertEqual(db.added, [])
        self.assertEqual(order.version, 3)
        with self.assertRaises(HTTPException):
            order_service.transition(db, FakeOrder(), "FLIGHT_COMPLETED", None, "farmer")  # wrong role


class VapidScriptTests(unittest.TestCase):
    def test_prints_keys_and_writes_nothing(self):
        before = set(Path.cwd().iterdir())
        out = subprocess.run([sys.executable, str(ROOT / "scripts/drone/generate_vapid_keys.py")], capture_output=True, text=True, check=True).stdout
        self.assertRegex(out, r"VAPID_PUBLIC_KEY=[A-Za-z0-9_-]{80,}")
        self.assertRegex(out, r"VAPID_PRIVATE_KEY=[A-Za-z0-9_-]{40,}")
        self.assertEqual(set(Path.cwd().iterdir()), before)


if __name__ == "__main__":
    unittest.main()
