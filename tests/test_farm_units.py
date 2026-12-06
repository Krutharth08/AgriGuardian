"""Farm planning unit tests that need no database: alert rules, forecast parsing, reference data,
Agmarknet record parsing, MSP lookup. All external HTTP is mocked (httpx.MockTransport)."""
from __future__ import annotations

import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from backend.app.services import market_prices, weather, weather_alerts, yield_reference

ROOT = Path(__file__).resolve().parents[1]


def forecast_payload(days):
    """Open-Meteo-shaped payload; `days` = list of dicts with optional rain/gust/tmax/tmin/code."""
    return {
        "daily": {
            "time": [d["date"] for d in days],
            "weather_code": [d.get("code", 1) for d in days],
            "temperature_2m_max": [d.get("tmax", 30) for d in days],
            "temperature_2m_min": [d.get("tmin", 15) for d in days],
            "precipitation_sum": [d.get("rain", 0) for d in days],
            "precipitation_probability_max": [d.get("prob", 10) for d in days],
            "wind_gusts_10m_max": [d.get("gust", 10) for d in days],
        },
        "hourly": {"time": [f"{d['date']}T12:00" for d in days], "weather_code": [d.get("hourly_code", 1) for d in days]},
    }


class AlertRuleTests(unittest.TestCase):
    def codes(self, **day):
        return {(h["code"], h["severity"]) for h in weather_alerts.evaluate_day(day)}

    def test_rain_thresholds_are_inclusive_and_pick_highest_category(self):
        self.assertEqual(self.codes(precipitation_mm=64.4), set())
        self.assertEqual(self.codes(precipitation_mm=64.5), {("heavy_rain", "warning")})
        self.assertEqual(self.codes(precipitation_mm=115.5), {("heavy_rain", "warning")})
        self.assertEqual(self.codes(precipitation_mm=115.6), {("very_heavy_rain", "severe")})
        self.assertEqual(self.codes(precipitation_mm=204.4), {("very_heavy_rain", "severe")})
        self.assertEqual(self.codes(precipitation_mm=204.5), {("extremely_heavy_rain", "extreme")})

    def test_wind_heat_cold_and_thunderstorm_thresholds(self):
        self.assertEqual(self.codes(wind_gust_max_kmh=49.9), set())
        self.assertEqual(self.codes(wind_gust_max_kmh=50), {("high_wind", "warning")})
        self.assertEqual(self.codes(temp_max_c=39.9), set())
        self.assertEqual(self.codes(temp_max_c=40), {("heat", "warning")})
        self.assertEqual(self.codes(temp_max_c=45), {("heat", "severe")})
        self.assertEqual(self.codes(temp_min_c=2.1), set())
        self.assertEqual(self.codes(temp_min_c=2), {("cold_frost", "warning")})
        self.assertEqual(self.codes(weather_codes=[3, 80]), set())
        self.assertEqual(self.codes(weather_codes=[95]), {("thunderstorm_hail", "warning")})
        self.assertEqual(self.codes(weather_codes=[95, 96]), {("thunderstorm_hail", "severe")})
        self.assertEqual(self.codes(weather_codes=[99]), {("thunderstorm_hail", "severe")})

    def test_missing_values_never_trigger(self):
        self.assertEqual(weather_alerts.evaluate_day({"precipitation_mm": None, "temp_max_c": None, "temp_min_c": None,
                                                      "wind_gust_max_kmh": "70", "weather_codes": [None]}), [])

    def test_env_overrides_thresholds(self):
        with patch.dict(os.environ, {"AGRIGUARDIAN_ALERT_HEAVY_RAIN_MM": "50"}):
            self.assertEqual(self.codes(precipitation_mm=55), {("heavy_rain", "warning")})

    def test_every_hit_names_rule_value_and_has_advice(self):
        for hit in weather_alerts.evaluate_day({"precipitation_mm": 300, "wind_gust_max_kmh": 80, "temp_max_c": 46,
                                                "temp_min_c": 1, "weather_codes": [99]}):
            self.assertTrue(hit["rule"])
            self.assertIsNotNone(hit["value"])
            advice = weather_alerts.ADVICE[hit["code"]].casefold()
            self.assertTrue(advice)
            for word in ("pesticide", "fungicide", "insecticide", "herbicide", "chemical"):
                self.assertNotIn(word, advice)

    def test_summarize_uses_hourly_codes_and_flags(self):
        record = {"ok": True, **forecast_payload([{"date": "2026-12-04", "rain": 70, "hourly_code": 96}])}
        days = weather_alerts.summarize(record)
        self.assertEqual(days[0]["precipitation_mm"], 70)
        self.assertEqual({f["code"] for f in days[0]["flags"]}, {"heavy_rain", "thunderstorm_hail"})
        self.assertEqual(weather_alerts.summarize({"ok": False}), [])

    def test_grid_point_batches_nearby_fields(self):
        self.assertEqual(weather_alerts.grid_point(30.9012, 75.8473), weather_alerts.grid_point(30.9149, 75.8301))
        self.assertNotEqual(weather_alerts.grid_point(30.90, 75.85), weather_alerts.grid_point(31.00, 75.85))


