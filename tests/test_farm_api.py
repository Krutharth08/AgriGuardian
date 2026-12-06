"""Farm planning API + worker tests against real PostgreSQL/PostGIS (docs/farm_planning/SPEC.md).

Covers: weather alert job (rules, dedupe, severity upgrade, batching, failures never alert,
preference off), weather/estimate ownership, crop-cycle validation, estimate fallbacks
(district -> state -> all-India, no data, no price), MSP vs mandi, net income only with costs,
past yields, Agmarknet caching. Open-Meteo and data.gov.in are mocked; nothing goes online.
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

if DB_TESTS_ENABLED:
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.main import app
    from backend.app.services import market_prices, weather, weather_alerts
    from database.models import MarketPriceCache, User, UserNotification, WeatherAlert
    from database.session import SessionLocal

YIELD_FIELDS = ["state", "district", "crop", "season", "years", "n_years", "yield_low_kg_ha", "yield_median_kg_ha",
                "yield_high_kg_ha", "statistic", "level", "source", "source_url", "verification", "retrieved_on"]


def forecast(start, rain=0.0, gust=10.0, tmax=30.0, tmin=15.0, code=1, rain_day=1):
    """7-day Open-Meteo-like record; the rule-triggering values are on day `rain_day`."""
    dates = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    pick = lambda value, calm: [value if i == rain_day else calm for i in range(7)]  # noqa: E731
    return {
        "ok": True, "fetched_at": datetime.now(timezone.utc).isoformat(), "source": "open-meteo",
        "daily": {"time": dates, "weather_code": pick(code, 1), "temperature_2m_max": pick(tmax, 30.0),
                  "temperature_2m_min": pick(tmin, 15.0), "precipitation_sum": pick(rain, 0.0),
                  "precipitation_probability_max": [50] * 7, "wind_gusts_10m_max": pick(gust, 10.0)},
        "hourly": {"time": [], "weather_code": []},
    }


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class FarmPlanningApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.client = TestClient(app)
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        cls.tmp.cleanup()

    def setUp(self):
        now = datetime.now(timezone.utc)
        self.owner, self.other = uuid4(), uuid4()
        with SessionLocal() as db:
            db.add_all([User(id=uid, email=f"{uid}@example.test", role="farmer", language="en", created_at=now, updated_at=now)
                        for uid in (self.owner, self.other)])
            db.commit()
        self.district = f"Dist{uuid4().hex[:8]}"  # unique so the 24 h price cache never leaks between runs
        self.act_as(self.owner)
        weather_alerts.clear_cache()
        self.env = patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "", "AGRIGUARDIAN_YIELD_REFERENCE": self.yields_csv([])})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        weather._transport = None
        market_prices._transport = None
        weather_alerts.clear_cache()
        app.dependency_overrides.pop(get_current_user, None)

    # ---------- helpers ----------
    def act_as(self, user_id):
        principal = AuthenticatedUser(user_id, f"{user_id}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal

    def yields_csv(self, rows) -> str:
        path = Path(self.tmp.name) / f"yields_{uuid4().hex}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=YIELD_FIELDS)
            writer.writeheader()
            base = {"years": "2016-17 to 2020-21", "n_years": 5, "statistic": "min/median/max of yearly yields",
                    "source": "test source", "source_url": "https://example.test/src", "verification": "test", "retrieved_on": "2026-12-03"}
            for row in rows:
                writer.writerow({**base, **row})
        return str(path)

    def use_yields(self, rows):
        os.environ["AGRIGUARDIAN_YIELD_REFERENCE"] = self.yields_csv(rows)

    def make_farm(self, **overrides):
        body = {"name": "Farm", "owner_name": "Owner", "state": "Punjab", "district": self.district, **overrides}
        response = self.client.post("/api/v1/farms", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def make_field(self, farm_id, **overrides):
        body = {"farm_id": farm_id, "name": "Plot", "area_hectares": 2.0, **overrides}
        response = self.client.post("/api/v1/fields", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def make_cycle(self, field_id, expect=201, **overrides):
        body = {"crop_name": "Wheat", "growth_stage": "sowing", "season": "Rabi 2026", **overrides}
        response = self.client.post(f"/api/v1/fields/{field_id}/crop-cycles", json=body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def estimate(self, cycle_id, expect=200):
        response = self.client.get(f"/api/v1/crop-cycles/{cycle_id}/estimate")
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def run_alerts(self, fetch):
        return weather_alerts.run_cycle(SessionLocal, fetch=fetch)

    def alerts_for(self, field_id):
        with SessionLocal() as db:
            return db.scalars(select(WeatherAlert).where(WeatherAlert.field_id == UUID(field_id))).all()

    def notifications(self, user_id):
        with SessionLocal() as db:
            return db.scalars(select(UserNotification).where(UserNotification.owner_id == user_id,
                                                             UserNotification.notification_type == "weather_alert")).all()

    # ---------- weather alert job ----------
    def test_alert_cycle_batches_dedupes_upgrades_and_respects_preference(self):
        today = weather_alerts.today_ist()
        farm = self.make_farm()
        near_a = self.make_field(farm["id"], latitude=29.4012, longitude=76.1111)
        near_b = self.make_field(farm["id"], latitude=29.4099, longitude=76.1050)  # same 0.05 degree cell
        no_location = self.make_field(farm["id"])
        self.act_as(self.other)
        other_field = self.make_field(self.make_farm()["id"], latitude=29.4012, longitude=76.1111)
        self.client.patch("/api/v1/users/me/preferences", json={"weather_alerts_enabled": False})
        self.act_as(self.owner)

        calls = []

        def fetch(lat, lon, rain=70.0):
            calls.append((lat, lon))
            return forecast(today, rain=rain)

        counts = self.run_alerts(fetch)
        cell = weather_alerts.grid_point(29.4012, 76.1111)
        self.assertEqual(calls.count(cell), 1, "two fields in one cell must share one forecast call")
        self.assertGreaterEqual(counts["fields"], 2)
        for field in (near_a, near_b):
            alerts = self.alerts_for(field["id"])
            self.assertEqual([(a.code, a.severity) for a in alerts], [("heavy_rain", "warning")])
            self.assertEqual(alerts[0].forecast_date, today + timedelta(days=1))
            self.assertIn("64.5", alerts[0].rule)
            self.assertEqual(alerts[0].value, 70.0)
        self.assertEqual(self.alerts_for(no_location["id"]), [])
        self.assertEqual(self.alerts_for(other_field["id"]), [], "alerts off for that user")
        self.assertEqual(len(self.notifications(self.owner)), 2)

        # Same forecast again: deduped, no new notifications.
        self.run_alerts(fetch)
        self.assertEqual(len(self.alerts_for(near_a["id"])), 1)
        self.assertEqual(len(self.notifications(self.owner)), 2)

        # Dismiss one, then the forecast worsens: one upgraded row per field, re-opened and notified again.
        alert_id = str(self.alerts_for(near_a["id"])[0].id)
        self.assertEqual(self.client.post(f"/api/v1/weather/alerts/{alert_id}/dismiss").status_code, 200)
        self.run_alerts(lambda lat, lon: fetch(lat, lon, rain=130.0))
        alerts = self.alerts_for(near_a["id"])
        self.assertEqual([(a.code, a.severity, a.notify_count) for a in alerts], [("very_heavy_rain", "severe", 2)])
        self.assertIsNone(alerts[0].dismissed_at)
        self.assertEqual(len(self.notifications(self.owner)), 4)

        # A weaker forecast later never downgrades or re-notifies.
        self.run_alerts(fetch)
        self.assertEqual(self.alerts_for(near_a["id"])[0].code, "very_heavy_rain")
        self.assertEqual(len(self.notifications(self.owner)), 4)

    def test_fetch_failures_never_create_alerts_and_stop_early(self):
        farm = self.make_farm()
        field = self.make_field(farm["id"], latitude=12.9716, longitude=77.5946)
        calls = []

        def failing(lat, lon):
            calls.append((lat, lon))
            return {"ok": False, "error": "HTTP 500"}

        counts = self.run_alerts(failing)
        self.assertEqual(self.alerts_for(field["id"]), [])
        self.assertEqual(self.notifications(self.owner), [])
        self.assertGreaterEqual(counts["failed_calls"], 1)
        self.assertLessEqual(len(calls), weather_alerts.MAX_CONSECUTIVE_FAILURES)

    def test_boundary_centroid_is_used_for_location(self):
        farm = self.make_farm()
        square = {"type": "Polygon", "coordinates": [[[75.1, 30.2], [75.11, 30.2], [75.11, 30.21], [75.1, 30.21], [75.1, 30.2]]]}
        field = self.make_field(farm["id"], boundary=square, area_hectares=None)
        seen = []
        today = weather_alerts.today_ist()
        self.run_alerts(lambda lat, lon: seen.append((lat, lon)) or forecast(today, gust=60))
        self.assertIn(weather_alerts.grid_point(30.205, 75.105), seen)
        self.assertEqual([a.code for a in self.alerts_for(field["id"])], ["high_wind"])

    # ---------- weather API ----------
    def test_field_weather_endpoint_states_and_ownership(self):
        farm = self.make_farm()
        located = self.make_field(farm["id"], latitude=26.85, longitude=80.95)
        unlocated = self.make_field(farm["id"])
        today = weather_alerts.today_ist()
        payload = forecast(today, rain=80.0)
        weather._transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"daily": payload["daily"], "hourly": payload["hourly"]}))

        body = self.client.get(f"/api/v1/weather/fields/{located['id']}").json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["location_basis"], "field_point")
        self.assertEqual(len(body["days"]), 7)
        self.assertEqual(body["days"][1]["flags"][0]["code"], "heavy_rain")
        self.assertEqual(body["observations"], [])

        body = self.client.get(f"/api/v1/weather/fields/{unlocated['id']}").json()
        self.assertEqual((body["status"], body["reason"]), ("not_configured", "no_location"))

        weather_alerts.clear_cache()
        weather._transport = httpx.MockTransport(lambda request: httpx.Response(503))
        body = self.client.get(f"/api/v1/weather/fields/{located['id']}").json()
        self.assertEqual((body["status"], body["days"]), ("unavailable", []))

        self.act_as(self.other)
        self.assertEqual(self.client.get(f"/api/v1/weather/fields/{located['id']}").status_code, 404)

    def test_alert_list_dismiss_and_ownership(self):
        farm = self.make_farm()
        field = self.make_field(farm["id"], latitude=22.57, longitude=88.36)
        today = weather_alerts.today_ist()
        self.run_alerts(lambda lat, lon: forecast(today, tmax=46.0))
        listed = self.client.get("/api/v1/weather/alerts").json()
        mine = [a for a in listed if a["field_id"] == field["id"]]
        self.assertEqual([(a["code"], a["severity"]) for a in mine], [("heat", "severe")])
        self.assertEqual(mine[0]["field_name"], "Plot")
        alert_id = mine[0]["id"]

        self.act_as(self.other)
        self.assertEqual(self.client.get("/api/v1/weather/alerts").json(), [])
        self.assertEqual(self.client.post(f"/api/v1/weather/alerts/{alert_id}/dismiss").status_code, 404)
        self.act_as(self.owner)
        dismissed = self.client.post(f"/api/v1/weather/alerts/{alert_id}/dismiss").json()
        self.assertIsNotNone(dismissed["dismissed_at"])
        self.assertNotIn(alert_id, [a["id"] for a in self.client.get("/api/v1/weather/alerts").json()])
        self.assertIn(alert_id, [a["id"] for a in self.client.get("/api/v1/weather/alerts?active=false").json()])

    def test_preferences_default_on_and_toggle(self):
        self.assertEqual(self.client.get("/api/v1/users/me/preferences").json(), {"weather_alerts_enabled": True})
        self.assertEqual(self.client.patch("/api/v1/users/me/preferences", json={"weather_alerts_enabled": False}).json(),
                         {"weather_alerts_enabled": False})
        self.assertEqual(self.client.get("/api/v1/users/me/preferences").json(), {"weather_alerts_enabled": False})
        self.assertEqual(self.client.patch("/api/v1/users/me/preferences", json={"unknown": 1}).status_code, 422)

    # ---------- crop record validation ----------
    def test_crop_cycle_details_validation(self):
        field = self.make_field(self.make_farm()["id"], area_hectares=2.0)
        ok = self.make_cycle(field["id"], sown_area_ha=2.1, seed_quantity_kg=100, seed_source="  ", irrigation="canal",
                             previous_crop="Rice", seed_cost_inr=3000, input_costs_inr=12000, notes="Line sown")
        self.assertEqual((ok["sown_area_ha"], ok["seed_source"], ok["irrigation"]), (2.1, None, "canal"))
        too_big = self.make_cycle(field["id"], expect=422, sown_area_ha=2.11)
        self.assertIn("field area", too_big["detail"])
        self.make_cycle(field["id"], expect=422, irrigation="flood")
        self.make_cycle(field["id"], expect=422, seed_quantity_kg=-1)
        early = self.make_cycle(field["id"], expect=422, actual_yield_kg=5000)
        self.assertIn("after harvest", early["detail"])
        self.make_cycle(field["id"], status="HARVESTED", actual_yield_kg=5000)
        self.make_cycle(field["id"], sowing_date="2026-11-01", actual_harvest_date="2027-04-10", actual_yield_kg=5000)

        path = f"/api/v1/fields/{field['id']}/crop-cycles/{ok['id']}"
        self.assertEqual(self.client.patch(path, json={"actual_yield_kg": 4000}).status_code, 422)
        patched = self.client.patch(path, json={"status": "HARVESTED", "actual_yield_kg": 4000})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["actual_yield_kg"], 4000)
        self.assertEqual(self.client.patch(path, json={"status": "ACTIVE"}).status_code, 422, "yield needs a harvested cycle")
        self.assertEqual(self.client.patch(path, json={"sown_area_ha": 5}).status_code, 422)

    # ---------- estimates ----------
    def test_estimate_ownership(self):
        cycle = self.make_cycle(self.make_field(self.make_farm()["id"])["id"])
        self.act_as(self.other)
        self.estimate(cycle["id"], expect=404)
        self.estimate(uuid4(), expect=404)

    def test_yield_level_fallbacks_and_no_data(self):
        rows = [
            {"state": "Punjab", "district": self.district, "crop": "Wheat", "season": "Rabi", "level": "district",
             "yield_low_kg_ha": 4000, "yield_median_kg_ha": 4500, "yield_high_kg_ha": 5000},
            {"state": "Punjab", "district": "", "crop": "Wheat", "season": "Rabi", "level": "state",
             "yield_low_kg_ha": 3000, "yield_median_kg_ha": 3500, "yield_high_kg_ha": 4000},
            {"state": "All India", "district": "", "crop": "Wheat", "season": "Rabi", "level": "all_india",
             "yield_low_kg_ha": 2000, "yield_median_kg_ha": 2500, "yield_high_kg_ha": 3000},
        ]
        self.use_yields(rows)
        district_cycle = self.make_cycle(self.make_field(self.make_farm()["id"])["id"], sown_area_ha=2.0)
        body = self.estimate(district_cycle["id"])
        self.assertEqual(body["yield"]["level"], "district")
        self.assertEqual((body["yield"]["low"], body["yield"]["typical"], body["yield"]["high"]), (8000, 9000, 10000))
        self.assertEqual(body["area"], {"value_ha": 2.0, "basis": "sown_area"})

        state_cycle = self.make_cycle(self.make_field(self.make_farm(district="Elsewhere")["id"], area_hectares=1.0)["id"])
        body = self.estimate(state_cycle["id"])
        self.assertEqual((body["yield"]["level"], body["yield"]["typical"]), ("state", 3500))
        self.assertEqual(body["area"]["basis"], "field_area")

        india_cycle = self.make_cycle(self.make_field(self.make_farm(state="Kerala")["id"], area_hectares=1.0)["id"])
        self.assertEqual(self.estimate(india_cycle["id"])["yield"]["level"], "all_india")

        self.use_yields([])
        body = self.estimate(india_cycle["id"])
        self.assertFalse(body["yield"]["available"])
        self.assertIn("No official yield reference", body["yield"]["message"])
        self.assertFalse(body["income"]["available"])
        self.assertIsNone(body["income"]["gross"])

    def test_msp_fallback_no_price_and_net_only_with_costs(self):
        self.use_yields([{"state": "All India", "district": "", "crop": c, "season": "Total", "level": "all_india",
                          "yield_low_kg_ha": 1000, "yield_median_kg_ha": 2000, "yield_high_kg_ha": 3000} for c in ("Wheat", "Tomato")])
        field = self.make_field(self.make_farm()["id"], area_hectares=1.0)
        wheat = self.make_cycle(field["id"])
        body = self.estimate(wheat["id"])
        self.assertEqual(body["price"]["mandi_status"], "no_api_key")
        self.assertEqual(body["price"]["basis"], "msp")
        self.assertIn("no data.gov.in API key", body["price"]["message"])
        msp = body["price"]["rs_per_quintal"]
        self.assertEqual(body["price"]["msp"]["marketing_season"], "RMS 2027-28")
        self.assertEqual(body["income"]["gross"], {"low": 10 * msp, "typical": 20 * msp, "high": 30 * msp})
        self.assertIsNone(body["income"]["costs"])
        self.assertIsNone(body["income"]["net"])

        self.client.patch(f"/api/v1/fields/{field['id']}/crop-cycles/{wheat['id']}", json={"seed_cost_inr": 1000})
        body = self.estimate(wheat["id"])
        self.assertEqual(body["income"]["costs"]["total"], 1000)
        self.assertEqual(body["income"]["net"]["typical"], 20 * msp - 1000)

        tomato = self.make_cycle(field["id"], crop_name="Tomato", season="Rabi 2026")
        body = self.estimate(tomato["id"])
        self.assertTrue(body["yield"]["available"])
        self.assertFalse(body["price"]["available"])
        self.assertIn("No price data available", body["price"]["message"])
        self.assertFalse(body["income"]["available"])
        self.assertIsNone(body["income"]["gross"])
        self.assertIn("No price data available", body["income"]["message"])

    def test_mandi_price_with_msp_comparison_and_24h_cache(self):
        self.use_yields([{"state": "All India", "district": "", "crop": "Wheat", "season": "Rabi", "level": "all_india",
                          "yield_low_kg_ha": 3000, "yield_median_kg_ha": 3500, "yield_high_kg_ha": 4000}])
        os.environ["DATA_GOV_IN_API_KEY"] = "test-key"
        calls = []

        def handler(request):
            calls.append(dict(request.url.params))
            return httpx.Response(200, json={"records": [
                {"state": "Punjab", "district": self.district, "market": "Khanna", "commodity": "Wheat", "variety": "Dara",
                 "arrival_date": "02/12/2026", "min_price": "2500", "max_price": "2800", "modal_price": "2700"},
                {"state": "Punjab", "district": self.district, "market": "Doraha", "commodity": "Wheat", "variety": "Dara",
                 "arrival_date": "01/12/2026", "min_price": "2450", "max_price": "2750", "modal_price": "2650"},
                {"state": "Punjab", "district": self.district, "market": "Khanna", "commodity": "Potato", "variety": "Other",
                 "arrival_date": "02/12/2026", "min_price": "800", "max_price": "1000", "modal_price": "900"},
            ]})

        market_prices._transport = httpx.MockTransport(handler)
        cycle = self.make_cycle(self.make_field(self.make_farm()["id"], area_hectares=1.0)["id"])
        body = self.estimate(cycle["id"])
        price = body["price"]
        self.assertEqual((price["basis"], price["scope"], price["rs_per_quintal"]), ("mandi", "district", 2675.0))
        self.assertEqual({m["market"] for m in price["markets"]}, {"Khanna", "Doraha"})
        self.assertEqual((price["date_from"], price["date_to"]), ("2026-12-01", "2026-12-02"))
        self.assertEqual(body["income"]["basis"], "mandi_modal")
        self.assertEqual(body["income"]["gross"]["typical"], round(35 * 2675.0))
        self.assertIsNotNone(body["income"]["at_msp"], "MSP is shown separately when both exist")
        self.assertEqual(body["income"]["at_msp"]["typical"], 35 * price["msp"]["rs_per_quintal"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["filters[district]"], self.district)

        self.estimate(cycle["id"])
        self.assertEqual(len(calls), 1, "second estimate must use the 24 h cache")

    def test_mandi_falls_back_to_state_then_msp_when_unavailable(self):
        os.environ["DATA_GOV_IN_API_KEY"] = "test-key"
        state = f"State{uuid4().hex[:6]}"  # unique: nothing cached for it yet

        def handler(request):
            if "filters[district]" in request.url.params:
                return httpx.Response(200, json={"records": []})
            return httpx.Response(200, json={"records": [
                {"state": state, "district": "Other", "market": "Far", "commodity": "Wheat", "arrival_date": "02/12/2026",
                 "min_price": "2500", "max_price": "2700", "modal_price": "2600"},
                {"state": "Elsewhere", "district": "Other", "market": "Wrong", "commodity": "Wheat", "arrival_date": "02/12/2026",
                 "min_price": "100", "max_price": "300", "modal_price": "200"}]})

        market_prices._transport = httpx.MockTransport(handler)
        cycle = self.make_cycle(self.make_field(self.make_farm(state=state)["id"])["id"])
        price = self.estimate(cycle["id"])["price"]
        self.assertEqual((price["basis"], price["scope"], price["rs_per_quintal"]), ("mandi", "state", 2600.0))
        self.assertIn("state mandis", price["message"])
        self.assertEqual([m["market"] for m in price["markets"]], ["Far"], "records from another state are dropped")

        market_prices._transport = httpx.MockTransport(lambda request: httpx.Response(500))
        down_state = f"S{uuid4().hex[:6]}"
        cycle = self.make_cycle(self.make_field(self.make_farm(state=down_state)["id"])["id"])
        price = self.estimate(cycle["id"])["price"]
        self.assertEqual((price["mandi_status"], price["basis"]), ("unavailable", "msp"))
        with SessionLocal() as db:
            self.assertIsNone(db.scalar(select(MarketPriceCache).where(MarketPriceCache.state == down_state)), "failures are not cached")
            self.assertIsNotNone(db.scalar(select(MarketPriceCache).where(MarketPriceCache.state == state)))

    def test_past_yield_used_as_typical_only_with_two_seasons(self):
        self.use_yields([{"state": "All India", "district": "", "crop": "Wheat", "season": "Rabi", "level": "all_india",
                          "yield_low_kg_ha": 3000, "yield_median_kg_ha": 3500, "yield_high_kg_ha": 4000}])
        field = self.make_field(self.make_farm()["id"], area_hectares=1.0)
        self.make_cycle(field["id"], season="Rabi 2024", status="HARVESTED", actual_yield_kg=4200)
        current = self.make_cycle(field["id"])
        body = self.estimate(current["id"])
        self.assertEqual(body["past_yield"]["seasons"], 1)
        self.assertFalse(body["past_yield"]["used_as_typical"])
        self.assertEqual((body["yield"]["basis"], body["yield"]["typical"]), ("official_reference", 3500))

        self.make_cycle(field["id"], season="Rabi 2025", status="HARVESTED", actual_yield_kg=4600, sown_area_ha=1.0)
        self.make_cycle(field["id"], crop_name="Tomato", season="Rabi 2025", status="HARVESTED", actual_yield_kg=90000)
        body = self.estimate(current["id"])
        self.assertEqual(body["past_yield"]["seasons"], 2, "other crops are not counted")
        self.assertTrue(body["past_yield"]["used_as_typical"])
        self.assertEqual((body["yield"]["basis"], body["yield"]["typical"]), ("your_past_yield", 4400))
        self.assertEqual(body["yield"]["official_per_ha"], {"low": 3000, "median": 3500, "high": 4000, "unit": "kg/ha"})
        self.assertEqual(body["yield"]["high"], 4400, "range widened to include the farmer's own typical")

    def test_risks_list_active_alerts_without_numeric_deductions(self):
        self.use_yields([{"state": "All India", "district": "", "crop": "Wheat", "season": "Rabi", "level": "all_india",
                          "yield_low_kg_ha": 3000, "yield_median_kg_ha": 3500, "yield_high_kg_ha": 4000}])
        field = self.make_field(self.make_farm()["id"], area_hectares=1.0, latitude=21.15, longitude=79.09)
        cycle = self.make_cycle(field["id"])
        self.run_alerts(lambda lat, lon: forecast(weather_alerts.today_ist(), code=95))
        body = self.estimate(cycle["id"])
        self.assertEqual([r["code"] for r in body["risks"] if r["type"] == "weather_alert"], ["thunderstorm_hail"])
        self.assertEqual(body["yield"]["typical"], 3500, "risks never change the numbers")
        self.assertTrue(body["disclaimers"])


if __name__ == "__main__":
    unittest.main()
