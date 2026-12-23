"""Soil check (sourced crop suggestions with crop rotation) and the Agronomist Connect directory.

Unit tests always run. API tests run against real PostgreSQL/PostGIS only when AGRIGUARDIAN_DB_TESTS=1 and
POSTGRES_DB contains "test" (same rule as the other database API tests).
"""
from __future__ import annotations

import io
import os
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from PIL import Image

from backend.app.services import soil_guide

ROOT = Path(__file__).resolve().parents[1]
DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")

if DB_TESTS_ENABLED:
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import delete

    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.core.rate_limit import limiter
    from backend.app.main import app
    from database.models import AgronomistProfile, CropCycle, SoilCheck, User
    from database.session import SessionLocal


def names(result):
    return [item["crop"] for item in result["suggestions"]]


class SoilGuideUnitTests(unittest.TestCase):
    def test_every_rule_points_at_a_known_source_and_crop(self):
        data = soil_guide.guide()
        for rule in data["soil_crops"]:
            self.assertIn(rule["source"], data["sources"])
            self.assertIn(rule["soil"], soil_guide.SOIL_TYPES)
            for crop in rule["crops"]:
                self.assertIn(crop, data["crops"])
        for rule in data["rotation"].values():
            self.assertIn(rule["source"], data["sources"])
            for crop in rule.get("crops", []):
                self.assertIn(crop, data["crops"])
        for crop in data["crops"].values():
            self.assertIn(crop["season_source"], data["sources"])

    def test_after_paddy_rabi_suggests_pulses_first_and_never_paddy(self):
        result = soil_guide.recommend(soil_type="alluvial", season="rabi", previous_crop="paddy")
        top = names(result)
        self.assertNotIn("paddy", top)
        self.assertEqual(soil_guide.guide()["crops"][top[0]]["group"], "pulse")
        self.assertIn("lentil", top)
        self.assertTrue(all(item["season"] == "rabi" for item in result["suggestions"]))
        self.assertTrue(all(reason["source"]["title"] for item in result["suggestions"] for reason in item["reasons"]))

    def test_paddy_after_paddy_is_flagged_and_ranked_down(self):
        result = soil_guide.recommend(soil_type="alluvial", season="kharif", previous_crop="paddy", same_crop_seasons=3)
        self.assertIn("paddy", [item["crop"] for item in result["avoid"]])
        self.assertIn("monoculture", [warning["code"] for warning in result["warnings"]])
        self.assertNotEqual(names(result)[0], "paddy")

    def test_low_nitrogen_lifts_pulses_and_gives_no_dose(self):
        result = soil_guide.recommend(soil_type="alluvial", season="rabi", soil_test={"nitrogen_kg_ha": 150, "ph": 5.4})
        self.assertEqual(result["soil_test"]["ratings"]["nitrogen"], "low")
        self.assertEqual(result["soil_test"]["ph_class"], "acidic")
        text = " ".join(advice["text"] for advice in result["soil_test"]["advice"])
        self.assertNotRegex(text, r"\d+\s*kg")
        self.assertIn("Soil Health Card", text)

    def test_soil_without_cited_crops_says_so_instead_of_guessing(self):
        result = soil_guide.recommend(soil_type="arid", season="kharif")
        self.assertEqual(result["suggestions"], [])
        self.assertTrue(result["no_cited_soil_match"])

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            soil_guide.recommend(soil_type="moon_dust", season="rabi")
        with self.assertRaises(ValueError):
            soil_guide.recommend(soil_type="black", season="monsoon")
        with self.assertRaises(ValueError):
            soil_guide.recommend(soil_type="black", season="rabi", previous_crop="tomato")

    def test_crop_names_from_crop_cycles_map_to_guide_keys(self):
        self.assertEqual(soil_guide.crop_key_for("Rice"), "paddy")
        self.assertEqual(soil_guide.crop_key_for("Bengal gram"), "gram")
        self.assertEqual(soil_guide.crop_key_for("Green gram (moong)"), "moong")
        self.assertIsNone(soil_guide.crop_key_for("Tomato"))
        self.assertEqual(soil_guide.same_crop_run(["paddy", "paddy", "wheat", "paddy"]), 2)
        self.assertEqual(soil_guide.same_crop_run([]), 0)


