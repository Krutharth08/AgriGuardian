"""Fly an approved AgriGuardian `.plan` in PX4 SITL (or ArduPilot SITL) with MAVSDK-Python.

SIMULATION ONLY. Real flights are flown by the licensed operator, who loads the approved
.plan into QGroundControl. This script refuses non-localhost connections unless
--allow-remote is given, and even then prints a warning.

    pip install -r scripts/drone/requirements-sim.txt
    python scripts/drone/sitl_run_mission.py --plan x.plan --meta x.plan.meta.json \
        [--address udp://:14540] [--log-out sitl-log.json]

Steps: verify the plan's SHA-256 against the meta sidecar (GET /missions/{id}/plan.meta),
upload geofence + mission, read the mission back and compare item count and spray
commands, arm, start, follow it to landing, and write a JSON log that can be submitted
with POST /missions/{id}/log and is_simulation=true. See docs/drone/SITL.md.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

SPRAY_COMMANDS = {181, 183, 187}  # DO_SET_RELAY, DO_SET_SERVO, DO_SET_ACTUATOR
CAMERA_TRIGGER_DISTANCE = 206
LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "0.0.0.0"}
EARTH_RADIUS_M = 6378137.0


class RunnerError(RuntimeError):
    pass


# ------------------------------------------------------------------ pure helpers (unit tested offline)
def canonical_sha256(plan: dict) -> str:
    data = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def verify_plan(plan_path: Path, meta_path: Path) -> tuple[dict, dict]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    expected = meta.get("plan_sha256")
    if not meta.get("approved_at"):
        raise RunnerError("The mission is not approved (meta.approved_at is empty). Refusing to fly.")
    # Security review S-15: an approved plan that was later superseded/completed/aborted keeps approved_at,
    # so the current status is checked too (older meta files without "status" are still accepted).
    if "status" in meta and meta.get("status") not in ("APPROVED", "IN_FLIGHT"):
        raise RunnerError(f"The mission is {meta.get('status')}, not APPROVED or IN_FLIGHT. Refusing to fly.")
    actual = canonical_sha256(plan)
    if not expected or actual != expected:
        raise RunnerError(f"Plan SHA-256 mismatch: file {actual} != approved {expected}. Refusing to fly.")
    if plan.get("fileType") != "Plan" or plan.get("version") != 1:
        raise RunnerError("Not a QGroundControl plan file (fileType 'Plan', version 1).")
    return plan, meta


def address_host(address: str) -> str:
    parts = urlsplit(address)
    if parts.scheme not in ("udp", "udpin", "udpout", "tcp", "tcpin", "tcpout", "serial"):
        raise RunnerError(f"Unsupported connection scheme in {address!r}")
    if parts.scheme == "serial":
        return "serial"
    return (parts.hostname or "").lower()


def check_address(address: str, allow_remote: bool) -> str | None:
    """Return a warning text when a remote address is allowed; raise when it is not."""
    host = address_host(address)
    if host in LOCAL_HOSTS:
        return None
    if not allow_remote:
        raise RunnerError(f"Refusing non-localhost connection {address!r}. Use --allow-remote only for a remote simulator.")
    return ("WARNING: connecting to a non-localhost address. This tool is for simulation only. "
            "Real flights must be flown through QGroundControl by the licensed operator.")


def fence_polygon(plan: dict) -> list[tuple[float, float]]:
    polygons = (plan.get("geoFence") or {}).get("polygons") or []
    inclusion = [p for p in polygons if p.get("inclusion")]
    return [(float(lat), float(lon)) for lat, lon in inclusion[0]["polygon"]] if inclusion else []


def point_in_polygon(lat: float, lon: float, polygon: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(polygon)
    for i in range(n):
        lat1, lon1 = polygon[i]
        lat2, lon2 = polygon[(i + 1) % n]
        if (lon1 > lon) != (lon2 > lon):
            crossing = lat1 + (lon - lon1) * (lat2 - lat1) / (lon2 - lon1)
            if lat < crossing:
                inside = not inside
    return inside


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def plan_summary(plan: dict) -> dict:
    items = plan["mission"]["items"]
    commands = [item["command"] for item in items]
    return {"items": len(items), "spray_commands": sum(1 for c in commands if c in SPRAY_COMMANDS),
            "camera_commands": sum(1 for c in commands if c == CAMERA_TRIGGER_DISTANCE),
            "home": plan["mission"]["plannedHomePosition"]}


# ------------------------------------------------------------------ simulator run
async def fly(plan_path: Path, plan: dict, address: str, timeout_s: float) -> dict:
    try:
        from mavsdk import System  # gRPC MAVSDK-Python (mavsdk<4); see requirements-sim.txt
    except ImportError as exc:
        raise RunnerError("mavsdk is not installed: pip install -r scripts/drone/requirements-sim.txt") from exc

    summary = plan_summary(plan)
    fence = fence_polygon(plan)
    drone = System()
    await drone.connect(system_address=address)
    print("Waiting for the simulator ...")
    async for state in drone.core.connection_state():
        if state.is_connected:
            break
    async for health in drone.telemetry.health():
        if health.is_global_position_ok and health.is_home_position_ok:
            break

    imported = await drone.mission_raw.import_qgroundcontrol_mission(str(plan_path))
    if imported.geofence_items:
        await drone.mission_raw.upload_geofence(imported.geofence_items)
    await drone.mission_raw.upload_mission(imported.mission_items)
    downloaded = await drone.mission_raw.download_mission()
    uploaded_spray = sum(1 for item in imported.mission_items if item.command in SPRAY_COMMANDS)
    downloaded_spray = sum(1 for item in downloaded if item.command in SPRAY_COMMANDS)
    if len(downloaded) != len(imported.mission_items) or downloaded_spray != uploaded_spray:
        raise RunnerError(f"Mission read-back mismatch: {len(downloaded)} items / {downloaded_spray} spray commands, "
                          f"expected {len(imported.mission_items)} / {uploaded_spray}.")

    started_at = datetime.now(timezone.utc)
    await drone.action.arm()
    await drone.mission_raw.start_mission()
    distance, max_alt, breached, last = 0.0, 0.0, False, None
    deadline = time.monotonic() + timeout_s
    was_airborne = False
    async for position in drone.telemetry.position():
        lat, lon, rel = position.latitude_deg, position.longitude_deg, position.relative_altitude_m
        max_alt = max(max_alt, rel)
        if last is not None:
            distance += haversine_m(last[0], last[1], lat, lon)
        last = (lat, lon)
        if fence and not point_in_polygon(lat, lon, fence):
            breached = True
        if rel > 1.0:
            was_airborne = True
        if was_airborne and await drone.mission_raw.is_mission_finished():
            in_air = await anext(drone.telemetry.in_air().__aiter__())
            if not in_air:
                break
        if time.monotonic() > deadline:
            raise RunnerError("Timed out before the mission finished.")
    ended_at = datetime.now(timezone.utc)
    return {
        "started_at": started_at.isoformat(), "ended_at": ended_at.isoformat(), "distance_m": round(distance, 1),
        "max_alt_m": round(max_alt, 2), "breached_geofence": breached, "mission_items": len(imported.mission_items),
        "downloaded_items": len(downloaded), "spray_commands": downloaded_spray, "plan_items": summary["items"],
        "is_simulation": True,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fly an approved AgriGuardian .plan in SITL (simulation only).")
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--meta", required=True, type=Path, help="JSON from GET /api/v1/missions/{id}/plan.meta")
    parser.add_argument("--address", default="udp://:14540")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--timeout", type=float, default=1800.0)
    parser.add_argument("--log-out", type=Path, default=Path("sitl-mission-log.json"))
    args = parser.parse_args(argv)
    try:
        plan, meta = verify_plan(args.plan, args.meta)
        warning = check_address(args.address, args.allow_remote)
        if warning:
            print(warning, file=sys.stderr)
        home = plan["mission"]["plannedHomePosition"]
        print(f"Plan verified ({meta['plan_sha256'][:12]}…). Start the simulator at the take-off point, e.g. "
              f"PX4_HOME_LAT={home[0]} PX4_HOME_LON={home[1]} PX4_HOME_ALT=0 make px4_sitl gz_x500")
        log = asyncio.run(fly(args.plan, plan, args.address, args.timeout))
    except RunnerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    log["mission_id"] = meta.get("mission_id")
    log["plan_sha256"] = meta.get("plan_sha256")
    args.log_out.write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(json.dumps(log, indent=2))
    return 1 if log["breached_geofence"] else 0


if __name__ == "__main__":
    sys.exit(main())
