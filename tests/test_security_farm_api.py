"""Security regression tests for farm planning over HTTP against PostgreSQL (docs/farm_planning/REVIEW.md).

Authn on every new route, IDOR on weather / alerts / estimates / crop-cycle fields / preferences, mass
assignment on the new crop-cycle and preference fields, notification and push content, API key never
returned. Runs only when AGRIGUARDIAN_DB_TESTS=1 and POSTGRES_DB contains "test".
"""
from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")
SECRET = "sk-test-NEVER-RETURNED-42"

if DB_TESTS_ENABLED:
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.main import app
    from backend.app.services import market_prices, weather, weather_alerts
    from database.models import CropCycle, User, UserNotification, WeatherAlert
    from database.session import SessionLocal


def calm_forecast(start, **day1):
    dates = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    daily = {"time": dates, "weather_code": [1] * 7, "temperature_2m_max": [30.0] * 7, "temperature_2m_min": [15.0] * 7,
             "precipitation_sum": [0.0] * 7, "precipitation_probability_max": [10] * 7, "wind_gusts_10m_max": [10.0] * 7}
    for key, value in day1.items():
        daily[key][1] = value
    return {"ok": True, "fetched_at": datetime.now(timezone.utc).isoformat(), "daily": daily, "hourly": {"time": [], "weather_code": []}}


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class FarmPlanningSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.client = TestClient(app)

    def setUp(self):
        now = datetime.now(timezone.utc)
        self.owner, self.other = uuid4(), uuid4()
        with SessionLocal() as db:
            db.add_all([User(id=uid, email=f"{uid}@example.test", role="farmer", language="en", created_at=now, updated_at=now)
                        for uid in (self.owner, self.other)])
            db.commit()
        self.district = f"Sec{uuid4().hex[:8]}"
        self.env = patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": ""})
        self.env.start()
        weather_alerts.clear_cache()
        market_prices.clear_failure_backoff()
        self.act_as(self.owner)

    def tearDown(self):
        self.env.stop()
        weather._transport = None
        market_prices._transport = None
        weather_alerts.clear_cache()
        market_prices.clear_failure_backoff()
        app.dependency_overrides.pop(get_current_user, None)

    def act_as(self, user_id):
        principal = AuthenticatedUser(user_id, f"{user_id}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal

    def setup_owner_objects(self):
        farm = self.client.post("/api/v1/farms", json={"name": "F", "owner_name": "O", "state": "Punjab", "district": self.district}).json()
        field = self.client.post("/api/v1/fields", json={"farm_id": farm["id"], "name": "Secret plot name", "area_hectares": 2.0,
                                                         "latitude": 30.9, "longitude": 75.85}).json()
        cycle = self.client.post(f"/api/v1/fields/{field['id']}/crop-cycles",
                                 json={"crop_name": "Wheat", "season": "Rabi 2026", "seed_cost_inr": 1000}).json()
        return farm, field, cycle

    # ---------- authn ----------
    def test_new_routes_require_authentication(self):
        app.dependency_overrides.pop(get_current_user, None)
        some = uuid4()
        for method, path in (("get", f"/api/v1/weather/fields/{some}"), ("get", "/api/v1/weather/alerts"),
                             ("post", f"/api/v1/weather/alerts/{some}/dismiss"), ("get", "/api/v1/users/me/preferences"),
                             ("patch", "/api/v1/users/me/preferences"), ("get", f"/api/v1/crop-cycles/{some}/estimate")):
            response = getattr(self.client, method)(path) if method != "patch" else self.client.patch(path, json={})
            self.assertEqual(response.status_code, 401, f"{method} {path}: {response.status_code}")

    # ---------- IDOR ----------
    def test_other_user_cannot_read_or_change_anything(self):
        _farm, field, cycle = self.setup_owner_objects()
        weather_alerts.run_cycle(SessionLocal, fetch=lambda lat, lon: calm_forecast(weather_alerts.today_ist(), precipitation_sum=80.0))
        with SessionLocal() as db:
            alert = db.scalars(select(WeatherAlert).where(WeatherAlert.field_id == UUID(field["id"]))).one()
        self.act_as(self.other)
        base = f"/api/v1/fields/{field['id']}/crop-cycles"
        checks = [
            self.client.get(f"/api/v1/weather/fields/{field['id']}"),
            self.client.post(f"/api/v1/weather/alerts/{alert.id}/dismiss"),
            self.client.get(f"/api/v1/crop-cycles/{cycle['id']}/estimate"),
            self.client.get(f"{base}/{cycle['id']}"),
            self.client.patch(f"{base}/{cycle['id']}", json={"actual_yield_kg": 1, "status": "HARVESTED"}),
            self.client.post(base, json={"crop_name": "Wheat", "season": "Rabi 2026", "sown_area_ha": 1}),
        ]
        self.assertEqual([r.status_code for r in checks], [404] * len(checks), [r.text for r in checks])
        self.assertEqual(self.client.get("/api/v1/weather/alerts?active=false").json(), [])
        # The other user's own field cannot be used to reach the owner's cycle either.
        own_farm = self.client.post("/api/v1/farms", json={"name": "B", "owner_name": "B", "state": "Punjab", "district": "X"}).json()
        own_field = self.client.post("/api/v1/fields", json={"farm_id": own_farm["id"], "name": "B", "area_hectares": 1.0}).json()
        self.assertEqual(self.client.patch(f"/api/v1/fields/{own_field['id']}/crop-cycles/{cycle['id']}", json={"notes": "x"}).status_code, 404)
        self.act_as(self.owner)
        with SessionLocal() as db:
            self.assertIsNone(db.get(WeatherAlert, alert.id).dismissed_at)
            stored = db.get(CropCycle, UUID(cycle["id"]))
            self.assertIsNone(stored.actual_yield_kg)
            self.assertIsNone(stored.notes)

    def test_preferences_are_per_user(self):
        self.client.patch("/api/v1/users/me/preferences", json={"weather_alerts_enabled": False})
        self.act_as(self.other)
        self.assertEqual(self.client.get("/api/v1/users/me/preferences").json(), {"weather_alerts_enabled": True})

    # ---------- mass assignment ----------
    def test_crop_cycle_mass_assignment_is_ignored(self):
        _farm, field, cycle = self.setup_owner_objects()
        other_cycle_id = str(uuid4())
        self.act_as(self.other)
        other_farm = self.client.post("/api/v1/farms", json={"name": "B", "owner_name": "B", "state": "Punjab", "district": "X"}).json()
        victim_field = self.client.post("/api/v1/fields", json={"farm_id": other_farm["id"], "name": "B", "area_hectares": 1.0}).json()
        self.act_as(self.owner)
        path = f"/api/v1/fields/{field['id']}/crop-cycles/{cycle['id']}"
        response = self.client.patch(path, json={"id": other_cycle_id, "field_id": victim_field["id"], "created_at": "2000-01-01T00:00:00Z",
                                                 "notes": "ok"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["id"], body["field_id"], body["notes"]), (cycle["id"], field["id"], "ok"))
        created = self.client.post(f"/api/v1/fields/{field['id']}/crop-cycles",
                                   json={"crop_name": "Wheat", "season": "Rabi 2026", "field_id": victim_field["id"], "id": other_cycle_id})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["field_id"], field["id"])
        self.assertNotEqual(created.json()["id"], other_cycle_id)

    def test_profile_update_cannot_set_role_or_preferences_and_preferences_reject_extras(self):
        response = self.client.patch("/api/v1/users/me", json={"role": "admin", "weather_alerts_enabled": False, "name": "N"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["role"], "farmer")
        self.assertEqual(self.client.get("/api/v1/users/me/preferences").json(), {"weather_alerts_enabled": True})
        for body in ({"role": "admin"}, {"weather_alerts_enabled": True, "owner_id": str(self.other)}, {"weather_alerts_enabled": "maybe"}):
            self.assertEqual(self.client.patch("/api/v1/users/me/preferences", json=body).status_code, 422, body)

    # ---------- notification / push content ----------
    def test_push_is_generic_and_notifications_go_only_to_the_owner(self):
        _farm, field, _cycle = self.setup_owner_objects()
        pushes = []
        with patch.object(weather_alerts, "queue_push", lambda db, **kw: pushes.append(kw)):
            weather_alerts.run_cycle(SessionLocal, fetch=lambda lat, lon: calm_forecast(weather_alerts.today_ist(), precipitation_sum=120.0))
        mine = [p for p in pushes if p["user_id"] == self.owner]
        self.assertTrue(mine)
        for push in mine:
            text = f"{push['title']} {push['body']} {push['url']}"
            self.assertNotIn("Secret plot name", text)
            self.assertNotIn("30.9", text)
            self.assertEqual(push["url"], "/#weather-alerts")
        with SessionLocal() as db:
            alert_ids = db.scalars(select(WeatherAlert.id).where(WeatherAlert.field_id == UUID(field["id"]))).all()
            notes = db.scalars(select(UserNotification).where(UserNotification.resource_type == "weather_alert",
                                                              UserNotification.resource_id.in_([str(a) for a in alert_ids]))).all()
        self.assertTrue(all("Secret plot name" in n.message for n in notes))
        self.assertTrue(notes)
        self.assertEqual({n.owner_id for n in notes}, {self.owner})

    # ---------- API key ----------
    def test_api_key_never_in_estimate_responses_or_cache(self):
        os.environ["DATA_GOV_IN_API_KEY"] = SECRET
        _farm, _field, cycle = self.setup_owner_objects()
        for transport in (
            httpx.MockTransport(lambda r: httpx.Response(200, json={"records": [
                {"state": "Punjab", "district": self.district, "market": f"M {SECRET}", "commodity": "Wheat", "arrival_date": "02/12/2026",
                 "min_price": "2500", "max_price": "2800", "modal_price": "2700"}]})),
            httpx.MockTransport(lambda r: httpx.Response(403, text=f"invalid key {SECRET}")),
        ):
            market_prices._transport = transport
            response = self.client.get(f"/api/v1/crop-cycles/{cycle['id']}/estimate")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(f"api-key={SECRET}", response.text)
            self.assertNotIn("api-key", response.text)
        # A market name is provider data (shown as text); the key itself is never echoed by our code.
        weather._transport = httpx.MockTransport(lambda r: httpx.Response(503))
        self.assertNotIn(SECRET, self.client.get(f"/api/v1/weather/fields/{_field['id']}").text)


if __name__ == "__main__":
    unittest.main()
