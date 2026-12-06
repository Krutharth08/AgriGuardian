"""Security regression tests for farm planning that need no database (docs/farm_planning/REVIEW.md).

S-01 data.gov.in key never in logs; S-02 user strings cannot alter outbound URLs; S-03 bounded forecast
cache; S-04 data.gov.in failure back-off; S-05 worker call cap rotates; S-06 build script download limits.
Nothing goes online: Open-Meteo and data.gov.in are mocked at the HTTP layer.
"""
from __future__ import annotations

import csv
import io
import logging
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.services import market_prices, weather, weather_alerts  # noqa: E402

SECRET = "sk-test-SECRET-1234567890"


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(self.format(record))


class DataGovKeyTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": SECRET})
        self.env.start()
        market_prices.clear_failure_backoff()

    def tearDown(self):
        self.env.stop()
        market_prices._transport = None
        market_prices.clear_failure_backoff()

    def test_api_key_is_redacted_from_httpx_info_logs(self):
        capture = _Capture()
        httpx_logger = logging.getLogger("httpx")
        old_level, old_disabled = httpx_logger.level, httpx_logger.disabled
        httpx_logger.disabled = False  # alembic's fileConfig (DB tests) disables existing loggers
        httpx_logger.setLevel(logging.DEBUG)
        httpx_logger.addHandler(capture)
        root = logging.getLogger()
        root.addHandler(capture)
        try:
            market_prices._transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"records": []}))
            market_prices.fetch_records("Punjab", "Ludhiana")
            market_prices._transport = httpx.MockTransport(lambda request: httpx.Response(500, text=f"bad key {SECRET}"))
            market_prices.fetch_records("Punjab", "Ludhiana")

            def boom(request):
                raise httpx.ConnectError(f"cannot reach {request.url}")

            market_prices._transport = httpx.MockTransport(boom)
            market_prices.fetch_records("Punjab", None)
        finally:
            httpx_logger.removeHandler(capture)
            root.removeHandler(capture)
            httpx_logger.setLevel(old_level)
            httpx_logger.disabled = old_disabled
        joined = "\n".join(capture.lines)
        self.assertIn("HTTP Request", joined, "httpx request log line expected (proves the test saw it)")
        self.assertNotIn(SECRET, joined)
        self.assertIn("[REDACTED]", joined)

    def test_place_strings_cannot_inject_query_parameters_or_change_host(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"records": []})

        market_prices._transport = httpx.MockTransport(handler)
        evil_state = "Punjab&api-key=attacker&filters[commodity]=x#frag"
        evil_district = "../../v1/other?x=1 http://evil.example/"
        market_prices.fetch_records(evil_state, evil_district)
        self.assertEqual(len(seen), 1)
        url = seen[0].url
        self.assertEqual(url.host, "api.data.gov.in")
        self.assertEqual(url.path, f"/resource/{market_prices.RESOURCE_ID}")
        params = url.params
        self.assertEqual(params.get_list("api-key"), [SECRET])
        self.assertEqual(params["filters[state]"], evil_state)
        self.assertEqual(params["filters[district]"], evil_district)
        self.assertNotIn("filters[commodity]", params)

    def test_failed_fetch_backs_off_instead_of_calling_on_every_request(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(503)

        class FakeDb:
            def scalar(self, *_a, **_k):
                return None

        market_prices._transport = httpx.MockTransport(handler)
        status, records, _ = market_prices.cached_records(FakeDb(), "Bihar", "Patna")
        self.assertEqual((status, records), ("unavailable", []))
        self.assertEqual(len(calls), 1)
        for _ in range(5):
            self.assertEqual(market_prices.cached_records(FakeDb(), "Bihar", "Patna")[0], "unavailable")
        self.assertEqual(len(calls), 1, "failures must back off, not hammer data.gov.in per request")
        market_prices.cached_records(FakeDb(), "Bihar", "Gaya")
        self.assertEqual(len(calls), 2, "back-off is per place")


class OpenMeteoTests(unittest.TestCase):
    def tearDown(self):
        weather._transport = None
        weather_alerts.clear_cache()

    def test_forecast_request_has_fixed_host_and_numeric_coordinates_only(self):
        seen = []
        weather._transport = httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(503))
        weather.fetch_forecast(12.345678, 77.5)
        self.assertTrue(seen)
        url = seen[0].url
        self.assertEqual((url.scheme, url.host, url.path), ("https", "api.open-meteo.com", "/v1/forecast"))
        self.assertEqual((url.params["latitude"], url.params["longitude"]), ("12.35", "77.50"))
        self.assertEqual(set(url.params.keys()), set(weather.forecast_params(0, 0).keys()))

    def test_forecast_cache_is_bounded(self):
        weather_alerts.clear_cache()
        ok = {"ok": True, "daily": {"time": []}, "hourly": {}}
        with patch.object(weather_alerts, "FORECAST_CACHE_MAX", 10):
            for i in range(50):
                weather_alerts.get_forecast(10 + i * 0.1, 70.0, fetch=lambda lat, lon: ok)
            self.assertLessEqual(len(weather_alerts._forecast_cache), 10)

    def test_failed_forecasts_are_not_cached(self):
        weather_alerts.clear_cache()
        weather_alerts.get_forecast(10, 70, fetch=lambda lat, lon: {"ok": False})
        self.assertEqual(weather_alerts._forecast_cache, {})


