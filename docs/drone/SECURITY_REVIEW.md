# Drone precision-spraying: security review

Reviewed on 2026-12-03 against `docs/drone/PRODUCT_SPEC.md` §I (security requirements and threat list), `FRONTEND_NOTES.md` and `ML_NOTES.md`.

**Scope.** The routes in `backend/app/api/v1/{video_analyses,treatments,orders,stores,operators,admin_drone,missions,push}.py`. The services in `backend/app/services/{orders,store_matching,mission_planner,spot_map,weather,push,treatment_kb,drone_jobs,csv_export,video_analysis,aerial_inference}.py`. Also `backend/app/core/*`, `backend/app/main.py`, `backend/app/schemas/drone.py`, `database/models/drone.py`, migration `d5a2c8f4b911`, `scripts/drone/*`, `frontend/drone/*.js`, `frontend/sw.js`, and the drone hooks in `frontend/app.js` and `frontend/api.js`.

**Method.** I read the code and checked it against every §I item. I wrote regression tests in `tests/test_security_drone_api.py` (PostGIS database) and `tests/test_security_drone_unit.py` (no database). Each test either proves a fix or pins down an existing control.

**Overall result.** I found no Critical issues. The authorisation model is sound:
- every route has an auth dependency;
- object access goes through scoped queries and returns 404;
- redaction before acceptance is correct;
- plan hashes are bound to approval;
- the three gates are re-checked under a row lock;
- offers are locked with `FOR UPDATE` and protected by partial unique indexes;
- SQL is parameterised;
- the push allow-list is correct;
- CSV cells are escaped;
- the frontend writes server data only with `textContent`.

Most findings are about availability (DoS) and defence in depth. One High and every Medium finding is fixed. One Medium finding (S-16, no wall-clock budget on spot-map jobs) is not fixed and is listed with the Low findings in "What remains".

Line numbers refer to the code after the fixes.

## Findings

