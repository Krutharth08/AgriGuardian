"""QA agent tests for the drone feature: flows and gaps not covered by tests/test_drone_*.py.

Covers: cancellation from every state (and lock-out afterwards), the §B role/permission matrix
(every role against every drone endpoint, expecting the correct 401/403/404), QGroundControl plan
geometry for PX4 and ArduPilot (geofence = field ⊕ buffer, waypoints inside it, spray commands only
inside the spray pass), Open-Meteo fail-closed variants at the HTTP transport layer, boundary inputs,
and operator-offer timeouts.

What is replaced (tests only), exactly as in tests/test_drone_api.py:
- the Supabase token lookup (`get_current_user` dependency override);
- Open-Meteo (httpx.MockTransport in backend.app.services.weather._transport);
- the treatment knowledge base directory: a temp dir with the SYNTHETIC verified fixture entry from
  tests/test_drone_treatment_kb.py (example.org sources). data/treatments/ is never touched;
- analysis rows are inserted directly with a fixed condition (no model is run).

Known defects are marked with ``unittest.expectedFailure`` and a QA bug id from docs/drone/QA_REPORT.md.
Remove the decorator when the bug is fixed (the test then passes normally).

Runs only when AGRIGUARDIAN_DB_TESTS=1 and POSTGRES_DB contains "test".
"""
from __future__ import annotations

import copy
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
    from shapely.geometry import LineString, Point, shape
    from sqlalchemy import func, select, update

    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.core.rate_limit import limiter
    from backend.app.main import app
    from backend.app.services import drone_jobs, weather
    from backend.app.services.treatment_kb import kb
    from database.models import (
        Analysis, AuditLog, CropCycle, OperatorProfile, OrderOffer, OrderStatusHistory, PreflightCheck, StoreProfile,
        TreatmentOrder, User, UserNotification,
    )
    from database.session import SessionLocal

from tests.test_drone_treatment_kb import FIXTURE_CHEMICAL, document

LAT0, LON0 = 29.3, 76.4  # away from the areas used by tests/test_drone_api.py
KY = 111319.49
KX = KY * math.cos(math.radians(LAT0))
PRODUCT = FIXTURE_CHEMICAL["id"]
KVK = "No verified recommendation — contact your local KVK/agriculture officer."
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
CANCELLABLE = ("AWAITING_STORE", "NO_STORE_AVAILABLE", "AWAITING_OPERATOR", "NO_OPERATOR_AVAILABLE", "OPERATOR_ASSIGNED",
               "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED")


def rect(lat, lon, w_m=100.0, h_m=100.0):
    dx, dy = w_m / KX, h_m / KY
    return {"type": "Polygon", "coordinates": [[[lon, lat], [lon + dx, lat], [lon + dx, lat + dy], [lon, lat + dy], [lon, lat]]]}


def l_shape(lat, lon):
    pts = [(0, 0), (120, 0), (120, 40), (40, 40), (40, 110), (0, 110), (0, 0)]
    return {"type": "Polygon", "coordinates": [[[lon + x / KX, lat + y / KY] for x, y in pts]]}


def to_m(geom):
    import numpy as np
    import shapely
    return shapely.transform(geom, lambda c: np.column_stack(((c[:, 0] - LON0) * KX, (c[:, 1] - LAT0) * KY)))