class ForecastFetchTests(unittest.TestCase):
    def tearDown(self):
        weather._transport = None

    def test_ok_payload_is_parsed_and_coordinates_rounded(self):
        seen = {}

        def handler(request):
            seen.update(dict(request.url.params))
            return httpx.Response(200, json=forecast_payload([{"date": "2026-12-04", "rain": 5}]))

        weather._transport = httpx.MockTransport(handler)
        record = weather.fetch_forecast(30.123456, 75.987654)
        self.assertTrue(record["ok"])
        self.assertEqual(seen["latitude"], "30.12")
        self.assertEqual(seen["forecast_days"], "7")
        self.assertEqual(record["daily"]["precipitation_sum"], [5])

    def test_failures_fail_closed(self):
        for response in (httpx.Response(500), httpx.Response(200, json=[1, 2]), httpx.Response(200, json={"daily": {}}),
                         httpx.Response(200, text="not json")):
            with self.subTest(response=response):
                weather._transport = httpx.MockTransport(lambda request, r=response: r)
                self.assertFalse(weather.fetch_forecast(30, 75)["ok"])

        def boom(request):
            raise httpx.ConnectError("down")

        weather._transport = httpx.MockTransport(boom)
        record = weather.fetch_forecast(30, 75)
        self.assertFalse(record["ok"])
        self.assertEqual(record["error"], "ConnectError")


