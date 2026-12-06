# AgriGuardian Drone: product specification (v1)

Owner: Krutharth · Author: PM agent · Date: 2026-12-02 · Status: approved for build. This spec is the only source of requirements.
Audience: backend, ML and frontend builder agents, the security agent and the QA agent. If anything here conflicts with the code, the code is what exists. Raise the conflict with the PM. Do not guess.

## 0. Existing system facts this spec depends on (checked in the code on 2026-12-02)

- Auth: `backend/app/core/auth.py::get_current_user` checks the bearer token against `SUPABASE_URL/auth/v1/user` and upserts `users` (new users get `role="farmer"`). Admin guard: `backend/app/api/v1/admin_reviews.py::require_admin` (`users.role == "admin"`). `UserUpdate` does **not** expose `role`, and must stay that way.
- Ownership: `backend/app/core/ownership.py` (`get_owned_field_or_404`, `ensure_field_active`). A non-owned object returns **404**, not 403. Keep this pattern.
- Audit: `backend/app/services/audit.py::write_audit(db, actor_id, event_type, resource_type, resource_id, details)`. Notifications: `backend/app/services/notifications.py::notify_user(...)` writes `user_notifications`.
- Field boundary: `fields.boundary` is **`geometry(Polygon,4326)`** (GeoJSON in Python via `database/geometry.py::Polygon4326`), with a GIST index. It is *not* `geography`. Distances and areas must therefore cast: `ST_Distance(a::geography, b::geography)`, `ST_Area(boundary::geography)`. `fields.latitude/longitude` are optional floats.
- Image pipeline: `backend/app/services/ai_inference.py::service.analyze(PIL.Image, expected_crop) -> dict` (Health Gate V2 → Condition V2.1, 24 classes, abstains below 0.70). The analysis rows are in `analyses`. Jobs are in `background_jobs`. `scripts/workers/run_job_worker.py` polls **only** `job_type == "AI_INFERENCE"`, and `recover_stale_jobs` requeues RUNNING jobs of any type.
- Treatment content today: **none**. The only related text is the generic `CHEMICAL_SAFETY_NOTE` in `backend/app/api/v1/actions.py` (mirrored in `frontend/app.js` as `CHEMICAL_SAFETY_TEXT`) and the "verify in person" recommendation in `field_services.py`. `models/vision/v2_1/inference.py` and `docs/live_ai_inference.md` say explicitly that the models do not recommend treatments. This feature adds treatment content only through the sourced knowledge base (§2.3).
- Weather: `/api/v1/weather/fields/{id}` returns `not_configured` (no adapter). This feature adds a separate Open-Meteo adapter that is used only for the drone preflight. It does **not** change the existing weather route.
- Migrations: the chain is linear and the head is `c3f8a1d6e2b7`. `tests/test_migrations.py` asserts that there is exactly one head and runs an upgrade/downgrade round trip.
- Errors: the API returns `{"detail": ..., "request_id": ...}`. `frontend/api.js::describeDetail` already renders `detail.message` when `detail` is an object. New endpoints use `detail = {"code": "<machine_code>", "message": "<human text>"}`.

---

## A. Goals and non-goals

### A.1 Goals (v1)
1. Farmers can analyse a crop **photo** (existing pipeline, unchanged) or a short **video** (frames sampled on the server, the same models run on each frame, one aggregated result).
2. Show the detected condition and a **sourced** treatment recommendation (chemical + non-chemical + safety) from a curated knowledge base. When no verified entry exists, show exactly: **"No verified recommendation — contact your local KVK/agriculture officer."**
3. The farmer approves a treatment, which creates a **TreatmentOrder**. The nearest verified agro-chemical store that stocks the product is offered the order. It accepts, or declines/times out and the order passes to the next nearest store. The store later confirms that the chemical is **loaded** onto the assigned drone (batch, quantity).
4. A verified licensed **operator** with a verified **drone** is assigned. The system plans an optional survey mission, an aerial spot map and a spray mission ("spray only where needed"). It exports a QGroundControl `.plan` file with a geofence. The operator reviews and approves. A preflight gate (Open-Meteo weather + operator checklist) must pass before the operator can mark take-off.
5. After the flight, a mission log is recorded and can be exported as CSV for regulatory reporting. The farmer sees a status timeline and gives feedback.
6. New roles: `store` and `operator`. Admins verify stores, operators and drones manually.
7. All flight software is built for PX4/ArduPilot and **tested only in simulation** (PX4 SITL + Gazebo, MAVSDK-Python). Everything uses free components.

### A.2 Non-goals (v1). Do not build these.
- **Real flight authorisation.** Real spraying legally needs a DGCA type-certified drone with a UIN, a pilot with a valid Remote Pilot Certificate (RPC), operation within VLOS and the applicable airspace zone (Digital Sky), and a pesticide approved (CIB&RC registration and drone-use approval) at its label dose, following the MoA&FW/CIB&RC SOP for drone application. **AgriGuardian records and checks inputs to these requirements. It does not replace, issue or verify any of them with the authorities.** Licence, RPC and UIN checks are manual admin checks.
- No automatic launch. The app never connects to a real vehicle, never arms one and never starts a mission. Missions reach a drone only when a human operator loads the `.plan` file into a ground control station.
- No BVLOS, no swarms, no live telemetry or ground control station inside the app, and no Digital Sky API integration (no public API is assumed).
- No payments, pricing, invoicing, delivery logistics or in-app chat.
- No new disease or pest classifier. Video reuses the V2/V2.1 models. The only new model is the aerial spot model (§G).
- No changes to existing behaviour: the photo flow, history, feedback, admin, farm memory, actions and the existing weather/satellite routes keep working unchanged.

### A.3 Non-negotiable product rules (every builder must follow these. QA tests each one.)
1. **No fabricated data or mocked predictions in production paths.** Test fixtures exist only under `tests/`. When a model, KB entry, weather response or store is missing, the app says so and does not substitute anything.
2. **Models abstain when unsure.** The video aggregation and the aerial model have explicit abstention rules (§G). An abstained result never leads to a treatment lookup or a spray cell.
3. **Three human approval gates:** (a) the farmer approves the treatment, which creates the order; (b) the store confirms the chemical is loaded; (c) the operator approves each mission plan, matched by plan SHA-256. Without an approved spray mission, a store load confirmation and a PASS preflight younger than 30 min, the operator cannot mark the flight started and the `.plan` cannot be downloaded (spray). **Chemical is never applied autonomously.**
4. **Every state change is audited** with `write_audit` in the same DB transaction as the change.
5. **Ownership/authorisation checks on every object.** Out-of-scope objects return 404.
6. **No secrets in code.** VAPID keys, DB and Supabase settings come from the environment only. Do not create `.env` files.
7. **Reversible migrations only.** Exactly one new migration with a full `downgrade()`.
8. **Preserve all existing features, models, checkpoints, datasets and data.** Do not edit existing model files or checkpoints.
9. Doses shown are always the **label range** from the source, followed by: "Final dose is set by the licensed operator according to the label and SOP."

---

## B. Roles and permissions

`users.role` values: `farmer` (default), `admin` (set in SQL, unchanged), `store`, `operator`. Authorisation for the store and operator capabilities is based on the **profile**, not only on `users.role`:
- `require_store(verified=True)`: a `store_profiles` row exists for the user with `verification_status == "VERIFIED"`.
- `require_operator(verified=True)`: the same, using `operator_profiles`.
- `users.role` is set to `store` or `operator` when the admin approves the profile (used for UI navigation). A user can have **at most one** of a store profile or an operator profile. Admins cannot register either. A store or operator user keeps the existing farmer features (these are owner-scoped, so this is safe).
- Pending, rejected and suspended profiles can only read and edit their own profile. They never receive offers.

| Capability | farmer | store (pending) | store (verified) | operator (pending) | operator (verified) | admin |
|---|---|---|---|---|---|---|
| Existing farmer features (own data) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Video analysis (own fields) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Treatment lookup for own analysis | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Create/cancel own order, feedback, timeline | ✓ (owner) | owner | owner | owner | owner | cancel any (non-IN_FLIGHT) |
| Register/edit own store profile | ✓ (if no profiles) | ✓ | ✓ (licence fields lock → re-verify) | – | – | – |
| Edit stock list | – | ✓ | ✓ | – | – | – |
| See/accept/decline store offers | – | – | ✓ own offers | – | – | read |
| View order after accept (redacted, §I.3) | – | – | ✓ accepted orders | – | – | ✓ |
| Confirm chemical loaded | – | – | ✓ own accepted order | – | – | – |
| Register/edit operator profile & drones | ✓ (if no profiles) | – | – | ✓ | ✓ (UIN/RPC fields lock → re-verify) | – |
| See/accept/decline operator offers | – | – | – | – | ✓ own | read |
| Generate/approve missions, upload survey images, preflight, start, log, abort | – | – | – | – | ✓ assigned orders | read only |
| View mission plan/map of an order | owner (read) | – | – | – | ✓ assigned | ✓ |
| Export mission logs CSV | – | – | – | – | ✓ own logs | ✓ all |
| Verify/reject/suspend stores, operators, drones | – | – | – | – | – | ✓ |
| Web Push subscribe (own) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |

---

## C. End-to-end flow and state machines