def geotagged_jpeg(lat, lon):
    image = Image.new("RGB", (320, 240), (30, 120, 40))
    exif = Image.Exif()
    gps = exif.get_ifd(0x8825)

    def dms(value):
        value = abs(value)
        d = int(value)
        m = int((value - d) * 60)
        return (float(d), float(m), round((value - d - m / 60) * 3600, 4))

    gps[1], gps[2], gps[3], gps[4] = "N", dms(lat), "E", dms(lon)
    gps[17] = 0.0
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def plan_geometry(plan):
    """(geofence polygon lon/lat, waypoint points, spray-ON legs, spray command count, spray left on at end)."""
    fence = plan["geoFence"]["polygons"][0]
    ring = [(p[1], p[0]) for p in fence["polygon"]]
    fence_poly = shape({"type": "Polygon", "coordinates": [ring + [ring[0]]]})
    on, last, legs, waypoints, sprays = False, None, [], [], 0
    for item in plan["mission"]["items"]:
        cmd, p = item["command"], item["params"]
        if cmd == 16:
            pt = (p[5], p[4])
            waypoints.append(Point(pt))
            if on and last is not None:
                legs.append(LineString([last, pt]))
            last = pt
        elif cmd in (181, 183, 187):
            sprays += 1
            if cmd == 183:
                on = p[1] >= 1500  # fixture actuator: pwm_on 1900 / pwm_off 1100
            elif cmd == 181:
                on = p[1] == 1
            else:
                on = any(v == 1 for v in p[:6] if v is not None)
    return fence_poly, waypoints, legs, sprays, on


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class QADroneBase(unittest.TestCase):
    """Shared fixtures. Not collected on its own (no test_ methods)."""

    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.tmp = Path(tempfile.mkdtemp(prefix="qa-drone-test-"))
        cls.kb_dir = cls.tmp / "kb"
        cls.kb_dir.mkdir()
        shutil.copy(ROOT / "data/treatments/schema.json", cls.kb_dir / "schema.json")
        (cls.kb_dir / "rice.json").write_text(json.dumps(document(FIXTURE_CHEMICAL)), encoding="utf-8")
        cls.weather_handler = [lambda request: httpx.Response(200, json=GOOD_WEATHER)]
        cls.weather_requests = []

        def transport(request):
            cls.weather_requests.append(request)
            return cls.weather_handler[0](request)

        cls.patches = [
            patch.object(kb, "_directory", cls.kb_dir),
            patch.dict(os.environ, {"AGRIGUARDIAN_DRONE_UPLOAD_DIR": str(cls.tmp / "uploads")}),
            patch.object(weather, "_transport", httpx.MockTransport(transport)),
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
        self.weather_handler[0] = lambda request: httpx.Response(200, json=GOOD_WEATHER)
        self.weather_requests.clear()
        now = datetime.now(timezone.utc)
        self.ids = {name: uuid4() for name in ("farmer", "farmer2", "storeA", "storeB", "storeP", "op1", "op2", "opP", "admin")}
        with SessionLocal() as db:
            db.execute(update(StoreProfile).where(StoreProfile.suspended_at.is_(None)).values(suspended_at=now))
            db.execute(update(OperatorProfile).where(OperatorProfile.suspended_at.is_(None)).values(suspended_at=now))
            for name, uid in self.ids.items():
                db.add(User(id=uid, email=f"{uid}@example.test", name=f"Name {name}", phone="+911234567890" if name == "farmer" else None,
                            role="admin" if name == "admin" else "farmer", language="en", created_at=now, updated_at=now))
            db.commit()
        self.farm = None
        self.act("farmer")

    def tearDown(self):
        app.dependency_overrides.pop(get_current_user, None)

    # ---------------------------------------------------------------- helpers
    def act(self, name):
        if name is None:
            app.dependency_overrides.pop(get_current_user, None)
            return
        uid = self.ids[name]
        principal = AuthenticatedUser(uid, f"{uid}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal

    def call(self, method, path, expected=None, **kwargs):
        response = self.client.request(method, "/api/v1" + path, **kwargs)
        if expected is not None:
            self.assertEqual(response.status_code, expected, f"{method} {path}: {response.text[:400]}")
        return response

    def make_field(self, boundary=None, *, offset=0):
        self.act("farmer")
        if self.farm is None:
            self.farm = self.call("POST", "/farms", 201, json={"name": "Farm", "owner_name": "Owner", "state": "Haryana",
                                                               "district": "Karnal", "village": "Qapur"}).json()
        boundary = boundary or rect(LAT0 + offset * 0.003, LON0)
        return self.call("POST", "/fields", 201, json={"farm_id": self.farm["id"], "name": f"Plot {offset}", "boundary": boundary}).json()

    def make_analysis(self, field_id, *, disease="Brown Spot", crop="Rice", abstained=False):
        with SessionLocal() as db:
            cycle = CropCycle(field_id=field_id, crop_name=crop, season="Kharif 2026")
            db.add(cycle)
            db.flush()
            analysis = Analysis(owner_id=self.ids["farmer"], field_id=field_id, crop_cycle_id=cycle.id, analysis_type="disease_detection",
                                status="completed", health_status="uncertain" if abstained else "unhealthy",
                                disease_name=None if abstained else disease, abstained=abstained, crop_name=crop, condition_classifier_used=True)
            db.add(analysis)
            db.commit()
            return str(analysis.id)

    def approve(self, kind, subject_id):
        self.act("admin")
        self.call("POST", f"/admin/drone/{kind}/{subject_id}/verification", 200,
                  json={"decision": "APPROVE", "note": "licence copy seen; issuing authority checked", "document_checked": True})

    def center(self):
        return (LAT0 + 50 / KY, LON0 + 50 / KX)

    def east(self, km):
        c = self.center()
        return {"lat": c[0], "lon": c[1] + km * 1000 / KX}

    def make_store(self, name, km, *, verify=True):
        self.act(name)
        store = self.call("POST", "/stores/register", 201, json={
            "business_name": f"Store {name}", "licence_number": f"LIC-{name}", "licence_issuing_authority": "Dept. of Agriculture",
            "licence_valid_until": (date.today() + timedelta(days=365)).isoformat(), "contact_phone": "+91 98765 43210",
            "address": "Main road", "district": "Karnal", "state": "Haryana", "location": self.east(km), "service_radius_km": 25}).json()
        self.call("PUT", "/stores/me/stock", 200, json={"items": [{"product_key": PRODUCT, "in_stock": True}]})
        if verify:
            self.approve("stores", store["id"])
        return store

    def make_operator(self, name, km, *, autopilot="ardupilot", verify=True):
        self.act(name)
        operator = self.call("POST", "/operators/register", 201, json={
            "full_name": f"Pilot {name}", "rpc_number": f"RPC-{name}", "rpc_valid_until": (date.today() + timedelta(days=365)).isoformat(),
            "contact_phone": "+91 91234 56789", "base_location": self.east(km), "service_radius_km": 50}).json()
        actuator = {"kind": "servo", "channel": 9, "pwm_on": 1900, "pwm_off": 1100} if autopilot == "ardupilot" else {"kind": "actuator", "index": 1}
        drone = self.call("POST", "/operators/me/drones", 201, json={
            "uin": f"UIN-{uuid4().hex[:10]}", "make_model": "QA X8", "autopilot": autopilot, "tank_capacity_l": 10, "spray_swath_m": 5,
            "spray_actuator": actuator, "camera": {"hfov_deg": 73.7, "image_width_px": 4000, "image_height_px": 3000}}).json()
        if verify:
            self.approve("operators", operator["id"])
            self.approve("drones", drone["id"])
        return operator, drone

    def order(self, field, **overrides):
        analysis = self.make_analysis(field["id"])
        self.act("farmer")
        body = {"analysis_id": analysis, "product_key": PRODUCT, "ack_ai_observation": True, "ack_label_dose": True, **overrides}
        return self.call("POST", "/orders", 201, json=body).json()

    def my_offer(self, name, party, order_id):
        self.act(name)
        offers = [o for o in self.call("GET", f"/{party}/me/offers", 200).json() if o["order_id"] == order_id]
        self.assertEqual(len(offers), 1, f"{name} offers for {order_id}: {offers}")
        return offers[0]["offer_id"]

    def store_accept(self, order_id, name="storeA"):
        self.act(name)
        return self.call("POST", f"/stores/me/offers/{self.my_offer(name, 'stores', order_id)}/accept", 200).json()

    def operator_accept(self, order_id, drone_id, name="op1"):
        self.act(name)
        return self.call("POST", f"/operators/me/offers/{self.my_offer(name, 'operators', order_id)}/accept", 200,
                         json={"drone_id": drone_id}).json()

    def approved_spray(self, order_id, source="full_field", op="op1"):
        self.act(op)
        mission = self.call("POST", f"/orders/{order_id}/missions/spray", 201, json={"source": source}).json()
        self.call("POST", f"/missions/{mission['id']}/approve", 200, json={"plan_sha256": mission["plan_sha256"], "confirm_reviewed": True})
        return mission

    def load(self, order_id, drone_id, store="storeA", expected=201):
        self.act(store)
        return self.call("POST", f"/orders/{order_id}/load", expected, json={
            "drone_id": drone_id, "batch_number": "B-7", "quantity_value": 2.0, "quantity_unit": "kg",
            "expiry_date": (date.today() + timedelta(days=100)).isoformat()})

    def preflight(self, mission_id, checklist=None, op="op1"):
        self.act(op)
        return self.call("POST", f"/missions/{mission_id}/preflight", 201, json={"checklist": checklist or CHECKLIST_ALL}).json()

    def status_of(self, order_id):
        with SessionLocal() as db:
            return db.get(TreatmentOrder, order_id).status

    def expire_offers(self, order_id):
        with SessionLocal() as db:
            db.execute(update(OrderOffer).where(OrderOffer.order_id == order_id, OrderOffer.status == "OFFERED")
                       .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            db.commit()

    def counts(self, order_id):
        with SessionLocal() as db:
            return (db.scalar(select(func.count()).select_from(OrderStatusHistory).where(OrderStatusHistory.order_id == order_id)),
                    db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.resource_id == order_id)),
                    db.get(TreatmentOrder, order_id).version)

    def order_in_state(self, state, offset):
        """Create a farmer order and drive it to `state` with the parties of this test (storeA, op1)."""
        field = self.make_field(offset=offset)
        order = self.order(field)
        oid = order["id"]
        if state == "AWAITING_STORE":
            return oid, None
        if state == "NO_STORE_AVAILABLE":
            self.expire_offers(oid)
            self.act("farmer")
            self.call("GET", f"/orders/{oid}", 200)
            return oid, None
        self.store_accept(oid)
        if state == "AWAITING_OPERATOR":
            return oid, None
        if state == "NO_OPERATOR_AVAILABLE":
            self.expire_offers(oid)
            self.act("farmer")
            self.call("GET", f"/orders/{oid}", 200)
            return oid, None
        self.operator_accept(oid, self.drone["id"])
        if state == "OPERATOR_ASSIGNED":
            return oid, None
        mission = self.approved_spray(oid)
        if state == "SPRAY_PLAN_APPROVED":
            return oid, mission
        self.load(oid, self.drone["id"])
        if state == "CHEMICAL_LOADED":
            return oid, mission
        pf = self.preflight(mission["id"])
        self.call("POST", f"/missions/{mission['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        if state == "IN_FLIGHT":
            return oid, mission
        now = datetime.now(timezone.utc)
        self.call("POST", f"/missions/{mission['id']}/log", 201, json={
            "outcome": "completed", "is_simulation": True, "started_at": (now - timedelta(minutes=5)).isoformat(),
            "ended_at": now.isoformat(), "area_sprayed_ha": mission["spray_area_ha"]})
        if state == "FLIGHT_COMPLETED":
            return oid, mission
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/feedback", 201, json={"rating": 5, "efficacy": "too_early"})
        return oid, mission  # CLOSED


class QACancellationTests(QADroneBase):
    def setUp(self):
        super().setUp()
        self.store = self.make_store("storeA", 2)
        self.operator, self.drone = self.make_operator("op1", 3)

    def test_cancel_from_every_cancellable_state(self):
        for offset, state in enumerate(CANCELLABLE):
            with self.subTest(state=state):
                oid, _mission = self.order_in_state(state, offset)
                self.assertEqual(self.status_of(oid), state)
                history_before, audit_before, version_before = self.counts(oid)
                self.act("farmer")
                body = self.call("POST", f"/orders/{oid}/cancel", 200, json={"reason": f"QA cancel from {state}"}).json()
                self.assertEqual(body["status"], "CANCELLED")
                history_after, audit_after, version_after = self.counts(oid)
                self.assertEqual(history_after, history_before + 1)
                self.assertGreater(audit_after, audit_before)
                self.assertEqual(version_after, version_before + 1)
                with SessionLocal() as db:
                    self.assertEqual(db.scalar(select(func.count()).select_from(OrderOffer)
                                               .where(OrderOffer.order_id == oid, OrderOffer.status == "OFFERED")), 0)
                    notified = set(db.scalars(select(UserNotification.owner_id).where(
                        UserNotification.resource_id == oid, UserNotification.title == "Order cancelled")).all())
                    order = db.get(TreatmentOrder, oid)
                    self.assertEqual(order.cancel_reason, f"QA cancel from {state}")
                    self.assertIsNotNone(order.closed_at)
                if state not in ("AWAITING_STORE", "NO_STORE_AVAILABLE"):
                    self.assertIn(self.ids["storeA"], notified, "store must be told about the cancellation")
                if state in ("OPERATOR_ASSIGNED", "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED"):
                    self.assertIn(self.ids["op1"], notified, "operator must be told about the cancellation")
                if state == "CHEMICAL_LOADED":
                    with SessionLocal() as db:
                        messages = db.scalars(select(UserNotification.message).where(
                            UserNotification.resource_id == oid, UserNotification.title == "Order cancelled")).all()
                    self.assertTrue(all("Return/secure the loaded chemical per label." in m for m in messages))

    def test_non_cancellable_states_return_409_and_write_nothing(self):
        for offset, state in enumerate(("IN_FLIGHT", "FLIGHT_COMPLETED", "CLOSED"), start=10):
            with self.subTest(state=state):
                oid, _mission = self.order_in_state(state, offset)
                self.assertEqual(self.status_of(oid), state)
                before = self.counts(oid)
                for actor in ("farmer", "admin"):
                    self.act(actor)
                    response = self.call("POST", f"/orders/{oid}/cancel", 409, json={"reason": "QA"})
                    self.assertEqual(response.json()["detail"]["code"], "invalid_transition")
                self.assertEqual(self.counts(oid), before)
        oid, _ = self.order_in_state("AWAITING_STORE", 20)
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/cancel", 200, json={"reason": "first"})
        before = self.counts(oid)
        self.call("POST", f"/orders/{oid}/cancel", 409, json={"reason": "second"})
        self.assertEqual(self.counts(oid), before)

    def test_admin_can_cancel_but_other_parties_cannot(self):
        oid, _ = self.order_in_state("OPERATOR_ASSIGNED", 30)
        for actor in ("farmer2", "storeA", "op1"):
            self.act(actor)
            self.call("POST", f"/orders/{oid}/cancel", 404, json={"reason": "not mine"})
        self.act("admin")
        self.call("POST", f"/orders/{oid}/cancel", 200, json={"reason": "admin intervention"})
        with SessionLocal() as db:
            row = db.scalar(select(OrderStatusHistory).where(OrderStatusHistory.order_id == oid, OrderStatusHistory.to_status == "CANCELLED"))
            self.assertEqual(row.actor_role, "admin")

    def test_cancelled_order_locks_out_store_and_operator(self):
        oid, mission = self.order_in_state("CHEMICAL_LOADED", 40)
        pf = self.preflight(mission["id"])
        self.assertEqual(pf["result"], "PASS")
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/cancel", 200, json={"reason": "weather"})
        # §I.3: cancelled orders hide post-accept data from the store again
        self.act("storeA")
        view = self.call("GET", f"/orders/{oid}", 200).json()
        self.assertIsNone(view["field"]["centroid"])
        self.assertIsNone(view["field"]["village"])
        self.assertIsNone(view["farmer"])
        self.assertIsNone(view["chemical_load"])
        self.call("POST", f"/orders/{oid}/load", 404, json={
            "drone_id": self.drone["id"], "batch_number": "B", "quantity_value": 1, "quantity_unit": "kg",
            "expiry_date": (date.today() + timedelta(days=10)).isoformat()})
        # operator: no new missions, no take-off (even with a PASS recorded before the cancel), no spray plan download
        self.act("op1")
        self.call("POST", f"/orders/{oid}/missions/spray", 409, json={"source": "full_field"})
        self.call("POST", f"/orders/{oid}/missions/survey", 409, json={})
        response = self.call("POST", f"/missions/{mission['id']}/start", 409, json={"preflight_id": pf["preflight_id"]})
        self.assertEqual(response.json()["detail"]["code"], "preflight_required")
        self.call("GET", f"/missions/{mission['id']}/plan.download", 409)
        blocked = self.preflight(mission["id"])
        self.assertEqual(blocked["result"], "BLOCKED")
        self.assertIn("order has ended", blocked["blocked_reasons"])
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/retry-matching", 409, json={})


class QARoleMatrixTests(QADroneBase):
    """Spec §B / §I.1–2: every role against every drone endpoint. Denials must be 401 / 403 / 404 exactly."""

    def test_role_permission_matrix(self):
        store = self.make_store("storeA", 2)
        self.make_store("storeB", 4)              # verified store, not on this order
        self.make_store("storeP", 3, verify=False)  # pending store
        operator, drone = self.make_operator("op1", 3)
        self.make_operator("op2", 5)              # verified operator, not on this order
        self.make_operator("opP", 1, verify=False)  # pending operator
        field = self.make_field(offset=0)
        order = self.order(field)
        oid = order["id"]
        store_offer = self.my_offer("storeA", "stores", oid)
        self.store_accept(oid)
        op_offer = self.my_offer("op1", "operators", oid)
        self.operator_accept(oid, drone["id"])
        self.act("op1")
        survey = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={}).json()
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        spf = self.preflight(survey["id"], SURVEY_CHECKLIST)
        self.call("POST", f"/missions/{survey['id']}/start", 200, json={"preflight_id": spf["preflight_id"]})
        c = self.center()
        self.call("POST", f"/missions/{survey['id']}/survey-images", 200, files=[("images[]", ("a.jpg", geotagged_jpeg(*c), "image/jpeg"))])
        now = datetime.now(timezone.utc)
        log = self.call("POST", f"/missions/{survey['id']}/log", 201, json={"outcome": "completed", "is_simulation": True,
                                                                         "started_at": now.isoformat(), "ended_at": now.isoformat()}).json()
        spot = self.call("POST", f"/missions/{survey['id']}/spot-map", 202).json()["spot_map_id"]
        spray = self.approved_spray(oid)
        mid = spray["id"]
        video_id = self.make_analysis(field["id"])
        with SessionLocal() as db:
            db.execute(update(Analysis).where(Analysis.id == video_id).values(media_type="video"))
            db.commit()
        snapshot = self.counts(oid)

        roles = ["anon", "farmer", "farmer2", "storeP", "storeB", "storeA", "opP", "op2", "op1", "admin"]
        load_body = {"drone_id": drone["id"], "batch_number": "B", "quantity_value": 1, "quantity_unit": "kg",
                     "expiry_date": (date.today() + timedelta(days=30)).isoformat()}
        log_body = {"outcome": "completed", "is_simulation": True, "started_at": now.isoformat(), "ended_at": now.isoformat()}
        S, O = "store", "operator"
        # (method, path, kwargs, kind, allowed roles). kind decides the denial code for the others:
        #   "scoped": get_current_user + object scope -> 404 for out-of-scope
        #   S / O : require_store / require_operator -> 403 role_required (no profile), 403 profile_not_verified (pending),
        #           404 (verified but out of scope)
        #   "admin": require_admin -> 403
        endpoints = [
            ("GET", f"/orders/{oid}", {}, "scoped", {"farmer", "storeA", "op1", "admin"}),
            ("GET", f"/orders/{oid}/timeline", {}, "scoped", {"farmer", "storeA", "op1", "admin"}),
            ("POST", f"/orders/{oid}/cancel", {"json": {"reason": "x"}}, "scoped", {"farmer", "admin"}),
            ("POST", f"/orders/{oid}/retry-matching", {"json": {}}, "scoped", {"farmer"}),
            ("POST", f"/orders/{oid}/feedback", {"json": {"rating": 3, "efficacy": "too_early"}}, "scoped", {"farmer"}),
            ("GET", f"/treatments/lookup?analysis_id={order['analysis_id'] if 'analysis_id' in order else video_id}", {}, "scoped", {"farmer"}),
            ("GET", f"/video-analyses/{video_id}", {}, "scoped", {"farmer"}),
            ("GET", f"/missions/{mid}", {}, "scoped", {"farmer", "op1", "admin"}),
            ("GET", f"/missions/{mid}/plan", {}, "scoped", {"farmer", "op1", "admin"}),
            ("GET", f"/missions/{mid}/weather", {}, "scoped", {"farmer", "op1", "admin"}),
            ("GET", f"/spot-maps/{spot}", {}, "scoped", {"farmer", "op1", "admin"}),
            ("POST", f"/orders/{oid}/load", {"json": load_body}, S, {"storeA"}),
            ("POST", f"/stores/me/offers/{store_offer}/accept", {}, S, set()),
            ("POST", f"/stores/me/offers/{store_offer}/decline", {"json": {}}, S, set()),
            ("POST", f"/operators/me/offers/{op_offer}/accept", {"json": {"drone_id": drone["id"]}}, O, set()),
            ("POST", f"/operators/me/offers/{op_offer}/decline", {"json": {}}, O, set()),
            ("POST", f"/orders/{oid}/missions/survey", {"json": {}}, O, {"op1"}),
            ("POST", f"/orders/{oid}/missions/spray", {"json": {"source": "full_field"}}, O, {"op1"}),
            ("POST", f"/missions/{mid}/approve", {"json": {"plan_sha256": "0" * 64, "confirm_reviewed": True}}, O, {"op1"}),
            ("GET", f"/missions/{mid}/plan.download", {}, O, {"op1"}),
            ("GET", f"/missions/{mid}/plan.meta", {}, O, {"op1"}),
            ("POST", f"/missions/{mid}/preflight", {"json": {"checklist": CHECKLIST_ALL}}, O, {"op1"}),
            ("POST", f"/missions/{mid}/start", {"json": {"preflight_id": str(uuid4())}}, O, {"op1"}),
            ("POST", f"/missions/{mid}/log", {"json": log_body}, O, {"op1"}),
            ("POST", f"/missions/{mid}/abort", {"json": {}}, O, {"op1"}),
            ("POST", f"/missions/{survey['id']}/survey-images", {"files": [("images[]", ("b.jpg", geotagged_jpeg(*c), "image/jpeg"))]}, O, {"op1"}),
            ("POST", f"/missions/{survey['id']}/spot-map", {}, O, {"op1"}),
            ("PUT", f"/spot-maps/{spot}/selection", {"json": {"cell_ids": []}}, O, {"op1"}),
            ("POST", f"/mission-logs/{log['id']}/mark-reported", {"json": {"reported_on": date.today().isoformat()}}, "scoped", {"op1", "admin"}),
            ("GET", "/admin/drone/verifications?kind=store&status=PENDING", {}, "admin", {"admin"}),
            ("GET", "/admin/drone/orders", {}, "admin", {"admin"}),
            ("GET", "/admin/drone/mission-logs/export.csv", {}, "admin", {"admin"}),
            ("POST", f"/admin/drone/stores/{store['id']}/verification", {"json": {"decision": "SUSPEND", "note": "x", "document_checked": False}}, "admin", {"admin"}),
            ("POST", f"/admin/drone/operators/{operator['id']}/verification", {"json": {"decision": "SUSPEND", "note": "x", "document_checked": False}}, "admin", {"admin"}),
            ("POST", f"/admin/drone/drones/{drone['id']}/verification", {"json": {"decision": "SUSPEND", "note": "x", "document_checked": False}}, "admin", {"admin"}),
        ]
        no_store_profile = {"farmer", "farmer2", "opP", "op2", "op1", "admin"}
        no_operator_profile = {"farmer", "farmer2", "storeP", "storeB", "storeA", "admin"}
        failures = []
        checked = 0
        for method, path, kwargs, kind, allowed in endpoints:
            for role in roles:
                if role in allowed:
                    continue  # positive paths are exercised by the flow tests; here we only assert denials
                self.act(None if role == "anon" else role)
                response = self.call(method, path, **copy.deepcopy(kwargs))
                checked += 1
                try:
                    detail = response.json().get("detail")
                except ValueError:
                    detail = None
                code = detail.get("code") if isinstance(detail, dict) else None
                if role == "anon":
                    expected = (401, None)
                elif kind == "scoped":
                    expected = (404, None)
                elif kind == "admin":
                    expected = (403, None)
                elif kind == S:
                    expected = (403, "role_required") if role in no_store_profile else (403, "profile_not_verified") if role == "storeP" else (404, None)
                else:
                    expected = (403, "role_required") if role in no_operator_profile else (403, "profile_not_verified") if role == "opP" else (404, None)
                got = (response.status_code, code if expected[1] else None)
                # the party that already accepted its own offer may get 409 (offer no longer OFFERED) instead of 404
                owner = (kind == S and role == "storeA") or (kind == O and role == "op1")
                if "/offers/" in path and owner and response.status_code in (404, 409):
                    continue
                if got != expected:
                    failures.append(f"{role:8} {method} {path.split('?')[0]} -> {response.status_code} {response.text[:120]} (expected {expected})")
        self.act("farmer")
        self.assertGreaterEqual(checked, 280, "the matrix must exercise every denied role x endpoint pair")
        self.assertEqual(failures, [], "\n" + "\n".join(failures))
        # a denied request must not change anything
        self.assertEqual(self.counts(oid), snapshot)
        with SessionLocal() as db:
            self.assertIsNone(db.get(StoreProfile, store["id"]).suspended_at)
            self.assertIsNone(db.get(OperatorProfile, operator["id"]).suspended_at)

    def test_positive_reads_per_role(self):
        self.make_store("storeA", 2)
        _operator, drone = self.make_operator("op1", 3)
        field = self.make_field(offset=1)
        oid = self.order(field)["id"]
        self.store_accept(oid)
        self.operator_accept(oid, drone["id"])
        mission = self.approved_spray(oid)
        for role in ("farmer", "storeA", "op1", "admin"):
            with self.subTest(role=role):
                self.act(role)
                self.call("GET", f"/orders/{oid}", 200)
                self.call("GET", f"/orders/{oid}/timeline", 200)
                listed = [o["id"] for o in self.call("GET", "/orders", 200).json()]
                self.assertIn(oid, listed)
        for role in ("farmer2", "storeB", "op2"):
            with self.subTest(role=role):
                self.act(role)
                listed = [o["id"] for o in self.call("GET", "/orders", 200).json()]
                self.assertNotIn(oid, listed)
        self.act("storeA")
        self.call("GET", f"/missions/{mission['id']}", 404)  # stores never see missions
        self.act("farmer")
        self.assertEqual(self.call("GET", f"/missions/{mission['id']}", 200).json()["id"], mission["id"])


class QAPlanGeometryTests(QADroneBase):
    """M1/M3 at API level for both autopilots, plus geofence = field ⊕ buffer."""

    def setUp(self):
        super().setUp()
        self.make_store("storeA", 2)

    def assigned(self, boundary, autopilot, offset):
        if not hasattr(self, "drones"):
            self.drones = {"ardupilot": self.make_operator("op1", 3, autopilot="ardupilot")[1],
                           "px4": self.make_operator("op2", 3.5, autopilot="px4")[1]}
        mine, other = ("op1", "op2") if autopilot == "ardupilot" else ("op2", "op1")
        field = self.make_field(boundary, offset=offset)
        oid = self.order(field)["id"]
        self.store_accept(oid)
        self.act(other)  # the nearer operator may get the offer first: it declines, so the order moves on
        for offer in self.call("GET", "/operators/me/offers", 200).json():
            if offer["order_id"] == oid:
                self.call("POST", f"/operators/me/offers/{offer['offer_id']}/decline", 204, json={})
        self.operator_accept(oid, self.drones[autopilot]["id"], name=mine)
        return oid, field

    def check_spray_plan(self, boundary, autopilot, offset):
        oid, field = self.assigned(boundary, autopilot, offset)
        op = "op1" if autopilot == "ardupilot" else "op2"
        self.act(op)
        mission = self.call("POST", f"/orders/{oid}/missions/spray", 201, json={"source": "full_field"}).json()
        response = self.call("GET", f"/missions/{mission['id']}/plan", 200)
        plan = response.json()
        self.assertEqual(response.headers["X-Plan-SHA256"], mission["plan_sha256"])
        self.assertEqual((plan["fileType"], plan["version"], plan["groundStation"]), ("Plan", 1, "QGroundControl"))
        self.assertEqual(plan["mission"]["firmwareType"], 3 if autopilot == "ardupilot" else 12)
        self.assertEqual(plan["mission"]["vehicleType"], 2)
        items = plan["mission"]["items"]
        self.assertEqual(items[0]["command"], 22)
        self.assertEqual(items[-1]["command"], 20)
        for item in items:  # QGC SimpleItem loader requirements
            self.assertEqual(item["type"], "SimpleItem")
            self.assertEqual(len(item["params"]), 7)
            if item["command"] in (16, 22):
                self.assertEqual(item["frame"], 3)
        self.assertIn("rallyPoints", plan)
        self.assertIn("plannedHomePosition", plan["mission"])
        expected_cmds = {183} if autopilot == "ardupilot" else {187}
        self.assertEqual({i["command"] for i in items if i["command"] in (181, 183, 187)}, expected_cmds)
        fence, waypoints, legs, sprays, left_on = plan_geometry(plan)
        self.assertTrue(plan["geoFence"]["polygons"][0]["inclusion"])
        self.assertFalse(left_on, "spray must be OFF before RTL")
        self.assertGreater(len(legs), 0)
        field_poly = shape(field["boundary"])
        expected_fence = to_m(field_poly).buffer(10.0)
        got = to_m(fence)
        self.assertTrue(got.buffer(0.5).contains(to_m(field_poly).buffer(9.5)), "geofence must contain field ⊕ buffer")
        self.assertLess(got.difference(expected_fence).area / expected_fence.area, 0.05, "geofence much larger than field ⊕ buffer")
        for wp in waypoints:
            self.assertTrue(got.buffer(0.05).contains(to_m(wp)), "waypoint outside the geofence")
        for leg in legs:
            self.assertTrue(to_m(field_poly).buffer(0.5).contains(to_m(leg)), "spray-ON leg outside the field")
        # spray OFF legs (transits) are the only legs allowed to leave the field
        return mission

    def test_full_field_plans_rectangle_lshape_px4_and_ardupilot(self):
        cases = [("rect-ardupilot", rect(LAT0, LON0), "ardupilot"), ("lshape-ardupilot", l_shape(LAT0 + 0.003, LON0), "ardupilot"),
                 ("rect-px4", rect(LAT0 + 0.006, LON0), "px4")]
        for offset, (name, boundary, autopilot) in enumerate(cases):
            with self.subTest(case=name):
                self.check_spray_plan(boundary, autopilot, offset)

    def test_survey_plan_has_camera_trigger_and_no_spray(self):
        oid, field = self.assigned(rect(LAT0, LON0, 150, 120), "ardupilot", 0)
        self.act("op1")
        mission = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={"altitude_m": 30, "speed_mps": 5}).json()
        plan = self.call("GET", f"/missions/{mission['id']}/plan", 200).json()
        cmds = [i["command"] for i in plan["mission"]["items"]]
        self.assertFalse({181, 183, 187} & set(cmds))
        triggers = [i for i in plan["mission"]["items"] if i["command"] == 206]
        self.assertEqual(len(triggers), 2)
        self.assertGreater(triggers[0]["params"][0], 0)
        self.assertEqual(triggers[-1]["params"][0], 0)
        fence, waypoints, _legs, _s, _on = plan_geometry(plan)
        for wp in waypoints:
            self.assertTrue(to_m(fence).buffer(0.05).contains(to_m(wp)))

    def test_altitude_speed_bounds_rejected(self):
        oid, _field = self.assigned(rect(LAT0, LON0), "ardupilot", 0)
        self.act("op1")
        for body in ({"altitude_m": 0.5}, {"altitude_m": 121}, {"speed_mps": 0.5}, {"speed_mps": 11}):
            with self.subTest(body=body):
                self.call("POST", f"/orders/{oid}/missions/spray", 422, json={"source": "full_field", **body})
                self.call("POST", f"/orders/{oid}/missions/survey", 422, json=body)


