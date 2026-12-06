# Drone precision spraying: QA report (v1)

Author: QA agent · Date: 2026-12-03 · Spec: `docs/drone/PRODUCT_SPEC.md` (§H is the checklist).
The security agent was editing product code while this QA ran (for example the 200 ha order cap and `core/body_limit.py` appeared mid-session). Every result below was re-checked against the code as it stood at the end of the session. The final e2e run and the final full pytest run came after the API and drone worker were restarted on that code.

## 1. What was tested, and how

| Layer | What ran | Real vs replaced |
|---|---|---|
| Live end-to-end over HTTP | `uvicorn backend.app.main:app` on :8000, `scripts/drone/run_drone_worker.py`, the existing photo worker `scripts/workers/run_job_worker.py`, on a fresh throwaway database `agri_qa_e2e_test` (`alembic upgrade head` from empty). A QA harness outside the repo (`/tmp/qa/e2e.py`, `/tmp/qa/probe2.py`) drove it with httpx. | **Real:** the production `get_current_user` (no bypass, no dependency override), FastAPI, PostGIS, the state machine, both workers, the real Health Gate V2 + Condition V2.1 models on CPU (photo and video), PyAV decoding, the mission planner, CSV. **Replaced:** `SUPABASE_URL` and `AGRIGUARDIAN_OPEN_METEO_URL` pointed at a local mock HTTP server (fake `/auth/v1/user` mapping token `qa-<uuid>` to a user; fake `/v1/forecast` whose behaviour is switchable: good, windy, HTTP 500, invalid JSON, list JSON, missing values, 12 s stall). `AGRIGUARDIAN_TREATMENT_KB_DIR` pointed at a temp dir holding the **synthetic** fixture entry from `tests/test_drone_treatment_kb.py` (example.org sources). It was first `pending_review` (KVK path), then switched to `verified` to continue the flow. The KB is file-based, so this was done in a test KB directory, not in the database. `data/treatments/` was never touched. Analyses with a fixed condition ("Brown Spot") were inserted with SQL, because the real models abstain on synthetic images. Nothing was patched inside the API process. |
| Automated (pytest) | New `tests/test_qa_drone_flows.py` (DB-gated like the others), plus the whole existing suite and the security agent's tests | As in `tests/test_drone_api.py`: `get_current_user` dependency override, `httpx.MockTransport` for Open-Meteo, temp KB dir |
| Frontend | `node --test tests/frontend/*.test.mjs`, then headless Chrome (Playwright 1.x + system Chrome 153) on `python3 -m http.server` serving `frontend/`, against the live API, with a `qa-<uuid>` session injected into `localStorage` for each role | OSM tiles and Google Fonts are blocked by the sandbox network (expected console noise) |
| SITL | `scripts/drone/sitl_run_mission.py` offline refusal paths only | No PX4/Gazebo available |

Reproduce: `service postgresql start; source /home/claude/work/testenv.sh; POSTGRES_DB=<db containing "test"> AGRIGUARDIAN_DB_TESTS=1 python -m pytest tests/test_qa_drone_flows.py -q`.

## 2. Test counts

| Suite | Result |
|---|---|
| Full pytest (`python -m pytest tests`, DB tests on, live test deselected) | **203 passed, 5 xfailed (= QA bugs below), 0 failed**, 217 subtests passed |
| `tests/test_live_ai_inference.py` against the live uvicorn API | 9 passed |
| `tests/test_qa_drone_flows.py` (new) | 25 tests: 20 passed + 5 expected failures (QA-01 ×2, QA-02, QA-03, QA-04), 44 subtests. The role matrix exercises ≥ 280 denied role × endpoint pairs. Without the DB: 25 skipped |
| Live e2e harness (final run) | 141 checks: 139 PASS, 2 FAIL (QA-01, QA-07) |
| Live concurrency / edge probes | 12 checks: 8 PASS, 4 FAIL (QA-02, QA-03, QA-04, QA-05) + 6 container/resolution probes, all as expected |
| Frontend `node --test tests/frontend/*.test.mjs` | 42/42 pass. `node --test tests/frontend/` (bare directory, as written in §H X1) fails on Node 22, see QA-08 |
| Headless browser | 17 drone routes across 4 roles rendered, plus 6 targeted string checks: **0 page errors**, and all 6 mandated strings were found in the DOM |
| Migration | `alembic upgrade head` on an empty DB, and the round-trip test in `tests/test_migrations.py`: pass. Single head `d5a2c8f4b911` |

