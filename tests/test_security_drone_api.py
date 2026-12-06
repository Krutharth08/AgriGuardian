"""Security regression tests for the drone feature (docs/drone/SECURITY_REVIEW.md).

Each test names the finding it proves fixed (S-xx) or the control it pins down (IDOR, gates,
mass assignment). They reuse the fixtures of tests/test_drone_api.py (same disposable PostGIS
test database, Supabase lookup override, Open-Meteo mock, synthetic KB fixture) without
re-running its tests.

Runs only when AGRIGUARDIAN_DB_TESTS=1 and POSTGRES_DB contains "test".
"""
from __future__ import annotations

import json
import os
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from tests import test_drone_api as base

if base.DB_TESTS_ENABLED:
    from sqlalchemy import select, update

    from backend.app.api.v1 import missions as missions_module
    from backend.app.api.v1 import orders as orders_module
    from backend.app.api.v1 import video_analyses as video_module
    from backend.app.services import drone_jobs
    from database.models import DroneMission, OrderOffer, SpotMap, TreatmentOrder
    from database.session import SessionLocal

CHECKLIST_ALL = base.CHECKLIST_ALL
SURVEY_CHECKLIST = base.SURVEY_CHECKLIST


class _Fixtures(base.DroneApiTests):
    """DroneApiTests' setup and helpers only; its own test methods are not collected again here."""


for _name in dir(base.DroneApiTests):
    if _name.startswith("test_"):
        setattr(_Fixtures, _name, None)