class QAWeatherFailClosedTests(QADroneBase):
    """P1/P3 at the HTTP transport layer: every malformed or missing upstream answer must BLOCK, never 5xx, never PASS."""

    def setUp(self):
        super().setUp()
        self.make_store("storeA", 2)
        _op, self.drone = self.make_operator("op1", 3)
        field = self.make_field(offset=0)
        self.oid = self.order(field)["id"]
        self.store_accept(self.oid)
        self.operator_accept(self.oid, self.drone["id"])
        self.mission = self.approved_spray(self.oid)
        self.load(self.oid, self.drone["id"])

    def blocked_with(self, handler):
        self.weather_handler[0] = handler
        self.weather_requests.clear()
        self.act("op1")
        response = self.call("POST", f"/missions/{self.mission['id']}/preflight", json={"checklist": CHECKLIST_ALL})
        self.assertEqual(response.status_code, 201, response.text[:300])
        body = response.json()
        self.assertEqual(body["result"], "BLOCKED")
        self.assertIn("weather unavailable", body["blocked_reasons"])
        self.assertIsNone(body["valid_until"])
        return body

    def test_fail_closed_variants(self):
        def raise_timeout(request):
            raise httpx.ReadTimeout("timed out", request=request)

        def drop_field(name):
            payload = copy.deepcopy(GOOD_WEATHER)
            payload["current"][name] = None
            return lambda request: httpx.Response(200, json=payload)

        variants = {
            "timeout": raise_timeout,
            "connect_error": lambda request: (_ for _ in ()).throw(httpx.ConnectError("refused", request=request)),
            "http_500": lambda request: httpx.Response(500, json={"error": True}),
            "http_429": lambda request: httpx.Response(429, json={"reason": "limit"}),
            "redirect": lambda request: httpx.Response(302, headers={"Location": "https://evil.example/"}),
            "invalid_json": lambda request: httpx.Response(200, content=b"<html>"),
            "empty_object": lambda request: httpx.Response(200, json={}),
            "missing_gust": drop_field("wind_gusts_10m"),
            "string_wind": lambda request: httpx.Response(200, json={**GOOD_WEATHER, "current": {**GOOD_WEATHER["current"], "wind_speed_10m": "5"}}),
            "short_hourly": lambda request: httpx.Response(200, json={**GOOD_WEATHER, "hourly": {**GOOD_WEATHER["hourly"], "precipitation_probability": [5]}}),
        }
        for name, handler in variants.items():
            with self.subTest(variant=name):
                self.blocked_with(handler)
        self.blocked_with(lambda request: httpx.Response(500))
        self.assertEqual(len([r for r in self.weather_requests if r.url.host == "api.open-meteo.com"]), 2, "one retry, then give up (spec §E.9)")

    def test_fail_closed_non_object_json(self):
        for payload in ([1, 2, 3], None, 42):
            with self.subTest(payload=payload):
                self.blocked_with(lambda request, p=payload: httpx.Response(200, json=p))

    def test_weather_endpoint_non_object_json(self):
        self.weather_handler[0] = lambda request: httpx.Response(200, json=[1, 2])
        self.act("op1")
        body = self.call("GET", f"/missions/{self.mission['id']}/weather", 200).json()
        self.assertFalse(body["weather_ok"])

    def test_rounded_coordinates_and_limits_and_pass(self):
        self.weather_handler[0] = lambda request: httpx.Response(200, json=GOOD_WEATHER)
        self.weather_requests.clear()
        body = self.preflight(self.mission["id"])
        self.assertEqual(body["result"], "PASS")
        params = dict(self.weather_requests[0].url.params)
        for key in ("latitude", "longitude"):
            self.assertRegex(params[key], r"^-?\d+\.\d{2}$")
        self.assertEqual(params["wind_speed_unit"], "kmh")
        self.assertEqual(params["timezone"], "Asia/Kolkata")
        self.assertTrue(body["thresholds"]["placeholder_limits"])
        for wind, gust, ok in ((10, 15, True), (10.1, 8, False), (5, 15.1, False)):
            with self.subTest(wind=wind, gust=gust):
                payload = copy.deepcopy(GOOD_WEATHER)
                payload["current"].update(wind_speed_10m=wind, wind_gusts_10m=gust)
                self.weather_handler[0] = lambda request, p=payload: httpx.Response(200, json=p)
                self.assertEqual(self.preflight(self.mission["id"])["result"], "PASS" if ok else "BLOCKED")

    def test_blocked_preflight_cannot_start_even_if_older_pass_exists(self):
        good = self.preflight(self.mission["id"])
        self.assertEqual(good["result"], "PASS")
        self.blocked_with(lambda request: httpx.Response(503))
        self.act("op1")
        response = self.call("POST", f"/missions/{self.mission['id']}/start", 409, json={"preflight_id": good["preflight_id"]})
        self.assertEqual(response.json()["detail"]["code"], "preflight_required")
        self.call("GET", f"/missions/{self.mission['id']}/plan.download", 409)