## 3. Acceptance criteria (§H.1)

PASS = verified by a test that ran in this session. FAIL = a defect was found. BLOCKED = could not be run in this environment. NOT RUN = deliberately not executed. Skipped tests are never counted as PASS.

| ID | Result | Evidence |
|---|---|---|
| V1 | **PASS** | Live: a 10 s 1920×1080 H.264 MP4 (159 KB) → 202. The drone worker completed the job with the real models: `frames_sampled=10` (≤ 16), all photo result keys present, listed in `GET /analyses`. The result abstained ("too few frames with a confident health result"), which is correct for a synthetic clip. WebM/VP9, WebM/VP8 and MOV/H.264 were also accepted and completed. Portrait 2160×3840 was accepted |
| V2 | **PASS** | Live: 60 MB → 413, 45 s → 422, 0.5 s → 422, AVI → 415, GIF → 415, `.txt` renamed `.mp4` → 415, a really truncated MP4 → 415. 3840×2400 → 422, 120 fps → 422. No `analyses` rows and no `.part` files left behind |
| V3 | **PASS** | Live: the abstained video's treatment lookup → `analysis_abstained` (also `tests/test_drone_api.py`) |
| V4 | **PASS** | `tests/test_drone_api.py::test_v1_v3_v4_*` (models unavailable → FAILED with a generic reason, no prediction stored) |
| T1 | **PASS** (but see note) | `tests/test_drone_treatment_kb.py`. Note: the shipped KB has **no crop files** (only `schema.json` and `README.md`), so T1 passes on an empty set. This is the intended safe state (§J.2), but it blocks every real order |
| T2 | **PASS** | Live: `pending_review` entry → `no_verified_recommendation` with the exact KVK text, and `POST /orders` → 404. The UI renders the exact KVK sentence (headless Chrome) |
| T3 | **PASS** | Live: the safety list contains the operator sentence. The offer and order show "Label range: 1–2 g/L … Final dose is set by the licensed operator according to the label and SOP." |
| O1 | **PASS** | Live + `QABoundaryInputTests`: no boundary → 409 `field_boundary_required`; not drone-approved → 409; abstained → 409 `analysis_not_usable`; wrong crop or condition → 422; duplicate open order → 409. 6 concurrent creates → exactly one 201 and five 409 (no 500). Fields over 200 ha → 422 `field_too_large` |
| O2 | **PASS** | Live: A (2 km, stocked), B (5 km), C (1 km, not stocked), D (3 km, unverified). First offer → A (`distance_km=2`). A declines → B (`distance_km=5`). Timeout: the **running worker's sweeper** expired an offer with no API read (within 30 s) and re-offered it. Expiring the last candidate → `NO_STORE_AVAILABLE`, and the farmer was notified once. Retry with > 100 km → 422. A declined store is never re-offered (`QATimeoutTests`) |
| O3 | **PASS** | Live: a declined (stale) offer replayed → 409. 5 concurrent accepts of one offer → exactly one 200, one history row. An expired operator offer cannot be accepted (`QATimeoutTests`) |
| O4 | **PASS** | Live: the store/operator offer JSON has no farmer, phone, centroid, boundary, lat/lon, village or field_id keys (recursive key scan). After the store accepts: centroid (4 dp), village and farmer name, no phone, no boundary. The operator gets the boundary and the phone. A store gets 404 on the order before accepting |
| O5 | **PASS** | Live: `order_status_history` rows = `order.status_changed` audit rows over a full order. `QACancellationTests`: every cancel adds exactly 1 history row and bumps `version`. Invalid cancels write nothing |
| O6 | **PASS** | Live: cancelling while IN_FLIGHT → 409 for both farmer and admin. `QACancellationTests`: cancelling from CHEMICAL_LOADED notifies the store and the operator with "Return/secure the loaded chemical per label." |
| M1 | **PASS** | Live + `QAPlanGeometryTests`: rectangle, L-shape (concave) and PX4: waypoints inside the geofence, spray-ON legs inside the field (0.5 m tolerance), spray OFF before RTL. Coverage ≥ 98 % and line spacing are covered by `tests/test_drone_planner.py` (passes) |
| M2 | **PASS** | Live: operator-selected 3 cells → 3 spray-ON legs, all inside the selected cells plus 1 dilated cell. `fallback_notice` verbatim |
| M3 | **PASS** | Live + automated: `fileType/version/groundStation`, firmware 3 (ArduPilot) / 12 (PX4), vehicleType 2, TAKEOFF first, RTL last, frame 3, inclusion geofence, servo 183 / relay 181 (ArduPilot) / actuator 187 (PX4), survey `DO_SET_CAM_TRIGG_DIST` start (> 0) and stop (0), and no spray command in the survey. QGC loader keys present (`rallyPoints`, `plannedHomePosition`, 7 params per SimpleItem, `doJumpId`). Altitude 0.5/121 m and speed 0.5/11 m/s → 422 |
| M4 | **PASS** | Live: wrong hash → 409. Download before approval → 409. Regenerating supersedes the previous mission, and approving the superseded one → 409. **Plan tampered in the DB after generation → approval 409 `plan_hash_mismatch`**. Download bytes SHA-256 = `X-Plan-SHA256` = `plan.meta` |
| M5 | **BLOCKED** | No PX4 SITL/Gazebo in this environment, and `docs/drone/SITL.md` shows no verification run. Offline parts PASS: the runner refuses a hash mismatch (exit 2), an unapproved meta (exit 2) and a non-localhost address without `--allow-remote` (exit 2). `mavsdk==3.17.4` is installed as pinned |
| M6 | **PASS** | Live: spot map → `model_unavailable`, reason "no released aerial model…", an empty 400-cell grid (all scores null). `source=aerial_model` → 409 with "use operator_manual or full_field" and the fallback text. Manual selection saved. Unknown cell → 422 and the selection is unchanged. The UI shows the "Nadir camera / flat terrain" note and both fallback banners verbatim |
| P1 | **PASS** with defect QA-01 | Live: wind 14 → BLOCKED "wind 14 km/h > 10 km/h". 12 s stall → BLOCKED in 10.1 s (2 × 5 s, one retry). HTTP 500, invalid JSON, missing gust → BLOCKED "weather unavailable". All within limits → PASS with `valid_until` = +30 min. One false checklist item → BLOCKED. **A 200 response with a JSON list → HTTP 500 (QA-01)** |
| P2 | **PASS** | Live: start with no load → 409. PASS older than 30 min → 409 `preflight_required`. PASS of another mission → 409. Newer BLOCKED after an older PASS → 409. 4 concurrent starts → one 200 |
| P3 | **PASS** | Live (mock server log) and automated (`MockTransport`): `latitude/longitude` sent with exactly 2 decimals |
| L1 | **PASS** with defect QA-03 | Live: area > 1.05 × planned → 422. Forged `batch_number/store_name/drone_uin/rpc_number` in the body are ignored, and the snapshots come from the DB. `ended_at < started_at` → 422. **`ended_at` 3 days in the future → accepted (QA-03)** |
| L2 | **PASS** | Live: the header equals §E.7 exactly. UTF-8 BOM. `=HYPERLINK(…)` exported as `'=HYPERLINK…`. Simulation logs excluded by default. Another operator gets only the header. Farmer → 403. Admin export includes all |
| L3 | **PASS** | `tests/test_drone_api.py::test_l2_csv_scope_and_simulation_filter_and_l3_reminder` |
| R1 | **PASS** | Live + matrix: pending store/operator → 403 `profile_not_verified` on offers, and no offers are made to them |
| R2 | **PASS** | Live: APPROVE without `document_checked` or a note → 422. Approval sets `users.role=store`. SUSPEND withdrawing offers: `tests/test_drone_api.py` |
| R3 | **PASS** | Live: `PATCH /users/me {"role":"admin"}` leaves `farmer`. A store user registering as an operator → 409 |
| X1 | **PASS** | Full suite green (above). `/api/v1/health/ready` → `ready` with no aerial model present. Node tests pass with the glob form only (QA-08) |

