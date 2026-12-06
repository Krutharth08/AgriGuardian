"""Survey and spray mission planning with QGroundControl `.plan` export (spec §E.7, §H M1–M4).

Pure Python + shapely; no database, no network. Geometry is computed in a local
equirectangular metre frame centred on the field (errors are well below 0.1 %
over field-sized extents) and converted back to WGS84 for the plan.

MAVLink command IDs used (common.xml):
  NAV_WAYPOINT=16, NAV_RETURN_TO_LAUNCH=20, NAV_TAKEOFF=22, DO_CHANGE_SPEED=178,
  DO_SET_RELAY=181, DO_SET_SERVO=183, DO_SET_ACTUATOR=187, DO_SET_CAM_TRIGG_DIST=206.

Spray actuation:
  - ArduPilot: servo -> DO_SET_SERVO(channel, pwm); relay -> DO_SET_RELAY(instance, 1/0).
  - PX4: DO_SET_ACTUATOR with actuator <index> = 1 (on) / -1 (off), other actuators NaN (null
    in the .plan) and param7 (actuator set index) = 0. Only indexes 1–4 are accepted, because
    params 5/6 are encoded as integers in MISSION_ITEM_INT. Support on the pinned PX4 version
    must be checked in SITL (docs/drone/SITL.md).
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field

from shapely import affinity
from shapely.geometry import GeometryCollection, LineString, MultiLineString, MultiPolygon, Point, Polygon, mapping, shape
from shapely.ops import unary_union


EARTH_RADIUS_M = 6378137.0

MAV_CMD_NAV_WAYPOINT = 16
MAV_CMD_NAV_RETURN_TO_LAUNCH = 20
MAV_CMD_NAV_TAKEOFF = 22
MAV_CMD_DO_CHANGE_SPEED = 178
MAV_CMD_DO_SET_RELAY = 181
MAV_CMD_DO_SET_SERVO = 183
MAV_CMD_DO_SET_ACTUATOR = 187
MAV_CMD_DO_SET_CAM_TRIGG_DIST = 206
SPRAY_COMMANDS = {MAV_CMD_DO_SET_SERVO, MAV_CMD_DO_SET_RELAY, MAV_CMD_DO_SET_ACTUATOR}

MAV_FRAME_MISSION = 2
MAV_FRAME_GLOBAL_RELATIVE_ALT = 3
FIRMWARE_TYPE = {"px4": 12, "ardupilot": 3}  # MAV_AUTOPILOT_PX4 / MAV_AUTOPILOT_ARDUPILOTMEGA
VEHICLE_TYPE_QUADROTOR = 2
SPEED_TYPE_GROUNDSPEED = 1

MIN_ALTITUDE_M, MAX_ALTITUDE_M = 1.0, 120.0
MIN_SPEED_MPS, MAX_SPEED_MPS = 1.0, 10.0


class PlanError(ValueError):
    """Input that cannot produce a safe plan (maps to HTTP 422)."""


# --------------------------------------------------------------------------- frames
@dataclass(frozen=True)
class LocalFrame:
    lat0: float
    lon0: float

    @classmethod
    def for_polygon(cls, geojson: dict) -> "LocalFrame":
        ring = geojson["coordinates"][0]
        points = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
        return cls(lat0=sum(p[1] for p in points) / len(points), lon0=sum(p[0] for p in points) / len(points))

    @property
    def _kx(self) -> float:
        return math.radians(1) * EARTH_RADIUS_M * math.cos(math.radians(self.lat0))

    @property
    def _ky(self) -> float:
        return math.radians(1) * EARTH_RADIUS_M

    def to_xy(self, lon: float, lat: float) -> tuple[float, float]:
        return ((lon - self.lon0) * self._kx, (lat - self.lat0) * self._ky)

    def to_lonlat(self, x: float, y: float) -> tuple[float, float]:
        return (self.lon0 + x / self._kx, self.lat0 + y / self._ky)

    def geom_to_xy(self, geom):
        return _map_coords(geom, lambda c: self.to_xy(c[0], c[1]))

    def geom_to_lonlat(self, geom):
        return _map_coords(geom, lambda c: self.to_lonlat(c[0], c[1]))


def _map_coords(geom, fn):
    import numpy as np
    import shapely

    return shapely.transform(geom, lambda coords: np.array([fn(c) for c in coords], dtype=float).reshape(-1, 2))


def polygon_xy(boundary: dict, frame: LocalFrame) -> Polygon:
    polygon = frame.geom_to_xy(shape(boundary))
    if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
        raise PlanError("Field boundary must be a valid, non-empty polygon.")
    return polygon


# --------------------------------------------------------------------------- plan JSON helpers
def canonical_json(plan: dict) -> bytes:
    """Canonical serialisation used for the plan hash and the downloaded file (spec §I.8)."""
    return json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def plan_sha256(plan: dict) -> str:
    return hashlib.sha256(canonical_json(plan)).hexdigest()


def _round(value: float, places: int = 7) -> float:
    return round(float(value), places)


def _nav_item(command: int, lat: float, lon: float, alt: float, params_head: list) -> dict:
    return {
        "AMSLAltAboveTerrain": None,
        "Altitude": _round(alt, 2),
        "AltitudeMode": 1,
        "autoContinue": True,
        "command": command,
        "frame": MAV_FRAME_GLOBAL_RELATIVE_ALT,
        "params": [*params_head, _round(lat), _round(lon), _round(alt, 2)],
        "type": "SimpleItem",
    }


def _do_item(command: int, params: list) -> dict:
    return {"autoContinue": True, "command": command, "frame": MAV_FRAME_MISSION, "params": params, "type": "SimpleItem"}


def spray_command(autopilot: str, actuator: dict, on: bool) -> dict:
    kind = (actuator or {}).get("kind")
    if autopilot == "ardupilot":
        if kind == "servo":
            pwm = actuator["pwm_on"] if on else actuator["pwm_off"]
            return _do_item(MAV_CMD_DO_SET_SERVO, [int(actuator["channel"]), int(pwm), 0, 0, 0, 0, 0])
        if kind == "relay":
            return _do_item(MAV_CMD_DO_SET_RELAY, [int(actuator["index"]), 1 if on else 0, 0, 0, 0, 0, 0])
        raise PlanError("ArduPilot drones need a 'servo' or 'relay' spray actuator.")
    if autopilot == "px4":
        if kind != "actuator":
            raise PlanError("PX4 drones need an 'actuator' spray actuator (DO_SET_ACTUATOR).")
        index = int(actuator["index"])
        if not 1 <= index <= 4:
            raise PlanError("PX4 spray actuator index must be 1–4.")
        params: list = [None] * 7
        params[index - 1] = 1 if on else -1
        params[6] = 0
        return _do_item(MAV_CMD_DO_SET_ACTUATOR, params)
    raise PlanError("Autopilot must be 'px4' or 'ardupilot'.")


def build_qgc_plan(*, autopilot: str, frame: LocalFrame, path_xy: list[tuple[float, float]], item_plan: list,
                   altitude_m: float, speed_mps: float, geofence_xy: Polygon) -> tuple[dict, int]:
    """item_plan: sequence of ("wp", index_into_path) or ("do", item_dict). Returns (plan, waypoint_count)."""
    if autopilot not in FIRMWARE_TYPE:
        raise PlanError("Autopilot must be 'px4' or 'ardupilot'.")
    lonlat = [frame.to_lonlat(x, y) for x, y in path_xy]
    home_lon, home_lat = lonlat[0]
    items = [
        _nav_item(MAV_CMD_NAV_TAKEOFF, home_lat, home_lon, altitude_m, [0, 0, 0, None]),
        _do_item(MAV_CMD_DO_CHANGE_SPEED, [SPEED_TYPE_GROUNDSPEED, _round(speed_mps, 2), -1, 0, 0, 0, 0]),
    ]
    waypoint_count = 0
    for kind, value in item_plan:
        if kind == "wp":
            lon, lat = lonlat[value]
            items.append(_nav_item(MAV_CMD_NAV_WAYPOINT, lat, lon, altitude_m, [0, 0, 0, None]))
            waypoint_count += 1
        else:
            items.append(value)
    items.append(_do_item(MAV_CMD_NAV_RETURN_TO_LAUNCH, [0, 0, 0, 0, 0, 0, 0]))
    for number, item in enumerate(items, start=1):
        item["doJumpId"] = number

    fence = geofence_xy.exterior
    if fence.is_ccw:  # QGC expects clockwise polygon vertices
        fence = LineString(list(fence.coords)[::-1])
    fence_points = [frame.to_lonlat(x, y) for x, y in list(fence.coords)[:-1]]
    plan = {
        "fileType": "Plan",
        "geoFence": {
            "circles": [],
            "polygons": [{"inclusion": True, "polygon": [[_round(lat), _round(lon)] for lon, lat in fence_points], "version": 1}],
            "version": 2,
        },
        "groundStation": "QGroundControl",
        "mission": {
            "cruiseSpeed": _round(speed_mps, 2),
            "firmwareType": FIRMWARE_TYPE[autopilot],
            "globalPlanAltitudeMode": 1,
            "hoverSpeed": _round(speed_mps, 2),
            "items": items,
            "plannedHomePosition": [_round(home_lat), _round(home_lon), 0],
            "vehicleType": VEHICLE_TYPE_QUADROTOR,
            "version": 2,
        },
        "rallyPoints": {"points": [], "version": 2},
        "version": 1,
    }
    return plan, waypoint_count


# --------------------------------------------------------------------------- geometry
def sweep_angle(polygon: Polygon) -> float:
    """Direction (radians) of the longest edge of the minimum rotated rectangle."""
    rect = polygon.minimum_rotated_rectangle
    coords = list(rect.exterior.coords)
    best, angle = -1.0, 0.0
    for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
        length = math.hypot(x2 - x1, y2 - y1)
        if length > best + 1e-9:
            best, angle = length, math.atan2(y2 - y1, x2 - x1)
    return angle


def _line_pieces(geom) -> list[LineString]:
    if geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom]
    if isinstance(geom, (MultiLineString, GeometryCollection)):
        pieces = []
        for part in geom.geoms:
            pieces.extend(_line_pieces(part))
        return pieces
    return []


def _merge_collinear(pieces: list[LineString]) -> list[LineString]:
    """Join pieces of one sweep line that touch end to end (a line crossing a shared cell edge)."""
    ordered = sorted(pieces, key=lambda p: min(p.coords[0][0], p.coords[-1][0]))
    merged: list[list[float]] = []
    for piece in ordered:
        x1, x2 = sorted((piece.coords[0][0], piece.coords[-1][0]))
        if merged and x1 - merged[-1][1] <= 1e-6:
            merged[-1][1] = max(merged[-1][1], x2)
        else:
            merged.append([x1, x2])
    y = pieces[0].coords[0][1] if pieces else 0.0
    return [LineString([(a, y), (b, y)]) for a, b in merged]


def sweep_segments(region, polygon_for_lines: Polygon, spacing: float, angle: float,
                   min_segment_m: float) -> tuple[list[list[LineString]], int]:
    """Parallel lines `spacing` apart across `polygon_for_lines`, clipped to `region`.

    Lines are centred so that the first and last line are at most spacing/2 from the
    polygon's extremes. Returns per-line lists of segments (rotated back to the local
    frame) and the number of segments dropped for being shorter than min_segment_m.
    """
    origin = (0.0, 0.0)
    rotated_poly = affinity.rotate(polygon_for_lines, -angle, origin=origin, use_radians=True)
    rotated_region = affinity.rotate(region, -angle, origin=origin, use_radians=True)
    minx, miny, maxx, maxy = rotated_poly.bounds
    height = maxy - miny
    count = max(1, math.ceil(height / spacing - 1e-9))
    first = miny + (height - (count - 1) * spacing) / 2.0
    lines: list[list[LineString]] = []
    dropped = 0
    for k in range(count):
        y = first + k * spacing
        sweep = LineString([(minx - 1.0, y), (maxx + 1.0, y)])
        pieces = [p for p in _line_pieces(rotated_region.intersection(sweep)) if p.length > 1e-6]
        pieces = _merge_collinear(pieces) if pieces else []
        kept = [p for p in pieces if p.length >= min_segment_m]
        dropped += len(pieces) - len(kept)
        if kept:
            lines.append([affinity.rotate(p, angle, origin=origin, use_radians=True) for p in kept])
    return lines, dropped


def _connect(p: tuple, q: tuple, fence: Polygon) -> list[tuple]:
    """Intermediate points so that p -> ... -> q stays inside `fence`."""
    tolerant = fence.buffer(1e-6)
    if tolerant.covers(LineString([p, q])):
        return []
    for corner in ((p[0], q[1]), (q[0], p[1])):
        if tolerant.covers(LineString([p, corner])) and tolerant.covers(LineString([corner, q])):
            return [corner]
    ring = LineString(fence.exterior.coords)
    total = ring.length
    d1, d2 = ring.project(Point(p)), ring.project(Point(q))
    vertices = [(ring.project(Point(c)), c) for c in list(fence.exterior.coords)[:-1]]

    def walk(start, end):
        if end >= start:
            inner = sorted([v for v in vertices if start < v[0] < end])
            return end - start, [c for _, c in inner]
        before = sorted([v for v in vertices if v[0] > start])
        after = sorted([v for v in vertices if v[0] < end])
        return total - start + end, [c for _, c in before] + [c for _, c in after]

    forward_len, forward = walk(d1, d2)
    backward_len, backward = walk(d2, d1)
    via = forward if forward_len <= backward_len else list(reversed(backward))
    start_pt = ring.interpolate(d1).coords[0]
    end_pt = ring.interpolate(d2).coords[0]
    return [start_pt, *via, end_pt]


def _route(lines: list[list[LineString]], fence_inner: Polygon, angle: float):
    """Boustrophedon order; returns (path points, (start, end) path indexes of each spray segment)."""
    path: list[tuple] = []
    segments: list[tuple[int, int]] = []  # (path index of spray start, path index of spray end)
    for index, segs in enumerate(lines):
        ordered = sorted(segs, key=lambda s: _along(s, angle))
        oriented = [_oriented(s, angle, forward=(index % 2 == 0)) for s in ordered]
        if index % 2 == 1:
            oriented.reverse()
        for seg in oriented:
            start, end = seg.coords[0], seg.coords[-1]
            if path:
                path.extend(_connect(path[-1], start, fence_inner))
            path.append(start)
            start_index = len(path) - 1
            path.append(end)
            segments.append((start_index, len(path) - 1))
    return path, segments


def _along(seg: LineString, angle: float) -> float:
    (x1, y1), (x2, y2) = seg.coords[0], seg.coords[-1]
    return min(x1 * math.cos(angle) + y1 * math.sin(angle), x2 * math.cos(angle) + y2 * math.sin(angle))


def _oriented(seg: LineString, angle: float, forward: bool) -> LineString:
    (x1, y1), (x2, y2) = seg.coords[0], seg.coords[-1]
    a1 = x1 * math.cos(angle) + y1 * math.sin(angle)
    a2 = x2 * math.cos(angle) + y2 * math.sin(angle)
    if (a1 <= a2) == forward:
        return seg
    return LineString([(x2, y2), (x1, y1)])


def path_length(points: list[tuple]) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))


def coverage_fraction(field_xy: Polygon, segments_xy: list[LineString], swath_m: float) -> float:
    """Share of the field inset by half a swath that the spray swaths cover (acceptance M1)."""
    inset = field_xy.buffer(-swath_m / 2.0)
    if inset.is_empty or inset.area <= 0:
        return 1.0
    covered = unary_union([s.buffer(swath_m / 2.0, cap_style="flat") for s in segments_xy])
    return covered.intersection(inset).area / inset.area


# --------------------------------------------------------------------------- results
@dataclass
class PlanResult:
    plan: dict
    plan_sha256: str
    geofence: dict
    path: dict
    spray_segments: dict
    waypoint_count: int
    spray_area_ha: float | None
    est_distance_m: float
    est_duration_s: float
    params: dict
    notes: list[str] = field(default_factory=list)


def _validate_flight(altitude_m: float, speed_mps: float) -> None:
    if not MIN_ALTITUDE_M <= altitude_m <= MAX_ALTITUDE_M:
        raise PlanError(f"Altitude must be within [{MIN_ALTITUDE_M:g}, {MAX_ALTITUDE_M:g}] m AGL.")
    if not MIN_SPEED_MPS <= speed_mps <= MAX_SPEED_MPS:
        raise PlanError(f"Speed must be within [{MIN_SPEED_MPS:g}, {MAX_SPEED_MPS:g}] m/s.")


def _geofence(field_xy: Polygon, buffer_m: float) -> Polygon:
    fence = field_xy.buffer(buffer_m, join_style="mitre", mitre_limit=2.0)
    if isinstance(fence, MultiPolygon):
        fence = max(fence.geoms, key=lambda g: g.area)
    return Polygon(fence.exterior)


def _estimate_duration(distance_m: float, speed_mps: float, altitude_m: float, waypoints: int) -> float:
    # Horizontal legs at cruise speed + climb/descent at ~2 m/s + ~2 s per waypoint for turns.
    return round(distance_m / speed_mps + 2 * altitude_m / 2.0 + 2.0 * waypoints, 1)


def _finish(*, frame, field_xy, fence, path_xy, item_plan, autopilot, altitude_m, speed_mps, params,
            spray_segments_xy, swath_m, notes) -> PlanResult:
    plan, waypoint_count = build_qgc_plan(
        autopilot=autopilot, frame=frame, path_xy=path_xy, item_plan=item_plan,
        altitude_m=altitude_m, speed_mps=speed_mps, geofence_xy=fence,
    )
    distance = path_length(path_xy)
    spray_area_ha = None
    if spray_segments_xy is not None:
        swaths = unary_union([s.buffer(swath_m / 2.0, cap_style="flat") for s in spray_segments_xy]) if spray_segments_xy else Polygon()
        spray_area_ha = round(swaths.intersection(field_xy).area / 10000.0, 4)
    path_lonlat = [frame.to_lonlat(x, y) for x, y in path_xy]
    segs_lonlat = [[frame.to_lonlat(*c) for c in seg.coords] for seg in (spray_segments_xy or [])]
    return PlanResult(
        plan=plan,
        plan_sha256=plan_sha256(plan),
        geofence=_geojson_polygon(frame.geom_to_lonlat(fence)),
        path={"type": "LineString", "coordinates": [[_round(lon), _round(lat)] for lon, lat in path_lonlat]},
        spray_segments={"type": "MultiLineString", "coordinates": [[[_round(lon), _round(lat)] for lon, lat in seg] for seg in segs_lonlat]},
        waypoint_count=waypoint_count,
        spray_area_ha=spray_area_ha,
        est_distance_m=round(distance, 1),
        est_duration_s=_estimate_duration(distance, speed_mps, altitude_m, waypoint_count),
        params=params,
        notes=notes,
    )


def _geojson_polygon(geom) -> dict:
    data = mapping(geom)
    return {"type": data["type"], "coordinates": [[list(map(float, c)) for c in ring] for ring in data["coordinates"]]}


def plan_spray(boundary: dict, *, autopilot: str, spray_actuator: dict, altitude_m: float, speed_mps: float,
               swath_m: float, buffer_m: float, min_segment_m: float = 3.0,
               target_cells: list[dict] | None = None) -> PlanResult:
    """Spray plan over the whole field (target_cells None) or only over the given cell polygons."""
    _validate_flight(altitude_m, speed_mps)
    if not 1.0 <= swath_m <= 15.0:
        raise PlanError("Swath must be within [1, 15] m.")
    if min_segment_m < 0 or min_segment_m > 50:
        raise PlanError("min_segment_m must be within [0, 50] m.")
    frame = LocalFrame.for_polygon(boundary)
    field_xy = polygon_xy(boundary, frame)
    fence = _geofence(field_xy, buffer_m)
    fence_inner = fence.buffer(-min(0.25, buffer_m / 4.0)) if buffer_m > 0 else fence
    if fence_inner.is_empty or isinstance(fence_inner, MultiPolygon):
        fence_inner = fence
    if target_cells is None:
        region = field_xy
    else:
        if not target_cells:
            raise PlanError("No cells were selected for spot spraying.")
        region = unary_union([frame.geom_to_xy(shape(cell)) for cell in target_cells]).intersection(field_xy)
        if region.is_empty or region.area <= 0:
            raise PlanError("The selected cells do not overlap the field.")
    angle = sweep_angle(field_xy)
    lines, dropped = sweep_segments(region, field_xy, swath_m, angle, min_segment_m)
    if not lines:
        raise PlanError("No spray segment is at least min_segment_m long; select larger areas or lower min_segment_m.")
    path_xy, segment_indexes = _route(lines, fence_inner, angle)
    # Return to the take-off point inside the fence before RTL so the return leg never crosses outside.
    path_xy.extend(_connect(path_xy[-1], path_xy[0], fence_inner))
    path_xy.append(path_xy[0])
    on = spray_command(autopilot, spray_actuator, True)
    off = spray_command(autopilot, spray_actuator, False)
    starts = {start: end for start, end in segment_indexes}
    ends = set(starts.values())
    item_plan: list = []
    for index in range(len(path_xy)):
        item_plan.append(("wp", index))
        if index in starts:
            item_plan.append(("do", dict(on)))
        elif index in ends:
            item_plan.append(("do", dict(off)))
    item_plan.append(("do", dict(off)))  # spray is always commanded off before RTL
    spray_segments_xy = [LineString([path_xy[s], path_xy[e]]) for s, e in segment_indexes]
    notes = []
    if dropped:
        notes.append(f"{dropped} spray segment(s) shorter than {min_segment_m:g} m were dropped.")
    params = {"altitude_m": altitude_m, "speed_mps": speed_mps, "swath_m": swath_m, "buffer_m": buffer_m,
              "min_segment_m": min_segment_m, "sweep_angle_deg": round(math.degrees(angle), 3),
              "dropped_short_segments": dropped, "turnaround_m": 0.0, "grid_m": None,
              "front_overlap": None, "side_overlap": None}
    return _finish(frame=frame, field_xy=field_xy, fence=fence, path_xy=path_xy, item_plan=item_plan,
                   autopilot=autopilot, altitude_m=altitude_m, speed_mps=speed_mps, params=params,
                   spray_segments_xy=spray_segments_xy, swath_m=swath_m, notes=notes)


def camera_footprint_m(altitude_m: float, camera: dict) -> tuple[float, float]:
    """Ground footprint (across-track width, along-track height) of a nadir camera over flat terrain."""
    hfov = float(camera["hfov_deg"])
    width_px, height_px = int(camera["image_width_px"]), int(camera["image_height_px"])
    if not 1 <= hfov < 180 or width_px <= 0 or height_px <= 0:
        raise PlanError("Camera needs hfov_deg in [1, 180) and positive image_width_px/image_height_px.")
    width = 2.0 * altitude_m * math.tan(math.radians(hfov) / 2.0)
    return width, width * height_px / width_px


def plan_survey(boundary: dict, *, autopilot: str, altitude_m: float, speed_mps: float, front_overlap: float,
                side_overlap: float, camera: dict, buffer_m: float) -> PlanResult:
    _validate_flight(altitude_m, speed_mps)
    if not 0.0 <= front_overlap < 0.95 or not 0.0 <= side_overlap < 0.95:
        raise PlanError("Overlaps must be within [0, 0.95).")
    frame = LocalFrame.for_polygon(boundary)
    field_xy = polygon_xy(boundary, frame)
    fence = _geofence(field_xy, buffer_m)
    fence_inner = fence.buffer(-min(0.25, buffer_m / 4.0)) if buffer_m > 0 else fence
    if fence_inner.is_empty or isinstance(fence_inner, MultiPolygon):
        fence_inner = fence
    footprint_w, footprint_h = camera_footprint_m(altitude_m, camera)
    spacing = footprint_w * (1.0 - side_overlap)
    trigger_distance = round(footprint_h * (1.0 - front_overlap), 2)
    if spacing < 0.5 or trigger_distance < 0.2:
        raise PlanError("Camera footprint is too small for this altitude and overlap.")
    angle = sweep_angle(field_xy)
    lines, _dropped = sweep_segments(field_xy, field_xy, spacing, angle, 0.5)
    if not lines:
        raise PlanError("The field is too small for a survey at these settings.")
    path_xy, _segments = _route(lines, fence_inner, angle)
    path_xy.extend(_connect(path_xy[-1], path_xy[0], fence_inner))
    path_xy.append(path_xy[0])
    item_plan: list = [("wp", 0), ("do", _do_item(MAV_CMD_DO_SET_CAM_TRIGG_DIST, [trigger_distance, 0, 1, 0, 0, 0, 0]))]
    item_plan.extend(("wp", index) for index in range(1, len(path_xy)))
    item_plan.append(("do", _do_item(MAV_CMD_DO_SET_CAM_TRIGG_DIST, [0, 0, 0, 0, 0, 0, 0])))
    params = {"altitude_m": altitude_m, "speed_mps": speed_mps, "front_overlap": front_overlap,
              "side_overlap": side_overlap, "buffer_m": buffer_m, "line_spacing_m": round(spacing, 3),
              "trigger_distance_m": trigger_distance, "footprint_m": [round(footprint_w, 3), round(footprint_h, 3)],
              "camera": camera, "sweep_angle_deg": round(math.degrees(angle), 3), "swath_m": None,
              "grid_m": None, "turnaround_m": 0.0}
    return _finish(frame=frame, field_xy=field_xy, fence=fence, path_xy=path_xy, item_plan=item_plan,
                   autopilot=autopilot, altitude_m=altitude_m, speed_mps=speed_mps, params=params,
                   spray_segments_xy=None, swath_m=0.0, notes=[])
