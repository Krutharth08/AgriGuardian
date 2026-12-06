"""QA: farm planning flows over HTTP against PostgreSQL (docs/farm_planning/REVIEW.md, QA matrix).

Open-Meteo and data.gov.in are mocked at the HTTP layer (httpx.MockTransport on the service modules), so the
real request building, parsing, rule evaluation, worker pass, notifications and estimate arithmetic all run.
Runs only when AGRIGUARDIAN_DB_TESTS=1 and POSTGRES_DB contains "test".
"""
from __future__ import annotations

import csv
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")
SHIPPED_YIELDS = str(ROOT / "data" / "reference" / "yields.csv")
YIELD_FIELDS = ["state", "district", "crop", "season", "years", "n_years", "yield_low_kg_ha", "yield_median_kg_ha",
                "yield_high_kg_ha", "statistic", "level", "source", "source_url", "verification", "retrieved_on"]

if DB_TESTS_ENABLED:
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.main import app
    from backend.app.services import market_prices, weather, weather_alerts, yield_reference
    from database.models import User, WeatherAlert
    from database.session import SessionLocal


def open_meteo_body(start, day1: dict | None = None, hourly_codes_day1: list | None = None) -> dict:
    """Open-Meteo JSON as the API returns it; day index 1 carries the scenario values."""
    dates = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    daily = {"time": dates, "weather_code": [1] * 7, "temperature_2m_max": [30.0] * 7, "temperature_2m_min": [15.0] * 7,
             "precipitation_sum": [0.0] * 7, "precipitation_probability_max": [20] * 7, "wind_gusts_10m_max": [10.0] * 7}
    for key, value in (day1 or {}).items():
        daily[key][1] = value
    hourly_time, hourly_codes = [], []
    for hour, code in enumerate(hourly_codes_day1 or []):
        hourly_time.append(f"{dates[1]}T{hour:02d}:00")
        hourly_codes.append(code)
    return {"latitude": 0, "longitude": 0, "daily": daily, "hourly": {"time": hourly_time, "weather_code": hourly_codes}}


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class FarmPlanningQaFlows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.client = TestClient(app)
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        now = datetime.now(timezone.utc)
        self.owner = uuid4()
        with SessionLocal() as db:
            db.add(User(id=self.owner, email=f"{self.owner}@example.test", role="farmer", language="en", created_at=now, updated_at=now))
            db.commit()
        self.district = f"Qa{uuid4().hex[:8]}"
        self.env = patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "", "AGRIGUARDIAN_YIELD_REFERENCE": SHIPPED_YIELDS,
                                           "AGRIGUARDIAN_WEATHER_MAX_CALLS_PER_CYCLE": "100000"})
        self.env.start()
        principal = AuthenticatedUser(self.owner, f"{self.owner}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal
        weather_alerts.clear_cache()
        market_prices.clear_failure_backoff()
        weather_alerts._next_cell_offset = 0

    def tearDown(self):
        self.env.stop()
        weather._transport = None
        market_prices._transport = None
        weather_alerts.clear_cache()
        market_prices.clear_failure_backoff()
        app.dependency_overrides.pop(get_current_user, None)

    # ---------- helpers ----------
    def farm(self, **kw):
        body = {"name": "QA farm", "owner_name": "QA", "state": "Punjab", "district": self.district, **kw}
        response = self.client.post("/api/v1/farms", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def field(self, farm_id, **kw):
        body = {"farm_id": farm_id, "name": f"Plot {uuid4().hex[:4]}", "area_hectares": 1.0, **kw}
        response = self.client.post("/api/v1/fields", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def cycle(self, field_id, expect=201, **kw):
        body = {"crop_name": "Wheat", "season": "Rabi 2026", **kw}
        response = self.client.post(f"/api/v1/fields/{field_id}/crop-cycles", json=body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def estimate(self, cycle_id):
        response = self.client.get(f"/api/v1/crop-cycles/{cycle_id}/estimate")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def yields(self, rows):
        path = Path(self.tmp.name) / f"y_{uuid4().hex}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=YIELD_FIELDS)
            writer.writeheader()
            for row in rows:
                writer.writerow({"years": "2016-17 to 2020-21", "n_years": 5, "statistic": "s", "source": "qa", "source_url": "https://example.test",
                                 "verification": "qa", "retrieved_on": "2026-12-03", "district": "", "state": "All India", "level": "all_india", **row})
        os.environ["AGRIGUARDIAN_YIELD_REFERENCE"] = str(path)

    def my_alerts(self, field_id):
        with SessionLocal() as db:
            return [(a.code, a.severity) for a in db.scalars(select(WeatherAlert).where(WeatherAlert.field_id == UUID(field_id)))]

    def my_weather_notifications(self):
        return [n for n in self.client.get("/api/v1/notifications").json() if n["notification_type"] == "weather_alert"]

    def open_meteo(self, scenarios: dict):
        """Route Open-Meteo requests by the rounded grid latitude to a scenario; everything else is calm."""
        today = weather_alerts.today_ist()

        def handler(request):
            lat = round(float(request.url.params["latitude"]), 2)
            day1, hourly = scenarios.get(lat, ({}, None))
            return httpx.Response(200, json=open_meteo_body(today, day1, hourly))

        weather._transport = httpx.MockTransport(handler)

    # ---------- fields + forecast endpoint ----------
    def test_forecast_endpoint_states_for_boundary_point_and_no_location(self):
        farm = self.farm()
        square = {"type": "Polygon", "coordinates": [[[75.1, 30.2], [75.11, 30.2], [75.11, 30.21], [75.1, 30.21], [75.1, 30.2]]]}
        with_boundary = self.field(farm["id"], boundary=square, area_hectares=None)
        with_point = self.field(farm["id"], latitude=26.85, longitude=80.95)
        bare = self.field(farm["id"])
        only_lat = self.field(farm["id"], latitude=26.85)
        self.assertGreater(with_boundary["area_hectares"], 0)
        self.open_meteo({30.2: ({"precipitation_sum": 70.0}, None)})

        body = self.client.get(f"/api/v1/weather/fields/{with_boundary['id']}").json()
        self.assertEqual((body["status"], body["location_basis"], len(body["days"])), ("ok", "boundary_centroid", 7))
        self.assertEqual(body["days"][1]["flags"][0]["code"], "heavy_rain")
        self.assertEqual(body["thresholds"]["heavy_rain_mm"], 64.5)
        body = self.client.get(f"/api/v1/weather/fields/{with_point['id']}").json()
        self.assertEqual((body["status"], body["location_basis"]), ("ok", "field_point"))
        self.assertEqual(body["days"][1]["flags"], [])
        for field in (bare, only_lat):
            body = self.client.get(f"/api/v1/weather/fields/{field['id']}").json()
            self.assertEqual((body["status"], body["reason"], body["days"]), ("not_configured", "no_location", []))

        # Adding a location later (PATCH lat/lon, as the UI offers) makes the forecast available.
        self.assertEqual(self.client.patch(f"/api/v1/fields/{bare['id']}", json={"latitude": 26.9, "longitude": 80.9}).status_code, 200)
        self.assertEqual(self.client.get(f"/api/v1/weather/fields/{bare['id']}").json()["status"], "ok")

        for bad in (lambda r: httpx.Response(503), lambda r: httpx.Response(200, text="not json"),
                    lambda r: httpx.Response(200, json=[1, 2]), lambda r: httpx.Response(200, json={"daily": {}})):
            weather_alerts.clear_cache()
            weather._transport = httpx.MockTransport(bad)
            body = self.client.get(f"/api/v1/weather/fields/{with_point['id']}").json()
            self.assertEqual((body["status"], body["days"]), ("unavailable", []))

        with patch("backend.app.api.v1.weather_alerts.settings.weather_provider", "acme-weather"):
            body = self.client.get(f"/api/v1/weather/fields/{with_point['id']}").json()
        self.assertEqual(body["status"], "provider_adapter_unavailable")

    # ---------- worker thresholds ----------
    def test_worker_pass_threshold_boundaries(self):
        farm = self.farm()
        cases = [
            ({"precipitation_sum": 64.4}, None, []),
            ({"precipitation_sum": 64.5}, None, [("heavy_rain", "warning")]),
            ({"precipitation_sum": 115.5}, None, [("heavy_rain", "warning")]),
            ({"precipitation_sum": 115.6}, None, [("very_heavy_rain", "severe")]),
            ({"precipitation_sum": 204.4}, None, [("very_heavy_rain", "severe")]),
            ({"precipitation_sum": 204.5}, None, [("extremely_heavy_rain", "extreme")]),
            ({"wind_gusts_10m_max": 49.9}, None, []),
            ({"wind_gusts_10m_max": 50.0}, None, [("high_wind", "warning")]),
            ({"temperature_2m_max": 39.9}, None, []),
            ({"temperature_2m_max": 40.0}, None, [("heat", "warning")]),
            ({"temperature_2m_max": 44.9}, None, [("heat", "warning")]),
            ({"temperature_2m_max": 45.0}, None, [("heat", "severe")]),
            ({"temperature_2m_min": 2.1}, None, []),
            ({"temperature_2m_min": 2.0}, None, [("cold_frost", "warning")]),
            ({"weather_code": 82}, None, []),
            ({"weather_code": 95}, None, [("thunderstorm_hail", "warning")]),
            ({"weather_code": 96}, None, [("thunderstorm_hail", "severe")]),
            ({"weather_code": 99}, None, [("thunderstorm_hail", "severe")]),
            ({"weather_code": 3}, [1, 95, 99, 2], [("thunderstorm_hail", "severe")]),
            ({"precipitation_sum": None, "wind_gusts_10m_max": None}, None, []),
        ]
        scenarios, fields = {}, []
        for index, (day1, hourly, expected) in enumerate(cases):
            lat = round(-40.0 - index * 0.2, 2)  # far from other tests' fields; one grid cell each
            fields.append((self.field(farm["id"], latitude=lat, longitude=-60.0), expected, day1))
            scenarios[lat] = (day1, hourly)
        self.open_meteo(scenarios)
        counts = weather_alerts.run_cycle(SessionLocal)
        self.assertEqual(counts["failed_calls"], 0)
        for field, expected, day1 in fields:
            self.assertEqual(self.my_alerts(field["id"]), expected, day1)
        alerts = self.client.get("/api/v1/weather/alerts").json()
        self.assertEqual(len(alerts), sum(len(e) for _f, e, _d in fields))
        self.assertEqual(len(self.my_weather_notifications()), len(alerts))
        tomorrow = (weather_alerts.today_ist() + timedelta(days=1)).isoformat()
        self.assertTrue(all(a["forecast_date"] == tomorrow and a["advice"] and a["rule"] for a in alerts))

    def test_dedupe_upgrade_dismiss_and_preference_off(self):
        farm = self.farm()
        field = self.field(farm["id"], latitude=-45.0, longitude=-61.0)
        self.open_meteo({-45.0: ({"precipitation_sum": 70.0}, None)})
        weather_alerts.run_cycle(SessionLocal)
        weather_alerts.run_cycle(SessionLocal)
        self.assertEqual(self.my_alerts(field["id"]), [("heavy_rain", "warning")])
        self.assertEqual(len(self.my_weather_notifications()), 1, "same forecast twice: one notification")

        alert_id = self.client.get("/api/v1/weather/alerts").json()[0]["id"]
        first = self.client.post(f"/api/v1/weather/alerts/{alert_id}/dismiss").json()
        again = self.client.post(f"/api/v1/weather/alerts/{alert_id}/dismiss").json()
        self.assertEqual(first["dismissed_at"], again["dismissed_at"], "dismiss is idempotent")
        self.assertEqual(self.client.get("/api/v1/weather/alerts").json(), [])
        weather_alerts.run_cycle(SessionLocal)
        self.assertEqual(self.client.get("/api/v1/weather/alerts").json(), [], "same severity stays dismissed")

        self.open_meteo({-45.0: ({"precipitation_sum": 210.0}, None)})
        weather_alerts.run_cycle(SessionLocal)
        active = self.client.get("/api/v1/weather/alerts").json()
        self.assertEqual([(a["id"], a["code"], a["severity"]) for a in active], [(alert_id, "extremely_heavy_rain", "extreme")])
        notes = self.my_weather_notifications()
        self.assertEqual(len(notes), 2)
        self.assertIn("extreme", notes[0]["title"])

        self.assertEqual(self.client.patch("/api/v1/users/me/preferences", json={"weather_alerts_enabled": False}).status_code, 200)
        other = self.field(farm["id"], latitude=-45.4, longitude=-61.0)
        self.open_meteo({-45.4: ({"temperature_2m_max": 46.0}, None)})
        weather_alerts.run_cycle(SessionLocal)
        self.assertEqual(self.my_alerts(other["id"]), [])
        self.assertEqual(len(self.my_weather_notifications()), 2, "preference off: no new notifications")
        body = self.client.get(f"/api/v1/weather/fields/{other['id']}").json()
        self.assertFalse(body["alerts_enabled"])
        self.assertEqual(body["days"][1]["flags"][0]["code"], "heat", "live flags still shown with alerts off")

    # ---------- crop record ----------
    def test_crop_cycle_all_new_fields_and_validation_edges(self):
        field = self.field(self.farm()["id"], area_hectares=0.57)
        full = {"sown_area_ha": 0.5985, "seed_quantity_kg": 0, "seed_source": "S" * 120, "seed_cost_inr": 0,
                "irrigation": "drip", "previous_crop": "P" * 100, "input_costs_inr": 999_999_999_999, "notes": "<img src=x onerror=alert(1)>" + "n" * 1900,
                "sowing_date": "2026-11-01", "expected_harvest_date": "2027-04-01"}
        created = self.cycle(field["id"], **full)
        for key in ("sown_area_ha", "seed_quantity_kg", "seed_source", "seed_cost_inr", "irrigation", "previous_crop", "input_costs_inr", "notes"):
            self.assertEqual(created[key], full[key], key)
        for irrigation in ("rainfed", "canal", "borewell", "sprinkler", "other"):
            self.cycle(field["id"], irrigation=irrigation)
        bad = [{"sown_area_ha": 0}, {"sown_area_ha": -1}, {"sown_area_ha": 0.5986}, {"seed_quantity_kg": -0.01},
               {"seed_cost_inr": -1}, {"input_costs_inr": 1e12}, {"seed_cost_inr": 999_999_999_999.5}, {"seed_source": "S" * 121}, {"previous_crop": "P" * 101},
               {"notes": "n" * 2001}, {"irrigation": "DRIP"}, {"irrigation": ""}, {"actual_yield_kg": 0},
               {"sown_area_ha": "abc"}, {"sowing_date": "2026-11-01", "actual_harvest_date": "2026-10-01"}]
        for body in bad:
            self.cycle(field["id"], expect=422, **body)
        self.cycle(field["id"], status="HARVESTED", actual_yield_kg=0)

        path = f"/api/v1/fields/{field['id']}/crop-cycles/{created['id']}"
        edit = self.client.patch(path, json={"seed_source": None, "notes": "  ", "irrigation": "canal", "actual_harvest_date": "2027-04-02",
                                             "actual_yield_kg": 1234.5})
        self.assertEqual(edit.status_code, 200, edit.text)
        self.assertEqual((edit.json()["seed_source"], edit.json()["notes"], edit.json()["actual_yield_kg"]), (None, None, 1234.5))
        self.assertEqual(self.client.patch(path, json={"crop_name": None}).status_code, 422)
        self.assertEqual(self.client.patch(path, json={"actual_harvest_date": None}).status_code, 422, "yield without harvest")
        listed = self.client.get(f"/api/v1/fields/{field['id']}/crop-cycles").json()
        self.assertTrue(all(len({"sown_area_ha", "seed_quantity_kg", "seed_source", "seed_cost_inr", "irrigation", "previous_crop",
                                 "input_costs_inr", "actual_yield_kg", "notes"} - set(c)) == 0 for c in listed))

    # ---------- estimates ----------
    def test_wheat_estimate_with_shipped_reference_msp_and_costs(self):
        field = self.field(self.farm()["id"], area_hectares=2.0)
        cycle = self.cycle(field["id"], sown_area_ha=1.5)
        body = self.estimate(cycle["id"])
        y, price, income = body["yield"], body["price"], body["income"]
        self.assertEqual((y["available"], y["level"], y["basis"], y["unit"]), (True, "all_india", "official_reference", "kg"))
        self.assertEqual(body["area"], {"value_ha": 1.5, "basis": "sown_area"})
        for key in ("low", "typical", "high"):
            self.assertAlmostEqual(y[key], y["per_ha"][key] * 1.5, delta=0.11)
        self.assertLessEqual(y["low"], y["typical"])
        self.assertLessEqual(y["typical"], y["high"])
        self.assertEqual((price["basis"], price["mandi_status"], price["msp"]["marketing_season"]), ("msp", "no_api_key", "RMS 2027-28"))
        for key in ("low", "typical", "high"):
            self.assertEqual(income["gross"][key], round(y[key] / 100 * price["rs_per_quintal"]))
        self.assertIsNone(income["net"])
        self.assertTrue(price["source_url"].startswith("https://"))
        self.assertTrue(y["source_url"].startswith("https://"))
        self.assertEqual(len(body["disclaimers"]), 4)

        self.client.patch(f"/api/v1/fields/{field['id']}/crop-cycles/{cycle['id']}", json={"seed_cost_inr": 2500.5, "input_costs_inr": 10000})
        income = self.estimate(cycle["id"])["income"]
        self.assertEqual(income["costs"]["total"], 12500.5)
        for key in ("low", "typical", "high"):
            self.assertEqual(income["net"][key], round(income["gross"][key] - 12500.5))

    def test_rice_estimate_uses_paddy_msp_and_carries_unit_caveat(self):
        cycle = self.cycle(self.field(self.farm()["id"], area_hectares=1.0)["id"], crop_name="Rice", season="Kharif 2026")
        body = self.estimate(cycle["id"])
        y = body["yield"]
        self.assertEqual((y["reference_season"], y["official_per_ha"]["median"]), ("Kharif", round(2553 / 0.67, 1)))
        self.assertEqual((y["product"], y["official_product"]), ("paddy", "milled rice"))
        conversion = y["conversion"]
        self.assertEqual((conversion["from"], conversion["to"], conversion["factor"]), ("milled rice", "paddy", 0.67))
        self.assertIn("out-turn ratio", conversion["basis"])
        self.assertTrue(conversion["source"].startswith("https://cag.gov.in/"))
        self.assertEqual(conversion["published_per_ha"]["median"], 2553.0, "the published milled-rice value stays traceable")
        self.assertEqual((body["price"]["msp"]["official_crop"], body["price"]["rs_per_quintal"]), ("Paddy", 2441.0))
        self.assertEqual(body["income"]["gross"]["typical"], round(y["typical"] / 100 * 2441))
        self.assertEqual(len(body["disclaimers"]), 5)
        self.assertIn("converted here to paddy", body["disclaimers"][-1])
        self.assertNotIn("understated", " ".join(body["disclaimers"]))

    def test_bug_rice_income_should_use_paddy_equivalent_yield(self):
        """REVIEW Q-01 (fixed): official milled-rice yields are converted to paddy before pricing.

        CAG Report No. 31 of 2015 cites the GoI out-turn ratio of 67 % (raw rice from paddy, Gokak Committee).
        """
        cycle = self.cycle(self.field(self.farm()["id"], area_hectares=1.0)["id"], crop_name="Rice", season="Kharif 2026")
        body = self.estimate(cycle["id"])
        self.assertAlmostEqual(body["income"]["gross"]["typical"], 2553 / 0.67 / 100 * 2441, delta=50)
        for key, rice in (("low", 2417), ("typical", 2553), ("high", 2622)):
            self.assertAlmostEqual(body["yield"]["per_ha"][key], rice / 0.67, delta=0.1, msg=key)
            self.assertAlmostEqual(body["income"]["gross"][key], rice / 0.67 / 100 * 2441, delta=50, msg=key)

    def test_rice_past_paddy_yields_are_not_converted_and_range_is_all_paddy(self):
        """REVIEW Q-02 (fixed): farmer paddy yields stay as recorded; the official low/high are paddy-equivalent too."""
        field = self.field(self.farm()["id"], area_hectares=1.0)
        for season, kg in (("Kharif 2024", 4000), ("Kharif 2025", 4200)):
            self.cycle(field["id"], crop_name="Rice", season=season, status="HARVESTED", actual_yield_kg=kg)
        current = self.cycle(field["id"], crop_name="Rice", season="Kharif 2026")
        body = self.estimate(current["id"])
        y = body["yield"]
        self.assertEqual((y["basis"], y["product"]), ("your_past_yield", "paddy"))
        self.assertEqual(body["past_yield"]["median_kg_per_ha"], 4100.0)
        self.assertEqual((y["low"], y["typical"], y["high"]), (round(2417 / 0.67, 1), 4100.0, 4100.0))
        self.assertEqual(y["official_per_ha"]["high"], round(2622 / 0.67, 1))

    def test_cotton_lint_reference_with_kapas_price_has_no_income(self):
        """REVIEW Q-06: official cotton yields are lint; MSP/mandi prices are kapas; no verified conversion."""
        self.yields([{"crop": "Cotton", "season": "Kharif", "yield_low_kg_ha": 400, "yield_median_kg_ha": 450, "yield_high_kg_ha": 500}])
        field = self.field(self.farm()["id"], area_hectares=1.0)
        cycle = self.cycle(field["id"], crop_name="Cotton", season="Kharif 2026", seed_cost_inr=1000)
        body = self.estimate(cycle["id"])
        self.assertTrue(body["yield"]["available"])
        self.assertEqual((body["yield"]["product"], body["yield"]["official_product"], body["yield"]["conversion"]), ("lint", "lint", None))
        self.assertTrue(body["price"]["available"])
        self.assertEqual(body["price"]["rs_per_quintal"], 8267.0, "kapas MSP is still returned")
        income = body["income"]
        self.assertEqual((income["available"], income["gross"], income["net"], income["at_msp"], income["reason"]),
                         (False, None, None, None, "unit_mismatch"))
        self.assertIn("cotton yield statistics are for lint; the price is for kapas", income["message"].lower())
        self.assertIn("no verified conversion", income["message"])
        self.assertIn("lint", body["disclaimers"][-1])

        # With two recorded kapas harvests, the range uses only the farmer's kapas yields, so income is comparable.
        for season, kg in (("Kharif 2024", 1500), ("Kharif 2025", 1700)):
            self.cycle(field["id"], crop_name="Cotton", season=season, status="HARVESTED", actual_yield_kg=kg)
        body = self.estimate(cycle["id"])
        y = body["yield"]
        self.assertEqual((y["basis"], y["product"], y["official_product"]), ("your_past_yield", None, "lint"))
        self.assertEqual((y["low"], y["typical"], y["high"]), (1500.0, 1600.0, 1700.0))
        self.assertEqual(y["official_per_ha"]["median"], 450.0)
        self.assertTrue(body["income"]["available"])
        self.assertEqual(body["income"]["gross"]["typical"], round(16 * 8267))

    def test_basmati_variety_says_msp_is_for_common_paddy(self):
        """REVIEW Q-07: no MSP is notified for Basmati; the Common paddy MSP is labelled, no number is invented."""
        field = self.field(self.farm()["id"], area_hectares=1.0)
        basmati = self.estimate(self.cycle(field["id"], crop_name="Rice", season="Kharif 2026", variety="Pusa Basmati 1121")["id"])
        msp = basmati["price"]["msp"]
        self.assertEqual((msp["variety"], msp["rs_per_quintal"]), ("Common", 2441.0))
        self.assertIn("No MSP is notified for Basmati", msp["variety_note"])
        self.assertIn("Common paddy", msp["variety_note"])
        self.assertIn("usually sells above MSP", basmati["price"]["message"])
        common = self.estimate(self.cycle(field["id"], crop_name="Rice", season="Kharif 2026", variety="PR 126")["id"])
        self.assertIsNone(common["price"]["msp"]["variety_note"])

    def test_alerts_of_archived_fields_and_farms_leave_active_lists(self):
        """REVIEW Q-08."""
        farm = self.farm()
        field = self.field(farm["id"], latitude=-47.0, longitude=-62.0)
        other_farm = self.farm()
        other = self.field(other_farm["id"], latitude=-47.4, longitude=-62.0)
        self.open_meteo({-47.0: ({"precipitation_sum": 70.0}, None), -47.4: ({"precipitation_sum": 70.0}, None)})
        weather_alerts.run_cycle(SessionLocal)
        active = lambda: sorted(a["field_id"] for a in self.client.get("/api/v1/weather/alerts").json())  # noqa: E731
        self.assertEqual(active(), sorted([field["id"], other["id"]]))
        self.assertEqual(self.client.patch(f"/api/v1/fields/{field['id']}", json={"archived": True}).status_code, 200)
        self.assertEqual(active(), [other["id"]])
        self.assertEqual(self.client.patch(f"/api/v1/farms/{other_farm['id']}", json={"archived": True}).status_code, 200)
        self.assertEqual(active(), [])
        history = self.client.get("/api/v1/weather/alerts?active=false").json()
        self.assertEqual(len(history), 2, "history still lists them")
        self.client.patch(f"/api/v1/fields/{field['id']}", json={"archived": False})
        self.assertEqual(active(), [field["id"]])

    def test_crop_without_reference_or_msp_and_with_two_past_harvests(self):
        field = self.field(self.farm()["id"], area_hectares=1.0)
        tomato = self.cycle(field["id"], crop_name="Tomato", season="Rabi 2026")
        body = self.estimate(tomato["id"])
        self.assertFalse(body["yield"]["available"])
        self.assertFalse(body["income"]["available"])
        self.assertIsNone(body["price"]["msp"])
        self.assertEqual(body["price"]["mandi_status"], "no_api_key")

        for season, kg in (("Rabi 2024", 30000), ("Rabi 2025", 34000)):
            self.cycle(field["id"], crop_name="Tomato", season=season, status="HARVESTED", actual_yield_kg=kg)
        body = self.estimate(tomato["id"])
        y = body["yield"]
        self.assertEqual((y["available"], y["basis"], y["level"]), (True, "your_past_yield", None))
        self.assertEqual((y["low"], y["typical"], y["high"]), (30000.0, 32000.0, 34000.0))
        self.assertFalse(body["price"]["available"])
        self.assertIn("No price data available", body["income"]["message"])

        self.yields([{"crop": "Potato", "season": "Total", "yield_low_kg_ha": 20000, "yield_median_kg_ha": 22000, "yield_high_kg_ha": 24000}])
        potato = self.estimate(self.cycle(field["id"], crop_name="Potato", season="Rabi 2026")["id"])
        self.assertTrue(potato["yield"]["available"])
        self.assertFalse(potato["price"]["available"])
        self.assertIsNone(potato["income"]["gross"])

    def test_mandi_success_no_key_and_api_errors(self):
        field = self.field(self.farm()["id"], area_hectares=1.0)
        cycle = self.cycle(field["id"], seed_cost_inr=5000)
        os.environ["DATA_GOV_IN_API_KEY"] = "qa-key"
        district = self.district

        def ok(request):
            return httpx.Response(200, json={"records": [
                {"State": "Punjab", "District": district, "Market": "Khanna", "Commodity": "Wheat", "Variety": "Dara",
                 "Arrival_Date": "02/12/2026", "Min_Price": "2400", "Max_Price": "2600", "Modal_Price": "2500"},
                {"state": "Punjab", "district": district, "market": "Bad", "commodity": "Wheat", "arrival_date": "02/12/2026",
                 "min_price": "3000", "max_price": "2000", "modal_price": "2500"},
                {"state": "Punjab", "district": district, "market": "<script>x</script>", "commodity": "Wheat", "arrival_date": "01/12/2026",
                 "min_price": "2500", "max_price": "2700", "modal_price": "2600"}]})

        market_prices._transport = httpx.MockTransport(ok)
        body = self.estimate(cycle["id"])
        price = body["price"]
        self.assertEqual((price["mandi_status"], price["basis"], price["scope"]), ("ok", "mandi", "district"))
        self.assertEqual(price["rs_per_quintal"], 2550.0)
        self.assertEqual({m["market"] for m in price["markets"]}, {"Khanna", "<script>x</script>"}, "inverted min/max row dropped")
        self.assertEqual(body["income"]["gross"]["typical"], round(body["yield"]["typical"] / 100 * 2550.0))
        self.assertEqual(body["income"]["at_msp"]["typical"], round(body["yield"]["typical"] / 100 * price["msp"]["rs_per_quintal"]))
        self.assertEqual(body["income"]["net"]["typical"], body["income"]["gross"]["typical"] - 5000)

        os.environ["DATA_GOV_IN_API_KEY"] = ""
        self.assertEqual(self.estimate(cycle["id"])["price"]["mandi_status"], "no_api_key")

        os.environ["DATA_GOV_IN_API_KEY"] = "qa-key"
        for failure in (lambda r: httpx.Response(403, json={"error": "Invalid key"}), lambda r: httpx.Response(200, text="<html>"),
                        lambda r: httpx.Response(200, json={"records": "nope"})):
            market_prices.clear_failure_backoff()
            market_prices._transport = httpx.MockTransport(failure)
            fresh = self.cycle(self.field(self.farm(district=f"D{uuid4().hex[:6]}")["id"], area_hectares=1.0)["id"])
            price = self.estimate(fresh["id"])["price"]
            self.assertEqual((price["mandi_status"], price["basis"]), ("unavailable", "msp"))
            self.assertIn("could not be reached", price["message"])

        def timeout(request):
            raise httpx.ReadTimeout("slow")

        market_prices.clear_failure_backoff()
        market_prices._transport = httpx.MockTransport(timeout)
        fresh = self.cycle(self.field(self.farm(district=f"D{uuid4().hex[:6]}")["id"], area_hectares=1.0)["id"], crop_name="Onion")
        body = self.estimate(fresh["id"])
        self.assertEqual((body["price"]["mandi_status"], body["price"]["available"]), ("unavailable", False))
        self.assertIn("No price data available", body["price"]["message"])


if __name__ == "__main__":
    unittest.main()