### §H.2 matrix coverage

| Area | Unit | DB API | SITL | Frontend | Manual |
|---|---|---|---|---|---|
| Video | PASS (existing) | PASS (live, real models) | – | PASS (node + browser: "heuristic not yet validated on videos") | NOT RUN (real phone video) |
| Treatment KB | PASS | PASS | – | PASS (KVK render) | NOT RUN (agronomist review; KB empty) |
| Order state machine | PASS | PASS (every cancellable state, races, timeouts via the real sweeper) | – | PASS (timeline/stepper rendered) | PASS (scripted with 9 accounts) |
| Matching | – | PASS (PostGIS distances 1/2/3/5 km) | – | – | NOT RUN (map check) |
| Redaction / IDOR | – | PASS (≥ 280 denied pairs, no state change) | – | – | – |
| Mission planner | PASS | PASS | BLOCKED | PASS (maps render) | NOT RUN (open `.plan` in QGC; structure checked against QGC loader keys) |
| Spot map | PASS | PASS (fallback) | – | PASS (cell grid) | – |
| Weather preflight | PASS | PASS (+ QA-01) | – | PASS (node) | NOT RUN (live Open-Meteo: no internet) |
| Logs and CSV | PASS | PASS (+ QA-03) | BLOCKED | – | NOT RUN (spreadsheet) |
| Push | PASS (existing) | PASS (existing) | – | PASS (node, SW in VM) | NOT RUN (real browser push) |
| Migration | PASS | PASS | – | – | – |