### C.1 Flow
1. Farmer uploads a photo (`POST /api/v1/analyses`, existing) or a video (`POST /api/v1/video-analyses`, new) for an owned field and crop cycle.
2. The analysis completes. The farmer opens **Treatment** → `GET /api/v1/treatments/lookup?analysis_id=`. The lookup needs a completed, non-abstained analysis with `disease_name` set and a known crop (from the crop cycle).
3. The farmer picks a **verified, drone-approved** chemical entry, ticks two acknowledgements ("this is an AI observation; I have checked the crop or had it checked" and "dose is set by the licensed operator per label") and approves → `POST /api/v1/orders`. The field must have a boundary. The order is created in `AWAITING_STORE`.
4. Store matching (§C.4) offers the order to store #1 and notifies it in-app and by optional Web Push. The store accepts, or declines/times out and the order goes to store #2, up to N stores.
5. When a store accepts, the order moves to `AWAITING_OPERATOR`. Operator matching works the same way. The operator accepts and picks one of their verified drones, and the order moves to `OPERATOR_ASSIGNED`.
6. Operator (optional survey): generate the survey mission → review → approve → download `.plan` → preflight → mark take-off → fly (in v1 this is SITL) → upload survey images → spot map job → review the map.
7. Operator: generate the spray mission from `aerial_model` (only if the spot map status is `ok` and the model is released), `operator_manual` (cells the operator selected on the map) or `full_field`. Review → approve (plan hash) → the order moves to `SPRAY_PLAN_APPROVED`.
8. Store confirms load (batch, quantity, onto `order.drone_id`) → `CHEMICAL_LOADED`.
9. Operator runs preflight (weather + checklist). PASS is valid for 30 min. Download `.plan` → mark take-off → `IN_FLIGHT`.
10. Operator submits the mission log → `FLIGHT_COMPLETED`. Farmer gives feedback → `CLOSED` (or the order auto-closes 14 days after completion).

### C.2 TreatmentOrder state machine (`treatment_orders.status`)

| From | To | Trigger (role) | Preconditions / effects |
|---|---|---|---|
| – | AWAITING_STORE | farmer `POST /orders` | KB entry verified + `approved_for_drone`; analysis owned, completed, not abstained; field owned, active, has boundary; no other open order for the same field + product. Starts store matching. |
| AWAITING_STORE | AWAITING_STORE | store declines / offer times out (system) | Next candidate offered. |
| AWAITING_STORE | NO_STORE_AVAILABLE | system | No candidate left within the radius. Farmer notified. |
| NO_STORE_AVAILABLE | AWAITING_STORE | farmer `POST /orders/{id}/retry-matching` | Optional larger radius (≤ 100 km). Stores that already declined are excluded. |
| AWAITING_STORE | AWAITING_OPERATOR | store accepts (verified store) | Order locked `FOR UPDATE`. Offer must be `OFFERED` and not expired. `store_id` set. Starts operator matching. |
| AWAITING_OPERATOR | AWAITING_OPERATOR | operator declines / times out | Next candidate. |
| AWAITING_OPERATOR | NO_OPERATOR_AVAILABLE | system | Farmer and store notified. |
| NO_OPERATOR_AVAILABLE | AWAITING_OPERATOR | farmer retry-matching | Same as the store retry. |
| AWAITING_OPERATOR | OPERATOR_ASSIGNED | operator accepts with `drone_id` | Drone is verified and owned by the operator. `operator_id` and `drone_id` set. |
| OPERATOR_ASSIGNED | SPRAY_PLAN_APPROVED | operator approves a spray mission | Mission DRAFT, `plan_sha256` matches. |
| SPRAY_PLAN_APPROVED | CHEMICAL_LOADED | store `POST /orders/{id}/load` | Accepted store only. Drone must equal `order.drone_id`. Product must equal the order product. |
| SPRAY_PLAN_APPROVED, CHEMICAL_LOADED | (same) | operator generates a new spray mission | The previous spray mission becomes SUPERSEDED. A new approval is required before take-off. The order state does not move backwards. |
| CHEMICAL_LOADED | IN_FLIGHT | operator `POST /missions/{id}/start` | Mission APPROVED (spray), current (not superseded), latest preflight PASS ≤ `PREFLIGHT_VALID_MIN` old. |
| IN_FLIGHT | FLIGHT_COMPLETED | operator `POST /missions/{id}/log` with `outcome="completed"` | Log persisted. Farmer notified. Reporting reminder scheduled. |
| IN_FLIGHT | CHEMICAL_LOADED | operator `POST /missions/{id}/abort` (log with `outcome="aborted"`) | Partial log kept. A new preflight is needed to fly again. |
| FLIGHT_COMPLETED | CLOSED | farmer feedback, or system after 14 days | – |
| any of AWAITING_*, NO_*_AVAILABLE, OPERATOR_ASSIGNED, SPRAY_PLAN_APPROVED, CHEMICAL_LOADED | CANCELLED | farmer (owner) or admin, `reason` required | Open offers become WITHDRAWN. The store and operator are notified. If CHEMICAL_LOADED, the message says "return/secure the loaded chemical per label". |

- Terminal states: `CLOSED`, `CANCELLED`. `IN_FLIGHT` cannot be cancelled. The operator must abort first.
- Every transition goes through one function, `services/orders.py::transition(db, order, to_status, actor_id, actor_role, reason=None, details=None)`. It validates against an `ALLOWED_TRANSITIONS` dict, bumps `order.version`, inserts `order_status_history`, calls `write_audit(event_type="order.status_changed")` and `notify_user` for the affected parties, and raises `409 {"code":"invalid_transition"}` otherwise.
- Timeouts (env-configurable, see §D.5): store offer 30 min, operator offer 60 min, max 5 candidates per matching round, preflight validity 30 min, auto-close 14 days, IN_FLIGHT > 4 h → admin notification only (the order is never auto-completed), mission-log reporting reminder on day 5 after completion when `reported_at` is null.
- Timeouts are enforced in two places: **lazily** (any read or write of an order or offer first expires due offers under a row lock), and by the sweeper `scripts/drone/run_drone_worker.py`, which also runs VIDEO_INFERENCE and AERIAL_SPOT_MAP jobs. The existing worker is not modified.

### C.3 Mission state machine (`drone_missions.status`)
`DRAFT → APPROVED → IN_FLIGHT → COMPLETED | ABORTED`, and `DRAFT|APPROVED → SUPERSEDED` (a newer mission of the same type exists for the order). A survey mission goes `APPROVED → IN_FLIGHT → COMPLETED` (completed when the operator submits its log). A survey needs no chemical load, but it does need a PASS preflight (survey wind threshold, no chemical checklist items). Approval stores `approved_by`, `approved_at` and `approved_plan_sha256`. The plan JSON is immutable after approval. Any change creates a new mission.

### C.4 Matching rules (`services/store_matching.py`)
- Field point = `ST_PointOnSurface(fields.boundary)` (always inside the field), cast to geography.
- Store candidates: `verification_status='VERIFIED'`, `suspended_at IS NULL`, licence not expired (`licence_valid_until >= today`), a `store_stock` row for the order's `product_key` with `in_stock=true`, `ST_DWithin(store.location::geography, point::geography, LEAST(order.search_radius_km, store.service_radius_km)*1000)`, not previously offered for this order. Ordered by distance, then `store_profiles.id`.
- Operator candidates: verified, not suspended, `rpc_valid_until >= today`, at least one verified drone, within `LEAST(radius, operator.service_radius_km)` of `operator.base_location`, ordered by distance.
- Only one `OFFERED` offer per order and party type at a time (partial unique index).
- Offers show `distance_km` rounded to 1 km.

---

## D. Data model

### D.1 Conventions
UUID PKs (`sa.Uuid`), `DateTime(timezone=True)` stored in UTC, statuses as `String(30)` with CHECK constraints, JSON as `sa.JSON` (same as existing tables), table names plural snake_case. One ORM file per table group under `database/models/`, exported in `database/models/__init__.py`. New geometry type `Point4326` is added to `database/geometry.py` (an additive change only, mirroring `Polygon4326`; SQLite fallback = JSON).

### D.2 Changes to existing tables (additive, nullable or with defaults)
`analyses`: `media_type String(10) NOT NULL server_default 'image'` (`image|video`); `video_path Text NULL`; `frame_summary JSON NULL` (video aggregation output, §G.2). The existing `image_path` holds the representative frame (JPEG) for video so that the existing UI keeps working.
`model_registry`: seed row `model_key='aerial_spot_detector'`, `display_name='Aerial Spot Detector'`, `status='PLANNED'`, `metadata_json={"note": "UAV spot map for spray planning. Enabled only when evaluation.json says releasable."}` (follow the seed pattern of d34f7e91ac20; downgrade deletes the row).

### D.3 New tables

**store_profiles**
| column | type | notes |
|---|---|---|
| id | Uuid PK | |
| user_id | Uuid FK users.id ON DELETE CASCADE, UNIQUE | |
| business_name | String(150) NOT NULL | |
| licence_number | String(80) NOT NULL | insecticide selling licence |
| licence_issuing_authority | String(150) NOT NULL | |
| licence_valid_until | Date NOT NULL | |
| contact_phone | String(32) NOT NULL | |
| address | Text NOT NULL | |
| district, state | String(100) NOT NULL | |
| location | geometry(Point,4326) NOT NULL | GIST index `ix_store_profiles_location_gist` |
| service_radius_km | Float NOT NULL default 25, CHECK 1–100 | |
| verification_status | String(20) NOT NULL default 'PENDING' | PENDING/VERIFIED/REJECTED |
| verification_note | Text NULL | |
| verified_by | Uuid FK users.id SET NULL | |
| verified_at, suspended_at | DateTime NULL | |
| created_at, updated_at | DateTime NOT NULL | |
Index: `(verification_status)`.

**store_stock**: id, `store_id FK store_profiles CASCADE`, `product_key String(120) NOT NULL` (KB entry id), `in_stock Boolean NOT NULL`, `updated_at`. UNIQUE `(store_id, product_key)`. Index `(product_key, in_stock)`.

