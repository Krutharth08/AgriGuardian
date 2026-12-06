"""Offline tests for the drone mission planner, QGC .plan export, spot-map projection and SITL runner helpers.

No database, no network. Covers acceptance M1, M2, M3 (structure), M4 (hash), M6 (empty grid)
and the offline parts of M5.
"""
import importlib.util
import json
import math
import tempfile
import unittest
from pathlib import Path

from shapely.geometry import LineString, Point, shape
from shapely.ops import unary_union

from backend.app.services import mission_planner as mp
from backend.app.services import spot_map

ROOT = Path(__file__).resolve().parents[1]
LAT0, LON0 = 30.2, 75.1
KY = 111319.49079327357  # metres per degree latitude for R=6378137
KX = KY * math.cos(math.radians(LAT0))
SERVO = {"kind": "servo", "channel": 9, "pwm_on": 1900, "pwm_off": 1100}
CAMERA = {"hfov_deg": 73.7, "image_width_px": 4000, "image_height_px": 3000}


def polygon_m(points_m):
    ring = [[LON0 + x / KX, LAT0 + y / KY] for x, y in points_m]
    ring.append(ring[0])
    return {"type": "Polygon", "coordinates": [ring]}


RECTANGLE_1HA = polygon_m([(0, 0), (125, 0), (125, 80), (0, 80)])
L_SHAPE = polygon_m([(0, 0), (120, 0), (120, 40), (40, 40), (40, 110), (0, 110)])
IRREGULAR_20 = polygon_m([
    (60 + r * math.cos(2 * math.pi * i / 20), 60 + r * math.sin(2 * math.pi * i / 20))
    for i, r in enumerate([55, 48, 60, 52, 45, 58, 62, 50, 47, 56, 61, 49, 53, 57, 46, 59, 51, 54, 48, 60])
])
POLYGONS = {"rectangle": RECTANGLE_1HA, "l_shape": L_SHAPE, "irregular20": IRREGULAR_20}


def spray(boundary, **overrides):
    args = dict(autopilot="ardupilot", spray_actuator=SERVO, altitude_m=3, speed_mps=4, swath_m=5, buffer_m=10, min_segment_m=3)
    args.update(overrides)
    return mp.plan_spray(boundary, **args)


def nav_points(plan):
    return [(item["params"][5], item["params"][4]) for item in plan["mission"]["items"] if item["command"] in (16, 22)]


def spray_segments_from_plan(plan):
    """Walk the item list: spray is ON between an ON command and the next OFF command."""
    on_value = {183: lambda p: p[1] == SERVO["pwm_on"], 181: lambda p: p[1] == 1, 187: lambda p: 1 in p[:6]}
    segments, current, spraying, last = [], None, False, None
    for item in plan["mission"]["items"]:
        cmd = item["command"]
        if cmd in (16, 22):
            point = (item["params"][5], item["params"][4])
            if spraying:
                current.append(point)
            last = point
        elif cmd in on_value:
            if on_value[cmd](item["params"]):
                spraying, current = True, [last]
            else:
                if spraying and current and len(current) > 1:
                    segments.append(current)
                spraying, current = False, None
    return segments


