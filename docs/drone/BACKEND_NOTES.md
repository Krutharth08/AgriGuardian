# Drone precision spraying: backend notes (contract changes)

One place for the frontend to look up API changes made after the v1 spec (`PRODUCT_SPEC.md` §E).
Section 1 is the PM triage round on `QA_REPORT.md` (2026-12-03). Section 2 repeats the security agent's
contract changes from `SECURITY_REVIEW.md` unchanged.

Error bodies keep the drone shape `{"detail": {"code": "...", "message": "..."}}` unless noted.

## 1. Bug-fix round (QA_REPORT.md triage)

### New endpoint: admin abort of an in-flight mission (QA-02)

`POST /api/v1/admin/drone/missions/{mission_id}/abort` (`require_admin`, like every `/admin/drone` route)

Request: `{"reason": "text, 1–1000 chars, required", "is_simulation": false}` (`is_simulation` is optional, default `false`; unknown keys → 422).

Effect, in one transaction:
- An `aborted` mission log is recorded for the **assigned operator** (snapshots from the DB: operator name, RPC, drone UIN and, for spray, product, batch and store). `started_at` = the recorded take-off (`mission.params._started_at`), `ended_at` = now, `notes` = `"Aborted by an administrator: <reason>"`. The log appears in the CSV export like any other.
- The mission becomes `ABORTED`.
- Spray mission: the order goes `IN_FLIGHT → CHEMICAL_LOADED` (actor role `admin`, history reason `"aborted by an administrator: <reason>"`). From there the order can be re-planned and re-flown, or cancelled by the farmer or the admin. Survey mission: the order status does not change.
- Audit: `mission_log.submitted` and `mission.aborted` (actor = admin, `details.actor_role = "admin"`, `details.reason`), plus `order.status_changed` for spray.
- Notifications: farmer, store and operator get "Flight aborted" (generic text, no PII). For a survey: farmer and operator.

Responses:
| Status | When |
|---|---|
| `201` | The mission log (same shape as `POST /missions/{id}/log`) |
| `401` / `403` | Not signed in / not an admin (`require_admin`) |
| `404` | Unknown mission |
| `409 invalid_transition` | The mission is not `IN_FLIGHT` (already logged, aborted, …) or the order has no operator; also when spray records are missing |
| `422` | Missing or blank `reason`, unknown keys |

Frontend: the admin order page (`#admin-drone/order/<id>`) shows an "Abort the flight (administrator)" panel with a required reason when the order has a mission in flight (`frontend/drone/admin-drone.js`, `DroneApi.adminAbortMission(id, reason)`).

### Changed behaviour

- **QA-02, `POST /missions/{id}/log` and `POST /missions/{id}/abort`:** an operator whose profile is no longer active (suspended, rejected) may still log or abort a mission that is `IN_FLIGHT` on an order assigned to them, so the flight record is not lost. Everything else (preflight, start, plan download, generate, approve, spot map, survey images, any mission not in flight) still answers `403 profile_not_verified`. The log's audit row has `details.operator_active`.
- **QA-02, notifications:** an aborted spray flight (`IN_FLIGHT → CHEMICAL_LOADED`) now notifies with the title "Flight aborted" (it used to reuse the "Chemical loaded" text). The operator is notified too when someone else (an admin) aborted it.
- **QA-03, flight-log times** (`POST /missions/{id}/log`, `POST /missions/{id}/abort`, admin abort):
  - `422 {"code": "log_time_in_future"}` when `started_at` or `ended_at` is later than now + `AGRIGUARDIAN_FLIGHT_LOG_CLOCK_SKEW_MIN` (default 5 min).
  - `422 {"code": "log_time_before_approval"}` when `started_at` is earlier than the mission's `approved_at` − `AGRIGUARDIAN_FLIGHT_LOG_EARLY_START_MIN` (default 15 min). The plan cannot be on the drone before approval; the tolerance covers device clock skew and take-off times typed from memory.
  - The existing schema errors (missing timezone, `ended_at < started_at`) are unchanged (pydantic 422 list). Telemetry is not stored when the times are rejected.