**operator_profiles**: id, `user_id` UNIQUE FK, `full_name String(150)`, `rpc_number String(80) NOT NULL`, `rpc_category String(40) NULL`, `rpc_valid_until Date NOT NULL`, `rpto_name String(150) NULL`, `contact_phone`, `base_location Point NOT NULL` (GIST), `service_radius_km Float default 50 CHECK 1–200`, verification fields as for stores, timestamps.

**drones**: id, `operator_id FK operator_profiles CASCADE`, `uin String(40) NOT NULL UNIQUE`, `make_model String(150) NOT NULL`, `type_certificate_number String(80) NULL`, `autopilot String(12) NOT NULL CHECK in ('px4','ardupilot')`, `tank_capacity_l Float NOT NULL CHECK >0`, `spray_swath_m Float NOT NULL CHECK 1–15`, `max_flow_l_per_min Float NULL`, `spray_actuator JSON NOT NULL` (e.g. `{"kind":"servo","channel":9,"pwm_on":1900,"pwm_off":1100}` or `{"kind":"relay","index":0}` or `{"kind":"actuator","index":1}`), `camera JSON NULL` (`hfov_deg`, `image_width_px`, `image_height_px`), verification fields, timestamps. Index `(operator_id)`.

**treatment_orders**
| column | type | notes |
|---|---|---|
| id | Uuid PK | |
| farmer_id | Uuid FK users.id NOT NULL | index |
| field_id | Uuid FK fields.id NOT NULL | index (no cascade; history is kept) |
| crop_cycle_id | Uuid FK crop_cycles.id NULL | |
| analysis_id | Uuid FK analyses.id NOT NULL | |
| crop_name, target_condition | String(100)/String(150) NOT NULL | snapshot |
| product_key | String(120) NOT NULL | index |
| recommendation_snapshot | JSON NOT NULL | full KB entry + `kb_file_sha256` at approval |
| field_area_ha | Float NOT NULL | from PostGIS at creation |
| status | String(30) NOT NULL | index; CHECK in the §C.2 states |
| search_radius_km | Float NOT NULL default 25 | |
| store_id | FK store_profiles NULL | index |
| operator_id | FK operator_profiles NULL | index |
| drone_id | FK drones NULL | |
| farmer_ack_at | DateTime NOT NULL | both acknowledgements |
| cancel_reason | Text NULL | |
| version | Integer NOT NULL default 1 | optimistic lock |
| created_at, updated_at, closed_at | DateTime | |
Partial unique index `ux_orders_open_field_product (field_id, product_key) WHERE status NOT IN ('CLOSED','CANCELLED')`.

**order_offers**: id, `order_id FK CASCADE`, `party_type String(10) CHECK in ('store','operator')`, `store_id FK NULL`, `operator_id FK NULL`, `rank Integer`, `distance_m Float`, `status String(12)` (OFFERED/ACCEPTED/DECLINED/EXPIRED/WITHDRAWN), `offered_at`, `expires_at`, `responded_at NULL`, `decline_reason String(300) NULL`. CHECK exactly one of store_id/operator_id, matching party_type. Partial unique `(order_id, party_type) WHERE status='OFFERED'`. Indexes `(store_id, status)`, `(operator_id, status)`, `(status, expires_at)`.

**order_status_history**: id, `order_id FK CASCADE` (index), `from_status NULL`, `to_status`, `actor_id FK users SET NULL`, `actor_role String(20)`, `reason Text NULL`, `created_at` (index). This table feeds the farmer timeline. Audit logs stay admin-only.

**chemical_loads**: id, `order_id FK UNIQUE`, `store_id FK`, `drone_id FK`, `product_key`, `batch_number String(80) NOT NULL`, `quantity_value Float NOT NULL CHECK >0`, `quantity_unit String(8) CHECK in ('L','mL','kg','g')`, `manufacture_date Date NULL`, `expiry_date Date NOT NULL` (must be ≥ today), `confirmed_by FK users`, `confirmed_at`.

**drone_missions**: id, `order_id FK` (index), `mission_type String(10) CHECK in ('survey','spray')`, `status String(12)`, `autopilot`, `params JSON NOT NULL` (altitude_m, speed_mps, swath_m, overlaps, buffer_m, grid_m, turnaround_m), `spray_cell_source String(20) NULL` (`aerial_model|aerial_model_edited|operator_manual|full_field`; spray only), `spot_map_id FK spot_maps NULL`, `plan_json JSON NOT NULL`, `plan_sha256 String(64) NOT NULL`, `geofence geometry(Polygon,4326) NOT NULL`, `waypoint_count Integer`, `spray_area_ha Float NULL`, `est_distance_m Float`, `est_duration_s Float`, `created_by FK users`, `approved_by NULL`, `approved_at NULL`, `approved_plan_sha256 NULL`, `created_at`, `updated_at`. Index `(order_id, mission_type, status)`.

**survey_images**: id, `mission_id FK CASCADE` (index), `file_path Text`, `sha256 String(64)` (UNIQUE with mission_id), `lat`, `lon` Float NOT NULL, `alt_agl_m Float NULL`, `yaw_deg Float NULL`, `captured_at DateTime NULL`, `width_px`, `height_px`, `uploaded_by`, `uploaded_at`.

**spot_maps**: id, `survey_mission_id FK` (index), `order_id FK`, `status String(20)` (`queued|running|ok|abstained|model_unavailable|failed`), `grid_m Float`, `cells JSON NULL` (list of `{"id":"r12c7","polygon":GeoJSON,"score":float|null,"n_images":int,"flagged":bool}`), `operator_selection JSON NULL` (list of cell ids), `selection_edited_by NULL`, `model_name`, `model_version`, `threshold Float NULL`, `abstained_fraction Float NULL`, `reason Text NULL`, `job_id FK background_jobs NULL`, `created_at`, `updated_at`.

**preflight_checks**: id, `mission_id FK` (index), `operator_id FK`, `weather JSON NOT NULL` (raw Open-Meteo subset + `fetched_at` + rounded query coords), `thresholds JSON NOT NULL`, `weather_ok Boolean`, `checklist JSON NOT NULL` (item → bool), `result String(8)` (`PASS|BLOCKED`), `blocked_reasons JSON`, `created_at` (index).

**mission_logs**: id, `mission_id FK UNIQUE`, `order_id FK` (index), `operator_id FK` (index), `outcome String(10)` (`completed|aborted`), `is_simulation Boolean NOT NULL`, `started_at`, `ended_at` NOT NULL, `area_sprayed_ha Float NULL`, `spray_volume_l Float NULL`, `product_quantity_used Float NULL`, `product_quantity_unit NULL`, snapshots (NOT NULL for spray: `product_key`, `product_name`, `active_ingredient`, `cib_rc_registration_no NULL`, `batch_number`, `drone_uin`, `operator_name`, `rpc_number`, `store_name`, `store_licence_number`), `preflight_id FK`, `telemetry_path Text NULL`, `notes Text NULL`, `reported_at DateTime NULL` (operator marks it reported), `created_at`.

**order_feedback**: id, `order_id FK UNIQUE`, `farmer_id FK`, `rating SmallInteger CHECK 1–5`, `efficacy String(20)` (`improved|no_change|worse|too_early`), `comment Text NULL` (≤ 2000), `follow_up_analysis_id FK analyses NULL`, `created_at`.

**push_subscriptions**: id, `user_id FK CASCADE` (index), `endpoint Text NOT NULL UNIQUE`, `p256dh String(200)`, `auth String(100)`, `user_agent String(300) NULL`, `created_at`, `revoked_at NULL`.

### D.4 Migration
File: `database/migrations/versions/d5a2c8f4b911_add_drone_spraying.py`, `revision="d5a2c8f4b911"`, `down_revision="c3f8a1d6e2b7"`. Upgrade creates the tables above in FK order, adds the `analyses` columns and seeds the registry row. Downgrade drops everything in reverse order and deletes the seed row. It never drops PostGIS. `alembic upgrade head` followed by `downgrade c3f8a1d6e2b7` must pass the existing round-trip test.

### D.5 Configuration (all optional; read with `os.getenv` like existing `AGRIGUARDIAN_*` settings; listed in `.env.example`)
`AGRIGUARDIAN_DRONE_UPLOAD_DIR=uploads/drone` · `AGRIGUARDIAN_TREATMENT_KB_DIR=data/treatments` · `AGRIGUARDIAN_VIDEO_MAX_MB=50` · `AGRIGUARDIAN_VIDEO_MAX_SECONDS=30` · `AGRIGUARDIAN_VIDEO_MAX_FRAMES=16` · `AGRIGUARDIAN_STORE_SEARCH_RADIUS_KM=25` · `AGRIGUARDIAN_OPERATOR_SEARCH_RADIUS_KM=50` · `AGRIGUARDIAN_STORE_OFFER_TIMEOUT_MIN=30` · `AGRIGUARDIAN_OPERATOR_OFFER_TIMEOUT_MIN=60` · `AGRIGUARDIAN_MAX_OFFER_CANDIDATES=5` · `AGRIGUARDIAN_PREFLIGHT_VALID_MIN=30` · `AGRIGUARDIAN_GEOFENCE_BUFFER_M=10` · `AGRIGUARDIAN_SPOT_GRID_M=5` · `AGRIGUARDIAN_SPOT_DILATE_CELLS=1` · `AGRIGUARDIAN_OPEN_METEO_URL=https://api.open-meteo.com/v1/forecast` · weather thresholds (§E.9) · `AGRIGUARDIAN_AERIAL_CHECKPOINT` (path chosen by the ML agent) · `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` (secret; push is disabled when absent).