class ReferenceDataTests(unittest.TestCase):
    def test_shipped_msp_rows_are_sourced(self):
        rows = list(csv.DictReader((ROOT / "data/reference/msp.csv").open(encoding="utf-8")))
        self.assertTrue(rows)
        seasons = {row["marketing_season"] for row in rows}
        self.assertTrue({"KMS 2026-27", "RMS 2026-27", "RMS 2027-28"} <= seasons)
        for row in rows:
            self.assertTrue(row["source_url"].startswith("https://www.pib.gov.in/"), row)
            self.assertGreater(float(row["msp_rs_per_quintal"]), 0)

    def test_shipped_yields_are_sourced_and_ordered(self):
        rows = list(csv.DictReader((ROOT / "data/reference/yields.csv").open(encoding="utf-8")))
        self.assertTrue(rows)
        for row in rows:
            self.assertIn(row["level"], {"district", "state", "all_india"})
            self.assertTrue(row["source_url"].startswith("https://"), row)
            self.assertLessEqual(float(row["yield_low_kg_ha"]), float(row["yield_median_kg_ha"]))
            self.assertLessEqual(float(row["yield_median_kg_ha"]), float(row["yield_high_kg_ha"]))

    def test_yield_lookup_prefers_district_then_state_then_all_india(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "yields.csv"
            fields = ["state", "district", "crop", "season", "years", "n_years", "yield_low_kg_ha", "yield_median_kg_ha",
                      "yield_high_kg_ha", "statistic", "level", "source", "source_url", "verification", "retrieved_on"]
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                base = {"years": "y", "n_years": 5, "statistic": "s", "source": "src", "source_url": "https://x", "verification": "v", "retrieved_on": "d"}
                writer.writerow({**base, "state": "Punjab", "district": "Ludhiana", "crop": "Rice", "season": "Kharif", "level": "district",
                                 "yield_low_kg_ha": 4000, "yield_median_kg_ha": 4100, "yield_high_kg_ha": 4200})
                writer.writerow({**base, "state": "Punjab", "district": "", "crop": "Rice", "season": "Kharif", "level": "state",
                                 "yield_low_kg_ha": 3000, "yield_median_kg_ha": 3100, "yield_high_kg_ha": 3200})
                writer.writerow({**base, "state": "All India", "district": "", "crop": "Rice", "season": "Total", "level": "all_india",
                                 "yield_low_kg_ha": 2000, "yield_median_kg_ha": 2100, "yield_high_kg_ha": 2200})
            with patch.dict(os.environ, {"AGRIGUARDIAN_YIELD_REFERENCE": str(path)}):
                self.assertEqual(yield_reference.lookup("Rice", "Punjab", "Ludhiana", "Kharif 2026")["level"], "district")
                self.assertEqual(yield_reference.lookup("rice", "punjab", "Patiala", "Kharif 2026")["level"], "state")
                self.assertEqual(yield_reference.lookup("Rice", "Kerala", "Thrissur", "Kharif 2026")["level"], "all_india")
                self.assertIsNone(yield_reference.lookup("Tomato", "Punjab", "Ludhiana", "Kharif 2026"))

    def test_season_parsing(self):
        self.assertEqual(yield_reference.season_of("Kharif 2026"), "Kharif")
        self.assertEqual(yield_reference.season_of("rabi 2026-27"), "Rabi")
        self.assertEqual(yield_reference.season_of("Zaid"), "Rabi")
        self.assertIsNone(yield_reference.season_of("2026"))

    def test_msp_lookup_by_season_and_variety(self):
        self.assertEqual(market_prices.msp_for("Wheat", None, "Rabi 2026")["marketing_season"], "RMS 2027-28")
        self.assertEqual(market_prices.msp_for("Wheat", None, "Rabi 2025")["marketing_season"], "RMS 2026-27")
        latest = market_prices.msp_for("Wheat", None, "Rabi 2030")
        self.assertEqual(latest["marketing_season"], "RMS 2027-28")
        self.assertIn("latest notified", latest["note"])
        common = market_prices.msp_for("Rice", None, "Kharif 2026")
        grade_a = market_prices.msp_for("Rice", "Grade A", "Kharif 2026")
        self.assertEqual(common["variety"], "Common")
        self.assertEqual(grade_a["variety"], "Grade A")
        self.assertGreater(grade_a["rs_per_quintal"], common["rs_per_quintal"])
        self.assertIsNone(market_prices.msp_for("Tomato"))


class AgmarknetParsingTests(unittest.TestCase):
    def tearDown(self):
        market_prices._transport = None

    def test_record_normalisation(self):
        good = {"state": "Punjab", "district": "Ludhiana", "market": "Khanna", "commodity": "Paddy(Dhan)(Common)",
                "variety": "Common", "arrival_date": "02/12/2026", "min_price": "2200", "max_price": "2400", "modal_price": "2300"}
        record = market_prices.normalise_record(good)
        self.assertEqual(record["arrival_date"], "2026-12-02")
        self.assertEqual(record["modal_price"], 2300.0)
        for broken in ({**good, "modal_price": "2500"}, {**good, "arrival_date": "31/02/2026"}, {**good, "market": ""},
                       {**good, "min_price": "NR"}, {**good, "modal_price": "0"}, "not a dict"):
            with self.subTest(broken=broken):
                self.assertIsNone(market_prices.normalise_record(broken))
        # Capitalised field names (another OGD resource style) are accepted too.
        capital = {k.title(): v for k, v in good.items()}
        self.assertIsNotNone(market_prices.normalise_record(capital))

    def test_commodity_matching_ignores_spacing_and_other_products(self):
        records = [
            {"commodity": "Paddy (Dhan) (Common)", "arrival_date": "2026-12-02", "modal_price": 1},
            {"commodity": "Paddy(Dhan)(Basmati)", "arrival_date": "2026-12-02", "modal_price": 1},
            {"commodity": "Rice", "arrival_date": "2026-12-02", "modal_price": 1},
            {"commodity": "Wheat Atta", "arrival_date": "2026-12-02", "modal_price": 1},
        ]
        self.assertEqual([r["commodity"] for r in market_prices.match_commodity("Rice", records)], ["Paddy (Dhan) (Common)"])
        self.assertEqual([r["commodity"] for r in market_prices.match_commodity("Rice", records, "Pusa Basmati")], ["Paddy(Dhan)(Basmati)"])
        self.assertEqual(market_prices.match_commodity("Wheat", records), [])

    def test_summary_uses_median_modal_of_latest_days(self):
        rows = []
        for day, modal in (("2026-11-20", 1000), ("2026-11-30", 2000), ("2026-12-01", 2100), ("2026-12-02", 2300), ("2026-12-02", 2500)):
            rows.append({"market": f"M{modal}", "district": "D", "state": "S", "arrival_date": day, "min_price": modal - 100,
                         "max_price": modal + 100, "modal_price": modal, "variety": None, "commodity": "Wheat"})
        summary = market_prices.summarise(rows)
        self.assertEqual(summary["rs_per_quintal"], 2200.0)  # median of 2000, 2100, 2300, 2500 (2026-11-20 excluded)
        self.assertEqual(summary["date_from"], "2026-11-30")
        self.assertEqual(summary["date_to"], "2026-12-02")
        self.assertEqual(summary["min_rs_per_quintal"], 1900)

    def test_fetch_without_key_never_calls_the_api(self):
        calls = []
        market_prices._transport = httpx.MockTransport(lambda request: calls.append(request) or httpx.Response(200, json={"records": []}))
        with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": ""}):
            self.assertEqual(market_prices.fetch_records("Punjab", "Ludhiana"), ("no_api_key", []))
        self.assertEqual(calls, [])

    def test_fetch_filters_locally_and_reports_failures(self):
        seen = []

        def handler(request):
            seen.append(dict(request.url.params))
            return httpx.Response(200, json={"records": [
                {"state": "Punjab", "district": "Ludhiana", "market": "Khanna", "commodity": "Wheat", "arrival_date": "02/12/2026",
                 "min_price": "2500", "max_price": "2700", "modal_price": "2600"},
                {"state": "Haryana", "district": "Karnal", "market": "Karnal", "commodity": "Wheat", "arrival_date": "02/12/2026",
                 "min_price": "2500", "max_price": "2700", "modal_price": "2600"},
            ]})

        market_prices._transport = httpx.MockTransport(handler)
        with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "test-key"}):
            status, records = market_prices.fetch_records("Punjab", "Ludhiana")
            self.assertEqual(status, "ok")
            self.assertEqual([r["district"] for r in records], ["Ludhiana"])
            self.assertEqual(seen[0]["filters[state]"], "Punjab")
            self.assertEqual(seen[0]["api-key"], "test-key")
            for response in (httpx.Response(403), httpx.Response(200, json={"message": "Invalid key"}), httpx.Response(200, text="<html>")):
                market_prices._transport = httpx.MockTransport(lambda request, r=response: r)
                self.assertEqual(market_prices.fetch_records("Punjab", "Ludhiana"), ("unavailable", []))


if __name__ == "__main__":
    unittest.main()