class PlannerGeometryTests(unittest.TestCase):
    def test_m1_full_field_geofence_spray_within_field_coverage_and_spacing(self):
        for name, boundary in POLYGONS.items():
            with self.subTest(polygon=name):
                result = spray(boundary)
                frame = mp.LocalFrame.for_polygon(boundary)
                field_xy = mp.polygon_xy(boundary, frame)
                fence_xy = frame.geom_to_xy(shape(result.geofence))
                # all waypoints inside the geofence (field ⊕ buffer)
                for lon, lat in nav_points(result.plan):
                    self.assertTrue(fence_xy.buffer(0.01).covers(Point(frame.to_xy(lon, lat))), (lon, lat))
                # the whole path stays inside the geofence
                path_xy = LineString([frame.to_xy(lon, lat) for lon, lat in result.path["coordinates"]])
                self.assertTrue(fence_xy.buffer(0.01).covers(path_xy))
                # spray-ON segments inside the field (0.5 m tolerance), derived from the plan items themselves
                segments = spray_segments_from_plan(result.plan)
                self.assertTrue(segments)
                seg_xy = [LineString([frame.to_xy(lon, lat) for lon, lat in seg]) for seg in segments]
                for seg in seg_xy:
                    self.assertTrue(field_xy.buffer(0.5).covers(seg))
                # coverage of the field inset by half a swath >= 98 %
                self.assertGreaterEqual(mp.coverage_fraction(field_xy, seg_xy, 5.0), 0.98)
                # adjacent sweep lines exactly one swath apart (±1 %)
                angle = math.radians(result.params["sweep_angle_deg"])
                offsets = sorted({round(-x * math.sin(angle) + y * math.cos(angle), 3)
                                  for seg in seg_xy for x, y in [seg.coords[0]]})
                gaps = [b - a for a, b in zip(offsets, offsets[1:]) if b - a > 0.5]
                self.assertTrue(gaps)
                for gap in gaps:
                    multiple = round(gap / 5.0)
                    self.assertGreaterEqual(multiple, 1)
                    self.assertAlmostEqual(gap / multiple, 5.0, delta=0.05)
                self.assertTrue(any(abs(g - 5.0) <= 0.05 for g in gaps))

    def test_m1_spray_area_close_to_field_area(self):
        result = spray(RECTANGLE_1HA)
        self.assertAlmostEqual(result.spray_area_ha, 1.0, delta=0.02)

    def test_m2_spot_spray_only_on_selected_cells_and_off_between(self):
        cells = spot_map.build_grid(RECTANGLE_1HA, 5.0)
        by_id = {c["id"]: c for c in cells}
        chosen = ["r2c3", "r8c10", "r12c20"]
        target = [by_id[c]["polygon"] for c in chosen]
        result = spray(RECTANGLE_1HA, target_cells=target, min_segment_m=3)
        frame = mp.LocalFrame.for_polygon(RECTANGLE_1HA)
        selected_xy = unary_union([frame.geom_to_xy(shape(p)) for p in target])
        segments = spray_segments_from_plan(result.plan)
        self.assertTrue(segments)
        for seg in segments:
            line = LineString([frame.to_xy(lon, lat) for lon, lat in seg])
            self.assertTrue(selected_xy.buffer(0.5).covers(line), "spray ON outside the selected cells")
            self.assertGreaterEqual(line.length, 3.0 - 1e-6)
        selected_area = selected_xy.area / 10000.0
        self.assertLessEqual(result.spray_area_ha, selected_area + 0.01)
        # spray is commanded OFF before every transit and before RTL
        commands = [i["command"] for i in result.plan["mission"]["items"]]
        self.assertEqual(commands[-2], 183)
        self.assertEqual(result.plan["mission"]["items"][-2]["params"][1], SERVO["pwm_off"])

    def test_m2_short_segments_are_dropped_consistently(self):
        cells = spot_map.build_grid(RECTANGLE_1HA, 5.0)
        target = [cells[0]["polygon"]]
        with self.assertRaises(mp.PlanError):
            spray(RECTANGLE_1HA, target_cells=target, min_segment_m=6)
        result = spray(RECTANGLE_1HA, target_cells=target, min_segment_m=3)
        self.assertEqual(result.params["dropped_short_segments"], 0)
        with self.assertRaises(mp.PlanError):
            spray(RECTANGLE_1HA, target_cells=[])

    def test_m3_plan_structure_ardupilot_and_px4(self):
        for autopilot, actuator, firmware, spray_cmd in (
            ("ardupilot", SERVO, 3, 183),
            ("ardupilot", {"kind": "relay", "index": 0}, 3, 181),
            ("px4", {"kind": "actuator", "index": 1}, 12, 187),
        ):
            with self.subTest(autopilot=autopilot, actuator=actuator["kind"]):
                plan = spray(RECTANGLE_1HA, autopilot=autopilot, spray_actuator=actuator).plan
                self.assertEqual(plan["fileType"], "Plan")
                self.assertEqual(plan["version"], 1)
                self.assertEqual(plan["groundStation"], "QGroundControl")
                mission = plan["mission"]
                self.assertEqual(mission["firmwareType"], firmware)
                self.assertEqual(mission["vehicleType"], 2)
                self.assertEqual(mission["version"], 2)
                self.assertEqual(len(mission["plannedHomePosition"]), 3)
                items = mission["items"]
                self.assertEqual(items[0]["command"], 22)
                self.assertEqual(items[-1]["command"], 20)
                self.assertTrue(any(i["command"] == spray_cmd for i in items))
                for number, item in enumerate(items, start=1):
                    self.assertEqual(item["type"], "SimpleItem")
                    self.assertEqual(item["doJumpId"], number)
                    self.assertEqual(len(item["params"]), 7)
                    self.assertIsInstance(item["autoContinue"], bool)
                    if item["command"] in (16, 22):
                        self.assertEqual(item["frame"], 3)
                        self.assertTrue(1 <= item["params"][6] <= 120)
                    else:
                        self.assertEqual(item["frame"], 2)
                fence = plan["geoFence"]
                self.assertEqual(fence["version"], 2)
                self.assertTrue(fence["polygons"][0]["inclusion"])
                self.assertEqual(fence["polygons"][0]["version"], 1)
                self.assertGreaterEqual(len(fence["polygons"][0]["polygon"]), 3)
                self.assertEqual(plan["rallyPoints"]["points"], [])
                json.dumps(plan, allow_nan=False)  # no NaN: QGC uses null
                if spray_cmd == 187:
                    on = next(i for i in items if i["command"] == 187)
                    self.assertEqual(on["params"][0], 1)
                    self.assertIsNone(on["params"][1])
                    self.assertEqual(on["params"][6], 0)

    def test_m3_geofence_vertices_clockwise(self):
        plan = spray(L_SHAPE).plan
        pts = plan["geoFence"]["polygons"][0]["polygon"]
        area2 = sum(a[1] * b[0] - b[1] * a[0] for a, b in zip(pts, pts[1:] + pts[:1]))  # lon=x, lat=y
        self.assertLess(area2, 0, "QGC expects clockwise fence vertices")

    def test_m3_survey_uses_camera_trigger_distance(self):
        result = mp.plan_survey(RECTANGLE_1HA, autopilot="px4", altitude_m=30, speed_mps=5, front_overlap=0.75,
                                side_overlap=0.65, camera=CAMERA, buffer_m=10)
        items = result.plan["mission"]["items"]
        triggers = [i for i in items if i["command"] == 206]
        self.assertEqual(len(triggers), 2)
        self.assertGreater(triggers[0]["params"][0], 0)
        self.assertEqual(triggers[-1]["params"][0], 0)
        self.assertFalse(any(i["command"] in mp.SPRAY_COMMANDS for i in items))
        footprint_w = 2 * 30 * math.tan(math.radians(73.7) / 2)
        self.assertAlmostEqual(result.params["line_spacing_m"], footprint_w * 0.35, places=2)
        self.assertAlmostEqual(result.params["trigger_distance_m"], round(footprint_w * 0.75 * 0.25, 2), places=2)
        self.assertIsNone(result.spray_area_ha)

    def test_m3_altitude_and_speed_limits(self):
        for kwargs in ({"altitude_m": 0.5}, {"altitude_m": 121}, {"speed_mps": 0.5}, {"speed_mps": 11}):
            with self.subTest(**kwargs), self.assertRaises(mp.PlanError):
                spray(RECTANGLE_1HA, **kwargs)

    def test_actuator_must_match_autopilot(self):
        with self.assertRaises(mp.PlanError):
            spray(RECTANGLE_1HA, autopilot="px4", spray_actuator=SERVO)
        with self.assertRaises(mp.PlanError):
            spray(RECTANGLE_1HA, autopilot="ardupilot", spray_actuator={"kind": "actuator", "index": 1})
        with self.assertRaises(mp.PlanError):
            spray(RECTANGLE_1HA, autopilot="px4", spray_actuator={"kind": "actuator", "index": 5})

    def test_m4_hash_is_canonical_and_deterministic(self):
        a = spray(L_SHAPE)
        b = spray(L_SHAPE)
        self.assertEqual(a.plan_sha256, b.plan_sha256)
        self.assertEqual(a.plan_sha256, mp.plan_sha256(json.loads(mp.canonical_json(a.plan))))
        tampered = json.loads(mp.canonical_json(a.plan))
        tampered["mission"]["items"][2]["params"][6] = 50
        self.assertNotEqual(mp.plan_sha256(tampered), a.plan_sha256)