- **QA-04, `GET /missions/{id}/plan.download`:** `409 {"code": "order_ended"}` for **any** mission (survey included) whose order is `CANCELLED` or `CLOSED`.
- **QA-06, spot-map grid size:**
  - `POST /missions/{id}/spot-map` picks the cell size: `AGRIGUARDIAN_SPOT_GRID_M` (default 5 m, the spec size) when the grid fits, otherwise the smallest size in 0.5 m steps whose grid has at most `AGRIGUARDIAN_SPOT_MAX_CELLS` cells (default 5000). The size is never below the configured one. **Read `grid_m` from the spot map; do not assume 5 m.** The stored `grid_m` is used by the worker job, by the empty grid for manual selection and by the spray planner (the spray mission's `params.grid_m` now records it for cell-based sources).
  - New `422 {"code": "field_too_large_for_spot_map"}` when even 50 m cells would exceed the cap (plan a full-field spray instead). With the 200 ha order cap and 5000 cells this needs an extreme bounding box (for example a very long, thin field).
  - Spot-map views have a new key `cell_count`.
  - `PUT /spot-maps/{id}/selection` **no longer returns `cells`** (it returns the rest of the view, including `cell_count` and `operator_selection`). The UI never read that answer; it re-reads `GET /spot-maps/{id}`, which still returns the full `cells` list.
- **QA-07, `POST /fields` and `PATCH /fields/{id}`:** `422 {"code": "field_too_large"}` when the boundary's PostGIS area, or a typed `area_hectares` without a boundary, is above `AGRIGUARDIAN_MAX_FIELD_HA` (default 1000 ha). Drone orders keep their own lower cap (`AGRIGUARDIAN_DRONE_MAX_FIELD_HA`, 200 ha).
- **QA-01, weather:** an Open-Meteo `200` whose JSON is not an object (list, `null`, number), or whose `current`/`hourly` sections have the wrong type, is now "weather unavailable": preflight is recorded as `BLOCKED` (201) and `GET /missions/{id}/weather` answers `weather_ok: false`, instead of HTTP 500.

### New settings (all optional, in `.env.example`)
`AGRIGUARDIAN_SPOT_MAX_CELLS=5000` · `AGRIGUARDIAN_MAX_FIELD_HA=1000` · `AGRIGUARDIAN_FLIGHT_LOG_CLOCK_SKEW_MIN=5` · `AGRIGUARDIAN_FLIGHT_LOG_EARLY_START_MIN=15`

### Not changed in this round
- QA-05 / S-17 (operator still sees the boundary and phone after cancellation): product decision, left open.
- QA-08 (`node --test tests/frontend/` on Node 22): docs only; use `node --test tests/frontend/*.test.mjs`.
- Farmer cancel while `IN_FLIGHT` is still `409` (spec §C.2). The admin abort above is the way out of a stuck flight; after it the order is `CHEMICAL_LOADED` and can be cancelled.

## 2. Security review contract changes (copied from `SECURITY_REVIEW.md`)
- `POST /orders`: new `422 {"code":"field_too_large"}` above `AGRIGUARDIAN_DRONE_MAX_FIELD_HA` (default 200 ha).
- `PATCH /fields/{id}` with `boundary`: new `409 {"code":"open_drone_order"}` while the field has a non-terminal drone order.
- `POST /missions/{id}/spot-map`: new `409 {"code":"spot_map_in_progress"}` and a 429 limit of 10 per hour per user and mission.
- `POST /operators/me/drones`: a 429 limit of 20 per day per user.
- The weather limit (30 per hour) is now per user **and** mission for both `GET /missions/{id}/weather` and `POST /missions/{id}/preflight`.
- Upload routes may answer `413 {"detail":{"code":"too_large",…}}` from the body-size middleware. This answer has `"request_id": null` when it is sent before the app runs.
- `POST /video-analyses`: 415 `unsupported_media` when the header probe takes more than 20 s.
- Preflight can be BLOCKED with the new reason `"stored plan does not match its approved SHA-256"`.
- Every response carries `X-Content-Type-Options: nosniff`.
- The SITL runner refuses meta whose `status` is not APPROVED or IN_FLIGHT.