class WorkerCallCapTests(unittest.TestCase):
    def tearDown(self):
        weather_alerts._next_cell_offset = 0
        weather_alerts.clear_cache()

    def test_call_cap_rotates_so_no_cell_is_starved(self):
        targets = [{"field_id": f"f{i}", "field_name": f"F{i}", "owner_id": "u", "grid": (10.0 + i, 70.0)} for i in range(5)]

        @contextmanager
        def db_factory():
            class Dummy:
                def commit(self):
                    pass
            yield Dummy()

        today = date.today()
        calm = {"ok": True, "daily": {"time": [(today + timedelta(days=i)).isoformat() for i in range(2)],
                                      "precipitation_sum": [0, 0]}, "hourly": {}}
        fetched: list[list] = []

        def fetch(lat, lon):
            fetched[-1].append(lat)
            return calm

        weather_alerts._next_cell_offset = 0
        with patch.dict(os.environ, {"AGRIGUARDIAN_WEATHER_MAX_CALLS_PER_CYCLE": "2"}), \
                patch.object(weather_alerts, "alert_targets", lambda db: targets):
            for _ in range(3):
                fetched.append([])
                counts = weather_alerts.run_cycle(db_factory, fetch=fetch)
                self.assertEqual(counts["calls"], 2)
        self.assertEqual(fetched, [[10.0, 11.0], [12.0, 13.0], [14.0, 10.0]])

    def test_pass_time_budget_stops_cleanly_and_resumes_next_cycle(self):
        """REVIEW S-07: a slow-but-successful provider cannot hold the worker past the per-pass budget."""
        targets = [{"field_id": f"f{i}", "field_name": f"F{i}", "owner_id": "u", "grid": (20.0 + i, 70.0)} for i in range(5)]
        commits: list[int] = []

        @contextmanager
        def db_factory():
            class Dummy:
                def commit(self):
                    commits.append(1)
            yield Dummy()

        today = date.today()
        calm = {"ok": True, "daily": {"time": [(today + timedelta(days=i)).isoformat() for i in range(2)],
                                      "precipitation_sum": [0, 0]}, "hourly": {}}
        fake_now = [0.0]
        fetched: list[list] = []

        def slow_fetch(lat, lon):
            fetched[-1].append(lat)
            fake_now[0] += 4.9  # each call takes 4.9 s
            return calm

        self.assertEqual(weather_alerts.max_pass_seconds(), 600)
        weather_alerts._next_cell_offset = 0
        with patch.dict(os.environ, {"AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS": "10", "AGRIGUARDIAN_WEATHER_MAX_CALLS_PER_CYCLE": "400"}), \
                patch.object(weather_alerts, "alert_targets", lambda db: targets):
            results = []
            for _ in range(3):
                fake_now[0] = 1000.0
                fetched.append([])
                results.append(weather_alerts.run_cycle(db_factory, fetch=slow_fetch, clock=lambda: fake_now[0]))
        # 0 s, 4.9 s, 9.8 s elapsed -> three calls; the budget check before the fourth stops the pass.
        self.assertEqual(fetched, [[20.0, 21.0, 22.0], [23.0, 24.0, 20.0], [21.0, 22.0, 23.0]])
        for counts in results:
            self.assertEqual((counts["calls"], counts["skipped_cells"], counts["time_budget_hit"], counts["failed_calls"]), (3, 2, True, 0))
        self.assertEqual(len(commits), 9, "every processed cell committed before stopping")
        with patch.dict(os.environ, {"AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS": "not-a-number"}):
            self.assertEqual(weather_alerts.max_pass_seconds(), 600)


class BuildScriptDownloadTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts" / "reference"))
        import build_yield_reference  # noqa: PLC0415

        self.mod = build_yield_reference
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(self.mod, "DOWNLOADS", Path(self.tmp.name)), patch.object(self.mod, "log", lambda m: None)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.tmp.cleanup()

    class _Resp(io.BytesIO):
        def __init__(self, data: bytes, url: str):
            super().__init__(data)
            self._url = url

        def geturl(self):
            return self._url

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    def _fake_urlopen(self, payload: bytes, final_url: str):
        meta = b'{"result": {"url": "https://mirror.example/apy.csv"}}'
        responses = iter([self._Resp(meta, "https://meta.example/"), self._Resp(payload, final_url)])
        return lambda request, timeout=None: next(responses)

    def test_oversized_download_is_stopped_and_removed(self):
        with patch.object(self.mod, "MAX_DOWNLOAD_BYTES", 1024), \
                patch.object(self.mod.urllib.request, "urlopen", self._fake_urlopen(b"x" * (3 << 20), "https://mirror.example/apy.csv")):
            self.assertIsNone(self.mod.download_apy())
        self.assertFalse((Path(self.tmp.name) / "apy_idp.csv").exists())

    def test_redirect_to_plain_http_is_refused(self):
        with patch.object(self.mod.urllib.request, "urlopen", self._fake_urlopen(b"year,crop\n", "http://evil.example/apy.csv")):
            self.assertIsNone(self.mod.download_apy())
        self.assertFalse((Path(self.tmp.name) / "apy_idp.csv").exists())

    def test_normal_download_is_saved(self):
        with patch.object(self.mod.urllib.request, "urlopen", self._fake_urlopen(b"year,crop\n", "https://mirror.example/apy.csv")):
            path = self.mod.download_apy()
        self.assertEqual(path.read_bytes(), b"year,crop\n")

    def test_hostile_apy_rows_are_skipped_not_trusted(self):
        csv_text = (
            "year,state_name,district_name,crop_name,season,area,production,production_unit\n"
            + "".join(f"{y},Punjab,Ludhiana,Wheat,Rabi,100,400,tonnes\n" for y in (2017, 2018, 2019))
            + "2019,Punjab,Ludhiana,Wheat,Rabi,-5,400,tonnes\n"          # negative area
            + "2019,Punjab,Ludhiana,Wheat,Rabi,0,400,tonnes\n"           # zero area
            + "2019,Punjab,Ludhiana,Wheat,Rabi,10,400,furlongs\n"        # unknown unit
            + "2019,../../etc,=cmd|' /C calc'!A0,Wheat,Rabi,abc,400,tonnes\n"  # junk numbers
            + "2019,Punjab,Ludhiana,Unobtainium,Rabi,10,40,tonnes\n"      # unknown crop
        )
        path = Path(self.tmp.name) / "apy.csv"
        path.write_text(csv_text, encoding="utf-8")
        rows = self.mod.apy_rows(path, "label", "https://example.test")
        district = [r for r in rows if r["level"] == "district"]
        self.assertEqual(len(district), 1)
        self.assertEqual(district[0]["yield_median_kg_ha"], 4000.0)
        self.assertTrue(all(r["district"] in ("Ludhiana", "") for r in rows))


    def test_formula_prefixes_are_escaped_in_yields_csv(self):
        """REVIEW S-08: APY state/district text cannot become a spreadsheet formula in yields.csv."""
        hostile = ["=cmd|' /C calc'!A0", "+SUM(A1)", "-2+3", "@SUM(A1)", "\tTab", "\rCR"]
        rows = [{"state": "Punjab", "district": text, "crop": "Wheat", "season": "Rabi", "years": "2017-18 to 2019-20", "n_years": 3,
                 "yield_low_kg_ha": -1.5, "yield_median_kg_ha": 4000.0, "yield_high_kg_ha": 4100.0, "statistic": "s",
                 "level": "district", "source": "=HYPERLINK(\"https://evil\")", "source_url": "https://example.test",
                 "verification": "v", "retrieved_on": "2026-12-04"} for text in hostile]
        path = Path(self.tmp.name) / "yields.csv"
        self.mod.write_rows(path, rows)
        with path.open(encoding="utf-8", newline="") as handle:
            written = list(csv.DictReader(handle))
        self.assertEqual([row["district"] for row in written], ["'" + text for text in hostile])
        self.assertTrue(all(row["source"].startswith("'=") for row in written))
        self.assertEqual(written[0]["yield_low_kg_ha"], "-1.5", "numeric columns are not altered")
        self.assertEqual(written[0]["state"], "Punjab")
        from backend.app.services import yield_reference  # noqa: PLC0415
        self.assertEqual(yield_reference.norm(written[0]["district"]), yield_reference.norm(hostile[0]), "lookup matching unchanged")
        self.assertEqual(self.mod.csv_safe("Ludhiana"), "Ludhiana")
        self.assertEqual(self.mod.csv_safe(5), 5)


if __name__ == "__main__":
    unittest.main()
