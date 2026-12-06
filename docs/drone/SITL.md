# Flying AgriGuardian plans in simulation (PX4 SITL + Gazebo)

**Simulation only.** AgriGuardian never connects to, arms or starts a real vehicle. A real flight needs a DGCA type-certified drone with a UIN, a pilot with a Remote Pilot Certificate, the airspace permission and a CIB&RC-approved product at label dose. For a real flight, the licensed operator loads the approved `.plan` into QGroundControl and flies it there. This page is only for checking plans in a simulator.

Status: the runner (`scripts/drone/sitl_run_mission.py`) and these steps were written without access to PX4 or Gazebo. The build environment could not run them. Its offline parts are unit-tested in `tests/test_drone_planner.py`: the hash check, the localhost check, the geofence test and the `.plan` structure. **The steps that need a simulator have not been run yet.** Before relying on the runner, run it once and record the result in the "Verification log" below.

## 1. Machine

Use Ubuntu 22.04 or 24.04, or Windows 11 with WSL2 running Ubuntu 22.04 or 24.04. You need about 15 GB of free disk space. For Gazebo under WSL2 you need WSLg, so Windows 11 is required for the GUI. Headless mode works without it.

```bash
sudo apt update && sudo apt install -y git python3-venv
git clone https://github.com/PX4/PX4-Autopilot.git --recursive
cd PX4-Autopilot
git checkout v1.15.4            # pin a release tag; record the one you used below
git submodule update --init --recursive
bash ./Tools/setup/ubuntu.sh    # installs the toolchain and Gazebo (Harmonic); log out and in afterwards
```

## 2. Get an approved plan from the API

You need an operator account with an approved mission. A spray mission must also be in `CHEMICAL_LOADED` with a PASS preflight; a survey mission needs only approval and a PASS preflight.

```bash
TOKEN=...   # your own session token; never commit it
API=http://127.0.0.1:8000/api/v1
MID=<mission id>
curl -sH "Authorization: Bearer $TOKEN" $API/missions/$MID/plan.download -o mission.plan
curl -sH "Authorization: Bearer $TOKEN" $API/missions/$MID/plan.meta -o mission.plan.meta.json
sha256sum mission.plan          # equals plan_sha256 in the meta file (the download is the canonical JSON)
```

## 3. Start the simulator at the field

PX4 SITL spawns at its default home (Zurich) unless you tell it otherwise. The runner prints the take-off point of the plan. Start PX4 there:

```bash
cd PX4-Autopilot
PX4_HOME_LAT=<lat> PX4_HOME_LON=<lon> PX4_HOME_ALT=0 make px4_sitl gz_x500
# headless: HEADLESS=1 PX4_HOME_LAT=... make px4_sitl gz_x500
```

For a spray plan on PX4, map the spray output to an actuator in the PX4 shell (`pxh>`) or in QGroundControl (Actuators, then an output with the function "Peripheral via Actuator Set 1"). AgriGuardian writes `MAV_CMD_DO_SET_ACTUATOR` (187) with actuator 1–4 set to `1` (on) or `-1` (off), the others `null` (NaN), and param7 (set index) `0`.

**Verify in SITL that the pinned PX4 release executes DO_SET_ACTUATOR as a mission item.** Watch the actuator output in `listener actuator_outputs` or in the QGC Actuators page while the mission runs. If it does not execute, do not use PX4 for spray plans until this is fixed. Record the result below.

For ArduPilot SITL (`sim_vehicle.py -v ArduCopter --custom-location=<lat>,<lon>,0,0`), AgriGuardian writes `DO_SET_SERVO` (183, channel and PWM) or `DO_SET_RELAY` (181, instance and 1/0), depending on the drone's `spray_actuator`.

## 4. Run the mission

```bash
python3 -m venv .venv-sim && . .venv-sim/bin/activate
pip install -r scripts/drone/requirements-sim.txt   # mavsdk==3.17.4 (gRPC MAVSDK-Python; v4+ has a different API)
python scripts/drone/sitl_run_mission.py --plan mission.plan --meta mission.plan.meta.json \
    --address udp://:14540 --log-out sitl-log.json
```

The runner:

1. refuses the run when the canonical SHA-256 of the plan does not equal `plan_sha256` in the meta file, or when the mission is not approved;
2. refuses non-localhost addresses unless `--allow-remote` is given, and even then prints a warning that real flights must go through QGC and the licensed operator;
3. uploads the geofence and the mission (`mission_raw.import_qgroundcontrol_mission`);
4. reads the mission back and checks that the item count and the number of spray commands are the same;
5. arms the **simulated** vehicle, starts the mission, follows it to landing, and checks each position against the inclusion geofence;
6. writes `sitl-log.json`: `started_at`, `ended_at`, `distance_m`, `max_alt_m`, `breached_geofence`, item counts and `is_simulation: true`. The exit code is 1 if the geofence was breached and 2 if the run was refused or failed.

If `mavsdk_server` rejects `udp://:14540` (newer MAVSDK builds use the `udpin://` scheme), use `--address udpin://0.0.0.0:14540`.

## 5. Submit the simulated log

Send the values to `POST /api/v1/missions/{id}/log` with `"is_simulation": true` (the simulation logs are excluded from the CSV export by default):

```bash
python - <<'EOF'
import json; log = json.load(open("sitl-log.json"))
print(json.dumps({"outcome": "completed", "is_simulation": True, "started_at": log["started_at"],
                  "ended_at": log["ended_at"], "area_sprayed_ha": None, "notes": f"SITL distance {log['distance_m']} m"}))
EOF
```

A completed **spray** log needs `area_sprayed_ha` > 0 and ≤ 1.05 × the planned `spray_area_ha`. Take it from the mission view. SITL does not measure sprayed area.

## 6. Automated SITL test (M5)

The acceptance test M5 runs only when `AGRIGUARDIAN_SITL_TESTS=1` and a simulator is listening on `udp://:14540` with its home at the plan's take-off point. It is not part of the default suite. Run it by hand with the commands in sections 2–4 and record the result below.

## Verification log

| Date | PX4 / ArduPilot version | Plan type | Result (items read back, spray commands executed, geofence breached?) | By |
|---|---|---|---|---|
| — | not yet run | — | The build environment had no simulator | — |