@unittest.skipUnless(base.DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class SecurityDroneApiTests(_Fixtures):
    # ------------------------------------------------------------------ helpers
    def completed_survey(self, order_id):
        self.act("op1")
        survey = self.call("POST", f"/orders/{order_id}/missions/survey", 201, json={"altitude_m": 30}).json()
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        pf = self.preflight(survey["id"], SURVEY_CHECKLIST)
        self.call("POST", f"/missions/{survey['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        self.call("POST", f"/missions/{survey['id']}/survey-images", 200,
                  files=[("images[]", ("a.jpg", base.geotagged_jpeg(*base.CENTER, yaw=0), "image/jpeg"))])
        now = datetime.now(timezone.utc)
        self.call("POST", f"/missions/{survey['id']}/log", 201, json={"outcome": "completed", "is_simulation": True,
                                                                      "started_at": (now - timedelta(minutes=5)).isoformat(),
                                                                      "ended_at": now.isoformat()})
        return survey

    # ------------------------------------------------------------------ S-04 request body caps
    def test_s04_upload_routes_refuse_oversized_bodies_before_parsing(self):
        field, order, drone = self.assigned_order()
        mission = self.approved_spray(order["id"])
        self.load(order["id"], drone["id"])
        pf = self.preflight(mission["id"])
        self.act("op1")
        self.call("POST", f"/missions/{mission['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        telemetry_dir = self.upload_dir / "telemetry"
        before = len(list(telemetry_dir.glob("*"))) if telemetry_dir.exists() else 0
        now = datetime.now(timezone.utc)
        form = {"outcome": "completed", "is_simulation": "true", "started_at": (now - timedelta(minutes=5)).isoformat(),
                "ended_at": now.isoformat(), "area_sprayed_ha": str(mission["spray_area_ha"])}
        with patch.object(missions_module, "MAX_TELEMETRY_BYTES", 10):  # cap = 10 B + 1 MB framing allowance
            response = self.call("POST", f"/missions/{mission['id']}/log", 413, data=form,
                                 files={"telemetry": ("f.ulg", b"\0" * (2 * 1024 * 1024), "application/octet-stream")})
        self.assertEqual(response.json()["detail"]["code"], "too_large")
        self.assertEqual(len(list(telemetry_dir.glob("*"))) if telemetry_dir.exists() else 0, before)
        self.assertEqual(self.order_status(order["id"]), "IN_FLIGHT")  # nothing was recorded
        # video: the whole request is refused from Content-Length, nothing is stored or queued
        self.act("farmer")
        videos_before = self.video_count()
        with patch.dict(os.environ, {"AGRIGUARDIAN_VIDEO_MAX_MB": "0.001"}):
            response = self.call("POST", "/video-analyses", 413, files={"video": ("v.mp4", b"\0" * (3 * 1024 * 1024), "video/mp4")})
        self.assertEqual(response.json()["detail"]["code"], "too_large")
        self.assertEqual(self.video_count(), videos_before)

    # ------------------------------------------------------------------ S-05 video probe off the event loop, bounded
    def test_s05_slow_video_probe_times_out_with_415_and_stores_nothing(self):
        field = self.make_field()
        from backend.app.services import video_analysis

        def slow_probe(path):
            time.sleep(2)
            return {"ok": True, "container": "mp4", "codec": "h264", "duration_s": 3.0, "width": 64, "height": 48, "fps": 10.0, "reason": None}

        before = self.video_count()
        with patch.object(video_analysis, "probe_video", slow_probe), patch.object(video_module, "PROBE_TIMEOUT_S", 0.2):
            response = self.call("POST", "/video-analyses", 415, files={"video": ("v.mp4", self.make_clip(3), "video/mp4")},
                                 data={"field_id": field["id"]})
        self.assertEqual(response.json()["detail"]["code"], "unsupported_media")
        self.assertEqual(self.video_count(), before)

    # ------------------------------------------------------------------ S-06 duplicate-order race answers 409, not 500
    def test_s06_open_order_race_returns_409(self):
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.make_store("storeA", base.east(2))
        self.create_order(field["id"], analysis, 201)
        # Simulate the second of two concurrent requests: its pre-check ran before the first committed.
        every_status = ("CLOSED", "CANCELLED", "AWAITING_STORE", "NO_STORE_AVAILABLE", "AWAITING_OPERATOR", "NO_OPERATOR_AVAILABLE",
                        "OPERATOR_ASSIGNED", "SPRAY_PLAN_APPROVED", "CHEMICAL_LOADED", "IN_FLIGHT", "FLIGHT_COMPLETED")
        with patch.object(orders_module, "OPEN_STATUSES_EXCLUDED", every_status):
            self.assertEqual(self.create_order(field["id"], analysis, 409).json()["detail"]["code"], "open_order_exists")
        with SessionLocal() as db:
            self.assertEqual(len(db.scalars(select(TreatmentOrder.id).where(TreatmentOrder.field_id == field["id"])).all()), 1)

    # ------------------------------------------------------------------ S-07 weather quota is per user
    def test_s07_viewer_cannot_exhaust_operator_preflight_quota(self):
        field, order, drone = self.assigned_order()
        mission = self.approved_spray(order["id"])
        self.load(order["id"], drone["id"])
        self.act("farmer")
        for _ in range(30):
            self.call("GET", f"/missions/{mission['id']}/weather", 200)
        self.assertEqual(self.call("GET", f"/missions/{mission['id']}/weather", 429).json()["detail"]["code"], "rate_limited")
        self.assertEqual(self.preflight(mission["id"])["result"], "PASS")  # the operator's gate still works

    # ------------------------------------------------------------------ S-08 drone registration throttled
    def test_s08_drone_registration_is_rate_limited(self):
        self.act("op1")
        self.call("POST", "/operators/register", 201, json={
            "full_name": "Pilot", "rpc_number": "RPC-X", "rpc_valid_until": (date.today() + timedelta(days=30)).isoformat(),
            "contact_phone": "+91 91234 56789", "base_location": base.east(3), "service_radius_km": 50})
        body = {"make_model": "X8", "autopilot": "ardupilot", "tank_capacity_l": 10, "spray_swath_m": 5,
                "spray_actuator": {"kind": "servo", "channel": 9, "pwm_on": 1900, "pwm_off": 1100}}
        for _ in range(20):
            self.call("POST", "/operators/me/drones", 201, json={**body, "uin": f"UIN-{uuid4().hex[:10]}"})
        self.assertEqual(self.call("POST", "/operators/me/drones", 429, json={**body, "uin": f"UIN-{uuid4().hex[:10]}"})
                         .json()["detail"]["code"], "rate_limited")

    # ------------------------------------------------------------------ S-09 one spot-map job at a time
    def test_s09_spot_map_jobs_cannot_be_flooded(self):
        field, order, drone = self.assigned_order()
        survey = self.completed_survey(order["id"])
        state = {"released": True, "registry_status": "AVAILABLE", "reason": None, "status": {"state": "ready", "detects": "disease_symptom"}}
        with patch.object(drone_jobs, "aerial_model_state", return_value=state):
            self.call("POST", f"/missions/{survey['id']}/spot-map", 202)
            self.assertEqual(self.call("POST", f"/missions/{survey['id']}/spot-map", 409).json()["detail"]["code"], "spot_map_in_progress")
        with SessionLocal() as db:
            self.assertEqual(len(db.scalars(select(SpotMap.id).where(SpotMap.survey_mission_id == survey["id"])).all()), 1)
        unavailable = {"released": False, "registry_status": None, "reason": "not released", "status": {"state": "unavailable"}}
        with SessionLocal() as db:  # the first job finished
            db.execute(update(SpotMap).where(SpotMap.survey_mission_id == survey["id"]).values(status="failed"))
            db.commit()
        with patch.object(drone_jobs, "aerial_model_state", return_value=unavailable):
            for _ in range(9):
                self.call("POST", f"/missions/{survey['id']}/spot-map", 202)
            self.assertEqual(self.call("POST", f"/missions/{survey['id']}/spot-map", 429).json()["detail"]["code"], "rate_limited")

    # ------------------------------------------------------------------ S-10 plan changed after approval
    def test_s10_tampered_plan_after_approval_blocks_preflight_start_and_download(self):
        field, order, drone = self.assigned_order()
        mission = self.approved_spray(order["id"])
        self.load(order["id"], drone["id"])
        with SessionLocal() as db:  # simulate a modified stored plan (DB tampering / bug)
            row = db.get(DroneMission, mission["id"])
            plan = json.loads(json.dumps(row.plan_json))
            plan["groundStation"] = "tampered"
            db.execute(update(DroneMission).where(DroneMission.id == mission["id"]).values(plan_json=plan))
            db.commit()
        pf = self.preflight(mission["id"])
        self.assertEqual(pf["result"], "BLOCKED")
        self.assertIn("stored plan does not match its approved SHA-256", pf["blocked_reasons"])
        self.act("op1")
        self.assertEqual(self.call("POST", f"/missions/{mission['id']}/start", 409, json={"preflight_id": pf["preflight_id"]})
                         .json()["detail"]["code"], "preflight_required")
        self.call("GET", f"/missions/{mission['id']}/plan.download", 409)
        self.assertEqual(self.order_status(order["id"]), "CHEMICAL_LOADED")

    # ------------------------------------------------------------------ S-11 field size cap
    def test_s11_oversized_field_cannot_be_ordered(self):
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        with patch.dict(os.environ, {"AGRIGUARDIAN_DRONE_MAX_FIELD_HA": "0.5"}):  # the fixture field is 1 ha
            self.assertEqual(self.create_order(field["id"], analysis, 422).json()["detail"]["code"], "field_too_large")
        self.create_order(field["id"], analysis, 201)

    # ------------------------------------------------------------------ S-13 no lazy work for out-of-scope callers
    def test_s13_out_of_scope_reader_does_not_touch_the_order(self):
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.make_store("storeA", base.east(2))
        order = self.create_order(field["id"], analysis).json()
        with SessionLocal() as db:
            db.execute(update(OrderOffer).where(OrderOffer.order_id == order["id"])
                       .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            db.commit()
        for who in ("farmer2", "storeA"):
            self.act(who)
            self.call("GET", f"/orders/{order['id']}", 404)
            self.call("GET", f"/orders/{order['id']}/timeline", 404)
        with SessionLocal() as db:
            self.assertEqual(db.scalars(select(OrderOffer.status).where(OrderOffer.order_id == order["id"])).all(), ["OFFERED"])
        self.act("farmer")  # the owner's read still applies the lazy timeout
        self.assertEqual(self.call("GET", f"/orders/{order['id']}", 200).json()["status"], "NO_STORE_AVAILABLE")

    # ------------------------------------------------------------------ S-14 boundary locked while an order is open
    def test_s14_boundary_cannot_change_under_an_open_order(self):
        field, order, drone = self.assigned_order()
        moved = json.loads(json.dumps(base.FIELD))
        for point in moved["coordinates"][0]:
            point[0] += 0.05
        self.act("farmer")
        self.assertEqual(self.call("PATCH", f"/fields/{field['id']}", 409, json={"boundary": moved}).json()["detail"]["code"],
                         "open_drone_order")
        self.call("PATCH", f"/fields/{field['id']}", 200, json={"name": "Renamed plot"})  # other edits still work
        self.call("POST", f"/orders/{order['id']}/cancel", 200, json={"reason": "redraw boundary"})
        self.call("PATCH", f"/fields/{field['id']}", 200, json={"boundary": moved})

    # ------------------------------------------------------------------ IDOR sweep beyond test_drone_api
    def test_idor_cross_account_objects(self):
        field, order, drone = self.assigned_order()
        oid = order["id"]
        survey = self.completed_survey(oid)
        with patch.object(drone_jobs, "aerial_model_state", return_value={"released": False, "status": {"state": "unavailable"},
                                                                          "registry_status": None, "reason": "not released"}):
            spot = self.call("POST", f"/missions/{survey['id']}/spot-map", 202).json()
        _op2, drone2 = self.make_operator("op2", base.east(9))
        self.make_store("storeB", base.east(9))
        # another operator: every operator object of op1's order is 404
        self.act("op2")
        self.call("PUT", f"/spot-maps/{spot['spot_map_id']}/selection", 404, json={"cell_ids": []})
        self.call("GET", f"/spot-maps/{spot['spot_map_id']}", 404)
        self.call("POST", f"/missions/{survey['id']}/survey-images", 404,
                  files=[("images[]", ("a.jpg", base.geotagged_jpeg(*base.CENTER), "image/jpeg"))])
        now = datetime.now(timezone.utc)
        self.call("POST", f"/missions/{survey['id']}/log", 404, json={"outcome": "completed", "is_simulation": True,
                                                                      "started_at": (now - timedelta(minutes=1)).isoformat(), "ended_at": now.isoformat()})
        self.call("PATCH", f"/operators/me/drones/{drone['id']}", 404, json={"make_model": "stolen"})
        # the accepted store never sees spot maps, survey data or missions
        self.act("storeA")
        self.call("GET", f"/spot-maps/{spot['spot_map_id']}", 404)
        self.call("GET", f"/missions/{survey['id']}/plan", 404)
        # another store: offers of storeA's order
        with SessionLocal() as db:
            store_offer = db.scalar(select(OrderOffer.id).where(OrderOffer.order_id == oid, OrderOffer.party_type == "store"))
            operator_offer = db.scalar(select(OrderOffer.id).where(OrderOffer.order_id == oid, OrderOffer.party_type == "operator"))
        self.act("storeB")
        self.call("POST", f"/stores/me/offers/{store_offer}/accept", 404)
        self.call("POST", f"/stores/me/offers/{store_offer}/decline", 404, json={})
        self.call("POST", f"/stores/me/offers/{operator_offer}/accept", 404)  # an operator offer is not a store offer
        self.act("op2")
        self.call("POST", f"/operators/me/offers/{operator_offer}/accept", 404, json={"drone_id": drone2["id"]})
        self.call("POST", f"/operators/me/offers/{store_offer}/accept", 404, json={"drone_id": drone2["id"]})
        # admin-only routes
        for who in ("farmer", "storeA", "op1"):
            self.act(who)
            self.call("GET", "/admin/drone/orders", 403)
            self.call("GET", "/admin/drone/mission-logs/export.csv", 403)
            self.call("POST", f"/admin/drone/drones/{drone['id']}/verification", 403,
                      json={"decision": "SUSPEND", "note": "not an admin"})

    def test_operator_cannot_accept_with_unverified_or_foreign_drone(self):
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.make_store("storeA", base.east(2))
        _op1, drone = self.make_operator("op1", base.east(3))
        _op2, foreign = self.make_operator("op2", base.east(30))
        order = self.create_order(field["id"], analysis).json()
        offer = self.offers("storeA", "stores")[0]
        self.call("POST", f"/stores/me/offers/{offer['offer_id']}/accept", 200)
        op_offer = self.offers("op1", "operators")[0]
        self.call("POST", f"/operators/me/offers/{op_offer['offer_id']}/accept", 404, json={"drone_id": foreign["id"]})
        pending = self.call("POST", "/operators/me/drones", 201, json={
            "uin": f"UIN-{uuid4().hex[:10]}", "make_model": "New", "autopilot": "ardupilot", "tank_capacity_l": 10, "spray_swath_m": 5,
            "spray_actuator": {"kind": "servo", "channel": 9, "pwm_on": 1900, "pwm_off": 1100}}).json()
        self.assertEqual(self.call("POST", f"/operators/me/offers/{op_offer['offer_id']}/accept", 409, json={"drone_id": pending["id"]})
                         .json()["detail"]["code"], "drone_not_verified")
        self.assertEqual(self.order_status(order["id"]), "AWAITING_OPERATOR")

    # ------------------------------------------------------------------ mass assignment
    def test_mass_assignment_of_verification_fields_is_rejected(self):
        store = self.make_store("storeA", base.east(2), verify=False)
        self.act("storeA")
        for field_name, value in (("verification_status", "VERIFIED"), ("verified_by", str(self.ids["admin"])), ("suspended_at", None),
                                  ("user_id", str(self.ids["farmer2"]))):
            with self.subTest(field=field_name):
                self.call("PATCH", "/stores/me", 422, json={field_name: value})
        self.assertEqual(self.call("GET", "/stores/me", 200).json()["verification_status"], "PENDING")
        self.act("op1")
        self.call("POST", "/operators/register", 422, json={
            "full_name": "P", "rpc_number": "R", "rpc_valid_until": "2030-01-01", "contact_phone": "+91 91234 56789",
            "base_location": base.east(3), "verification_status": "VERIFIED"})
        operator, drone = self.make_operator("op1", base.east(3))
        self.act("op1")
        self.call("PATCH", "/operators/me", 422, json={"verification_status": "VERIFIED"})
        self.call("PATCH", f"/operators/me/drones/{drone['id']}", 422, json={"operator_id": str(uuid4())})
        self.call("PATCH", f"/operators/me/drones/{drone['id']}", 422, json={"verification_status": "VERIFIED"})
        self.act("farmer")
        field = self.make_field()
        analysis = self.make_analysis(field["id"])
        self.call("POST", "/orders", 422, json={"analysis_id": analysis, "product_key": base.PRODUCT, "ack_ai_observation": True,
                                               "ack_label_dose": True, "status": "CHEMICAL_LOADED"})
        self.assertIsNotNone(store)

    # ------------------------------------------------------------------ state-machine bypass attempts
    def test_gate_bypass_attempts(self):
        field, order, drone = self.assigned_order()
        oid = order["id"]
        self.act("op1")
        mission = self.call("POST", f"/orders/{oid}/missions/spray", 201, json={"source": "full_field"}).json()
        mid = mission["id"]
        # a DRAFT cannot be preflighted to PASS, started or downloaded
        draft_pf = self.preflight(mid)
        self.assertEqual(draft_pf["result"], "BLOCKED")
        self.call("POST", f"/missions/{mid}/start", 409, json={"preflight_id": draft_pf["preflight_id"]})
        self.call("GET", f"/missions/{mid}/plan.download", 409)
        # the store cannot load before the operator approved the plan
        self.assertEqual(self.load(oid, drone["id"], 409).json()["detail"]["code"], "invalid_transition")
        # approved but not loaded: preflight blocks, start and download refused
        self.act("op1")
        self.call("POST", f"/missions/{mid}/approve", 200, json={"plan_sha256": mission["plan_sha256"], "confirm_reviewed": True})
        unloaded = self.preflight(mid)
        self.assertEqual(unloaded["result"], "BLOCKED")
        self.assertIn("chemical load not confirmed by the store", unloaded["blocked_reasons"])
        self.call("POST", f"/missions/{mid}/start", 409, json={"preflight_id": unloaded["preflight_id"]})
        self.call("GET", f"/missions/{mid}/plan.download", 409)
        # approving twice is refused; the farmer and the store cannot approve or start
        self.call("POST", f"/missions/{mid}/approve", 409, json={"plan_sha256": mission["plan_sha256"], "confirm_reviewed": True})
        for who, code in (("farmer", 403), ("storeA", 403)):
            self.act(who)
            self.call("POST", f"/missions/{mid}/approve", code, json={"plan_sha256": mission["plan_sha256"], "confirm_reviewed": True})
            self.call("POST", f"/missions/{mid}/start", code, json={"preflight_id": unloaded["preflight_id"]})
        # a suspended drone blocks the preflight even after the load
        self.load(oid, drone["id"])
        self.act("admin")
        self.call("POST", f"/admin/drone/drones/{drone['id']}/verification", 200, json={"decision": "SUSPEND", "note": "inspection due"})
        suspended = self.preflight(mid)
        self.assertEqual(suspended["result"], "BLOCKED")
        self.assertIn("drone not verified or suspended", suspended["blocked_reasons"])
        self.assertEqual(self.order_status(oid), "CHEMICAL_LOADED")