### D.6 Treatment knowledge base files (`data/treatments/<crop>.json`, validated by `data/treatments/schema.json`)
```json
{"schema_version": 1, "crop": "Rice",
 "entries": [{
   "id": "rice.brown_spot.<active-ingredient-slug>.<formulation-slug>",   // = product_key; stable, lowercase
   "type": "chemical" | "non_chemical",
   "target_condition": "Brown Spot",            // MUST equal a V2.1 class label
   "target_type": "disease" | "pest" | "weed",
   "product": {"active_ingredient": "…", "formulation": "…", "trade_name": null, "cib_rc_registration_no": null},  // chemical only
   "label_dose": {"min": 0, "max": 0, "unit": "g/ha|ml/ha|kg/ha|L/ha|g/L|ml/L", "water_volume_l_per_ha": null},  // chemical only, exactly as in source
   "phi_days": null,                             // only if the source states it
   "approved_for_drone": false,
   "drone_approval": null,                       // required when approved_for_drone=true: {"evidence": "<quoted line>", "source_url": "https://…", "publisher_type": "CIB&RC"|"MoA&FW"|"DPPQS"}
   "steps": ["…"],                               // non_chemical only
   "sources": [{"publisher": "…", "publisher_type": "ICAR"|"SAU"|"KVK"|"CIB&RC"|"DPPQS"|"MoA&FW", "title": "…", "url": "https://…", "accessed_on": "YYYY-MM-DD", "section": "page/table"}],  // ≥1, https only
   "review": {"status": "pending_review"|"verified"|"retired", "reviewed_by": null, "reviewed_on": null, "notes": null}
 }]}
```
Loader (`services/treatment_kb.py`): it loads all files at startup and on mtime change. Invalid entries are excluded and logged, and they never crash the API. `kb_version` = SHA-256 over the sorted file bytes. Builders may add only entries whose source page they actually opened during the build, with `review.status="pending_review"`. **Never write an entry from memory.**

---

## E. REST API contract (all under `/api/v1`, bearer auth, JSON unless noted)

Common errors: `401` unauthenticated · `403 {"code":"role_required"}` wrong role, or profile not verified (`"profile_not_verified"`) · `404` not found **or not in scope** · `409 {"code":"invalid_transition"|"offer_expired"|"preflight_required"|"plan_hash_mismatch"|"open_order_exists"|"field_boundary_required"|"not_approved_for_drone"}` · `413` too large · `415 {"code":"unsupported_media"}` · `422` validation · `429 {"code":"rate_limited"}` · `503 {"code":"weather_unavailable"|"model_unavailable"}`. Every list endpoint returns at most 100 items, newest first, with `?before=<iso>` paging.

### E.1 Video analysis (`backend/app/api/v1/video_analyses.py`, prefix `/video-analyses`)
- `POST /video-analyses` (multipart; any signed-in user): `video` (file), `field_id?`, `crop_cycle_id?`, `notes?` (≤5000). Ownership and archive checks are identical to `POST /analyses`. Limits in §I.4. → `202 {"analysis_id","job_id","status":"QUEUED","media_type":"video"}`. Creates an `analyses` row (`analysis_type="video_disease_detection"`, `media_type="video"`, `status="pending"`) and a `background_jobs` row (`job_type="VIDEO_INFERENCE"`, payload `{"analysis_id"}`). Errors: 413 size, 415 container/codec, 422 duration < 2 s or > max, resolution > 3840×2160, fps > 60.
- `GET /video-analyses/{analysis_id}` (owner) → the existing `AnalysisRecordResponse` fields + `media_type`, `frame_summary` (§G.2). The existing `GET /analyses/{id}` also returns the row (without `frame_summary`).

### E.2 Treatments (`treatments.py`, prefix `/treatments`)
- `GET /treatments/lookup?analysis_id=` (analysis owner) →
```json
{"status":"verified"|"no_verified_recommendation"|"analysis_abstained"|"analysis_not_completed"|"crop_unknown"|"healthy",
 "message":"No verified recommendation — contact your local KVK/agriculture officer.",
 "crop":"Rice","condition":"Brown Spot","analysis_id":"…",
 "chemical":[{"product_key":"…","active_ingredient":"…","formulation":"…","trade_name":null,"cib_rc_registration_no":null,
   "label_dose":{"min":0,"max":0,"unit":"g/ha","water_volume_l_per_ha":null},"phi_days":null,
   "approved_for_drone":false,"drone_approval":null,"sources":[{"publisher":"…","publisher_type":"ICAR","title":"…","url":"https://…","accessed_on":"2026-12-01"}]}],
 "non_chemical":[{"id":"…","steps":["…"],"sources":[…]}],
 "safety":["<generic CHEMICAL_SAFETY_NOTE>","Final dose is set by the licensed operator according to the label and SOP."],
 "kb_version":"<sha256 of KB files>","disclaimer":"AI observation, not a diagnosis. Confirm in the field before treatment."}
```
  Only entries with `review.status=="verified"` are returned. When `status != "verified"`, the lists are empty and `message` is set.
- `GET /treatments/products?approved_for_drone=true` (any signed-in user; used by store stock UI) → `[{"product_key","crop","target_condition","active_ingredient","formulation","trade_name"}]` (verified entries only).

### E.3 Orders (`orders.py`, prefix `/orders`)
- `POST /orders` (farmer) `{"analysis_id","product_key","ack_ai_observation":true,"ack_label_dose":true,"search_radius_km?":25}`. The field and crop come from the analysis. → `201 OrderView`. Errors: 409 `not_approved_for_drone`, `field_boundary_required`, `open_order_exists`; 422 acknowledgements not true; 404 analysis/product.
- `GET /orders` → role-scoped list (farmer: own; store: orders it accepted; operator: orders assigned; admin: all, `?status=`).
- `GET /orders/{id}` → `OrderView`, redacted per viewer (§I.3):
```json
{"id","status","version","created_at","crop_name","target_condition","product":{"product_key","active_ingredient","formulation","label_dose"},
 "field":{"id","area_ha","centroid":[lat,lon],"boundary":GeoJSON|null,"village","district","state"},
 "farmer":{"name","phone"}|null,"store":{"business_name","phone","licence_number"}|null,
 "operator":{"full_name","phone","rpc_number"}|null,"drone":{"uin","make_model"}|null,
 "chemical_load":{…}|null,"missions":[{"id","mission_type","status","spray_cell_source"}],"allowed_actions":["cancel",…]}
```
- `POST /orders/{id}/cancel` (owner farmer | admin) `{"reason"}` → OrderView.
- `POST /orders/{id}/retry-matching` (owner) `{"search_radius_km": ≤100}` → OrderView (only from `NO_*_AVAILABLE`).
- `GET /orders/{id}/timeline` (farmer owner, assigned store/operator, admin) → `[{"to_status","from_status","actor_role","reason","created_at"}]` (actor ids are not shown to non-admins).
- `POST /orders/{id}/feedback` (owner, status FLIGHT_COMPLETED) `{"rating":1-5,"efficacy","comment?","follow_up_analysis_id?"}` → `201`. Sets the order to CLOSED. Second attempt → 409.
- `POST /orders/{id}/load` (verified store that accepted) `{"drone_id","batch_number","quantity_value","quantity_unit","manufacture_date?","expiry_date"}` → `201 chemical_load`. 409 if the state is not SPRAY_PLAN_APPROVED, the drone does not match, or the product has expired.

### E.4 Store (`stores.py`, prefix `/stores`)
- `POST /stores/register` (user without profiles, not admin) `{"business_name","licence_number","licence_issuing_authority","licence_valid_until","contact_phone","address","district","state","location":{"lat","lon"},"service_radius_km"}` → `201 StoreProfile` (status PENDING). Admins are notified.
- `GET /stores/me`, `PATCH /stores/me` (changing licence fields or location resets status to PENDING and is audited).
- `GET /stores/me/stock` → `[{"product_key","in_stock","updated_at"}]`; `PUT /stores/me/stock` `{"items":[{"product_key","in_stock"}]}` (keys must be verified KB entries, ≤500 items).
- `GET /stores/me/offers?status=OFFERED` → `[{"offer_id","order_id","expires_at","distance_km","district","product":{…},"estimated_quantity":{"value","unit","basis":"field_area × label max"},"field_area_ha"}]`. **No farmer identity, coordinates or boundary.**
- `POST /stores/me/offers/{offer_id}/accept` → OrderView (now including the post-accept fields). `POST /stores/me/offers/{offer_id}/decline` `{"reason?"}` → `204`. 409 `offer_expired`.

### E.5 Operator and drones (`operators.py`, prefix `/operators`)
- `POST /operators/register` `{"full_name","rpc_number","rpc_category?","rpc_valid_until","rpto_name?","contact_phone","base_location":{"lat","lon"},"service_radius_km"}` → 201 (PENDING). `GET/PATCH /operators/me` (RPC changes → PENDING).
- `POST /operators/me/drones` `{"uin","make_model","type_certificate_number?","autopilot","tank_capacity_l","spray_swath_m","max_flow_l_per_min?","spray_actuator","camera?"}` → 201 (PENDING). `GET /operators/me/drones`. `PATCH /operators/me/drones/{id}` (changing UIN, type certificate or autopilot → PENDING).
- `GET /operators/me/offers` → same redaction as the store offers, plus `field_area_ha`. `POST .../offers/{id}/accept` `{"drone_id"}` → OrderView with boundary and farmer contact. `POST .../decline` → 204.

