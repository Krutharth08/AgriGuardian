"""Focused tests for the PM triage fixes of QA_REPORT.md: QA-01, QA-02, QA-03, QA-04, QA-06 and QA-07.

The unit tests run without a database. The API tests reuse the QA fixtures (tests/test_qa_drone_flows.py:
dependency-overridden auth, Open-Meteo MockTransport, temp synthetic KB) and run only when
AGRIGUARDIAN_DB_TESTS=1 and POSTGRES_DB contains "test".
"""
from __future__ import annotations

import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx

from backend.app.services import spot_map, weather
from tests.test_qa_drone_flows import (
    DB_TESTS_ENABLED, GOOD_WEATHER, KX, KY, LAT0, LON0, SURVEY_CHECKLIST, QADroneBase, geotagged_jpeg, rect,
)

if DB_TESTS_ENABLED:
    from sqlalchemy import select

    from database.models import AuditLog, DroneMission, MissionLog, SpotMap, TreatmentOrder, UserNotification
    from database.session import SessionLocal


def square(lat, lon, w_m, h_m):
    return rect(lat, lon, w_m, h_m)


class WeatherNonObjectJsonTests(unittest.TestCase):
    """QA-01 at the adapter: a 200 answer that is not a JSON object is 'weather unavailable', never an exception."""

    def fetch_with(self, payload):
        body = json.dumps(payload).encode()  # explicit body: httpx sends no body at all for json=None
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body, headers={"content-type": "application/json"}))
        with patch.object(weather, "_transport", transport):
            return weather.fetch(29.3, 76.4)

    def test_non_object_bodies_fail_closed(self):
        for payload in ([1, 2, 3], None, 42, "text", True):
            with self.subTest(payload=payload):
                record = self.fetch_with(payload)
                self.assertFalse(record["ok"])
                self.assertEqual(record["error"], "non-object JSON")
                ok, reasons, _limits = weather.evaluate(record, "spray")
                self.assertFalse(ok)
                self.assertEqual(reasons, [weather.UNAVAILABLE])

    def test_wrongly_typed_sections_fail_closed(self):
        for payload in ({"current": [1], "hourly": GOOD_WEATHER["hourly"]},
                        {"current": GOOD_WEATHER["current"], "hourly": [1, 2]},
                        {"current": GOOD_WEATHER["current"], "hourly": {**GOOD_WEATHER["hourly"], "precipitation": 5}}):
            with self.subTest(payload=str(payload)[:60]):
                ok, reasons, _limits = weather.evaluate(self.fetch_with(payload), "spray")
                self.assertFalse(ok)
                self.assertEqual(reasons, [weather.UNAVAILABLE])

    def test_good_payload_still_passes(self):
        ok, reasons, _limits = weather.evaluate(self.fetch_with(GOOD_WEATHER), "spray")
        self.assertTrue(ok, reasons)