class SpotMapTests(unittest.TestCase):
    def test_empty_grid_covers_field_without_scores(self):
        cells = spot_map.build_grid(RECTANGLE_1HA, 5.0)
        self.assertEqual(len(cells), 25 * 16)
        self.assertTrue(all(c["score"] is None and not c["flagged"] for c in cells))
        self.assertEqual(len({c["id"] for c in cells}), len(cells))

    def test_projection_scoring_threshold_and_dilation(self):
        boundary = RECTANGLE_1HA
        cells = spot_map.build_grid(boundary, 5.0)
        centre_lon, centre_lat = LON0 + 62.5 / KX, LAT0 + 40 / KY
        rows, cols = 20, 20
        prob = [[0.1] * cols for _ in range(rows)]
        prob[4][15] = 0.95  # patch up and to the right of the image centre
        obs = spot_map.AerialObservation(lat=centre_lat, lon=centre_lon, alt_agl_m=70, yaw_deg=0, hfov_deg=90,
                                         width_px=4000, height_px=4000, grid={"rows": rows, "cols": cols, "prob": prob})
        scored, fraction = spot_map.score_cells(boundary, cells, [obs], threshold=0.5, dilate=1)
        flagged_seed = [c for c in scored if c["flagged"] and not c.get("dilated")]
        self.assertTrue(1 <= len(flagged_seed) <= 4, len(flagged_seed))  # a 7 m patch covers 1-4 cell centres
        frame = mp.LocalFrame.for_polygon(boundary)
        centre = frame.geom_to_xy(shape(flagged_seed[0]["polygon"])).centroid
        image_centre = Point(frame.to_xy(centre_lon, centre_lat))
        self.assertGreater(centre.x, image_centre.x + 30)   # east = image right when yaw = 0
        self.assertGreater(centre.y, image_centre.y + 30)   # north = image top when yaw = 0
        self.assertGreater(sum(1 for c in scored if c.get("dilated")), 0)
        self.assertLess(fraction, 0.25)
        # yaw 90 (facing east): image top -> east, image right -> south
        obs.yaw_deg = 90
        scored, _ = spot_map.score_cells(boundary, cells, [obs], threshold=0.5, dilate=0)
        seed = next(c for c in scored if c["flagged"])
        c90 = frame.geom_to_xy(shape(seed["polygon"])).centroid
        self.assertGreater(c90.x, image_centre.x + 30)
        self.assertLess(c90.y, image_centre.y - 30)

    def test_abstained_when_uncovered_or_null(self):
        cells = spot_map.build_grid(RECTANGLE_1HA, 5.0)
        obs = spot_map.AerialObservation(lat=LAT0, lon=LON0, alt_agl_m=10, yaw_deg=0, hfov_deg=60, width_px=1000, height_px=1000,
                                         grid={"rows": 2, "cols": 2, "prob": [[None, None], [None, None]]})
        scored, fraction = spot_map.score_cells(RECTANGLE_1HA, cells, [obs], threshold=0.5, dilate=1)
        self.assertEqual(fraction, 1.0)
        self.assertFalse(any(c["flagged"] for c in scored))
        self.assertGreater(fraction, spot_map.MAX_ABSTAINED_FRACTION)