class QABoundaryInputTests(QADroneBase):
    def test_field_polygons(self):
        self.act("farmer")
        farm = self.call("POST", "/farms", 201, json={"name": "F", "owner_name": "O", "state": "Haryana", "district": "Karnal", "village": "Q"}).json()
        bowtie = {"type": "Polygon", "coordinates": [[[LON0, LAT0], [LON0 + 0.001, LAT0 + 0.001], [LON0 + 0.001, LAT0], [LON0, LAT0 + 0.001], [LON0, LAT0]]]}
        collinear = {"type": "Polygon", "coordinates": [[[LON0, LAT0], [LON0 + 0.001, LAT0], [LON0 + 0.002, LAT0], [LON0, LAT0]]]}
        two_points = {"type": "Polygon", "coordinates": [[[LON0, LAT0], [LON0 + 0.001, LAT0], [LON0, LAT0]]]}
        out_of_range = {"type": "Polygon", "coordinates": [[[200, 95], [201, 95], [201, 96], [200, 95]]]}
        for name, boundary in (("self-intersecting", bowtie), ("zero-area", collinear), ("two points", two_points), ("out of range", out_of_range)):
            with self.subTest(name=name):
                response = self.call("POST", "/fields", json={"farm_id": farm["id"], "name": name, "boundary": boundary})
                self.assertEqual(response.status_code, 422, response.text[:200])

    def test_oversized_field_cannot_be_ordered(self):
        # 2.5 km x 2 km = ~500 ha; the field itself is accepted (existing behaviour), the drone order is not (S-11 cap, default 200 ha)
        self.make_store("storeA", 2)
        field = self.make_field(rect(LAT0 + 0.05, LON0, 2500, 2000), offset=0)
        analysis = self.make_analysis(field["id"])
        self.act("farmer")
        response = self.call("POST", "/orders", 422, json={"analysis_id": analysis, "product_key": PRODUCT, "ack_ai_observation": True, "ack_label_dose": True})
        self.assertEqual(response.json()["detail"]["code"], "field_too_large")

    def test_order_guards_for_unusable_analysis_and_kb(self):
        field = self.make_field(offset=0)
        self.act("farmer")
        cases = [
            (self.make_analysis(field["id"], abstained=True), 409, "analysis_not_usable"),
            (self.make_analysis(field["id"], disease="False Smut"), 422, "product_not_for_condition"),
            (self.make_analysis(field["id"], crop="Wheat"), 422, "product_not_for_condition"),
        ]
        for analysis, status, code in cases:
            with self.subTest(code=code):
                self.act("farmer")
                response = self.call("POST", "/orders", status, json={"analysis_id": analysis, "product_key": PRODUCT,
                                                                     "ack_ai_observation": True, "ack_label_dose": True})
                self.assertEqual(response.json()["detail"]["code"], code)
        lookup = self.call("GET", f"/treatments/lookup?analysis_id={cases[1][0]}", 200).json()
        self.assertEqual((lookup["status"], lookup["message"], lookup["chemical"]), ("no_verified_recommendation", KVK, []))
        self.call("POST", "/orders", 422, json={"analysis_id": cases[0][0], "product_key": PRODUCT, "ack_ai_observation": False, "ack_label_dose": True})
        self.call("POST", "/orders", 422, json={"analysis_id": cases[0][0], "product_key": PRODUCT, "ack_ai_observation": True,
                                               "ack_label_dose": True, "search_radius_km": 101})

    def test_survey_image_and_telemetry_inputs(self):
        self.make_store("storeA", 2)
        _op, drone = self.make_operator("op1", 3)
        field = self.make_field(offset=0)
        oid = self.order(field)["id"]
        self.store_accept(oid)
        self.operator_accept(oid, drone["id"])
        self.act("op1")
        survey = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={}).json()
        self.call("POST", f"/missions/{survey['id']}/survey-images", 409, files=[("images[]", ("a.jpg", b"x", "image/jpeg"))])  # not approved yet
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        c = self.center()
        plain = io.BytesIO()
        Image.new("RGB", (64, 64)).save(plain, "JPEG")
        png = io.BytesIO()
        Image.new("RGB", (64, 64)).save(png, "PNG")
        good = geotagged_jpeg(*c)
        files = [("images[]", ("ok.jpg", good, "image/jpeg")), ("images[]", ("dup.jpg", good, "image/jpeg")),
                 ("images[]", ("nogps.jpg", plain.getvalue(), "image/jpeg")), ("images[]", ("far.jpg", geotagged_jpeg(c[0] + 0.01, c[1]), "image/jpeg")),
                 ("images[]", ("png.jpg", png.getvalue(), "image/jpeg")), ("images[]", ("corrupt.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 300, "image/jpeg"))]
        body = self.call("POST", f"/missions/{survey['id']}/survey-images", 200, files=files).json()
        self.assertEqual(len(body["accepted"]), 1)
        reasons = {r["filename"]: r["reason"] for r in body["rejected"]}
        self.assertEqual(set(reasons), {"dup.jpg", "nogps.jpg", "far.jpg", "png.jpg", "corrupt.jpg"})
        too_many = [("images[]", (f"{i}.jpg", geotagged_jpeg(c[0] + i * 1e-6, c[1]), "image/jpeg")) for i in range(51)]
        self.call("POST", f"/missions/{survey['id']}/survey-images", 413, files=too_many)
        pf = self.preflight(survey["id"], SURVEY_CHECKLIST)
        self.call("POST", f"/missions/{survey['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        now = datetime.now(timezone.utc).isoformat()
        response = self.call("POST", f"/missions/{survey['id']}/log", data={"outcome": "completed", "is_simulation": "true", "started_at": now, "ended_at": now},
                             files={"telemetry": ("flight.exe", b"MZ" * 10, "application/octet-stream")})
        self.assertEqual(response.status_code, 415, response.text[:200])
        response = self.call("POST", f"/missions/{survey['id']}/log", 201, data={"outcome": "completed", "is_simulation": "true", "started_at": now, "ended_at": now},
                             files={"telemetry": ("flight.ulg", b"ULog" + b"\x00" * 64, "application/octet-stream")})
        self.assertTrue(response.json()["has_telemetry"])
        self.assertNotIn("telemetry_path", response.json())
        spot = self.call("POST", f"/missions/{survey['id']}/spot-map", 202).json()
        self.assertEqual(spot["status"], "model_unavailable")
        self.call("PUT", f"/spot-maps/{spot['spot_map_id']}/selection", 422, json={"cell_ids": ["r99999c99999"]})
        self.call("PUT", f"/spot-maps/{spot['spot_map_id']}/selection", 422, json={"cell_ids": ["../etc"]})
        response = self.call("POST", f"/orders/{oid}/missions/spray", 409, json={"source": "operator_manual", "spot_map_id": spot["spot_map_id"]})
        self.assertEqual(response.json()["detail"]["code"], "selection_required")
        response = self.call("POST", f"/orders/{oid}/missions/spray", 409, json={"source": "aerial_model", "spot_map_id": spot["spot_map_id"]})
        self.assertEqual(response.json()["detail"]["code"], "spot_map_not_usable")
        self.assertIn("use operator_manual or full_field", response.json()["detail"]["message"])


class QATimeoutTests(QADroneBase):
    def test_operator_offer_timeout_to_no_operator_available_notifies_farmer_and_store(self):
        self.make_store("storeA", 2)
        _op1, drone1 = self.make_operator("op1", 3)
        self.make_operator("op2", 6)
        field = self.make_field(offset=0)
        oid = self.order(field)["id"]
        self.store_accept(oid)
        first = self.my_offer("op1", "operators", oid)
        self.expire_offers(oid)
        with SessionLocal() as db:  # sweeper path (no API read)
            drone_jobs.sweep(db)
        with SessionLocal() as db:
            self.assertEqual(db.get(OrderOffer, first).status, "EXPIRED")
        self.my_offer("op2", "operators", oid)
        self.expire_offers(oid)
        self.act("farmer")
        self.assertEqual(self.call("GET", f"/orders/{oid}", 200).json()["status"], "NO_OPERATOR_AVAILABLE")
        with SessionLocal() as db:
            notified = set(db.scalars(select(UserNotification.owner_id).where(
                UserNotification.resource_id == oid, UserNotification.title == "No operator available")).all())
        self.assertEqual(notified, {self.ids["farmer"], self.ids["storeA"]})
        # expired offers cannot be accepted (O3)
        self.act("op1")
        response = self.call("POST", f"/operators/me/offers/{first}/accept", json={"drone_id": drone1["id"]})
        self.assertIn(response.status_code, (404, 409))
        # retry with a larger radius re-offers; expired (not declined) operators are eligible again in a new round
        self.act("farmer")
        self.assertEqual(self.call("POST", f"/orders/{oid}/retry-matching", 200, json={"search_radius_km": 60}).json()["status"], "AWAITING_OPERATOR")
        self.operator_accept(oid, drone1["id"])
        self.assertEqual(self.status_of(oid), "OPERATOR_ASSIGNED")

    def test_declined_store_is_never_reoffered_after_retry(self):
        self.make_store("storeA", 2)
        field = self.make_field(offset=0)
        oid = self.order(field)["id"]
        offer = self.my_offer("storeA", "stores", oid)
        self.act("storeA")
        self.call("POST", f"/stores/me/offers/{offer}/decline", 204, json={"reason": "no stock"})
        self.assertEqual(self.status_of(oid), "NO_STORE_AVAILABLE")
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/retry-matching", 200, json={"search_radius_km": 50})
        self.assertEqual(self.status_of(oid), "NO_STORE_AVAILABLE")
        self.act("storeA")
        self.assertEqual([o for o in self.call("GET", "/stores/me/offers", 200).json() if o["order_id"] == oid], [])


class QAInFlightTests(QADroneBase):
    """In-flight edge cases: the 4 h admin alert, suspension mid-flight, log time sanity, cancelled-order plans."""

    def setUp(self):
        super().setUp()
        self.make_store("storeA", 2)
        self.operator, self.drone = self.make_operator("op1", 3)

    def test_in_flight_over_4h_alerts_admin_once_and_never_completes(self):
        oid, mission = self.order_in_state("IN_FLIGHT", 0)
        later = datetime.now(timezone.utc) + timedelta(hours=5)
        with SessionLocal() as db:
            first = drone_jobs.sweep(db, later)
        with SessionLocal() as db:
            drone_jobs.sweep(db, later + timedelta(minutes=1))
        self.assertGreaterEqual(first["flight_alerts"], 1)
        with SessionLocal() as db:
            alerts = db.scalar(select(func.count()).select_from(UserNotification).where(
                UserNotification.owner_id == self.ids["admin"], UserNotification.resource_id == oid))
        self.assertEqual(alerts, 1, "one admin alert, not one per sweep")
        self.assertEqual(self.status_of(oid), "IN_FLIGHT", "an in-flight order is never auto-completed")

    def test_suspended_operator_in_flight_order_can_still_be_resolved(self):
        oid, mission = self.order_in_state("IN_FLIGHT", 1)
        self.act("admin")
        self.call("POST", f"/admin/drone/operators/{self.operator['id']}/verification", 200,
                  json={"decision": "SUSPEND", "note": "licence query", "document_checked": False})
        self.act("op1")
        aborted = self.call("POST", f"/missions/{mission['id']}/abort", json={}).status_code == 201
        if not aborted:
            self.act("admin")
            aborted = self.call("POST", f"/orders/{oid}/cancel", json={"reason": "operator suspended"}).status_code == 200
        self.assertTrue(aborted, "some actor must be able to take a suspended operator's order out of IN_FLIGHT")

    def test_flight_log_cannot_end_in_the_future(self):
        _oid, mission = self.order_in_state("IN_FLIGHT", 2)
        now = datetime.now(timezone.utc)
        self.act("op1")
        self.call("POST", f"/missions/{mission['id']}/log", 422, json={
            "outcome": "completed", "is_simulation": False, "started_at": now.isoformat(),
            "ended_at": (now + timedelta(days=3)).isoformat(), "area_sprayed_ha": mission["spray_area_ha"]})

    def test_survey_plan_not_downloadable_after_cancel(self):
        oid, _ = self.order_in_state("OPERATOR_ASSIGNED", 3)
        self.act("op1")
        survey = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={}).json()
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/cancel", 200, json={"reason": "not needed"})
        self.act("op1")
        self.call("GET", f"/missions/{survey['id']}/plan.download", 409)

    def test_log_time_order_and_snapshot_integrity(self):
        _oid, mission = self.order_in_state("IN_FLIGHT", 4)
        now = datetime.now(timezone.utc)
        self.act("op1")
        self.call("POST", f"/missions/{mission['id']}/log", 422, json={
            "outcome": "completed", "is_simulation": False, "started_at": now.isoformat(),
            "ended_at": (now - timedelta(hours=1)).isoformat(), "area_sprayed_ha": mission["spray_area_ha"]})
        self.call("POST", f"/missions/{mission['id']}/log", 422, json={
            "outcome": "completed", "is_simulation": False, "started_at": (now - timedelta(minutes=9)).isoformat(),
            "ended_at": now.isoformat(), "area_sprayed_ha": 0})
        log = self.call("POST", f"/missions/{mission['id']}/log", 201, json={
            "outcome": "completed", "is_simulation": False, "started_at": (now - timedelta(minutes=9)).isoformat(),
            "ended_at": now.isoformat(), "area_sprayed_ha": mission["spray_area_ha"], "batch_number": "FORGED",
            "rpc_number": "FORGED", "drone_uin": "FORGED", "store_licence_number": "FORGED"}).json()
        self.assertEqual(log["batch_number"], "B-7")
        self.assertEqual(log["rpc_number"], "RPC-op1")
        self.assertEqual(log["drone_uin"], self.drone["uin"])
        self.assertEqual(log["store_licence_number"], "LIC-storeA")
        # a second log for the same mission is refused
        self.call("POST", f"/missions/{mission['id']}/log", 409, json={
            "outcome": "completed", "is_simulation": False, "started_at": now.isoformat(), "ended_at": now.isoformat(),
            "area_sprayed_ha": mission["spray_area_ha"]})


if __name__ == "__main__":
    unittest.main()