class AgronomistUnitTests(unittest.TestCase):
    def test_phone_cleaning_and_distance(self):
        from backend.app.api.v1.agronomists import clean_phone, haversine_km
        self.assertEqual(clean_phone("+91 98765-43210"), "+919876543210")
        with self.assertRaises(ValueError):
            clean_phone("12345")
        self.assertAlmostEqual(haversine_km(22.55, 72.95, 22.55, 72.95), 0.0, places=3)
        self.assertTrue(50 < haversine_km(22.55, 72.95, 23.02, 72.57) < 80)


def jpeg_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (110, 70, 40)).save(buffer, format="JPEG")
    return buffer.getvalue()


AGRONOMIST = {
    "full_name": "Dr. Test Agronomist", "qualification": "MSc Agriculture (Agronomy)", "organisation": "KVK Test District",
    "credential_note": "Subject matter specialist, KVK; registration on file.", "phone": "+91 98765 43210",
    "whatsapp": "9876543210", "languages": ["Gujarati", "Hindi", "English"], "crops": ["Paddy", "Wheat"],
    "district": "Anand", "state": "Gujarat", "latitude": 22.55, "longitude": 72.95,
    "available_hours": "Mon-Sat 9am-5pm", "consent_to_share_contact": True,
}


@unittest.skipUnless(DB_TESTS_ENABLED, "needs AGRIGUARDIAN_DB_TESTS=1 and a test PostgreSQL database")
class SoilAndAgronomistApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()

    def setUp(self):
        limiter._hits.clear()
        now = datetime.now(timezone.utc)
        self.farmer, self.other, self.agro, self.admin = uuid4(), uuid4(), uuid4(), uuid4()
        with SessionLocal() as db:
            for uid, role in ((self.farmer, "farmer"), (self.other, "farmer"), (self.agro, "farmer"), (self.admin, "admin")):
                db.add(User(id=uid, email=f"{uid}@example.test", name=f"User {role}", role=role, language="en", created_at=now, updated_at=now))
            db.commit()
        self.act_as(self.farmer)

    def tearDown(self):
        with SessionLocal() as db:
            db.execute(delete(SoilCheck).where(SoilCheck.owner_id.in_([self.farmer, self.other])))
            db.execute(delete(AgronomistProfile).where(AgronomistProfile.user_id.in_([self.agro, self.farmer, self.other])))
            db.commit()

    def act_as(self, user_id):
        principal = AuthenticatedUser(user_id, f"{user_id}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal

    def make_field(self):
        farm = self.client.post("/api/v1/farms", json={"name": "Farm", "owner_name": "Owner", "state": "Gujarat", "district": "Anand"})
        self.assertEqual(farm.status_code, 201, farm.text)
        field = self.client.post("/api/v1/fields", json={"farm_id": farm.json()["id"], "name": "Plot", "area_hectares": 1.0, "latitude": 22.55, "longitude": 72.95})
        self.assertEqual(field.status_code, 201, field.text)
        return field.json()["id"]

    def add_cycles(self, field_id, crops):
        now = datetime.now(timezone.utc)
        with SessionLocal() as db:
            for year, crop in zip(range(2026, 2026 - len(crops), -1), crops):
                db.add(CropCycle(field_id=field_id, crop_name=crop, growth_stage="harvested", season="Kharif",
                                 sowing_date=date(year, 6, 20), status="completed", created_at=now))
            db.commit()

    # ---- soil
    def test_soil_check_uses_field_history_and_stores_photo(self):
        field_id = self.make_field()
        self.add_cycles(field_id, ["Paddy", "Paddy", "Paddy"])
        history = self.client.get(f"/api/v1/soil/fields/{field_id}/history").json()
        self.assertEqual(history["previous_crop"], "paddy")
        self.assertEqual(history["same_crop_seasons"], 3)
        response = self.client.post("/api/v1/soil/checks", data={"soil_type": "alluvial", "season": "rabi", "field_id": field_id, "nitrogen_kg_ha": "180"},
                                    files={"photo": ("soil.jpg", jpeg_bytes(), "image/jpeg")})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertTrue(body["has_photo"])
        self.assertEqual(body["soil_type_source"], "farmer")
        self.assertEqual(body["previous_crop"], "paddy")
        rec = body["recommendations"]
        self.assertIn("monoculture", [w["code"] for w in rec["warnings"]])
        self.assertEqual(soil_guide.guide()["crops"][rec["suggestions"][0]["crop"]]["group"], "pulse")
        listed = self.client.get("/api/v1/soil/checks").json()["items"]
        self.assertEqual(listed[0]["id"], body["id"])

    def test_soil_check_validation_and_ownership(self):
        bad = self.client.post("/api/v1/soil/checks", data={"soil_type": "alluvial", "season": "rabi", "ph": "15"})
        self.assertEqual(bad.status_code, 422)
        notimage = self.client.post("/api/v1/soil/checks", data={"soil_type": "black", "season": "kharif"},
                                    files={"photo": ("x.jpg", b"not an image", "image/jpeg")})
        self.assertEqual(notimage.status_code, 400)
        ok = self.client.post("/api/v1/soil/checks", data={"soil_type": "black", "season": "kharif"})
        self.assertEqual(ok.status_code, 201, ok.text)
        self.act_as(self.other)
        self.assertEqual(self.client.get(f"/api/v1/soil/checks/{ok.json()['id']}").status_code, 404)
        field_id = None
        self.act_as(self.farmer)
        field_id = self.make_field()
        self.act_as(self.other)
        self.assertEqual(self.client.get(f"/api/v1/soil/fields/{field_id}/history").status_code, 404)

    # ---- agronomists
    def test_listing_hidden_until_verified_then_shown_nearest(self):
        self.act_as(self.agro)
        created = self.client.post("/api/v1/agronomists/register", json=AGRONOMIST)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["verification_status"], "PENDING")
        self.assertEqual(created.json()["phone"], "+919876543210")
        self.act_as(self.farmer)
        listed = self.client.get("/api/v1/agronomists", params={"lat": 22.6, "lon": 72.9, "district": "Anand", "state": "Gujarat"}).json()
        self.assertNotIn(created.json()["id"], [item["id"] for item in listed["items"]])
        self.assertEqual(listed["kisan_call_centre"], "1800-180-1551")
        self.assertEqual(self.client.post(f"/api/v1/admin/agronomists/{created.json()['id']}/verification", json={"decision": "VERIFIED", "note": "Checked KVK id."}).status_code, 403)
        self.act_as(self.admin)
        verified = self.client.post(f"/api/v1/admin/agronomists/{created.json()['id']}/verification", json={"decision": "VERIFIED", "note": "Checked KVK id."})
        self.assertEqual(verified.status_code, 200, verified.text)
        self.act_as(self.farmer)
        listed = self.client.get("/api/v1/agronomists", params={"lat": 22.6, "lon": 72.9, "district": "Anand", "state": "Gujarat"}).json()
        item = next(item for item in listed["items"] if item["id"] == created.json()["id"])
        self.assertEqual(item["district"], "Anand")
        self.assertIsNotNone(item["distance_km"])
        self.assertNotIn("latitude", item)
        self.assertNotIn("credential_note", item)
        self.assertEqual(self.client.post(f"/api/v1/agronomists/{item['id']}/contact", json={"channel": "whatsapp", "urgent": True}).status_code, 204)

    def test_consent_required_one_listing_and_credential_change_needs_reverification(self):
        self.act_as(self.agro)
        self.assertEqual(self.client.post("/api/v1/agronomists/register", json={**AGRONOMIST, "consent_to_share_contact": False}).status_code, 422)
        created = self.client.post("/api/v1/agronomists/register", json=AGRONOMIST).json()
        self.assertEqual(self.client.post("/api/v1/agronomists/register", json=AGRONOMIST).status_code, 409)
        self.act_as(self.admin)
        self.client.post(f"/api/v1/admin/agronomists/{created['id']}/verification", json={"decision": "VERIFIED", "note": "Checked KVK id."})
        self.act_as(self.agro)
        hours = self.client.put("/api/v1/agronomists/me", json={**AGRONOMIST, "available_hours": "Mon-Fri 10am-4pm"}).json()
        self.assertEqual(hours["verification_status"], "VERIFIED")
        changed = self.client.put("/api/v1/agronomists/me", json={**AGRONOMIST, "qualification": "PhD Agronomy"}).json()
        self.assertEqual(changed["verification_status"], "PENDING")
        self.act_as(self.admin)
        self.assertEqual(self.client.post("/api/v1/agronomists/register", json=AGRONOMIST).status_code, 403)