### E.6 Admin (`admin_drone.py`, prefix `/admin/drone`, `require_admin`)
- `GET /admin/drone/verifications?kind=store|operator|drone&status=PENDING` → list with all submitted fields.
- `POST /admin/drone/stores/{id}/verification`, `/operators/{id}/verification`, `/drones/{id}/verification` `{"decision":"APPROVE"|"REJECT"|"SUSPEND"|"REINSTATE","note":"…","document_checked":true}`. APPROVE requires `document_checked=true` and a note describing what was checked (for example, "licence copy seen; issuing authority …"). APPROVE sets `users.role`. SUSPEND withdraws that party's open offers. → updated profile. Audited, and the subject is notified.
- `GET /admin/drone/orders?status=` and `GET /admin/drone/mission-logs/export.csv?from=&to=&include_simulation=false`.

### E.7 Missions (`missions.py`; operator = the verified operator assigned to the order)
- `POST /orders/{id}/missions/survey` (operator, order OPERATOR_ASSIGNED or later and not terminal) `{"altitude_m":30,"speed_mps":5,"front_overlap":0.75,"side_overlap":0.65,"camera?":{…}}` (camera defaults to `drone.camera`. Without camera info → 422) → `201 MissionView`.
- `POST /orders/{id}/missions/spray` (operator) `{"source":"aerial_model"|"operator_manual"|"full_field","spot_map_id?":…,"altitude_m":3,"speed_mps":4,"swath_m?":(drone default),"min_segment_m":3}` → 201. `aerial_model` requires spot map `status=="ok"`, the model `released`, and model `detects` compatible with the order's target (§G.3). Otherwise → 409 `{"code":"spot_map_not_usable","message":"…use operator_manual or full_field"}`. `operator_manual` requires `operator_selection` to be non-empty.
- `GET /missions/{id}` (operator, order farmer read-only, admin) → `MissionView {"id","order_id","mission_type","status","params","spray_cell_source","waypoint_count","spray_area_ha","est_distance_m","est_duration_s","plan_sha256","geofence":GeoJSON,"path":GeoJSON LineString,"spray_segments":GeoJSON MultiLineString,"approved_by","approved_at","fallback_notice":str|null}`.
- `GET /missions/{id}/plan` → the QGC plan JSON (for review, any status). Response header `X-Plan-SHA256`.
- `POST /missions/{id}/approve` (operator) `{"plan_sha256":"…","confirm_reviewed":true}` → MissionView. 409 `plan_hash_mismatch` or wrong status.
- `GET /missions/{id}/plan.download` (operator) → `application/json` attachment `agriguardian-<mission8>.plan`. Allowed only when the mission is APPROVED or IN_FLIGHT and, for spray, the order is CHEMICAL_LOADED or IN_FLIGHT. Otherwise 409. `GET /missions/{id}/plan.meta` → `{"mission_id","plan_sha256","approved_by","approved_at","autopilot"}` (sidecar used by the SITL runner).
- `POST /missions/{id}/survey-images` (operator, survey mission APPROVED/IN_FLIGHT/COMPLETED; multipart `images[]`, ≤ 50 per request) → `{"accepted":[{"id","sha256"}],"rejected":[{"filename","reason"}]}`.
- `POST /missions/{id}/spot-map` (operator, survey COMPLETED, ≥ 1 image) → `202 {"spot_map_id","job_id","status":"queued"}` (job_type `AERIAL_SPOT_MAP`). If the aerial model is not released, a spot map row is created immediately with `status="model_unavailable"` and a `reason`.
- `GET /spot-maps/{id}` (operator, farmer read-only, admin) → spot map incl. `cells`, `operator_selection`, `status`, `reason`, `model_name/version`.
- `PUT /spot-maps/{id}/selection` (operator) `{"cell_ids":[…]}` → saved. These ids are on the same grid. For `model_unavailable`, the backend builds an **empty grid over the field** (no scores) so that the operator can select cells manually.
- `POST /missions/{id}/preflight` (operator) `{"checklist":{…§E.9 items: true/false}}` → `201 {"preflight_id","result":"PASS"|"BLOCKED","weather":{…},"thresholds":{…},"blocked_reasons":["wind 14 km/h > 10 km/h", …],"valid_until"}`.
- `GET /missions/{id}/weather` (operator, farmer read-only) → weather evaluation without recording a preflight (rate limited).
- `POST /missions/{id}/start` (operator) `{"preflight_id"}` → MissionView (IN_FLIGHT). 409 `preflight_required`.
- `POST /missions/{id}/log` (operator; multipart allowed for `telemetry` file `.ulg/.bin/.tlog` ≤ 200 MB) `{"outcome":"completed"|"aborted","is_simulation":bool,"started_at","ended_at","area_sprayed_ha?","spray_volume_l?","product_quantity_used?","product_quantity_unit?","notes?"}` → `201 MissionLog`. For spray, `area_sprayed_ha ≤ mission.spray_area_ha × 1.05` and `> 0` when completed. Snapshots are filled from the DB, never from the client. `POST /missions/{id}/abort` is a shorthand for log with `outcome="aborted"`.
- `POST /mission-logs/{id}/mark-reported` (operator owner | admin) `{"reported_on":"YYYY-MM-DD","reference?":"…"}`.
- `GET /mission-logs/export.csv?from=&to=&include_simulation=false` (operator: own; admin: all) → `text/csv; charset=utf-8`. Columns: `log_id,order_id,is_simulation,outcome,date_ist,start_time_ist,end_time_ist,state,district,village,field_lat,field_lon,crop,target_condition,product_name,active_ingredient,formulation,cib_rc_registration_no,batch_number,product_quantity_used,product_quantity_unit,spray_volume_l,area_sprayed_ha,drone_uin,drone_make_model,operator_name,rpc_number,store_name,store_licence_number,wind_kmh,gust_kmh,temp_c,preflight_id,reported_at,notes`. Field coordinates are rounded to 4 decimals. Formula-injection escaping is required (§I.6). **The exact CIB&RC reporting format is an open question (J).**

### E.8 Push (`push.py`, prefix `/push`)
- `GET /push/vapid-public-key` → `{"enabled":bool,"public_key":str|null}`.
- `POST /push/subscriptions` `{"endpoint","keys":{"p256dh","auth"}}` → 201 (endpoint host allow-list, §I). `DELETE /push/subscriptions/{id}` (owner) → 204.
- Push payload = `{"title","body","url":"/#orders/<id>"}`. It must never contain coordinates, names or phone numbers. A failure (404/410) revokes the subscription. Push is always a best-effort extra on top of the in-app notification.

### E.9 Weather preflight (`services/weather.py`)
- Query Open-Meteo `forecast` with `latitude/longitude` = field point **rounded to 2 decimals**, `current=wind_speed_10m,wind_gusts_10m,precipitation,temperature_2m,relative_humidity_2m`, `hourly=precipitation,precipitation_probability,wind_speed_10m,wind_gusts_10m`, `forecast_hours=3`, `wind_speed_unit=kmh`, `timezone=Asia/Kolkata`. Timeout 5 s, one retry. Record `fetched_at` and the raw values.
- **Fail closed:** a network error or missing values → `BLOCKED` with reason "weather unavailable". The response is never substituted.
- Defaults (env overrides). **These are placeholders. Before any real-world use they MUST be checked against the current MoA&FW/CIB&RC SOP for drone pesticide application and the product label. The UI shows them as "configured limits".**
  `AGRIGUARDIAN_SPRAY_MAX_WIND_KMH=10`, `AGRIGUARDIAN_SPRAY_MAX_GUST_KMH=15`, `AGRIGUARDIAN_SPRAY_MAX_PRECIP_MM=0.0` (current and next `LOOKAHEAD` hours), `AGRIGUARDIAN_SPRAY_MAX_PRECIP_PROB_PCT=30`, `AGRIGUARDIAN_SPRAY_MAX_TEMP_C=35`, `AGRIGUARDIAN_SPRAY_LOOKAHEAD_H=2`, `AGRIGUARDIAN_SURVEY_MAX_WIND_KMH=20`, `AGRIGUARDIAN_SURVEY_MAX_PRECIP_MM=0.5`.