| ID | Severity | File:line | Issue | Exploit scenario | Fix | Status |
|---|---|---|---|---|---|---|
| S-05 | **High** | `api/v1/video_analyses.py:126`, `services/video_analysis.py:106,206` | The API parsed every untrusted video upload with FFmpeg (`av.open` + `find_stream_info`, which decodes some frames), **synchronously inside an `async` route**. There was no time bound and FFmpeg chose the demuxer itself. | Any signed-in user uploads a crafted ≤ 50 MB MP4/WebM that is slow to demux or probe. The probe blocks the single event loop, so every user's request stalls while it runs. The upload limit of 10 per hour per account does not stop several accounts. Auto-probing also lets FFmpeg pick an unexpected demuxer for crafted bytes. | The probe now runs in the threadpool with `asyncio.wait_for(…, 20 s)` and returns 415 on timeout, so the event loop is never blocked. The demuxer is forced from the sniffed magic bytes (`mov` for MP4/MOV, `matroska` for WebM), both in the API probe and in the worker decode. | **Fixed**, with a residual: a timed-out probe thread keeps running until FFmpeg returns. Recommended: run the probe in a subprocess with `RLIMIT_AS`/`RLIMIT_CPU` and kill it on timeout. |
| S-04 | Medium | `core/body_limit.py` (new), `main.py:107`; routes `missions.py:420,685`, `video_analyses.py` | Starlette spools every multipart file part to a temporary file **before** the route runs, and it has no per-file limit. The 50 MB, 25 MB and 200 MB checks ran only after the whole body was on disk. | A signed-in user (video) or any verified operator (survey images, telemetry) streams many GB in one request and fills the temporary disk or upload volume. | A pure ASGI middleware caps the whole body per route: video at `AGRIGUARDIAN_VIDEO_MAX_MB` + 1 MB, survey images at 50 × 25 MB + 2 MB, mission log at 200 MB + 1 MB. A `Content-Length` above the cap gets 413 before any byte is read. A chunked body is counted while it streams and aborted with 413 `too_large`. The middleware sits inside CORS, so the 413 is readable by the browser. | **Fixed** |
| S-07 | Medium | `missions.py:587,630` | The weather rate limit was keyed **per mission only**. Read-only viewers (`GET /missions/{id}/weather`) shared the quota with the operator's preflight. | The farmer (or a script with the farmer's token) calls `/weather` 30 times an hour. The operator's `POST /preflight` then gets 429 and the spray gate cannot pass. | Keyed per user and mission, as the "per user" wording in §I.5 says. | **Fixed** |
| S-09 | Medium | `missions.py:505` | `POST /missions/{id}/spot-map` had no limit. Each call queues an `AERIAL_SPOT_MAP` job that runs the model over up to 1000 images. | An operator floods the drone worker with jobs (worker DoS for every order). | Returns 409 `spot_map_in_progress` while a spot map of the survey is queued or running. The check runs under the order row lock. A new limit `spot_map` allows 10 per hour per user and mission. | **Fixed** |
| S-11 | Medium | `orders.py:252` (`max_field_ha`) | Field polygons have no size limit. Survey and spray planning and the spot grid scale with the field. With the model unavailable, the spot grid is built **inside the API request**. | Draw a huge boundary, order a treatment, then accept it with your own operator account (a farmer may be their own operator by design). `spot-map` then builds millions of cells and exhausts API memory. | Orders are refused with 422 `field_too_large` above `AGRIGUARDIAN_DRONE_MAX_FIELD_HA` (default 200 ha; added to `.env.example`). S-14 stops the boundary being enlarged later. | **Fixed** |
| S-14 | Medium | `api/v1/fields.py:110-117` | The field boundary could be changed while a drone order was open. | After a store or operator accepts (or after a plan is approved), the farmer moves or enlarges the boundary. New plans, the survey-image geofence check and the store's centroid then silently use a polygon nobody accepted. This also bypasses the S-11 cap. | `PATCH /fields/{id}` with `boundary` returns 409 `open_drone_order` while a non-terminal order exists for the field. Other edits (name, archive) still work. Cancel or close the order first. | **Fixed** |
| S-08 | Medium | `operators.py:114` | Drone registration had no limit, and each registration notifies **every admin**. | A pending operator scripts thousands of drones and spams admin notifications and push. | New limit `drone_registration`: 20 per day per user. | **Fixed** |
| S-10 | Low | `missions.py:605` (`server_checks`) | `start` and preflight did not re-check that the stored plan still hashes to `approved_plan_sha256`. Only the download did. | A stored plan changed after approval (DB edit or a future bug) could still be marked as flying. | `server_checks` adds "stored plan does not match its approved SHA-256". Preflight is then BLOCKED and start returns 409. | **Fixed** |
| S-06 | Low | `orders.py:263-275` | `transition()` flushes the new order inside `create_order` *before* the `try/except IntegrityError`. A concurrent duplicate order therefore raised a 500, not 409. | Two clicks or tabs create the same order. One gets a 500 (no duplicate is created). | The flush and its audit row are inside the `try`, so the race answers 409 `open_order_exists`. | **Fixed** |
| S-13 | Low | `orders.py:96`, `missions.py:103,116,552`, `orders.py:422` | Several handlers took `SELECT … FOR UPDATE` (and the lazy offer expiry) on the order **before** checking scope. | Any signed-in user, or any verified operator or store, could lock or touch other people's orders by id: contention, and a small timing oracle. | Scope is checked with a plain select first. Only in-scope callers lock. Results are unchanged (still 404). | **Fixed** |
| S-12 | Low | `main.py:74` | No `X-Content-Type-Options` header on downloads (`.plan` JSON, CSV). | Old browsers could content-sniff a download as HTML. | `X-Content-Type-Options: nosniff` is set on every response. | **Fixed** |
| S-15 | Low | `scripts/drone/sitl_run_mission.py:51` | The SITL runner checked `approved_at` and the hash only. A superseded, completed or aborted plan keeps `approved_at`. | An old approved `.plan` with its meta could be flown in SITL after it was superseded. | Refuses when `meta.status` is present and not `APPROVED` or `IN_FLIGHT`. Older meta files without `status` are still accepted. | **Fixed** |
| S-16 | Medium | `services/drone_jobs.py:228` | Spot-map jobs have no wall-clock budget. Video jobs use a thread budget that cannot kill the decode (`drone_jobs.py:138`). | A large survey (1000 images) or a pathological video keeps a worker thread busy, and timed-out decodes pile up. | Recommended: run jobs in a subprocess with a timeout and resource limits. S-09 and the per-mission image cap reduce exposure. | Open (worker architecture change) |
| S-17 | Low | `orders.py:156` | After **cancellation**, the store is redacted again (as the spec says). The assigned **operator** still sees the boundary, the farmer's phone and the village. | A cancelled operator keeps reading the farmer's contact details. | Spec §I.3 only requires re-hiding for the store, and changing the operator view is a contract change, so it was left as is. Recommended: apply the store redaction to non-farmer, non-admin viewers of CANCELLED orders. | Open (product decision) |
| S-18 | Low | `stores.py:26`, `operators.py:26` | `business_name`, `contact_phone`, `full_name` and the store `address` can change after verification without re-verification. | A verified store renames itself to look like another business. | Recommended: add `business_name` (and the operator's `full_name`) to the re-verification fields. Left as is because the spec lists only licence and RPC fields plus location. | Open (spec) |
| S-19 | Low | `stores.py:49`, `push.py:39-46`, `stores.py:71` | Check-then-insert races: (a) two concurrent registrations can create **both** a store and an operator profile for one user, because there are unique constraints per table but not across tables; (b) a duplicate push endpoint or registration race raises IntegrityError, which becomes a 500. | Needs deliberate concurrent requests. Integrity is otherwise kept. | Recommended: lock the `users` row (`SELECT … FOR UPDATE`) in `ensure_can_register`, and map IntegrityError to 409. | Open |
| S-20 | Low | `missions.py:426` | The 1000-images-per-mission cap is checked without a lock, so concurrent uploads can exceed it slightly. | Two parallel uploads near the cap. | Accepted (bounded by 50 per request and the rate limit). | Accepted |
| S-21 | Low | `missions.py:889` | The operator CSV export allows `verified=False`, so a suspended or rejected operator can still export their own past logs (village and 4-dp field coordinates). | A suspended operator keeps exporting farmer locations from their history. | Probably intended, since operators must report their own flights. Confirm with the owner. | Accepted (confirm) |
| S-22 | Low | `push.py:39` | `409 endpoint_in_use` shows that a push endpoint belongs to another account. | Needs the other browser's secret endpoint URL first. | Accepted. | Accepted |
| S-23 | Low | `treatments.py:65` | Every lookup writes an audit row and is not rate-limited. | Audit-table growth by a scripted user. | Recommended: add a lookup limit (for example 120 per hour). | Open |
| S-24 | Info | `services/aerial_inference.py:250` (also existing `ai_inference.py`) | `torch.load(..., weights_only=False)` unpickles the checkpoint. It is gated by a SHA-256 match with `evaluation.json` in the same directory. | Anyone who can write the model directory can run code in the API and worker, but such a person already controls the host. | Recommended: `weights_only=True` once the checkpoint format is confirmed to hold only tensors and primitives. | Accepted |
| S-25 | Info | `frontend/index.html` | No Content-Security-Policy, and the Leaflet attribution in `config.js` is HTML. Both are pre-existing and deploy-controlled. The drone code itself writes server data only with `textContent`. Leaflet tooltips get DOM nodes, source links are https-only with `rel="noopener noreferrer nofollow"`, the download file name is sanitised, and the service worker opens only in-scope hash routes and has no fetch handler. | Defence in depth against a future XSS. | Recommended: a CSP header at the static host (`default-src 'self'; img-src 'self' https://tile.openstreetmap.org data:; connect-src <api> https://*.supabase.co`). | Open (deployment) |
| S-26 | Info | `core/rate_limit.py` | The rate limiter is in-process (spec §I.5 known limit). | With several API processes, the limits multiply. | Document. Use Redis if the API is scaled out. | Accepted |

### Checked and found sound (with tests)
- **Authentication.** Every new route depends on exactly one of `get_current_user`, `require_store`, `require_operator` or `require_admin`.
- **IDOR.** Orders, timelines, missions, `.plan`/meta/download, spot maps (GET and PUT), survey-image upload, mission logs, mark-reported, CSV scope, offers (cross-store, store↔operator offer-id swap), drones (PATCH, accept with a foreign or unverified drone, load with the wrong drone), push subscriptions and admin routes all return 404 or 403 for other accounts. Covered by `tests/test_drone_api.py::test_idor_other_accounts_get_404` plus `test_security_drone_api.py::test_idor_cross_account_objects` and `test_operator_cannot_accept_with_unverified_or_foreign_drone`.
- **Location and PII minimisation.** Offers contain only the district, distance rounded to 1 km, area, product and estimated quantity. The store sees the centroid (4 dp), village and farmer name, never the phone or boundary, and loses them again on cancel. The operator gets the boundary and the phone after acceptance. Push and notification texts are generic. Open-Meteo receives coordinates rounded to 2 dp. Audit details contain no phone numbers or coordinates.
- **State machine.** Every transition goes through `transition()` with role checks. The tests check:
  - a DRAFT mission cannot PASS preflight, start or download;
  - there is no load before approval;
  - there is no PASS, start or download without a load;
  - a double approve is refused;
  - farmers and stores cannot approve or start;
  - a suspended drone blocks the preflight;
  - the approval hash must match (`plan_hash_mismatch`);
  - a superseded mission and a stale or foreign preflight are rejected (existing tests).

  Covered by `test_gate_bypass_attempts` and S-10.
- **Mass assignment.** Every request schema is `extra="forbid"`, so `verification_status`, `verified_by`, `suspended_at`, `user_id`, `operator_id` and `status` are refused with 422 (`test_mass_assignment_of_verification_fields_is_rejected`). `role` is not in `UserUpdate`. Mission log snapshots come from the database.
- **SQL.** Every `text()` statement uses bound parameters. Filters go through the ORM.
- **Uploads.**
  - Video: magic-byte sniffing, not the file extension; a `<uuid>.<ext>` file name; never served; decoded only in the worker with at most 16 frames.
  - Survey images: Pillow format check (JPEG), 25 MB and 60 MP checked before any decode, decompression-bomb errors caught, EXIF GPS within 100 m of the field, SHA-256 de-duplication, never served.
  - Telemetry: extension allow-list, server-generated name, never parsed.
  - Paths: every stored path is checked with `relative_to(upload_root)`.
- **CSV.** All cells are quoted; `= + - @ \t \r` prefixes get `'`; the file is UTF-8 with a BOM; the download is an attachment with a fixed name.
- **SSRF.** Push endpoints must be `https` on port 443 with no userinfo, and the host must equal or end with `.`+ an allow-listed suffix. Sends time out after 5 s and do not follow redirects (`max_redirects=0`). The weather host comes from configuration only, with `follow_redirects=False`.
- **Secrets.** The VAPID keys are read from the environment only and never logged. `generate_vapid_keys.py` prints to stdout. `.env.example` has placeholders only. No `.env` file was created.
- **Errors.** The 500 handler returns a generic message with a request id. Job failures show a generic reason; exception text stays in the logs or `analyses.error`, which the API does not return.
- **CORS.** An explicit origin list from `AGRIGUARDIAN_CORS_ORIGINS`, `allow_credentials=False` (bearer tokens), and only the needed headers exposed.
- **Concurrency.** Offer accept and decline, load, start, log, abort, approve, selection and spot-map requests lock the order with `FOR UPDATE` and re-check the status. There are partial unique indexes for one open offer per party and one open order per field and product, and unique rows for the load, log and feedback.

## Contract changes (for QA and the frontend)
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

## STRIDE summary
| Category | Main threats | Controls (after this review) | Residual |
|---|---|---|---|
| **Spoofing** | Fake store or operator; forged licence or RPC; token theft | Supabase bearer tokens are checked server-side on every request. Capability comes from the verified profile, not `users.role`. Admin verification needs `document_checked` and a note. Licence and RPC edits trigger re-verification. Expiry dates are enforced. | Name and phone edits skip re-verification (S-18). Manual document checks are only as good as the admin. |
| **Tampering** | Plan changed after approval; client-forged log snapshots; mass assignment; boundary moved under an order | SHA-256 binding at approval, re-checked at preflight, start and download, and by the SITL runner. Snapshots come from the database. `extra="forbid"`. Boundary locked while an order is open (S-14). | No signed plans. Database administrators remain trusted. |
| **Repudiation** | "I never approved, loaded or flew this" | `write_audit` in the same transaction for every state change (order history, offers, load with batch, approvals with hash, preflight with result, logs, CSV export with row count). | Server-side push revocations (404 or 410) are not audited. |
| **Information disclosure** | Stores harvesting farmer locations; IDOR; PII in push, audit or CSV; SSRF | Redaction before acceptance, distance rounded to 1 km, scoped 404s, generic notifications, coordinates rounded to 2 dp for Open-Meteo, push host allow-list, no redirects, CSV escaping, no internal errors returned. | Operator view after cancel (S-17). Coarse triangulation by colluding stores is accepted (rate limits, audit). |
| **Denial of service** | Upload floods; parser hangs; job floods; huge fields; quota starvation | Body caps (S-04), probe off the event loop with a timeout and a forced demuxer (S-05), spot-map throttle (S-09), field cap (S-11), per-user weather quota (S-07), drone registration limit (S-08), per-route rate limits. | Worker jobs have no hard kill (S-16). The limiter is in-process (S-26). |
| **Elevation of privilege** | Role escalation; acting on others' orders; skipping a gate | `role` cannot be set by users. Admins cannot hold store or operator profiles. Profile-based guards. `transition()` checks the actor role. Three gates are enforced server-side under row locks. The app never talks to a vehicle. | Store and operator registration race (S-19). |

## Test evidence
- New tests: `tests/test_security_drone_api.py` (14 tests: S-04 to S-11, S-13, S-14, IDOR sweep, foreign or unverified drone, mass assignment, gate bypass) and `tests/test_security_drone_unit.py` (9 tests: chunked and declared body caps, cap wiring, forced demuxer, SITL status refusal, SSRF edge cases, CSV escaping, limit entries).
- Full suite after the fixes: `python3 -m pytest -q tests --ignore=tests/test_live_ai_inference.py` gave 183 passed (160 before the review plus 23 new). `node --test tests/frontend/*.test.mjs` gave 42 passed.