def load_runner():
    spec = importlib.util.spec_from_file_location("sitl_run_mission", ROOT / "scripts/drone/sitl_run_mission.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SitlRunnerOfflineTests(unittest.TestCase):
    def setUp(self):
        self.runner = load_runner()
        self.result = spray(RECTANGLE_1HA)
        self.tmp = Path(tempfile.mkdtemp(prefix="sitl-test-"))
        self.plan_path = self.tmp / "x.plan"
        self.plan_path.write_bytes(mp.canonical_json(self.result.plan))

    def write_meta(self, **overrides):
        meta = {"mission_id": "m", "plan_sha256": self.result.plan_sha256, "approved_at": "2026-12-02T00:00:00+00:00",
                "approved_by": "u", "autopilot": "ardupilot", **overrides}
        path = self.tmp / "x.plan.meta.json"
        path.write_text(json.dumps(meta))
        return path

    def test_hash_match_and_mismatch(self):
        plan, _meta = self.runner.verify_plan(self.plan_path, self.write_meta())
        self.assertEqual(self.runner.plan_summary(plan)["spray_commands"],
                         sum(1 for i in self.result.plan["mission"]["items"] if i["command"] in mp.SPRAY_COMMANDS))
        with self.assertRaises(self.runner.RunnerError):
            self.runner.verify_plan(self.plan_path, self.write_meta(plan_sha256="0" * 64))
        with self.assertRaises(self.runner.RunnerError):
            self.runner.verify_plan(self.plan_path, self.write_meta(approved_at=None))
        # the downloaded file bytes hash to the same value as the canonical plan
        import hashlib
        self.assertEqual(hashlib.sha256(self.plan_path.read_bytes()).hexdigest(), self.result.plan_sha256)

    def test_refuses_remote_without_flag(self):
        self.assertIsNone(self.runner.check_address("udp://:14540", False))
        self.assertIsNone(self.runner.check_address("udpin://0.0.0.0:14540", False))
        with self.assertRaises(self.runner.RunnerError):
            self.runner.check_address("udp://192.168.1.20:14540", False)
        warning = self.runner.check_address("tcp://10.0.0.5:5760", True)
        self.assertIn("QGroundControl", warning)

    def test_fence_point_in_polygon(self):
        fence = self.runner.fence_polygon(self.result.plan)
        lon, lat = self.result.path["coordinates"][0]
        self.assertTrue(self.runner.point_in_polygon(lat, lon, fence))
        self.assertFalse(self.runner.point_in_polygon(lat + 0.01, lon, fence))


if __name__ == "__main__":
    unittest.main()