- Checklist items (all must be `true`; spray items are marked *): `airspace_zone_green_confirmed` (Digital Sky), `drone_uin_matches` (shows the order's drone UIN), `rpc_valid` (shows the RPC number and expiry), `vlos_maintained`, `onsite_wind_checked` (handheld anemometer; forecast ≠ on-site), `ppe_worn`*, `buffer_from_water_and_non_target_crops`*, `bystanders_cleared`, `chemical_approved_for_drone_at_label_dose`*, `chemical_batch_matches_load`* (shows batch and quantity), `drone_preflight_inspection_done`, `geofence_uploaded`. The server additionally checks the facts it can verify itself: RPC expiry ≥ today, drone verified, store/operator not suspended, load exists (spray), mission APPROVED and current.

---

## F. Module boundaries and file ownership

Each file has exactly **one** owner. Only the owner edits it. Everyone else sends change requests to the PM. A builder can read any file.

### F.1 Backend agent
- `database/models/drone.py` (all new ORM classes), `database/models/__init__.py` (exports), `database/models/analysis.py` (add the 3 columns only), `database/geometry.py` (add `Point4326` only).
- `database/migrations/versions/d5a2c8f4b911_add_drone_spraying.py`.
- Routes: `backend/app/api/v1/video_analyses.py`, `treatments.py`, `orders.py`, `stores.py`, `operators.py`, `admin_drone.py`, `missions.py`, `push.py`. `backend/app/main.py`: router registration only (no lifespan change).
- Schemas: `backend/app/schemas/drone.py` (or `drone_*.py`).
- Core: `backend/app/core/roles.py` (`require_store`, `require_operator`), `backend/app/core/rate_limit.py` (in-process sliding window keyed by user + route).
- Services: `orders.py` (state machine), `store_matching.py`, `mission_planner.py` (survey/spray/geofence/QGC export, pure Python + shapely), `spot_map.py` (georeference the aerial grid to field cells), `weather.py`, `push.py`, `treatment_kb.py` (loader + validator), `drone_jobs.py` (runs VIDEO_INFERENCE and AERIAL_SPOT_MAP jobs by calling the ML functions), `csv_export.py`.
- Data: `data/treatments/schema.json`, `data/treatments/README.md`, `data/treatments/<crop>.json`.
- Scripts: `scripts/drone/run_drone_worker.py`, `scripts/drone/generate_vapid_keys.py` (prints keys to stdout; never writes files), `scripts/drone/sitl_run_mission.py` (MAVSDK runner), `scripts/drone/requirements-sim.txt` (`mavsdk`), `docs/drone/SITL.md`.
- Tests: `tests/test_drone_*.py`.
- Shared files owned by the backend agent: **`requirements.txt`** (add `av` (PyAV), `shapely`, `numpy==2.5.2`, `pywebpush`; pins chosen by the backend agent), **`.env.example`**, **`docs/SETUP.md`**, **`.gitignore`** (add `/uploads/drone/`).

### F.2 ML agent
- `backend/app/services/video_analysis.py`, `backend/app/services/aerial_inference.py`. These are pure functions: no DB, no HTTP, no FastAPI imports.
- `scripts/aerial/*` (fetch datasets with licence check, build splits, train, evaluate, write `evaluation.json`), `models/vision/aerial/README.md`, `docs/ml/aerial_model.md`, `tests/test_aerial_*.py`, `tests/test_video_*.py`.
- Shared file owned by the ML agent: **`requirements-dev.txt`** (training-only deps).
- Must not edit `ai_inference.py`, existing checkpoints or existing datasets. The ML agent calls `service.analyze` and does not modify it.

**Contract: `backend/app/services/video_analysis.py`**
```python
ALLOWED_CONTAINERS = {"mp4", "mov", "webm"}         # detected from bytes, not filename
ALLOWED_CODECS = {"h264", "hevc", "vp8", "vp9", "av1"}
def probe_video(path: pathlib.Path) -> dict:
    """Header-level probe; never decodes all frames. Never raises for bad input."""
    # {"ok": bool, "container": str|None, "codec": str|None, "duration_s": float|None,
    #  "width": int|None, "height": int|None, "fps": float|None, "reason": str|None}
def sample_frames(path, *, max_frames: int = 16, target_fps: float = 1.0,
                  min_sharpness: float | None = None) -> list[dict]:
    # [{"index": int, "timestamp_s": float, "image": PIL.Image.Image (RGB), "sharpness": float, "usable": bool}]
def analyze_video(path, *, expected_crop: str | None = None, analyzer=None,
                  max_frames: int = 16) -> dict:
    """analyzer defaults to backend.app.services.ai_inference.service. Raises RuntimeError only when models are unavailable."""
```
`analyze_video` returns the **same keys as `AIInferenceService.analyze`** (`health_status, health_confidence, condition, confidence, top_predictions, model_name, model_version, inference_ms, device, condition_classifier_used, abstained, crop_check`) plus:
`"media": {"type":"video","duration_s","frames_sampled","frames_usable"}`, `"frames": [{"timestamp_s","health_status","health_confidence","condition","confidence","abstained"}]`, `"aggregation": {"method":"vote_v1","agreeing_frames":int,"required_frames":int,"reason":str}`, `"representative_frame": PIL.Image | None` (the backend saves it as JPEG to `image_path` and drops it from JSON). The backend stores `media`, `frames` and `aggregation` in `analyses.frame_summary`.

**Contract: `backend/app/services/aerial_inference.py`**
```python
MODEL_KEY = "aerial_spot_detector"
def load() -> None: ...                       # idempotent, never raises; loads only if evaluation.json says releasable
def status() -> dict:
    # {"state": "ready"|"unavailable"|"disabled_below_release_bar"|"error", "model_name": str|None,
    #  "model_version": str|None, "detects": "crop_stress"|"disease_symptom"|"weed"|None,
    #  "operating_threshold": float|None, "abstain_band": [lo, hi]|None,
    #  "gsd_cm_range": [min, max]|None, "release_bar": dict|None, "metrics": dict|None, "reason": str|None}
def analyze_aerial_image(image: PIL.Image.Image, *, gsd_cm: float | None = None) -> dict:
    # {"status": "ok"|"abstained"|"unavailable"|"rejected_input",
    #  "model_name","model_version","detects",
    #  "grid": {"rows": int, "cols": int, "prob": list[list[float|None]]} | None,   # row 0 = image top; None = abstain for that patch
    #  "image_score": float|None, "threshold": float|None,
    #  "abstain_reason": str|None, "inference_ms": float, "device": str}
```
The backend's `spot_map.py` projects each grid patch centre to the ground using the image's EXIF GPS, `alt_agl_m`, yaw and camera HFOV. It assumes a nadir camera and flat terrain, and the UI states this assumption. It assigns each patch to a field cell: the cell score is the max over covering patches. A cell is flagged when score ≥ threshold. Flagged cells are dilated by `SPOT_DILATE_CELLS`. If `abstained_fraction` (cells whose covering patches are all None, or that are uncovered) > 0.25, or `status()` is not ready, the spot map status is `abstained` or `model_unavailable` and the map cannot be used as an `aerial_model` source.

### F.3 Frontend agent
- `frontend/*` and `tests/frontend/*`. New code lives in `frontend/drone/*.js` ES modules (`orders.js`, `treatment.js`, `store.js`, `operator.js`, `missions-map.js`, `admin-drone.js`, `push.js`), `frontend/sw.js` (push service worker at the root scope), and `frontend/vendor/leaflet/` (Leaflet 1.9.x, BSD-2, with its LICENSE; vendored, not from a CDN). Edits to `app.js`, `index.html`, `api.js`, `i18n.js`, `styles.css` and `config.js` are limited to wiring: nav entries per role, imports, API methods and strings.
- Maps: OSM tiles `https://tile.openstreetmap.org/{z}/{x}/{y}.png` as a configurable `config.js` `tileUrl`, with visible attribution "© OpenStreetMap contributors" linking to the copyright page, `maxZoom: 19`, no prefetching, no bulk download and no offline tile caching (OSM tile usage policy). Production use must move to a self-hosted or permitted tile source (J).
- Video upload: client-side pre-checks (type, ≤ 50 MB, duration via `<video>` metadata ≤ 30 s). The server remains authoritative.

### F.4 Security agent and QA agent
The security agent writes `docs/drone/SECURITY_REVIEW.md` and `tests/test_security_drone_*.py`. The QA agent writes `docs/drone/QA_REPORT.md` and `tests/test_qa_drone_*.py`. Neither edits source files: they file defects with the owner through the PM. The PM owns `docs/drone/PRODUCT_SPEC.md`.

---

## G. AI/ML model inventory

### G.1 Existing models: reused, unchanged
| Model | Use in this feature | Status |
|---|---|---|
| Health Gate V2 (EfficientNet-B0) | photo and per-frame video | production, abstains < 0.70 |
| Condition V2.1 D (ConvNeXt-Tiny, 24 classes) | photo and per-frame video; its label is the KB `target_condition` key | production, abstains < 0.70 |
| Condition v3_finetuned | opt-in via env only | unchanged |
| Crop Validator v1 | per-frame `crop_check` if released | currently `disabled_below_release_bar`; stays off |

These models were trained on **close-up leaf/plant photos**. They must **not** be run on aerial survey images. The aerial path uses only the new aerial model.

### G.2 Video aggregation (no new model). Pre-registered rule `vote_v1`:
- Sample at 1 fps, max 16 frames. A frame is usable if its variance-of-Laplacian sharpness ≥ `min_sharpness`. The ML agent sets this on a few non-test clips and documents it. Fewer than 3 usable frames → `abstained=true`, `health_status="uncertain"`, reason "too few clear frames".
- H = usable frames whose health is not `uncertain`. If |H| < 3 → uncertain.
- `unhealthy` if #unhealthy ≥ max(2, ⌈0.3·|H|⌉). `healthy` if #unhealthy = 0. Otherwise `uncertain` (mixed).
- Condition: among unhealthy frames with a non-null condition, the majority label L is chosen if count(L) ≥ max(2, ⌈0.5·#unhealthy frames where the classifier ran⌉). `confidence` = mean confidence of the frames with L. Otherwise `condition=null`, `abstained=true`.
- `top_predictions` = mean per-class confidence over the classifier frames (classes missing from a frame's top-3 count as 0), top 3, labelled uncalibrated.
- The existing thresholds stay at 0.70. Do not tune anything on the frozen test sets. The UI labels video results "aggregated from N frames; heuristic not yet validated on videos" until the ML agent evaluates `vote_v1` on a held-out set of real field videos.

### G.3 New: aerial spot model (`aerial_spot_detector`)
- Purpose: produce a per-patch probability that an area of a nadir UAV RGB image needs treatment, for the class declared in `detects`. **Compatibility rule:** the `aerial_model` source is allowed only if `detects` matches the order's target type. The KB entry carries `target_type`: `disease|pest|weed`. `weed` ↔ `weed`; `disease|pest` ↔ `disease_symptom|crop_stress`. Otherwise the plan falls back to manual or full field. A weed model must never place fungicide spots.
- Candidate datasets (the ML agent must verify **licence, commercial-use terms and content** for each before downloading, and record them in `docs/ml/aerial_model.md`): Agriculture-Vision (anomaly segmentation; believed to be research-only/non-commercial; must be verified), WeedMap, WeedsGalore, CoFly-WeedDB, PDT (pest/disease tree dataset), and the Indian UAV paddy dataset named by the owner as arXiv 2601.01084 (verify that it exists, what its labels are and what licence it has). Do not use a dataset whose licence is unknown or forbids the owner's use.
- Architecture: prefer Apache-2.0 or BSD code and weights: a torchvision segmentation model (for example DeepLabV3/LRASPP with a MobileNetV3/ResNet backbone, BSD-3 code; check the pretrained-weight terms), RT-DETR (HF transformers, Apache-2.0), or RF-DETR (Apache-2.0). **Do not use Ultralytics YOLO (AGPL-3.0).** Output is rasterised to the `grid.prob` contract whatever the architecture.
- Splits: by field/site/flight (no tile from the same field or flight in both train and test). The test split is frozen before training, and its hash is recorded.
- **Release bar (pre-registered; written into `evaluation.json` before the test split is evaluated):** on the frozen test split, at the 5 m-cell-equivalent patch level: recall ≥ 0.85 at precision ≥ 0.60 for the positive class at the chosen operating threshold (picked on validation only); for a segmentation model, IoU(positive) ≥ 0.50; abstention rate ≤ 20%; metrics reported per source dataset, and **at least one Indian-field test set** must also meet recall ≥ 0.80. If no Indian aerial data with a usable licence exists, the model **cannot be released** for use in this app.
- Abstention: a patch whose prob is in `abstain_band` (set on validation) → None. The whole image is `rejected_input` when it is blurred, over- or under-exposed, or has a GSD outside `gsd_cm_range` (×0.5–×2 of the training GSD).
- `evaluation.json` keys: `releasable` (bool), `release_bar`, `metrics`, `per_dataset`, `operating_threshold`, `abstain_band`, `gsd_cm_range`, `detects`, `dataset_licences`, `test_split_sha256`. `load()` reads `releasable`. The admin model registry row is set to `AVAILABLE` only by a human after review.
- **Until the model is released, the spray plan falls back to `operator_manual` (the operator selects cells on the map) or `full_field`.** The mission view and the farmer's timeline say which, verbatim: "Spray area chosen by the operator on the map (aerial AI model not available)" or "Full-field spray (no spot map used)". This text is generated server-side in `fallback_notice`.

---

## H. Acceptance criteria and QA matrix

### H.1 Acceptance criteria (each one is a test)
**Video**
- V1. A 10 s, 1080p H.264 MP4 of a crop returns 202. The job completes. `frame_summary.frames_sampled` ≤ 16. The result keys match the photo result. The history list shows it.
- V2. Rejections, with nothing queued and nothing stored: 60 MB → 413. 45 s → 422. An AVI or GIF or a renamed `.txt` → 415. A 0.5 s clip → 422.
- V3. A clip where every frame is blurred or abstains → `abstained=true`, no condition, and the treatment lookup returns `analysis_abstained`.
- V4. With models unavailable, the job fails with the generic `failure_reason` and no prediction is stored.

**Treatment KB**
- T1. Every entry in `data/treatments/*.json` validates against `schema.json`. Chemical entries without `sources[].url`, `label_dose` or `active_ingredient` fail the test. `approved_for_drone=true` without `drone_approval.source_url` fails.
- T2. A lookup for a condition or crop with no verified entry returns `no_verified_recommendation` and the exact KVK message. A `pending_review` entry is never returned.
- T3. The dose text always shows a range and the operator sentence. No numeric dose appears that is not in the KB file.

**Orders and matching**
- O1. Creating an order without a field boundary → 409 `field_boundary_required`. With a non-drone-approved product → 409. With an abstained analysis → 409/422. When the same field and product already has an open order → 409.
- O2. With stores A (2 km, stocked), B (5 km, stocked), C (1 km, not stocked) and D (3 km, unverified), the first offer goes to A. A declines → B. B times out (clock advanced) → `NO_STORE_AVAILABLE`, and the farmer is notified.
- O3. Two stores trying to accept the same order at the same time (sequential is impossible, so simulate an expired offer and a stale offer) → only a valid `OFFERED` offer can accept. An expired one → 409 `offer_expired`.
- O4. Before accepting, the store offer payload contains no farmer name, phone, coordinates or boundary (asserted on the JSON keys). After accepting, it contains the centroid, village and farmer name. The polygon is visible only to the operator.
- O5. Every transition writes `order_status_history` and an `audit_logs` row, both in the same commit. An invalid transition → 409 and nothing is written.
- O6. Cancelling while IN_FLIGHT → 409. Cancelling from CHEMICAL_LOADED notifies both the store and the operator.

**Missions**
- M1. For the test polygons (rectangle 1 ha, L-shape concave, 20-vertex irregular), full-field spray waypoints all lie within `geofence` (field ⊕ buffer). Spray-ON segments lie within the field polygon (tolerance 0.5 m). Swath coverage of the field inset by half a swath is ≥ 98%. Adjacent line spacing equals the swath ±1%.
- M2. Spot spray with 3 selected cells: spray-ON segments intersect only the selected (dilated) cells. Spray is OFF between cells. Segments shorter than `min_segment_m` are merged or dropped consistently. `spray_area_ha` ≤ the selected area plus edge tolerance.
- M3. The `.plan` JSON has `fileType:"Plan"`, `version:1`, `groundStation:"QGroundControl"`, `mission.firmwareType` 12 (PX4) or 3 (ArduPilot), `vehicleType` 2, the items `NAV_TAKEOFF(22)` first and `NAV_RETURN_TO_LAUNCH(20)` last, `NAV_WAYPOINT(16)`, frame 3 (relative altitude), `geoFence.polygons[0].inclusion=true`, and the spray commands `DO_SET_SERVO(183)`/`DO_SET_RELAY(181)` (ArduPilot) or `DO_SET_ACTUATOR(187)` (PX4; the backend agent verifies support on the pinned PX4 version in SITL and documents it in `docs/drone/SITL.md`). Survey plans use `DO_SET_CAM_TRIGG_DIST(206)` (start with the computed distance, stop with 0). Altitude is within [1, 120] m AGL and speed within [1, 10] m/s, otherwise 422.
- M4. Approval with the wrong `plan_sha256` → 409. `.plan` download before approval → 409. After approval, any regenerate creates a new mission, and the old one becomes SUPERSEDED and cannot be started.
- M5. **SITL (gated by `AGRIGUARDIAN_SITL_TESTS=1`):** `scripts/drone/sitl_run_mission.py --plan x.plan --meta x.plan.meta.json` against PX4 SITL + Gazebo (`udp://:14540`) refuses when the sha256 does not match the meta, refuses non-localhost addresses unless `--allow-remote` is given (and even then prints a warning that real flights must go through QGC by the licensed operator), uploads the mission and geofence, completes it, downloads the mission back and asserts the item count and spray commands, and writes a JSON log (`started_at, ended_at, distance_m, max_alt_m, breached_geofence:false`) that can be submitted with `is_simulation=true`.
- M6. Spot map with the aerial model unavailable → `status="model_unavailable"`, an empty grid is returned for manual selection, and `source="aerial_model"` → 409 with the fallback text.

**Preflight and logs**
- P1. Open-Meteo returns wind 14 km/h with the default 10 → BLOCKED with the reason listed. A timeout → BLOCKED "weather unavailable". All within limits and all checklist items true → PASS with `valid_until` 30 min ahead.
- P2. `start` with no PASS, a PASS older than 30 min, a PASS for another mission, or a missing load (spray) → 409 `preflight_required`.
- P3. The query sent to Open-Meteo carries coordinates rounded to 2 decimals (asserted in a mocked transport).
- L1. Log `completed` → order FLIGHT_COMPLETED. The snapshots match the DB even if the client sends other values. `area_sprayed_ha` > 1.05 × planned → 422.
- L2. The CSV export contains only the caller's logs (operator), excludes simulation by default, escapes `=cmd` as `'=cmd`, and has a header that matches §E.7 exactly.
- L3. The day-5 reminder notification fires for an unreported log (sweeper with a fake clock).

**Roles and admin**
- R1. A pending store or operator receives no offers and gets 403 `profile_not_verified` on offer endpoints.
- R2. Admin APPROVE requires `document_checked=true` and a note. Approval sets `users.role`. SUSPEND withdraws open offers. Every decision is audited.
- R3. `PATCH /users/me` with `role` changes nothing (existing schema). A user with a store profile cannot register as an operator → 409.

**Regression**
- X1. All existing tests pass: `python -m pytest tests -q`, the DB tests with `AGRIGUARDIAN_DB_TESTS=1`, `tests/test_migrations.py`, and `node --test tests/frontend/`. `/api/v1/health/ready` is unchanged, and it is **not** made dependent on the aerial model.

### H.2 QA test matrix
| Area | Unit (no DB) | DB API (`AGRIGUARDIAN_DB_TESTS=1`) | SITL (`AGRIGUARDIAN_SITL_TESTS=1`) | Frontend (`node --test`) | Manual (TEST_PLAN additions) |
|---|---|---|---|---|---|
| Video probe/sample/aggregate | ✓ synthetic clips generated in the test | ✓ upload → job → result | – | ✓ client pre-check | real phone video |
| Treatment KB | ✓ schema and lookup | ✓ lookup ownership | – | ✓ "No verified recommendation" render | agronomist review |
| Order state machine | ✓ transition table | ✓ full flow, races, timeouts | – | ✓ timeline render | 3 accounts end to end |
| Store/operator matching | – | ✓ PostGIS distance, stock, radius | – | – | map check of distances |
| Redaction / IDOR | – | ✓ per role × endpoint | – | – | – |
| Mission planner | ✓ geometry and plan JSON | ✓ approve/hash/supersede | ✓ fly plan | ✓ map overlay | open the `.plan` in QGC |
| Spot map | ✓ projection maths | ✓ job + fallback | – | ✓ cell select | – |
| Weather preflight | ✓ mocked transport | ✓ start gating | – | ✓ blocked reasons UI | live Open-Meteo once |
| Logs and CSV | ✓ escaping | ✓ scope, filters | ✓ SITL log submit | – | open in a spreadsheet |
| Push | ✓ host allow-list | ✓ subscribe/revoke | – | ✓ sw registration | real browser push |
| Migration | ✓ linear head | ✓ up/down round trip | – | – | – |

---

## I. Security requirements (for the security agent)

1. **Authz per role.** Every new route declares exactly one dependency: `get_current_user`, `require_store`, `require_operator` or `require_admin`. Object access always goes through scoped queries: farmer `treatment_orders.farmer_id == user.id`; store `order.store_id == my_store.id` **and** order accepted; operator `order.operator_id == my_operator.id`. Missions, spot maps, logs and images are resolved through their order. Out of scope → 404.
2. **IDOR.** The tests enumerate each `{id}` route with a second account of every role and expect 404. Offer ids are checked against the caller's own profile. `drone_id` in operator accept and store load must belong to the operator or the order respectively.
3. **Location and PII minimisation.** Before acceptance, stores and operators see only the district, `distance_km` (rounded to 1 km), area, product and estimated quantity. After the store accepts: field centroid (4 dp), village, farmer name, and the farmer phone **only if** the open question in J is answered "yes" (default: no phone to the store). After the operator accepts: boundary, centroid, farmer name and phone. Neither ever sees analysis images, notes, other fields or other orders. Notifications and push bodies carry no location or PII. Open-Meteo receives coordinates rounded to 2 dp only. Cancelled orders hide post-accept data from the store again.
4. **Uploads.**
   - Video: ≤ 50 MB (streamed and counted, as `analysis.py` does), container detected from magic bytes (`ftyp` for MP4/MOV, EBML for WebM), 2–30 s, ≤ 3840×2160, ≤ 60 fps, ≤ 1 video stream used (audio ignored). Decoding happens only in the worker, with a wall-clock budget of 60 s and at most 16 frames held in memory. Files are stored as `<uuid>.<ext>` under `uploads/drone/videos/`, never served statically.
   - Survey images: JPEG only, ≤ 25 MB, ≤ 60 MP (Pillow decompression-bomb guard), EXIF GPS required and within the field boundary buffered by 100 m, ≤ 50 per request and ≤ 1000 per mission.
   - Telemetry: extension allow-list, ≤ 200 MB, stored and never parsed in v1.
   - All paths are resolved and checked with `relative_to(UPLOAD_DIR)`, as `job_runner.py` does.
5. **Rate limits** (per user, `core/rate_limit.py`; 429 with `Retry-After`): video uploads 10/h; orders create 10/day; retry-matching 5/day per order; registrations 5/day; offer accept/decline 60/h; survey-image upload 40 requests/h per mission; weather (`/weather` + preflight) 30/h per mission; CSV export 20/h; push subscribe 10/day. The limiter is in-process, which is acceptable for a single API process. This is documented as a known limit.
6. **CSV injection:** any cell starting with `= + - @ \t \r` is prefixed with `'`. Always quote. UTF-8 output with a BOM for Excel.
7. **Push SSRF:** the subscription `endpoint` must be `https` and its host must end with one of `fcm.googleapis.com`, `updates.push.services.mozilla.com`, `notify.windows.com`, `push.apple.com`. Sends have a 5 s timeout and do not follow redirects. VAPID private key only from the environment. `generate_vapid_keys.py` prints to stdout.
8. **Plan integrity:** `plan_sha256` = SHA-256 of canonical JSON (`sort_keys=True, separators=(",",":")`). Approval binds the hash. Download serves exactly the stored JSON. The SITL runner verifies the hash.
9. **Concurrency:** offer accept/decline, load, start and log all lock the order with `SELECT … FOR UPDATE` and check `status` and `version`.
10. **Audit** (in the same transaction): `video_analysis.queued`, `treatment.looked_up` (no PII), `order.created`, `order.status_changed`, `offer.created/accepted/declined/expired/withdrawn`, `store.registered/updated`, `operator.registered/updated`, `drone.registered/updated`, `verification.decided`, `stock.updated`, `mission.generated/approved/superseded/started/aborted`, `survey_images.uploaded`, `spot_map.requested/completed/selection_saved`, `preflight.recorded` (with result), `chemical_load.confirmed`, `mission_log.submitted/marked_reported`, `csv.exported` (row count), `push.subscribed/revoked`. Audit `details` never include phone numbers, coordinates or tokens.
11. **Secrets and config:** no keys in code or tests. Open-Meteo and OSM need no keys. Do not create `.env` files.

**Threat list (short)**
| # | Threat | Mitigation |
|---|---|---|
| 1 | A store harvests farmer locations through offers | Redaction before accept; rounded distance; rate limits; audit |
| 2 | A fake store or operator (forged licence/RPC) | Manual admin verification with a note; expiry dates enforced; re-verification on edit; suspend |
| 3 | Role escalation | `role` is not in `UserUpdate`; role is set only by admin verification; capability checks use profiles |
| 4 | IDOR on orders, missions, offers, logs | Scoped queries; 404; automated cross-account tests |
| 5 | Plan tampered with after approval | Hash binding; immutable plan; runner hash check |
| 6 | Spraying without approval or in bad weather | Three gates; fail-closed weather; `start` requires a fresh PASS; the app never talks to the vehicle |
| 7 | Malicious video or image (parser exploits, bombs) | Magic-byte checks, size/duration/pixel caps, worker-only decode, pinned and updated PyAV/Pillow |
| 8 | Offer race / replay after timeout | Row locks, expiry check under lock, partial unique index |
| 9 | Push endpoint SSRF / info leak | Host allow-list; no PII in payloads |
| 10 | CSV formula injection | Escaping |
| 11 | Fabricated treatment advice | KB-only content, verified status, schema tests, exact fallback message |
| 12 | Misleading spot map (wrong model class, out-of-distribution imagery) | `detects` compatibility rule, GSD range, abstention, fallback notice |

---

## J. Risks and open questions for the owner

**Risks**
1. **Regulatory.** Drone pesticide spraying in India needs a type-certified drone, a UIN, an RPC pilot, the airspace rules, and CIB&RC-approved products and doses for drone use. The software only records these. Liability for any real flight remains with the operator. Get legal or agronomy review before any field pilot.
2. **Treatment KB will start empty or near-empty.** Builders must not write entries from memory. They may draft only entries whose source they actually fetched, marked `pending_review`. Until a qualified person verifies them, every lookup shows the KVK message and **no order can be created**. This is the intended safe behaviour, but it blocks the end-to-end demo with real products.
3. **Open-Meteo terms:** the free API is for non-commercial use. A startup in production may need their paid plan or self-hosting (the software is open source). Fail-closed behaviour protects safety but can block flights during outages.
4. **OSM tile policy:** tile.openstreetmap.org is not for heavy or commercial app traffic. Production needs a self-hosted or permitted tile provider (the URL is configurable).
5. **Aerial data licences and domain gap:** Agriculture-Vision and others may be non-commercial. Indian aerial labelled data is scarce, so the aerial model may never meet its bar. The manual and full-field fallback keeps the product usable.
6. **Georeferencing without an orthomosaic** (nadir and flat-terrain assumption) can misplace spots by metres. The 1-cell dilation and operator review mitigate this. Orthomosaic tools (for example OpenDroneMap) are a v2 option.
7. **PX4 vs ArduPilot payload commands** differ by version. This is verified only in SITL, and hardware behaviour is unverified.
8. **The video heuristic (`vote_v1`) is unvalidated** until real field videos are collected.
9. **The in-process rate limiter and sweeper** assume a single API process.

**Open questions (each has a default. Builders use the default unless the owner changes it.)**
1. CIB&RC spray-data reporting: confirm the 7-day rule, the required fields and the format. *Default: the §E.7 CSV and a manual "mark reported".*
2. Who verifies KB entries (name/role: agronomist, KVK scientist)? *Default: only the owner can set `review.status="verified"` by editing the file. There is no UI.*
3. Should stores see the farmer's phone after accepting? *Default: no; operator only.*
4. Who brings the chemical to the drone: the store delivers, or the operator collects? *Default: no logistics in the app. The store confirms the load against the drone UIN.*
5. Can a farmer pick a specific store or operator instead of the nearest? *Default: no (nearest only).*
6. Can a user who is both the farmer and a verified operator fly their own order? *Default: allowed and audited. A store owner cannot be offered their own order.*
7. Should the PHI/REI be shown to the farmer as a harvest-date warning against the crop cycle? *Default: show the PHI text only when the KB has it. No date calculation in v1.*
8. Default search radii (25 km for stores, 50 km for operators) and the offer timeouts (30 and 60 min): are these acceptable?
9. Data retention for survey images, videos and telemetry. *Default: kept until manual deletion. Not used for training without the existing consent flag.*
10. Languages: are new strings English-only in v1, using the existing i18n fallback? *Default: yes.*