## 4. Additional checks beyond §H

- **Cancellation from every state** (`QACancellationTests`): all 7 cancellable states → 200 with reason, `closed_at`, offers WITHDRAWN, history + audit, store/operator notified when assigned. IN_FLIGHT, FLIGHT_COMPLETED, CLOSED and CANCELLED → 409 with nothing written. Admin can cancel. Other farmers, the store and the operator → 404. After a cancel, the store's view hides centroid, village, farmer and load. The store cannot load. The operator cannot generate missions, start (even with a PASS recorded before the cancel) or download the spray plan, and a new preflight → BLOCKED "order has ended".
- **Role matrix** (`QARoleMatrixTests`): 35 endpoints × 10 actors (anonymous; owner farmer; other farmer; pending, foreign verified and assigned store; pending, foreign verified and assigned operator; admin). Every denial is exactly 401 / 403 `role_required` / 403 `profile_not_verified` / 404 as §B and §I.1 require. Denied calls change nothing.
- **Abort and re-fly** (live): abort → order back to CHEMICAL_LOADED, the old mission is ABORTED and cannot pass preflight, and a new approved mission can fly.
- **Survey images** (live + automated): JPEG with GPS accepted; rejected with clear reasons: duplicate, no GPS, > 100 m from the field, PNG, corrupt. 51 files → 413. Telemetry `.exe` → 415. `.ulg` stored, and `telemetry_path` is never returned.
- **Privacy**: no notification title/body contains a village, phone, name or coordinate. No audit row contains a phone number.
- **Concurrency** (live, threads): order create, store accept and mission start are all single-winner with no 500s.

## 5. Bug list (severity-sorted)

Triage update (PM bug-fix round, 2026-12-03): QA-01, QA-02, QA-03, QA-04, QA-06 and QA-07 are fixed by the backend engineer (see the last column and `docs/drone/BACKEND_NOTES.md`). The five expected failures in `tests/test_qa_drone_flows.py` were un-marked without changing their assertions and now pass. Results in sections 2–4 and 6 are the original QA run and were not re-run by QA.

No Critical or High defects were found: no gate bypass, no IDOR, no unapproved or stale-plan flight, no fabricated data.

