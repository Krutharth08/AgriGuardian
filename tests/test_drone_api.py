"""Drone feature API tests against the disposable PostGIS test database.

What is real: FastAPI routing and validation, PostGIS matching/distances/areas, the order state
machine, audit and notification rows, mission planning, preflight gating, CSV export.

What is replaced (tests only):
- the Supabase token lookup (`get_current_user` override, as in test_api_hardening.py);
- Open-Meteo (httpx.MockTransport in backend.app.services.weather._transport);
- the treatment knowledge base directory: a temp dir holding one SYNTHETIC verified fixture entry
  (placeholder product name and example.org URLs). It never touches data/treatments/;
- the ML video function in the video job test (unittest.mock), and the analysis rows, which are
  inserted directly with a fixed condition (no model is run).

Runs only when AGRIGUARDIAN_DB_TESTS=1 and POSTGRES_DB contains "test".
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")

if DB_TESTS_ENABLED:
    import httpx
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from PIL import Image
    from sqlalchemy import func, select, update

    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.core.rate_limit import limiter
    from backend.app.main import app
    from backend.app.services import drone_jobs, weather
    from backend.app.services.treatment_kb import kb
    from database.models import (
        Analysis, AuditLog, BackgroundJob, CropCycle, MissionLog, OrderOffer, OrderStatusHistory, PreflightCheck,
        StoreProfile, TreatmentOrder, User, UserNotification,
    )
    from database.session import SessionLocal

from tests.test_drone_treatment_kb import FIXTURE_CHEMICAL, document

LAT0, LON0 = 30.2, 75.1
KY = 111319.49
KX = KY * math.cos(math.radians(LAT0))
SIDE_M = 100.0
FIELD = {"type": "Polygon", "coordinates": [[[LON0, LAT0], [LON0 + SIDE_M / KX, LAT0], [LON0 + SIDE_M / KX, LAT0 + SIDE_M / KY],
                                             [LON0, LAT0 + SIDE_M / KY], [LON0, LAT0]]]}
CENTER = (LAT0 + 50 / KY, LON0 + 50 / KX)
PRODUCT = FIXTURE_CHEMICAL["id"]
CHECKLIST_ALL = {k: True for k in (
    "airspace_zone_green_confirmed", "drone_uin_matches", "rpc_valid", "vlos_maintained", "onsite_wind_checked", "ppe_worn",
    "buffer_from_water_and_non_target_crops", "bystanders_cleared", "chemical_approved_for_drone_at_label_dose",
    "chemical_batch_matches_load", "drone_preflight_inspection_done", "geofence_uploaded")}
SURVEY_CHECKLIST = {k: v for k, v in CHECKLIST_ALL.items() if k not in (
    "ppe_worn", "buffer_from_water_and_non_target_crops", "chemical_approved_for_drone_at_label_dose", "chemical_batch_matches_load")}
GOOD_WEATHER = {
    "current": {"time": "t", "wind_speed_10m": 5, "wind_gusts_10m": 8, "precipitation": 0, "temperature_2m": 28, "relative_humidity_2m": 60},
    "hourly": {"time": ["a", "b", "c"], "precipitation": [0, 0, 0], "precipitation_probability": [5, 5, 5],
               "wind_speed_10m": [5, 5, 5], "wind_gusts_10m": [8, 8, 8]},
}


def east(km: float) -> dict:
    return {"lat": CENTER[0], "lon": CENTER[1] + km * 1000 / KX}


def geotagged_jpeg(lat: float, lon: float, yaw: float | None = 0.0, color=(30, 120, 40)) -> bytes:
    image = Image.new("RGB", (320, 240), color)
    exif = Image.Exif()
    gps = exif.get_ifd(0x8825)

    def dms(value):
        value = abs(value)
        d = int(value)
        m = int((value - d) * 60)
        return (float(d), float(m), round((value - d - m / 60) * 3600, 4))

    gps[1], gps[2], gps[3], gps[4] = "N", dms(lat), "E", dms(lon)
    if yaw is not None:
        gps[17] = float(yaw)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class DroneApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.tmp = Path(tempfile.mkdtemp(prefix="drone-api-test-"))
        cls.kb_dir = cls.tmp / "kb"
        cls.kb_dir.mkdir()
        shutil.copy(ROOT / "data/treatments/schema.json", cls.kb_dir / "schema.json")
        pending = copy.deepcopy(FIXTURE_CHEMICAL)
        pending["id"] = "rice.brown_spot.pending_fixture.x"
        pending["review"] = {"status": "pending_review", "reviewed_by": None, "reviewed_on": None, "notes": None}
        not_drone = copy.deepcopy(FIXTURE_CHEMICAL)
        not_drone["id"] = "rice.brown_spot.not_drone_fixture.x"
        not_drone["approved_for_drone"] = False
        not_drone["drone_approval"] = None
        (cls.kb_dir / "rice.json").write_text(json.dumps(document(FIXTURE_CHEMICAL, pending, not_drone)), encoding="utf-8")
        cls.upload_dir = cls.tmp / "uploads"
        cls.weather_payload = copy.deepcopy(GOOD_WEATHER)
        cls.patches = [
            patch.object(kb, "_directory", cls.kb_dir),
            patch.dict(os.environ, {"AGRIGUARDIAN_DRONE_UPLOAD_DIR": str(cls.upload_dir)}),
            patch.object(weather, "_transport", httpx.MockTransport(lambda request: httpx.Response(200, json=cls.weather_payload))),
        ]
        for item in cls.patches:
            item.start()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        for item in cls.patches:
            item.stop()
        app.dependency_overrides.clear()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        limiter.reset()
        type(self).weather_payload.clear()
        type(self).weather_payload.update(copy.deepcopy(GOOD_WEATHER))
        now = datetime.now(timezone.utc)
        self.ids = {name: uuid4() for name in ("farmer", "farmer2", "storeA", "storeB", "storeC", "storeD", "op1", "op2", "admin")}
        with SessionLocal() as db:
            # remove verified parties left by earlier tests so matching only sees this test's parties
            db.execute(update(StoreProfile).where(StoreProfile.suspended_at.is_(None)).values(suspended_at=now))
            from database.models import OperatorProfile
            db.execute(update(OperatorProfile).where(OperatorProfile.suspended_at.is_(None)).values(suspended_at=now))
            for name, uid in self.ids.items():
                db.add(User(id=uid, email=f"{uid}@example.test", name=f"Name {name}", phone="+911234567890" if name == "farmer" else None,
                            role="admin" if name == "admin" else "farmer", language="en", created_at=now, updated_at=now))
            db.commit()
        self.act("farmer")

    def tearDown(self):
        app.dependency_overrides.pop(get_current_user, None)

    # ------------------------------------------------------------------ helpers
    def act(self, name):
        uid = self.ids[name]
        principal = AuthenticatedUser(uid, f"{uid}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal

    def call(self, method, path, expected=None, **kwargs):
        response = self.client.request(method, "/api/v1" + path, **kwargs)
        if expected is not None:
            self.assertEqual(response.status_code, expected, f"{method} {path}: {response.text}")
        return response

    def make_field(self, boundary=FIELD):
        self.act("farmer")
        farm = self.call("POST", "/farms", 201, json={"name": "Farm", "owner_name": "Owner", "state": "Punjab", "district": "Ludhiana",
                                                    "village": "Testpur"}).json()
        body = {"farm_id": farm["id"], "name": "Plot", "area_hectares": 1.0}
        if boundary:
            body["boundary"] = boundary
        return self.call("POST", "/fields", 201, json=body).json()

    def make_analysis(self, field_id, *, owner="farmer", disease="Brown Spot", abstained=False, status="completed", crop="Rice"):
        with SessionLocal() as db:
            cycle = CropCycle(field_id=field_id, crop_name=crop, season="Kharif 2026")
            db.add(cycle)
            db.flush()
            analysis = Analysis(owner_id=self.ids[owner], field_id=field_id, crop_cycle_id=cycle.id, analysis_type="disease_detection",
                                status=status, health_status="uncertain" if abstained else "unhealthy", disease_name=None if abstained else disease,
                                abstained=abstained, crop_name=crop, condition_classifier_used=True)
            db.add(analysis)
            db.commit()
            return str(analysis.id)

    def approve(self, kind, subject_id):
        self.act("admin")
        self.call("POST", f"/admin/drone/{kind}/{subject_id}/verification", 200,
                  json={"decision": "APPROVE", "note": "licence copy seen; issuing authority checked", "document_checked": True})

    def make_store(self, name, location, *, stocked=True, verify=True):
        self.act(name)
        store = self.call("POST", "/stores/register", 201, json={
            "business_name": f"Store {name}", "licence_number": f"LIC-{name}", "licence_issuing_authority": "Dept. of Agriculture",
            "licence_valid_until": (date.today() + timedelta(days=365)).isoformat(), "contact_phone": "+91 98765 43210",
            "address": "Main road", "district": "Ludhiana", "state": "Punjab", "location": location, "service_radius_km": 25}).json()
        if stocked:
            self.call("PUT", "/stores/me/stock", 200, json={"items": [{"product_key": PRODUCT, "in_stock": True}]})
        if verify:
            self.approve("stores", store["id"])
        return store

    def make_operator(self, name, location, *, autopilot="ardupilot"):
        self.act(name)
        operator = self.call("POST", "/operators/register", 201, json={
            "full_name": f"Pilot {name}", "rpc_number": f"RPC-{name}", "rpc_valid_until": (date.today() + timedelta(days=365)).isoformat(),
            "contact_phone": "+91 91234 56789", "base_location": location, "service_radius_km": 50}).json()
        actuator = {"kind": "servo", "channel": 9, "pwm_on": 1900, "pwm_off": 1100} if autopilot == "ardupilot" else {"kind": "actuator", "index": 1}
        drone = self.call("POST", "/operators/me/drones", 201, json={
            "uin": f"UIN-{uuid4().hex[:10]}", "make_model": "Test X8", "autopilot": autopilot, "tank_capacity_l": 10, "spray_swath_m": 5,
            "spray_actuator": actuator, "camera": {"hfov_deg": 73.7, "image_width_px": 4000, "image_height_px": 3000}}).json()
        self.approve("operators", operator["id"])
        self.approve("drones", drone["id"])
        return operator, drone

    def create_order(self, field_id, analysis_id, expected=201, **overrides):
        self.act("farmer")
        body = {"analysis_id": analysis_id, "product_key": PRODUCT, "ack_ai_observation": True, "ack_label_dose": True, **overrides}
        return self.call("POST", "/orders", expected, json=body)

    def offers(self, name, party):
        self.act(name)
        return self.call("GET", f"/{party}/me/offers", 200).json()

    def order_status(self, order_id):
        with SessionLocal() as db:
            return db.get(TreatmentOrder, order_id).status

    def assigned_order(self):
        """Farmer order accepted by storeA and op1 (OPERATOR_ASSIGNED)."""
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.make_store("storeA", east(2))
        operator, drone = self.make_operator("op1", east(3))
        order = self.create_order(field["id"], analysis).json()
        offer = self.offers("storeA", "stores")[0]
        self.call("POST", f"/stores/me/offers/{offer['offer_id']}/accept", 200)
        offer = self.offers("op1", "operators")[0]
        self.call("POST", f"/operators/me/offers/{offer['offer_id']}/accept", 200, json={"drone_id": drone["id"]})
        return field, order, drone

    def approved_spray(self, order_id):
        self.act("op1")
        mission = self.call("POST", f"/orders/{order_id}/missions/spray", 201, json={"source": "full_field"}).json()
        self.call("POST", f"/missions/{mission['id']}/approve", 200, json={"plan_sha256": mission["plan_sha256"], "confirm_reviewed": True})
        return mission

    def load(self, order_id, drone_id, expected=201):
        self.act("storeA")
        return self.call("POST", f"/orders/{order_id}/load", expected, json={
            "drone_id": drone_id, "batch_number": "B-42", "quantity_value": 2.5, "quantity_unit": "kg",
            "expiry_date": (date.today() + timedelta(days=200)).isoformat()})

    def preflight(self, mission_id, checklist=None, expected=201):
        self.act("op1")
        return self.call("POST", f"/missions/{mission_id}/preflight", expected, json={"checklist": checklist or CHECKLIST_ALL}).json()

    # ------------------------------------------------------------------ treatments
    def test_treatment_lookup_verified_first_and_fallbacks(self):
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        body = self.call("GET", f"/treatments/lookup?analysis_id={analysis}", 200).json()
        self.assertEqual(body["status"], "verified")
        keys = {c["product_key"] for c in body["chemical"]}
        self.assertIn(PRODUCT, keys)
        # Sourced entries awaiting agronomist review are shown, marked, after verified ones; they are never orderable (O1 test).
        status = {c["product_key"]: c["review_status"] for c in body["chemical"]}
        self.assertEqual(status["rice.brown_spot.pending_fixture.x"], "pending_review")
        self.assertEqual(status[PRODUCT], "verified")
        self.assertEqual(body["chemical"][-1]["review_status"], "pending_review")
        self.assertIn("Final dose is set by the licensed operator according to the label and SOP.", body["safety"])
        other = self.make_analysis(field["id"], disease="False Smut")
        body = self.call("GET", f"/treatments/lookup?analysis_id={other}", 200).json()
        self.assertEqual(body["status"], "no_verified_recommendation")
        self.assertEqual(body["message"], "No verified recommendation — contact your local KVK/agriculture officer.")
        self.assertEqual(body["chemical"], [])
        abstained = self.make_analysis(field["id"], abstained=True)
        self.assertEqual(self.call("GET", f"/treatments/lookup?analysis_id={abstained}", 200).json()["status"], "analysis_abstained")
        self.act("farmer2")
        self.call("GET", f"/treatments/lookup?analysis_id={analysis}", 404)
        products = self.call("GET", "/treatments/products?approved_for_drone=true", 200).json()
        self.assertEqual([p["product_key"] for p in products], [PRODUCT])
        with SessionLocal() as db:
            self.assertTrue(db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.event_type == "treatment.looked_up")))

    # ------------------------------------------------------------------ order creation (O1)
    def test_o1_order_creation_guards(self):
        no_boundary = self.make_field(boundary=None)
        analysis = self.make_analysis(no_boundary["id"])
        self.assertEqual(self.create_order(no_boundary["id"], analysis, 409).json()["detail"]["code"], "field_boundary_required")
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.assertEqual(self.create_order(field["id"], analysis, 409, product_key="rice.brown_spot.not_drone_fixture.x").json()["detail"]["code"],
                         "not_approved_for_drone")
        self.create_order(field["id"], analysis, 404, product_key="rice.brown_spot.pending_fixture.x")
        abstained = self.make_analysis(field["id"], abstained=True)
        self.assertEqual(self.create_order(field["id"], abstained, 409).json()["detail"]["code"], "analysis_not_usable")
        self.create_order(field["id"], analysis, 422, ack_label_dose=False)
        self.create_order(field["id"], analysis, 201)
        self.assertEqual(self.create_order(field["id"], analysis, 409).json()["detail"]["code"], "open_order_exists")
        self.act("farmer2")
        self.call("POST", "/orders", 404, json={"analysis_id": analysis, "product_key": PRODUCT, "ack_ai_observation": True, "ack_label_dose": True})

    # ------------------------------------------------------------------ matching (O2, O3)
    def test_o2_nearest_stocked_verified_store_then_decline_then_timeout(self):
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.make_store("storeA", east(2))
        self.make_store("storeB", east(5))
        self.make_store("storeC", east(1), stocked=False)
        self.make_store("storeD", east(3), verify=False)
        order = self.create_order(field["id"], analysis).json()
        self.assertEqual(order["status"], "AWAITING_STORE")
        offers_a = self.offers("storeA", "stores")
        self.assertEqual(len(offers_a), 1)
        self.assertEqual(offers_a[0]["distance_km"], 2)
        self.assertEqual(self.offers("storeC", "stores"), [])
        self.act("storeD")
        self.assertEqual(self.call("GET", "/stores/me/offers", 403).json()["detail"]["code"], "profile_not_verified")  # R1
        self.act("storeA")
        self.call("POST", f"/stores/me/offers/{offers_a[0]['offer_id']}/decline", 204, json={"reason": "busy"})
        offers_b = self.offers("storeB", "stores")
        self.assertEqual(len(offers_b), 1)
        self.assertEqual(offers_b[0]["distance_km"], 5)
        with SessionLocal() as db:  # advance the clock for this offer
            db.execute(update(OrderOffer).where(OrderOffer.id == offers_b[0]["offer_id"]).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            db.commit()
        self.act("farmer")
        self.assertEqual(self.call("GET", f"/orders/{order['id']}", 200).json()["status"], "NO_STORE_AVAILABLE")
        with SessionLocal() as db:
            self.assertEqual(db.get(OrderOffer, offers_b[0]["offer_id"]).status, "EXPIRED")
            titles = db.scalars(select(UserNotification.title).where(UserNotification.owner_id == self.ids["farmer"])).all()
            self.assertIn("No store available", titles)
        # O3: the expired offer can no longer be accepted
        self.act("storeB")
        self.assertEqual(self.call("POST", f"/stores/me/offers/{offers_b[0]['offer_id']}/accept", 409).json()["detail"]["code"], "offer_expired")
        self.act("storeA")
        self.assertEqual(self.call("POST", f"/stores/me/offers/{offers_a[0]['offer_id']}/accept", 409).json()["detail"]["code"], "offer_expired")
        # retry with a larger radius: declined store A stays excluded, B (expired, new round) can be offered again
        self.act("farmer")
        retried = self.call("POST", f"/orders/{order['id']}/retry-matching", 200, json={"search_radius_km": 30}).json()
        self.assertEqual(retried["status"], "AWAITING_STORE")
        self.assertEqual(self.offers("storeA", "stores"), [])
        self.assertEqual(len(self.offers("storeB", "stores")), 1)

    def test_sweeper_expires_offers_without_reads(self):
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.make_store("storeA", east(2))
        order = self.create_order(field["id"], analysis).json()
        with SessionLocal() as db:
            counts = drone_jobs.sweep(db, now=datetime.now(timezone.utc) + timedelta(minutes=31))
        self.assertGreaterEqual(counts["orders_refreshed"], 1)
        self.assertEqual(self.order_status(order["id"]), "NO_STORE_AVAILABLE")

    # ------------------------------------------------------------------ redaction (O4) and IDOR
    def test_o4_redaction_before_and_after_accept(self):
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.make_store("storeA", east(2))
        operator, drone = self.make_operator("op1", east(3))
        order = self.create_order(field["id"], analysis).json()
        offer = self.offers("storeA", "stores")[0]
        self.assertEqual(set(offer), {"offer_id", "order_id", "status", "expires_at", "distance_km", "district", "crop_name",
                                      "target_condition", "product", "estimated_quantity", "field_area_ha"})
        text = json.dumps(offer)
        for forbidden in ("Name farmer", "+911234567890", "Testpur", "boundary", "centroid", str(round(CENTER[0], 3))):
            self.assertNotIn(forbidden, text)
        self.act("storeA")
        self.call("GET", f"/orders/{order['id']}", 404)  # not accepted yet
        accepted = self.call("POST", f"/stores/me/offers/{offer['offer_id']}/accept", 200).json()
        self.assertIsNotNone(accepted["field"]["centroid"])
        self.assertEqual(accepted["field"]["village"], "Testpur")
        self.assertEqual(accepted["farmer"]["name"], "Name farmer")
        self.assertIsNone(accepted["farmer"]["phone"])
        self.assertIsNone(accepted["field"]["boundary"])
        self.assertEqual(accepted["missions"], [])
        op_offer = self.offers("op1", "operators")[0]
        self.assertNotIn("Testpur", json.dumps(op_offer))
        self.assertNotIn("boundary", json.dumps(op_offer))
        assigned = self.call("POST", f"/operators/me/offers/{op_offer['offer_id']}/accept", 200, json={"drone_id": drone["id"]}).json()
        self.assertIsNotNone(assigned["field"]["boundary"])
        self.assertEqual(assigned["farmer"]["phone"], "+911234567890")
        self.assertEqual(assigned["drone"]["id"], drone["id"])
        self.act("storeA")
        store_view = self.call("GET", f"/orders/{order['id']}", 200).json()
        self.assertEqual(store_view["drone"]["id"], drone["id"])  # needed for POST /orders/{id}/load
        self.assertIsNone(store_view["field"]["boundary"])
        # cancelled orders hide post-accept data from the store again
        self.act("farmer")
        self.call("POST", f"/orders/{order['id']}/cancel", 200, json={"reason": "changed my mind"})
        self.act("storeA")
        hidden = self.call("GET", f"/orders/{order['id']}", 200).json()
        self.assertIsNone(hidden["field"]["centroid"])
        self.assertIsNone(hidden["field"]["village"])
        self.assertIsNone(hidden["farmer"])

    def test_idor_other_accounts_get_404(self):
        field, order, drone = self.assigned_order()
        mission = self.approved_spray(order["id"])
        self.act("op1")
        survey = self.call("POST", f"/orders/{order['id']}/missions/survey", 201, json={}).json()
        self.make_store("storeB", east(4))
        self.make_operator("op2", east(4))
        oid, mid = order["id"], mission["id"]
        routes = [
            ("GET", f"/orders/{oid}", None), ("GET", f"/orders/{oid}/timeline", None),
            ("POST", f"/orders/{oid}/cancel", {"reason": "x"}), ("POST", f"/orders/{oid}/retry-matching", {}),
            ("POST", f"/orders/{oid}/feedback", {"rating": 5, "efficacy": "improved"}),
            ("GET", f"/missions/{mid}", None), ("GET", f"/missions/{mid}/plan", None), ("GET", f"/missions/{mid}/weather", None),
        ]
        operator_routes = [
            ("POST", f"/orders/{oid}/missions/spray", {"source": "full_field"}), ("POST", f"/orders/{oid}/missions/survey", {}),
            ("POST", f"/missions/{mid}/approve", {"plan_sha256": "0" * 64, "confirm_reviewed": True}),
            ("GET", f"/missions/{mid}/plan.download", None), ("GET", f"/missions/{mid}/plan.meta", None),
            ("POST", f"/missions/{mid}/preflight", {"checklist": CHECKLIST_ALL}), ("POST", f"/missions/{mid}/start", {"preflight_id": str(uuid4())}),
            ("POST", f"/missions/{mid}/abort", {}), ("POST", f"/missions/{survey['id']}/spot-map", None),
        ]
        for who in ("farmer2", "storeB", "op2"):
            self.act(who)
            for method, path, body in routes:
                with self.subTest(who=who, path=path, method=method):
                    self.assertEqual(self.call(method, path, json=body).status_code, 404)
            self.assertEqual(self.call("GET", "/orders", 200).json(), [])
        self.act("op2")
        for method, path, body in operator_routes:
            with self.subTest(who="op2", path=path):
                self.assertEqual(self.call(method, path, json=body).status_code, 404)
        self.act("storeB")
        self.assertEqual(self.call("POST", f"/orders/{oid}/load", json={"drone_id": drone["id"], "batch_number": "x", "quantity_value": 1,
                                                                        "quantity_unit": "L", "expiry_date": "2030-01-01"}).status_code, 404)
        # the accepted store cannot see missions or the plan; the farmer can read but not act as operator
        self.act("storeA")
        self.call("GET", f"/missions/{mid}", 404)
        self.act("farmer")
        self.call("GET", f"/missions/{mid}", 200)
        self.assertEqual(self.call("GET", f"/missions/{mid}/plan.download").status_code, 403)
        # operator accept with someone else's drone
        self.act("op2")
        with SessionLocal() as db:
            offer_id = db.scalar(select(OrderOffer.id).where(OrderOffer.order_id == oid, OrderOffer.party_type == "store"))
        self.call("POST", f"/stores/me/offers/{offer_id}/accept", 403)  # op2 has no store profile

    # ------------------------------------------------------------------ full flow (O5, M3/M4, P1/P2, L1)
    def test_full_flow_gates_and_audit(self):
        field, order, drone = self.assigned_order()
        oid = order["id"]
        self.act("op1")
        self.assertEqual(self.call("GET", f"/orders/{oid}", 200).json()["status"], "OPERATOR_ASSIGNED")
        mission = self.call("POST", f"/orders/{oid}/missions/spray", 201, json={"source": "full_field"}).json()
        self.assertEqual(mission["fallback_notice"], "Full-field spray (no spot map used)")
        self.assertEqual(mission["status"], "DRAFT")
        mid = mission["id"]
        self.assertEqual(self.call("GET", f"/missions/{mid}/plan.download", 409).json()["detail"]["code"], "invalid_transition")
        plan = self.call("GET", f"/missions/{mid}/plan", 200)
        self.assertEqual(hashlib.sha256(plan.content).hexdigest(), mission["plan_sha256"])
        self.assertEqual(plan.headers["X-Plan-SHA256"], mission["plan_sha256"])
        self.assertEqual(self.call("POST", f"/missions/{mid}/approve", 409, json={"plan_sha256": "a" * 64, "confirm_reviewed": True})
                         .json()["detail"]["code"], "plan_hash_mismatch")
        self.call("POST", f"/missions/{mid}/approve", 200, json={"plan_sha256": mission["plan_sha256"], "confirm_reviewed": True})
        self.assertEqual(self.order_status(oid), "SPRAY_PLAN_APPROVED")
        self.call("GET", f"/missions/{mid}/plan.download", 409)  # not loaded yet
        # store load: wrong drone, then correct
        self.act("storeA")
        _op2, other_drone = self.make_operator("op2", east(9))
        self.act("storeA")
        self.assertEqual(self.load(oid, other_drone["id"], 409).json()["detail"]["code"], "drone_mismatch")
        self.load(oid, drone["id"])
        self.assertEqual(self.order_status(oid), "CHEMICAL_LOADED")
        self.load(oid, drone["id"], 409)
        # start without preflight
        self.act("op1")
        self.assertEqual(self.call("POST", f"/missions/{mid}/start", 409, json={"preflight_id": str(uuid4())}).json()["detail"]["code"],
                         "preflight_required")
        self.call("GET", f"/missions/{mid}/plan.download", 409)
        blocked = self.preflight(mid, {**CHECKLIST_ALL, "ppe_worn": False})
        self.assertEqual(blocked["result"], "BLOCKED")
        self.assertIn("checklist: ppe_worn not confirmed", blocked["blocked_reasons"])
        self.call("POST", f"/missions/{mid}/start", 409, json={"preflight_id": blocked["preflight_id"]})
        type(self).weather_payload["current"]["wind_speed_10m"] = 14
        windy = self.preflight(mid)
        self.assertEqual(windy["result"], "BLOCKED")
        self.assertIn("wind 14 km/h > 10 km/h", windy["blocked_reasons"])
        type(self).weather_payload["current"]["wind_speed_10m"] = 5
        passed = self.preflight(mid)
        self.assertEqual(passed["result"], "PASS")
        valid_until = datetime.fromisoformat(passed["valid_until"])
        self.assertAlmostEqual((valid_until - datetime.now(timezone.utc)).total_seconds(), 1800, delta=60)
        view = self.call("GET", f"/missions/{mid}", 200).json()
        self.assertEqual(view["latest_preflight"]["id"], passed["preflight_id"])
        self.assertEqual(view["latest_preflight"]["result"], "PASS")
        download = self.call("GET", f"/missions/{mid}/plan.download", 200)
        self.assertEqual(hashlib.sha256(download.content).hexdigest(), mission["plan_sha256"])
        self.assertIn(f"agriguardian-{mid[:8]}.plan", download.headers["Content-Disposition"])
        meta = self.call("GET", f"/missions/{mid}/plan.meta", 200).json()
        self.assertEqual(meta["plan_sha256"], mission["plan_sha256"])
        started = self.call("POST", f"/missions/{mid}/start", 200, json={"preflight_id": passed["preflight_id"]}).json()
        self.assertEqual(started["status"], "IN_FLIGHT")
        self.assertEqual(self.order_status(oid), "IN_FLIGHT")
        # O6: IN_FLIGHT cannot be cancelled
        self.act("farmer")
        self.assertEqual(self.call("POST", f"/orders/{oid}/cancel", 409, json={"reason": "stop"}).json()["detail"]["code"], "invalid_transition")
        # L1: area check and snapshots from DB
        self.act("op1")
        now = datetime.now(timezone.utc)
        log_body = {"outcome": "completed", "is_simulation": True, "started_at": (now - timedelta(minutes=10)).isoformat(),
                    "ended_at": now.isoformat(), "area_sprayed_ha": mission["spray_area_ha"] * 1.2, "product_name": "FAKE",
                    "batch_number": "FAKE", "drone_uin": "FAKE"}
        self.call("POST", f"/missions/{mid}/log", 422, json=log_body)
        log_body["area_sprayed_ha"] = mission["spray_area_ha"]
        log = self.call("POST", f"/missions/{mid}/log", 201, json=log_body).json()
        self.assertEqual(log["batch_number"], "B-42")
        self.assertEqual(log["drone_uin"], drone["uin"])
        self.assertEqual(log["store_licence_number"], "LIC-storeA")
        self.assertNotEqual(log["product_name"], "FAKE")
        self.assertEqual(log["preflight_id"], passed["preflight_id"])
        self.assertEqual(self.order_status(oid), "FLIGHT_COMPLETED")
        self.assertEqual(self.call("GET", f"/missions/{mid}", 200).json()["mission_log_id"], log["id"])
        # feedback closes the order; second attempt 409
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/feedback", 201, json={"rating": 4, "efficacy": "too_early"})
        self.assertEqual(self.order_status(oid), "CLOSED")
        self.call("POST", f"/orders/{oid}/feedback", 409, json={"rating": 4, "efficacy": "too_early"})
        # O5: every transition has a history row and an audit row
        timeline = self.call("GET", f"/orders/{oid}/timeline", 200).json()
        self.assertEqual([t["to_status"] for t in reversed(timeline)],
                         ["AWAITING_STORE", "AWAITING_OPERATOR", "OPERATOR_ASSIGNED", "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED",
                          "IN_FLIGHT", "FLIGHT_COMPLETED", "CLOSED"])
        self.assertNotIn("actor_id", timeline[0])
        with SessionLocal() as db:
            history = db.scalar(select(func.count()).select_from(OrderStatusHistory).where(OrderStatusHistory.order_id == oid))
            audits = db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.event_type == "order.status_changed",
                                                                                 AuditLog.resource_id == oid))
            self.assertEqual(history, audits)
            events = set(db.scalars(select(AuditLog.event_type).where(AuditLog.resource_id.in_([oid, mid]))).all())
            self.assertTrue({"order.created", "mission.approved", "mission.started", "preflight.recorded"} <= events)
            for details in db.scalars(select(AuditLog.details).where(AuditLog.resource_id.in_([oid, mid]))).all():
                self.assertNotIn("+91", json.dumps(details))
        self.act("admin")
        self.assertIn("actor_id", self.call("GET", f"/orders/{oid}/timeline", 200).json()[0])

    def test_o5_invalid_transition_writes_nothing(self):
        field, order, drone = self.assigned_order()
        with SessionLocal() as db:
            before = db.scalar(select(func.count()).select_from(OrderStatusHistory).where(OrderStatusHistory.order_id == order["id"]))
        self.load(order["id"], drone["id"], 409)  # OPERATOR_ASSIGNED -> CHEMICAL_LOADED is not allowed
        self.act("farmer")
        self.call("POST", f"/orders/{order['id']}/feedback", 409, json={"rating": 5, "efficacy": "improved"})
        with SessionLocal() as db:
            after = db.scalar(select(func.count()).select_from(OrderStatusHistory).where(OrderStatusHistory.order_id == order["id"]))
        self.assertEqual(before, after)

    def test_o6_cancel_from_chemical_loaded_notifies_store_and_operator(self):
        field, order, drone = self.assigned_order()
        self.approved_spray(order["id"])
        self.load(order["id"], drone["id"])
        self.act("farmer")
        cancelled = self.call("POST", f"/orders/{order['id']}/cancel", 200, json={"reason": "rain expected"}).json()
        self.assertEqual(cancelled["status"], "CANCELLED")
        with SessionLocal() as db:
            for who in ("storeA", "op1"):
                messages = db.scalars(select(UserNotification.message).where(UserNotification.owner_id == self.ids[who],
                                                                             UserNotification.title == "Order cancelled")).all()
                self.assertTrue(any("Return/secure the loaded chemical per label." in m for m in messages), who)
        self.call("POST", f"/orders/{order['id']}/cancel", 409, json={"reason": "again"})

    # ------------------------------------------------------------------ preflight / start gating (P2), supersede (M4)
    def test_p2_and_m4_stale_or_foreign_preflight_and_superseded_mission(self):
        field, order, drone = self.assigned_order()
        oid = order["id"]
        first = self.approved_spray(oid)
        self.load(oid, drone["id"])
        old_pass = self.preflight(first["id"])
        with SessionLocal() as db:
            db.execute(update(PreflightCheck).where(PreflightCheck.id == old_pass["preflight_id"])
                       .values(created_at=datetime.now(timezone.utc) - timedelta(minutes=31)))
            db.commit()
        self.act("op1")
        self.assertEqual(self.call("POST", f"/missions/{first['id']}/start", 409, json={"preflight_id": old_pass["preflight_id"]})
                         .json()["detail"]["code"], "preflight_required")
        # regenerate: the approved mission becomes SUPERSEDED; the order stays CHEMICAL_LOADED
        second = self.call("POST", f"/orders/{oid}/missions/spray", 201, json={"source": "full_field", "altitude_m": 4}).json()
        self.assertEqual(self.call("GET", f"/missions/{first['id']}", 200).json()["status"], "SUPERSEDED")
        self.assertEqual(self.order_status(oid), "CHEMICAL_LOADED")
        fresh_for_old = self.preflight(first["id"])
        self.assertEqual(fresh_for_old["result"], "BLOCKED")
        self.call("POST", f"/missions/{first['id']}/start", 409, json={"preflight_id": fresh_for_old["preflight_id"]})
        self.call("GET", f"/missions/{first['id']}/plan.download", 409)
        self.call("POST", f"/missions/{second['id']}/approve", 200, json={"plan_sha256": second["plan_sha256"], "confirm_reviewed": True})
        passed = self.preflight(second["id"])
        self.assertEqual(passed["result"], "PASS")
        # a PASS for another mission cannot start this one
        self.call("POST", f"/missions/{second['id']}/start", 409, json={"preflight_id": fresh_for_old["preflight_id"]})
        self.call("POST", f"/missions/{second['id']}/start", 200, json={"preflight_id": passed["preflight_id"]})
        # abort returns to CHEMICAL_LOADED; the aborted mission cannot fly again
        aborted = self.call("POST", f"/missions/{second['id']}/abort", 201, json={"is_simulation": True}).json()
        self.assertEqual(aborted["outcome"], "aborted")
        self.assertEqual(self.order_status(oid), "CHEMICAL_LOADED")
        self.call("POST", f"/missions/{second['id']}/start", 409, json={"preflight_id": passed["preflight_id"]})

    def test_weather_timeout_blocks_preflight(self):
        field, order, drone = self.assigned_order()
        mission = self.approved_spray(order["id"])
        self.load(order["id"], drone["id"])

        def boom(request):
            raise httpx.ConnectTimeout("timeout", request=request)

        with patch.object(weather, "_transport", httpx.MockTransport(boom)):
            result = self.preflight(mission["id"])
        self.assertEqual(result["result"], "BLOCKED")
        self.assertIn("weather unavailable", result["blocked_reasons"])

    # ------------------------------------------------------------------ survey + spot map (M6)
    def test_m6_survey_images_and_spot_map_fallback(self):
        field, order, drone = self.assigned_order()
        oid = order["id"]
        self.act("op1")
        survey = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={"altitude_m": 30}).json()
        self.assertTrue(any(i["command"] == 206 for i in self.call("GET", f"/missions/{survey['id']}/plan", 200).json()["mission"]["items"]))
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        pf = self.preflight(survey["id"], SURVEY_CHECKLIST)
        self.assertEqual(pf["result"], "PASS", pf["blocked_reasons"])
        self.call("POST", f"/missions/{survey['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        self.assertEqual(self.order_status(oid), "OPERATOR_ASSIGNED")  # survey does not move the order
        files = [
            ("images[]", ("a.jpg", geotagged_jpeg(*CENTER, yaw=10), "image/jpeg")),
            ("images[]", ("b.jpg", geotagged_jpeg(*CENTER, yaw=10), "image/jpeg")),  # duplicate bytes
            ("images[]", ("far.jpg", geotagged_jpeg(CENTER[0] + 0.01, CENTER[1]), "image/jpeg")),
            ("images[]", ("png.png", b"\x89PNG\r\n\x1a\n" + b"0" * 100, "image/png")),
        ]
        result = self.call("POST", f"/missions/{survey['id']}/survey-images", 200, files=files).json()
        self.assertEqual(len(result["accepted"]), 1)
        self.assertEqual({r["reason"] for r in result["rejected"]},
                         {"duplicate image", "GPS position is not within 100 m of the field", "not a valid JPEG"})
        now = datetime.now(timezone.utc)
        self.call("POST", f"/missions/{survey['id']}/spot-map", 409)  # survey not completed yet
        self.call("POST", f"/missions/{survey['id']}/log", 201, json={"outcome": "completed", "is_simulation": True,
                                                                      "started_at": (now - timedelta(minutes=5)).isoformat(), "ended_at": now.isoformat()})
        with patch.object(drone_jobs, "aerial_model_state", return_value={"released": False, "status": {"state": "disabled_below_release_bar"},
                                                                          "registry_status": "PLANNED", "reason": "aerial model below release bar"}):
            spot = self.call("POST", f"/missions/{survey['id']}/spot-map", 202).json()
            self.assertEqual(spot["status"], "model_unavailable")
            spot_view = self.call("GET", f"/spot-maps/{spot['spot_map_id']}", 200).json()
            self.assertTrue(spot_view["cells"])
            self.assertTrue(all(c["score"] is None for c in spot_view["cells"]))
            self.assertEqual(self.call("GET", f"/missions/{survey['id']}", 200).json()["latest_spot_map_id"], spot["spot_map_id"])
            refused = self.call("POST", f"/orders/{oid}/missions/spray", 409, json={"source": "aerial_model", "spot_map_id": spot["spot_map_id"]}).json()
            self.assertEqual(refused["detail"]["code"], "spot_map_not_usable")
            self.assertIn("Spray area chosen by the operator on the map (aerial AI model not available)", refused["detail"]["message"])
        self.call("POST", f"/orders/{oid}/missions/spray", 409, json={"source": "operator_manual", "spot_map_id": spot["spot_map_id"]})
        self.call("PUT", f"/spot-maps/{spot['spot_map_id']}/selection", 422, json={"cell_ids": ["r999c999"]})
        chosen = [c["id"] for c in spot_view["cells"][:6]]
        self.call("PUT", f"/spot-maps/{spot['spot_map_id']}/selection", 200, json={"cell_ids": chosen})
        manual = self.call("POST", f"/orders/{oid}/missions/spray", 201, json={"source": "operator_manual", "spot_map_id": spot["spot_map_id"]}).json()
        self.assertEqual(manual["spray_cell_source"], "operator_manual")
        self.assertEqual(manual["fallback_notice"], "Spray area chosen by the operator on the map (aerial AI model not available)")
        self.assertLess(manual["spray_area_ha"], 0.05)
        self.act("farmer")
        self.call("GET", f"/spot-maps/{spot['spot_map_id']}", 200)
        self.call("PUT", f"/spot-maps/{spot['spot_map_id']}/selection", 403, json={"cell_ids": chosen})
        self.act("farmer2")
        self.call("GET", f"/spot-maps/{spot['spot_map_id']}", 404)

    def test_spot_map_job_with_stubbed_released_model_and_detects_rule(self):
        """The aerial model is stubbed here (tests only) to exercise georeferencing, the job and the compatibility rule."""
        field, order, drone = self.assigned_order()
        oid = order["id"]
        self.act("op1")
        survey = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={"altitude_m": 120}).json()
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        pf = self.preflight(survey["id"], SURVEY_CHECKLIST)
        self.call("POST", f"/missions/{survey['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        self.call("POST", f"/missions/{survey['id']}/survey-images", 200,
                  files=[("images[]", ("a.jpg", geotagged_jpeg(*CENTER, yaw=0), "image/jpeg"))])
        now = datetime.now(timezone.utc)
        self.call("POST", f"/missions/{survey['id']}/log", 201, json={"outcome": "completed", "is_simulation": True,
                                                                      "started_at": (now - timedelta(minutes=5)).isoformat(), "ended_at": now.isoformat()})
        prob = [[0.1] * 10 for _ in range(10)]
        prob[5][5] = 0.9
        state = {"released": True, "registry_status": "AVAILABLE", "reason": None,
                 "status": {"state": "ready", "detects": "disease_symptom", "operating_threshold": 0.5, "model_name": "stub", "model_version": "0"}}
        stub_result = {"status": "ok", "model_name": "stub", "model_version": "0", "detects": "disease_symptom",
                       "grid": {"rows": 10, "cols": 10, "prob": prob}, "image_score": 0.9, "threshold": 0.5,
                       "abstain_reason": None, "inference_ms": 1.0, "device": "cpu"}
        with patch.object(drone_jobs, "aerial_model_state", return_value=state), \
                patch("backend.app.services.aerial_inference.analyze_aerial_image", return_value=stub_result):
            queued = self.call("POST", f"/missions/{survey['id']}/spot-map", 202).json()
            self.assertEqual(queued["status"], "queued")
            drone_jobs.run_spot_map_job(queued["job_id"])
            spot = self.call("GET", f"/spot-maps/{queued['spot_map_id']}", 200).json()
            self.assertEqual(spot["status"], "ok", spot["reason"])
            flagged = [c for c in spot["cells"] if c["flagged"]]
            self.assertTrue(0 < len(flagged) < len(spot["cells"]))
            mission = self.call("POST", f"/orders/{oid}/missions/spray", 201, json={"source": "aerial_model", "spot_map_id": queued["spot_map_id"]}).json()
            self.assertEqual(mission["spray_cell_source"], "aerial_model")
            self.assertIsNone(mission["fallback_notice"])
            # a weed model must never place spots for a disease order
            weed_state = copy.deepcopy(state)
            weed_state["status"]["detects"] = "weed"
            with patch.object(drone_jobs, "aerial_model_state", return_value=weed_state):
                self.assertEqual(self.call("POST", f"/orders/{oid}/missions/spray", 409,
                                           json={"source": "aerial_model", "spot_map_id": queued["spot_map_id"]}).json()["detail"]["code"],
                                 "spot_map_not_usable")
            # an operator edit of the flagged cells is recorded as aerial_model_edited
            self.call("PUT", f"/spot-maps/{queued['spot_map_id']}/selection", 200, json={"cell_ids": [flagged[0]["id"]]})
            edited = self.call("POST", f"/orders/{oid}/missions/spray", 201, json={"source": "aerial_model", "spot_map_id": queued["spot_map_id"],
                                                                                   "min_segment_m": 1}).json()
            self.assertEqual(edited["spray_cell_source"], "aerial_model_edited")

    # ------------------------------------------------------------------ logs & CSV (L2, L3)
    def test_l2_csv_scope_and_simulation_filter_and_l3_reminder(self):
        field, order, drone = self.assigned_order()
        mission = self.approved_spray(order["id"])
        self.load(order["id"], drone["id"])
        pf = self.preflight(mission["id"])
        self.call("POST", f"/missions/{mission['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        now = datetime.now(timezone.utc)
        log = self.call("POST", f"/missions/{mission['id']}/log", 201, json={
            "outcome": "completed", "is_simulation": False, "started_at": (now - timedelta(minutes=9)).isoformat(), "ended_at": now.isoformat(),
            "area_sprayed_ha": mission["spray_area_ha"], "notes": "=HYPERLINK(\"x\")"}).json()
        csv_text = self.call("GET", "/mission-logs/export.csv", 200).content.decode("utf-8")
        self.assertTrue(csv_text.startswith("﻿\"log_id\""))
        self.assertIn(log["id"], csv_text)
        self.assertIn("'=HYPERLINK", csv_text)
        self.assertIn(f"{CENTER[0]:.4f}"[:6], csv_text)
        self.make_operator("op2", east(9))
        self.act("op2")
        self.assertNotIn(log["id"], self.call("GET", "/mission-logs/export.csv", 200).text)
        self.call("POST", f"/mission-logs/{log['id']}/mark-reported", 404, json={"reported_on": date.today().isoformat()})
        self.act("admin")
        self.assertIn(log["id"], self.call("GET", "/admin/drone/mission-logs/export.csv", 200).text)
        with SessionLocal() as db:
            db.execute(update(MissionLog).where(MissionLog.id == log["id"]).values(is_simulation=True))
            db.commit()
        self.act("op1")
        self.assertNotIn(log["id"], self.call("GET", "/mission-logs/export.csv", 200).text)
        self.assertIn(log["id"], self.call("GET", "/mission-logs/export.csv?include_simulation=true", 200).text)
        with SessionLocal() as db:
            db.execute(update(MissionLog).where(MissionLog.id == log["id"]).values(is_simulation=False))
            db.commit()
            counts = drone_jobs.sweep(db, now=now + timedelta(days=2))
            self.assertEqual(counts["reporting_reminders"], 0)
            drone_jobs.sweep(db, now=now + timedelta(days=5, minutes=1))
            drone_jobs.sweep(db, now=now + timedelta(days=6))  # idempotent
            reminders = db.scalar(select(func.count()).select_from(UserNotification).where(
                UserNotification.owner_id == self.ids["op1"], UserNotification.notification_type == "DRONE_REPORTING_REMINDER"))
            self.assertEqual(reminders, 1)
            drone_jobs.sweep(db, now=now + timedelta(days=15))
        self.assertEqual(self.order_status(order["id"]), "CLOSED")  # auto-closed 14 days after completion
        self.call("POST", f"/mission-logs/{log['id']}/mark-reported", 200, json={"reported_on": date.today().isoformat(), "reference": "R-1"})
        self.call("POST", f"/mission-logs/{log['id']}/mark-reported", 409, json={"reported_on": date.today().isoformat()})

    # ------------------------------------------------------------------ roles & admin (R1–R3)
    def test_r_roles_and_admin_decisions(self):
        self.act("storeA")
        store = self.call("POST", "/stores/register", 201, json={
            "business_name": "S", "licence_number": "L1", "licence_issuing_authority": "A", "licence_valid_until": "2030-01-01",
            "contact_phone": "+91 98765 43210", "address": "x", "district": "D", "state": "S", "location": east(1)}).json()
        self.assertEqual(store["verification_status"], "PENDING")
        self.assertEqual(self.call("POST", "/operators/register", 409, json={
            "full_name": "x", "rpc_number": "r", "rpc_valid_until": "2030-01-01", "contact_phone": "+91 98765 43210",
            "base_location": east(1)}).json()["detail"]["code"], "profile_exists")
        self.assertEqual(self.call("GET", "/stores/me/offers", 403).json()["detail"]["code"], "profile_not_verified")
        self.call("PATCH", "/users/me", json={"role": "admin"})
        with SessionLocal() as db:
            self.assertEqual(db.get(User, self.ids["storeA"]).role, "farmer")
        self.act("farmer")
        self.assertEqual(self.call("GET", "/stores/me", 403).json()["detail"]["code"], "role_required")
        self.call("GET", "/admin/drone/verifications?kind=store", 403)
        self.act("admin")
        self.assertEqual(self.call("POST", "/stores/register", 403, json={
            "business_name": "S", "licence_number": "L1", "licence_issuing_authority": "A", "licence_valid_until": "2030-01-01",
            "contact_phone": "+91 98765 43210", "address": "x", "district": "D", "state": "S", "location": east(1)}).json()["detail"]["code"], "role_required")
        pending = self.call("GET", "/admin/drone/verifications?kind=store&status=PENDING", 200).json()
        self.assertIn(store["id"], [p["id"] for p in pending])
        self.call("POST", f"/admin/drone/stores/{store['id']}/verification", 422, json={"decision": "APPROVE", "note": "looked at it", "document_checked": False})
        self.call("POST", f"/admin/drone/stores/{store['id']}/verification", 422, json={"decision": "APPROVE", "note": "ok", "document_checked": True})
        self.call("POST", f"/admin/drone/stores/{store['id']}/verification", 200,
                  json={"decision": "APPROVE", "note": "licence copy seen; authority confirmed", "document_checked": True})
        with SessionLocal() as db:
            self.assertEqual(db.get(User, self.ids["storeA"]).role, "store")
        # SUSPEND withdraws open offers
        self.act("storeA")
        self.call("PUT", "/stores/me/stock", 200, json={"items": [{"product_key": PRODUCT, "in_stock": True}]})
        self.call("PUT", "/stores/me/stock", 422, json={"items": [{"product_key": "rice.brown_spot.pending_fixture.x", "in_stock": True}]})
        field = self.make_field()
        order = self.create_order(field["id"], self.make_analysis(field["id"])).json()
        self.assertEqual(len(self.offers("storeA", "stores")), 1)
        self.act("admin")
        self.call("POST", f"/admin/drone/stores/{store['id']}/verification", 200, json={"decision": "SUSPEND", "note": "complaint under review"})
        with SessionLocal() as db:
            statuses = db.scalars(select(OrderOffer.status).where(OrderOffer.order_id == order["id"])).all()
            self.assertEqual(statuses, ["WITHDRAWN"])
            decisions = db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.event_type == "verification.decided",
                                                                                   AuditLog.resource_id == store["id"]))
            self.assertEqual(decisions, 2)
        self.assertEqual(self.order_status(order["id"]), "NO_STORE_AVAILABLE")
        self.act("storeA")
        self.assertEqual(self.call("GET", "/stores/me/offers", 403).json()["detail"]["code"], "profile_not_verified")
        # licence change re-triggers verification
        self.act("admin")
        self.call("POST", f"/admin/drone/stores/{store['id']}/verification", 200, json={"decision": "REINSTATE", "note": "resolved"})
        self.act("storeA")
        updated = self.call("PATCH", "/stores/me", 200, json={"licence_number": "L2"}).json()
        self.assertEqual(updated["verification_status"], "PENDING")

    # ------------------------------------------------------------------ push
    def test_push_subscription_allow_list_and_ownership(self):
        self.assertEqual(self.call("GET", "/push/vapid-public-key", 200).json()["enabled"], False)
        keys = {"p256dh": "B" * 87, "auth": "a" * 22}
        self.call("POST", "/push/subscriptions", 422, json={"endpoint": "https://evil.example.com/x", "keys": keys})
        sub = self.call("POST", "/push/subscriptions", 201, json={"endpoint": f"https://fcm.googleapis.com/fcm/send/{uuid4()}", "keys": keys}).json()
        self.act("farmer2")
        self.call("DELETE", f"/push/subscriptions/{sub['id']}", 404)
        self.act("farmer")
        self.call("DELETE", f"/push/subscriptions/{sub['id']}", 204)

    # ------------------------------------------------------------------ video (V1, V2, V3/V4)
    def make_clip(self, seconds: float, fmt="mp4", codec="libx264", size=(64, 48), fps=10) -> bytes:
        import av
        import numpy as np

        buffer = io.BytesIO()
        with av.open(buffer, mode="w", format=fmt) as container:
            stream = container.add_stream(codec, rate=fps)
            stream.width, stream.height = size
            stream.pix_fmt = "yuv420p"
            for index in range(max(1, int(seconds * fps))):
                frame = av.VideoFrame.from_ndarray(np.full((size[1], size[0], 3), (index * 7) % 255, dtype=np.uint8), format="rgb24")
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        return buffer.getvalue()

    def video_count(self):
        directory = self.upload_dir / "videos"
        return len(list(directory.glob("*"))) if directory.exists() else 0

    def test_v2_video_rejections_store_nothing(self):
        field = self.make_field()
        files_before = self.video_count()
        with SessionLocal() as db:
            jobs_before = db.scalar(select(func.count()).select_from(BackgroundJob).where(BackgroundJob.job_type == "VIDEO_INFERENCE"))
        cases = [
            (b"just some text pretending" * 10, "clip.mp4", 415),
            (b"GIF89a" + b"\0" * 200, "clip.gif", 415),
            (b"RIFF\0\0\0\0AVI LIST" + b"\0" * 200, "clip.avi", 415),
            (self.make_clip(0.5), "short.mp4", 422),
            (self.make_clip(45, size=(32, 32), fps=2), "long.mp4", 422),
        ]
        for payload, name, expected in cases:
            with self.subTest(name=name):
                response = self.call("POST", "/video-analyses", files={"video": (name, payload, "video/mp4")}, data={"field_id": field["id"]})
                self.assertEqual(response.status_code, expected, response.text)
        with patch.dict(os.environ, {"AGRIGUARDIAN_VIDEO_MAX_MB": "0.001"}):
            self.call("POST", "/video-analyses", 413, files={"video": ("big.mp4", self.make_clip(3), "video/mp4")})
        self.assertEqual(self.video_count(), files_before)
        with SessionLocal() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(BackgroundJob).where(BackgroundJob.job_type == "VIDEO_INFERENCE")), jobs_before)
        self.act("farmer2")
        self.call("POST", "/video-analyses", 404, files={"video": ("c.mp4", self.make_clip(3), "video/mp4")}, data={"field_id": field["id"]})

    def test_v1_v3_v4_video_queue_and_job_outcomes(self):
        field = self.make_field()
        queued = self.call("POST", "/video-analyses", 202, files={"video": ("crop.mp4", self.make_clip(3), "video/mp4")},
                           data={"field_id": field["id"]}).json()
        self.assertEqual(queued["media_type"], "video")
        self.assertEqual(queued["status"], "QUEUED")
        with SessionLocal() as db:
            job = db.get(BackgroundJob, queued["job_id"])
            self.assertEqual((job.job_type, job.status), ("VIDEO_INFERENCE", "QUEUED"))
        abstained_result = {
            "health_status": "uncertain", "health_confidence": None, "condition": None, "confidence": None, "top_predictions": [],
            "model_name": "EfficientNet-B0 Health Gate", "model_version": "V2", "inference_ms": 1.0, "device": "cpu",
            "condition_classifier_used": False, "abstained": True, "crop_check": None,
            "media": {"type": "video", "duration_s": 3.0, "frames_sampled": 3, "frames_usable": 0}, "frames": [],
            "aggregation": {"method": "vote_v1", "agreeing_frames": 0, "required_frames": 3, "reason": "too few clear frames"},
            "representative_frame": Image.new("RGB", (8, 8)),
        }
        with patch("backend.app.services.video_analysis.analyze_video", return_value=abstained_result):
            drone_jobs.run_video_job(queued["job_id"])
        record = self.call("GET", f"/video-analyses/{queued['analysis_id']}", 200).json()
        self.assertEqual(record["status"], "completed")
        self.assertTrue(record["abstained"])
        self.assertLessEqual(record["frame_summary"]["media"]["frames_sampled"], 16)
        self.assertEqual(self.call("GET", f"/analyses/{queued['analysis_id']}", 200).json()["id"], queued["analysis_id"])
        self.assertEqual(self.call("GET", f"/treatments/lookup?analysis_id={queued['analysis_id']}", 200).json()["status"], "analysis_abstained")
        # V4: models unavailable -> generic failure, no prediction stored
        second = self.call("POST", "/video-analyses", 202, files={"video": ("crop.mp4", self.make_clip(3), "video/mp4")}).json()
        with patch("backend.app.services.video_analysis.analyze_video", side_effect=RuntimeError("Health Gate unavailable")):
            drone_jobs.run_video_job(second["job_id"])
        failed = self.call("GET", f"/video-analyses/{second['analysis_id']}", 200).json()
        self.assertEqual(failed["status"], "failed")
        self.assertIsNone(failed["disease_name"])
        self.assertIsNone(failed["health_status"])
        self.assertTrue(failed["failure_reason"])
        self.act("farmer2")
        self.call("GET", f"/video-analyses/{queued['analysis_id']}", 404)


if __name__ == "__main__":
    unittest.main()