class AdaptiveSpotGridTests(unittest.TestCase):
    """QA-06: the grid never exceeds the cap, and never goes below the configured (spec) cell size."""

    def test_small_field_keeps_the_configured_cell_size(self):
        boundary = square(LAT0, LON0, 100, 100)
        self.assertEqual(spot_map.choose_grid_m(boundary, 5.0, 5000), 5.0)
        self.assertTrue(400 <= len(spot_map.build_grid(boundary, 5.0, max_cells=5000)) <= 441)  # 20x20 plus edge slivers

    def test_large_fields_get_coarser_cells_within_the_cap(self):
        for w_m, h_m in ((1000, 1000), (2000, 1000), (1414, 1414), (3000, 300)):  # 100-200 ha, square and elongated
            with self.subTest(w=w_m, h=h_m):
                boundary = square(LAT0, LON0, w_m, h_m)
                grid_m = spot_map.choose_grid_m(boundary, 5.0, 5000)
                self.assertGreater(grid_m, 5.0)
                self.assertLessEqual(spot_map.bbox_cell_count(boundary, grid_m), 5000)
                self.assertGreater(spot_map.bbox_cell_count(boundary, grid_m - spot_map.GRID_STEP_M), 5000,
                                   "the smallest step that fits is chosen")
                cells = spot_map.build_grid(boundary, grid_m, max_cells=5000)
                self.assertLessEqual(len(cells), 5000)

    def test_cell_size_never_below_the_configured_minimum(self):
        self.assertEqual(spot_map.choose_grid_m(square(LAT0, LON0, 30, 30), 5.0, 5000), 5.0)
        self.assertEqual(spot_map.choose_grid_m(square(LAT0, LON0, 30, 30), 8.0, 5000), 8.0)

    def test_too_large_for_any_allowed_cell_size(self):
        with self.assertRaises(ValueError):
            spot_map.choose_grid_m(square(LAT0, LON0, 10000, 10000), 5.0, 5000)  # would need 141 m cells
        with self.assertRaises(ValueError):
            spot_map.choose_grid_m(square(LAT0, LON0, 100, 100), 5.0, 0)

    def test_build_grid_refuses_an_oversized_grid_before_building(self):
        with self.assertRaises(ValueError):
            spot_map.build_grid(square(LAT0, LON0, 1000, 1000), 5.0, max_cells=5000)


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class TriageApiTests(QADroneBase):
    def setUp(self):
        super().setUp()
        self.make_store("storeA", 2)
        self.operator, self.drone = self.make_operator("op1", 3)

    def suspend_op1(self):
        self.act("admin")
        self.call("POST", f"/admin/drone/operators/{self.operator['id']}/verification", 200,
                  json={"decision": "SUSPEND", "note": "licence query", "document_checked": False})

    def log_body(self, mission, *, started=None, ended=None, outcome="completed"):
        now = datetime.now(timezone.utc)
        return {"outcome": outcome, "is_simulation": False, "started_at": (started or now - timedelta(minutes=1)).isoformat(),
                "ended_at": (ended or now).isoformat(), "area_sprayed_ha": mission["spray_area_ha"]}

    # ------------------------------------------------------------------ QA-02
    def test_suspended_operator_can_log_only_the_in_flight_mission(self):
        oid, mission = self.order_in_state("IN_FLIGHT", 60)
        other_oid, other_mission = self.order_in_state("CHEMICAL_LOADED", 61)
        self.suspend_op1()
        self.act("op1")
        # new work and other missions still need a verified profile
        for method, path, body in (("POST", f"/missions/{other_mission['id']}/preflight", {"checklist": {}}),
                                   ("POST", f"/missions/{other_mission['id']}/abort", {}),
                                   ("POST", f"/missions/{other_mission['id']}/log", self.log_body(other_mission)),
                                   ("POST", f"/orders/{other_oid}/missions/spray", {"source": "full_field"}),
                                   ("GET", f"/missions/{mission['id']}/plan.download", None)):
            with self.subTest(path=path):
                response = self.call(method, path, 403, **({"json": body} if body is not None else {}))
                self.assertEqual(response.json()["detail"]["code"], "profile_not_verified")
        log = self.call("POST", f"/missions/{mission['id']}/log", 201, json=self.log_body(mission)).json()
        self.assertEqual(log["rpc_number"], "RPC-op1")
        self.assertEqual(self.status_of(oid), "FLIGHT_COMPLETED")
        self.assertEqual(self.status_of(other_oid), "CHEMICAL_LOADED")
        # the mission is no longer in flight, so the exception is gone
        self.assertEqual(self.call("POST", f"/missions/{mission['id']}/abort", 403, json={}).json()["detail"]["code"], "profile_not_verified")
        with SessionLocal() as db:
            audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "mission_log.submitted", AuditLog.resource_id == log["id"]))
            self.assertFalse(audit.details["operator_active"])

    def test_suspended_operator_can_abort_their_in_flight_mission(self):
        oid, mission = self.order_in_state("IN_FLIGHT", 62)
        self.suspend_op1()
        self.act("op1")
        log = self.call("POST", f"/missions/{mission['id']}/abort", 201, json={}).json()
        self.assertEqual(log["outcome"], "aborted")
        self.assertEqual(self.status_of(oid), "CHEMICAL_LOADED")
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/cancel", 200, json={"reason": "operator suspended"})

    def test_admin_abort_in_flight_mission(self):
        oid, mission = self.order_in_state("IN_FLIGHT", 63)
        self.suspend_op1()
        path = f"/admin/drone/missions/{mission['id']}/abort"
        for actor in ("farmer", "op1", "storeA"):
            with self.subTest(actor=actor):
                self.act(actor)
                self.call("POST", path, 403, json={"reason": "operator suspended mid-flight"})
        self.act("admin")
        self.call("POST", path, 422, json={})
        self.call("POST", path, 422, json={"reason": "   "})
        self.call("POST", "/admin/drone/missions/00000000-0000-0000-0000-000000000000/abort", 404, json={"reason": "x"})
        since = datetime.now(timezone.utc)
        log = self.call("POST", path, 201, json={"reason": "operator suspended mid-flight"}).json()
        self.assertEqual(log["outcome"], "aborted")
        self.assertIn("Aborted by an administrator: operator suspended mid-flight", log["notes"])
        self.assertEqual(log["rpc_number"], "RPC-op1", "the log belongs to the assigned operator")
        self.assertEqual(log["batch_number"], "B-7")
        self.assertEqual(self.status_of(oid), "CHEMICAL_LOADED")
        self.call("POST", path, 409, json={"reason": "again"})
        with SessionLocal() as db:
            self.assertEqual(db.get(DroneMission, mission["id"]).status, "ABORTED")
            self.assertIsNotNone(db.scalar(select(MissionLog).where(MissionLog.mission_id == mission["id"])))
            aborted = db.scalar(select(AuditLog).where(AuditLog.event_type == "mission.aborted", AuditLog.resource_id == mission["id"]))
            self.assertEqual(aborted.actor_id, self.ids["admin"])
            self.assertEqual(aborted.details["actor_role"], "admin")
            self.assertEqual(aborted.details["reason"], "operator suspended mid-flight")
            changed = db.scalar(select(AuditLog).where(AuditLog.event_type == "order.status_changed", AuditLog.resource_id == oid,
                                                       AuditLog.created_at >= since))
            self.assertEqual((changed.details["from"], changed.details["to"], changed.details["actor_role"]),
                             ("IN_FLIGHT", "CHEMICAL_LOADED", "admin"))
            for party in ("farmer", "storeA", "op1"):
                notes = db.scalars(select(UserNotification).where(UserNotification.owner_id == self.ids[party],
                                                                  UserNotification.resource_id == oid,
                                                                  UserNotification.created_at >= since)).all()
                self.assertEqual([n.title for n in notes], ["Flight aborted"], party)
        # the order is no longer stuck: the admin can now cancel it
        self.call("POST", f"/orders/{oid}/cancel", 200, json={"reason": "operator suspended"})

    def test_admin_abort_of_a_survey_keeps_the_order_status(self):
        oid, _ = self.order_in_state("OPERATOR_ASSIGNED", 64)
        self.act("op1")
        survey = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={}).json()
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        pf = self.preflight(survey["id"], SURVEY_CHECKLIST)
        self.call("POST", f"/missions/{survey['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        self.act("admin")
        self.call("POST", f"/admin/drone/missions/{survey['id']}/abort", 201, json={"reason": "drone lost link", "is_simulation": True})
        self.assertEqual(self.status_of(oid), "OPERATOR_ASSIGNED")
        with SessionLocal() as db:
            self.assertEqual(db.get(DroneMission, survey["id"]).status, "ABORTED")
            titles = db.scalars(select(UserNotification.title).where(UserNotification.owner_id == self.ids["op1"],
                                                                     UserNotification.resource_id == oid)).all()
        self.assertIn("Flight aborted", titles)

    # ------------------------------------------------------------------ QA-03
    def test_flight_log_time_plausibility(self):
        _oid, mission = self.order_in_state("IN_FLIGHT", 65)
        now = datetime.now(timezone.utc)
        self.act("op1")
        cases = {
            "ended 10 min in the future": (self.log_body(mission, ended=now + timedelta(minutes=10)), "log_time_in_future"),
            "started and ended tomorrow": (self.log_body(mission, started=now + timedelta(days=1), ended=now + timedelta(days=1)), "log_time_in_future"),
            "started a day before approval": (self.log_body(mission, started=now - timedelta(days=1)), "log_time_before_approval"),
        }
        for name, (body, code) in cases.items():
            with self.subTest(case=name):
                response = self.call("POST", f"/missions/{mission['id']}/log", 422, json=body)
                self.assertEqual(response.json()["detail"]["code"], code)
        abort = self.call("POST", f"/missions/{mission['id']}/abort", 422, json={"ended_at": (now + timedelta(hours=2)).isoformat()})
        self.assertEqual(abort.json()["detail"]["code"], "log_time_in_future")
        with SessionLocal() as db:
            self.assertIsNone(db.scalar(select(MissionLog).where(MissionLog.mission_id == mission["id"])), "rejected logs write nothing")
        # a device clock a little ahead (within the 5 min skew) is accepted
        self.call("POST", f"/missions/{mission['id']}/log", 201, json=self.log_body(mission, ended=now + timedelta(minutes=2)))

    def test_flight_log_skew_is_configurable(self):
        _oid, mission = self.order_in_state("IN_FLIGHT", 66)
        now = datetime.now(timezone.utc)
        self.act("op1")
        with patch.dict(os.environ, {"AGRIGUARDIAN_FLIGHT_LOG_CLOCK_SKEW_MIN": "0"}):
            self.call("POST", f"/missions/{mission['id']}/log", 422, json=self.log_body(mission, ended=now + timedelta(minutes=2)))

    # ------------------------------------------------------------------ QA-04
    def test_survey_plan_download_after_cancel_uses_order_ended_code(self):
        oid, _ = self.order_in_state("OPERATOR_ASSIGNED", 67)
        self.act("op1")
        survey = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={}).json()
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        self.call("GET", f"/missions/{survey['id']}/plan.download", 200)
        self.act("farmer")
        self.call("POST", f"/orders/{oid}/cancel", 200, json={"reason": "not needed"})
        self.act("op1")
        response = self.call("GET", f"/missions/{survey['id']}/plan.download", 409)
        self.assertEqual(response.json()["detail"]["code"], "order_ended")

    # ------------------------------------------------------------------ QA-07
    def test_field_area_upper_bound(self):
        self.act("farmer")
        farm = self.call("POST", "/farms", 201, json={"name": "Big", "owner_name": "O", "state": "Haryana", "district": "Karnal", "village": "Q"}).json()
        huge = square(LAT0 - 1.5, LON0, 100_000, 100_000)  # ~1,000,000 ha
        response = self.call("POST", "/fields", 422, json={"farm_id": farm["id"], "name": "huge", "boundary": huge})
        self.assertEqual(response.json()["detail"]["code"], "field_too_large")
        response = self.call("POST", "/fields", 422, json={"farm_id": farm["id"], "name": "typed", "area_hectares": 5000})
        self.assertEqual(response.json()["detail"]["code"], "field_too_large")
        ok = self.call("POST", "/fields", 201, json={"farm_id": farm["id"], "name": "ok", "boundary": square(LAT0 - 1.5, LON0, 2000, 2000)}).json()
        self.assertAlmostEqual(ok["area_hectares"], 400, delta=5)
        self.call("PATCH", f"/fields/{ok['id']}", 422, json={"boundary": huge})
        self.call("PATCH", f"/fields/{ok['id']}", 200, json={"name": "still ok"})
        typed = self.call("POST", "/fields", 201, json={"farm_id": farm["id"], "name": "typed ok", "area_hectares": 12}).json()
        self.call("PATCH", f"/fields/{typed['id']}", 422, json={"area_hectares": 1001})
        with patch.dict(os.environ, {"AGRIGUARDIAN_MAX_FIELD_HA": "300"}):
            self.call("POST", "/fields", 422, json={"farm_id": farm["id"], "name": "cap 300", "boundary": square(LAT0 - 1.5, LON0, 2000, 2000)})

    # ------------------------------------------------------------------ QA-06
    def completed_survey_on(self, boundary, image_point):
        field = self.make_field(boundary, offset=68)
        oid = self.order(field)["id"]
        self.store_accept(oid)
        self.operator_accept(oid, self.drone["id"])
        self.act("op1")
        survey = self.call("POST", f"/orders/{oid}/missions/survey", 201, json={}).json()
        self.call("POST", f"/missions/{survey['id']}/approve", 200, json={"plan_sha256": survey["plan_sha256"], "confirm_reviewed": True})
        body = self.call("POST", f"/missions/{survey['id']}/survey-images", 200,
                         files=[("images[]", ("a.jpg", geotagged_jpeg(*image_point), "image/jpeg"))]).json()
        self.assertEqual(len(body["accepted"]), 1, body)
        pf = self.preflight(survey["id"], SURVEY_CHECKLIST)
        self.call("POST", f"/missions/{survey['id']}/start", 200, json={"preflight_id": pf["preflight_id"]})
        now = datetime.now(timezone.utc).isoformat()
        self.call("POST", f"/missions/{survey['id']}/log", 201, json={"outcome": "completed", "is_simulation": True, "started_at": now, "ended_at": now})
        return oid, survey

    def test_spot_map_grid_is_bounded_and_used_by_the_planner(self):
        lat, lon = LAT0 + 0.2, LON0
        boundary = square(lat, lon, 500, 400)  # 20 ha: 8,000 cells at 5 m
        oid, survey = self.completed_survey_on(boundary, (lat + 200 / KY, lon + 250 / KX))
        with patch.dict(os.environ, {"AGRIGUARDIAN_SPOT_MAX_CELLS": "10"}):
            response = self.call("POST", f"/missions/{survey['id']}/spot-map", 422)
            self.assertEqual(response.json()["detail"]["code"], "field_too_large_for_spot_map")
        with patch.dict(os.environ, {"AGRIGUARDIAN_SPOT_MAX_CELLS": "400"}):
            created = self.call("POST", f"/missions/{survey['id']}/spot-map", 202).json()
        spot = self.call("GET", f"/spot-maps/{created['spot_map_id']}", 200).json()
        self.assertEqual(spot["status"], "model_unavailable")
        self.assertGreaterEqual(spot["grid_m"], 5.0)
        self.assertGreater(spot["grid_m"], 5.0)
        self.assertLessEqual(len(spot["cells"]), 400)
        self.assertEqual(spot["cell_count"], len(spot["cells"]))
        chosen = [cell["id"] for cell in spot["cells"][:3]]
        saved = self.call("PUT", f"/spot-maps/{spot['id']}/selection", 200, json={"cell_ids": chosen}).json()
        self.assertNotIn("cells", saved, "the selection answer no longer repeats the whole grid")
        self.assertEqual(saved["cell_count"], len(spot["cells"]))
        self.assertEqual(saved["operator_selection"], sorted(chosen))
        mission = self.call("POST", f"/orders/{oid}/missions/spray", 201,
                            json={"source": "operator_manual", "spot_map_id": spot["id"], "min_segment_m": 0}).json()
        self.assertEqual(mission["params"]["grid_m"], spot["grid_m"])
        cell_area_ha = spot["grid_m"] ** 2 / 10000.0
        self.assertLessEqual(mission["spray_area_ha"], 3 * cell_area_ha * 1.25, "spray limited to the three (coarser) cells")
        with SessionLocal() as db:
            self.assertEqual(db.get(SpotMap, spot["id"]).grid_m, spot["grid_m"])


if __name__ == "__main__":
    unittest.main()