| ID | Severity | Title | Steps to reproduce | Expected | Actual | Suspected location | Fixed in triage |
|---|---|---|---|---|---|---|---|
| QA-02 | **Medium** | An order is stuck IN_FLIGHT when the operator is suspended mid-flight | Drive an order to IN_FLIGHT. Admin `POST /admin/drone/operators/{id}/verification {"decision":"SUSPEND",…}`. Operator `POST /missions/{id}/abort` (or `/log`). Farmer/admin `POST /orders/{id}/cancel` | Some actor can record the (partial) flight log or take the order out of IN_FLIGHT. The regulatory flight record must still be capturable | Operator → 403 `profile_not_verified`. Farmer and admin cancel → 409 ("abort first"). The order stays IN_FLIGHT indefinitely (only the 4 h admin alert fires), and no flight log can be submitted. The only workaround is REINSTATE | `missions.py` `submit_log`/`abort_mission` use `require_operator(verified=True)`; `orders.py` cancel excludes IN_FLIGHT; no admin abort. Test: `QAInFlightTests.test_suspended_operator_in_flight_order_can_still_be_resolved` (xfail) | **Fixed** (backend round): the assigned operator can still log/abort an `IN_FLIGHT` mission while suspended (nothing else); new admin `POST /admin/drone/missions/{id}/abort` with a required reason (aborted log, audit, farmer/store/operator notified) and an admin UI button. xfail removed; `tests/test_drone_triage_fixes.py` |
| QA-03 | **Medium** | Implausible flight log times are accepted into the regulatory record | Order IN_FLIGHT → `POST /missions/{id}/log {"outcome":"completed","started_at":now,"ended_at":now+3 days,…}` | 422: `ended_at` not in the future (small clock-skew tolerance), `started_at` not before the mission's recorded start/preflight | 201. Order → FLIGHT_COMPLETED, and the row appears in the CSV export with a future date | `schemas/drone.py::MissionLogCreate` (validator only checks `ended_at ≥ started_at`); `missions.py::_record_log`. Test: `test_flight_log_cannot_end_in_the_future` (xfail) | **Fixed**: 422 `log_time_in_future` (5 min skew) and `log_time_before_approval` (15 min tolerance before `approved_at`), also on abort. xfail removed; `tests/test_drone_triage_fixes.py` |
| QA-06 | **Medium** (performance) | The spot-map grid grows with field area and is built inside the API request | Order on a large field (up to the 200 ha cap) → completed survey → `POST /missions/{id}/spot-map` with no released model | Bounded cost (cap cells, compress, or build in the worker) | Measured with `spot_map.build_grid` at 5 m: 10 ha = 4 k cells/1 MB/0.2 s; 100 ha = 40 k cells/**10 MB JSON/1.7 s**; 1000 ha = 400 k cells/103 MB/18.6 s. At the 200 ha cap that is ≈ 80 k cells/≈ 20 MB built synchronously in the request, stored in `spot_maps.cells`, returned by every `GET /spot-maps/{id}` and `PUT …/selection`, and drawn as one Leaflet polygon per cell | `missions.py::request_spot_map` → `drone_jobs.empty_grid_cells` → `spot_map.build_grid`; `save_selection` also rebuilds it. Fine for the 1 ha demo | **Fixed**: adaptive cell size (≥ `AGRIGUARDIAN_SPOT_GRID_M`, ≤ `AGRIGUARDIAN_SPOT_MAX_CELLS`=5000 cells, 422 `field_too_large_for_spot_map` beyond 50 m cells); stored `grid_m` used by the job and planner; `PUT …/selection` no longer returns `cells`. Still built in the request, but bounded. `tests/test_drone_triage_fixes.py` |
| QA-01 | **Low** (fail-closed holds) | The weather adapter returns HTTP 500 on a 200 response whose JSON is not an object | Make Open-Meteo return `200 [1,2,3]` (or `null`, `42`) → `POST /missions/{id}/preflight` or `GET /missions/{id}/weather` | 201 with `result=BLOCKED`, `"weather unavailable"`, and the preflight row recorded | HTTP 500 "An internal error occurred." (`AttributeError: 'list' object has no attribute 'get'`). No preflight is recorded. Safety holds (no PASS), but the operator gets no reason | `backend/app/services/weather.py:87` (`payload.get(...)`; the `except` only catches `httpx.HTTPError, ValueError`). Tests: `QAWeatherFailClosedTests.test_fail_closed_non_object_json`, `test_weather_endpoint_non_object_json` (xfail) | **Fixed**: non-object JSON and wrongly typed sections → BLOCKED "weather unavailable" (recorded). xfails removed; `tests/test_drone_triage_fixes.py` |
| QA-04 | **Low** | An approved survey `.plan` can still be downloaded after the order is cancelled | Order OPERATOR_ASSIGNED → generate and approve a survey → farmer cancels → operator `GET /missions/{survey}/plan.download` | 409 (order ended) | 200 with the plan. Flying it is still prevented because preflight → BLOCKED "order has ended" | `missions.py::download_plan`: the order-status check exists only for `spray`. Test: `test_survey_plan_not_downloadable_after_cancel` (xfail) | **Fixed**: 409 `order_ended` for any mission of a cancelled/closed order. xfail removed |
| QA-05 | **Low** / PM question | The operator keeps the boundary and the farmer's phone after cancellation | Cancel an order at OPERATOR_ASSIGNED or later → operator `GET /orders/{id}` | Spec §I.3 only requires hiding post-accept data from the **store**. Data minimisation suggests hiding it from the operator too once the order is CANCELLED | The operator still sees the boundary, centroid, farmer name and phone | `orders.py::order_view` (`cancelled_for_store` applies only when `not full_access`). Not encoded as a failing test because the spec is silent | Open (product decision, see S-17) |
| QA-07 | **Low** (existing endpoint) | `POST /fields` accepts arbitrarily large polygons | `POST /fields` with a 100 km × 100 km boundary | A sane maximum area (or a warning) | 201, `area_hectares≈1,002,900`. Drone orders on it are refused (`field_too_large`, 200 ha), so the drone feature is protected | `backend/app/api/v1/fields.py::_set_area_from_boundary` (existing feature, not drone code) | **Fixed**: 422 `field_too_large` above `AGRIGUARDIAN_MAX_FIELD_HA` (default 1000 ha), boundary or typed area. `tests/test_drone_triage_fixes.py` |
| QA-08 | **Low** (docs) | The §H X1 command `node --test tests/frontend/` fails on Node 22 | Run it | Passes | "Cannot find module …/tests/frontend". `node --test tests/frontend/*.test.mjs` passes 42/42 (already noted in FRONTEND_NOTES) | `docs/drone/PRODUCT_SPEC.md` §H X1 / `docs/TEST_PLAN.md` should use the glob | Open (docs only) |

### Observations (not defects)
- **Geofence corners**: the geofence is the field buffered by 10 m with mitred corners. On the 100 m test square its corners lie 14.1 m from the field (area 14 398 m² vs 14 314 m² for a round buffer). It is a superset of field ⊕ buffer, so it is safe. If the regulator's buffer is a maximum, use round or bevel joins.
- **Video heuristic on non-crop content**: two synthetic 3 s WebM clips (green stripes) were called `healthy` (0.71–0.72, just above 0.70) from exactly 3 frames. This fails safe (`healthy` never leads to a treatment), but it confirms §J.8: `vote_v1` is unvalidated, and the crop validator is disabled.
- **Rate limiting** counts rejected video uploads towards the 10/h limit (`enforce` runs before validation). This is defensible as abuse protection, but a farmer who makes a few format mistakes is locked out for an hour.
- Existing tooling, outside the drone scope: `scripts/workers/run_job_worker.py` needs `PYTHONPATH=.` (the drone worker inserts its own path). On a DB that the existing pytest suite has used, it crashes on leftover QUEUED jobs whose image path is outside `AGRIGUARDIAN_UPLOAD_DIR` (`ValueError` from `relative_to`). `index.html` loads Google Fonts from a CDN.
- The frontend probes `/stores/me` and `/operators/me` for every role, so non-store/non-operator users see two 403s in the console (documented; harmless).

## 6. Release readiness

**Local demo: GO, with conditions.** The whole flow ran end to end on a fresh database with real HTTP, real auth code, both workers and the real photo/video models: photo, video, KVK fallback, verified treatment, approval, nearest-store matching by PostGIS distance with decline, timeout and accept, operator assignment, survey, `model_unavailable` spot map with manual cells, spray plan bound to its hash, store load, fail-closed preflight, take-off gating, completion, CSV and feedback. Every drone screen rendered without JavaScript errors. Conditions:
1. The shipped KB is empty. A demo needs a test KB dir (as QA did with the synthetic fixture) or entries that the owner has verified. Never ship the fixture as a real product.
2. The aerial model is not released, so demos must use `operator_manual` or `full_field` (the UI says so verbatim).
3. Keep demo fields small (≤ a few ha) because of QA-06.
4. Do not suspend an operator during a demo flight (QA-02).

**Real field use: NO-GO.** Blocking reasons:
- **Regulatory (§A.2, §J.1):** no legal/agronomy review. Licence, RPC and UIN checks are manual. CIB&RC reporting format is unconfirmed (§J open question 1).
- **No verified treatment content.** Every real lookup returns the KVK message and no real order can be created.
- **Weather limits are placeholders** that have not been checked against the MoA&FW/CIB&RC SOP and product labels.
- **M5 SITL never run.** PX4 `DO_SET_ACTUATOR` and ArduPilot servo/relay execution are unverified in simulation and on hardware. No `.plan` has been opened in real QGroundControl.
- **QA-02 and QA-03 must be fixed:** a stuck in-flight order with no flight record, and falsifiable regulatory logs. QA-06 should be fixed before field sizes above ~20 ha.
- Video aggregation and the aerial model are unvalidated on real field data (§J.5, §J.8). Open-Meteo free-tier and OSM tile terms, and the single-process rate limiter and sweeper (§J.3, §J.4, §J.9), need production decisions.
