# Drone spraying: frontend notes

Author: frontend agent · 2026-12-02 · Contract: `docs/drone/PRODUCT_SPEC.md` (§B, §C, §E, §H, §I). No `BACKEND_NOTES.md` existed when this was written; the request and response shapes below were checked against `backend/app/schemas/drone.py` and the route modules as they were on 2026-12-02.

## What was built

| Route | Who | Screen |
|---|---|---|
| `#video`, `#video/<analysisId>` | any signed-in user | Video upload (client pre-checks: MP4/MOV/WEBM, ≤ 50 MB, 2–30 s read from `<video>` metadata), upload progress (XHR), job polling, an honest result (abstained, frame counts, "heuristic not yet validated on videos"). |
| `#treatment/<analysisId>` | analysis owner | `GET /treatments/lookup`. Verified: chemical cards (active ingredient, formulation, CIB&RC no., label dose **range** + the operator sentence, PHI only if present, drone-approval evidence, https-only source links), non-chemical steps, safety list. Anything else: exactly "No verified recommendation — contact your local KVK/agriculture officer." Approval form with both acknowledgements, search radius and a confirm dialog → `POST /orders`. |
| `#orders`, `#orders/<id>`, `#orders/<id>/mission/<missionId>` | farmer | Order list, order detail with progress stepper (incl. NO_STORE_AVAILABLE / NO_OPERATOR_AVAILABLE / CANCELLED), status history from `/timeline`, retry with radius ≤ 100 km, cancel with reason (CHEMICAL_LOADED warning), feedback after completion, read-only mission map with the spray-mode banner. |
| `#store`, `#store/order/<id>` | store | Registration/profile (Leaflet location picker + lat/lon + "use my location"), verification state, stock list from `/treatments/products?approved_for_drone=true`, offer inbox (only district, rounded distance, area, product, estimated quantity, expiry), accept/decline, accepted orders, confirm-loaded form (batch, quantity, unit, dates, explicit confirmation). |
| `#operator`, `#operator/order/<id>`, `#operator/mission/<id>` | operator | Registration/profile, drones (UIN, autopilot, tank, swath, actuator, optional camera), offers with drone choice, assigned orders, survey/spray mission generation, mission page (below), mission-log CSV export. |
| `#partner` | farmer without a store/operator profile | Choice between store and operator registration, plus the regulatory note from §A.2. |
| `#admin-drone`, `#admin-drone/order/<id>`, `#admin-drone/mission/<id>` | admin | Verification queue (store/operator/drone × PENDING/VERIFIED/REJECTED) showing all submitted fields, decision form (APPROVE needs `document_checked` and a note ≥ 10 characters), orders by status, all-operators CSV export, note that KB entries have no in-app review (§J.2). |

Mission page (operator): spray-mode banner (server `fallback_notice` verbatim), plan summary and planner notes, Leaflet map (field boundary, geofence, flight path, spray-on segments, spot-map cells coloured by probability with grey/dashed "no data"), plan review → tick "I reviewed" → approve bound to the plan hash, `.plan` + metadata download only when §E.7 allows it, survey image upload in batches of 50, spot-map request and auto-refresh, cell selection and save (also for `model_unavailable` empty grids), "check weather" (not recorded), preflight checklist (all §E.9 items, spray-only items hidden for surveys, record button disabled until all are ticked), PASS/BLOCKED result with reasons, weather values and the "configured limits are placeholders" warning, take-off button only when `startGate` passes, flight log (completed or aborted, simulation vs real chosen explicitly, area ≤ planned × 1.05, optional telemetry), mark reported.

Other wiring: nav entries per role (`droneNavVisibility`), hash routes with parameters (`#view/param/...`) in `app.js::navigate`, "Treatment options" buttons on completed, non-abstained analyses (history list and the photo result), Web Push opt-in button (only shown when `GET /push/vapid-public-key` says `enabled`), `frontend/sw.js` (push + notification click only; no fetch handler, no caching), Leaflet 1.9.4 vendored in `frontend/vendor/leaflet/` (see `VERSION.txt`), `tileUrl`/`tileAttribution` in `config.js`.

## Change requests for the backend (blocking or important)

1. **Blocking for the store load:** `OrderView.drone` is `{"uin","make_model"}` without an id, but `POST /orders/{id}/load` requires `drone_id`. The store has no other way to learn it. Please add `"id"` to `order_view()["drone"]` (it is not sensitive: the store must confirm against that drone anyway). Until then the load form shows "The server did not provide the assigned drone, so the load cannot be confirmed yet." and sends nothing. The frontend already reads `order.drone.id` (or `order.drone_id`).
2. **CORS headers:** `X-Plan-SHA256` and `Content-Disposition` are not in `expose_headers`, so a browser on another origin cannot read them. The approval still binds to the hash: the frontend sends `MissionView.plan_sha256` from the record it reviewed, and the server rejects a mismatch with 409 `plan_hash_mismatch`. If the header is exposed (`expose_headers=["X-Plan-SHA256", "Content-Disposition", "X-Request-ID"]`), the client also checks that the reviewed plan's header equals the mission hash before sending. Without `Content-Disposition`, downloads use `agriguardian-<mission8>.plan`, `agriguardian-<mission8>.plan.meta.json` and `mission-logs.csv`.
3. **Survey → spot map link:** `MissionView` has `spot_map_id` only for spray missions. There is no endpoint to find the spot map of a survey mission. The frontend remembers the `spot_map_id` returned by `POST /missions/{id}/spot-map` in `localStorage` (key `agriguardian.drone.<userId>.spotmaps`, ids only). On another device the operator cannot see or select that map. Suggest adding `latest_spot_map_id` to the survey `MissionView` (the frontend already reads `spot_map_id` and `latest_spot_map_id`).
4. **Latest preflight and mission log ids:** there is no GET for a mission's latest preflight or its log. The frontend keeps the last preflight response in `sessionStorage` and the log id in `localStorage` (ids and results only). The take-off button therefore needs the PASS to have been recorded in this browser session; "mark reported" needs the log to have been submitted from this device. Suggest `latest_preflight` and `mission_log_id` in `MissionView` (already read if present: `mission_log_id`, `log.id`, `mission_log.id`).

## API contract assumptions

- Hash routes and the push `url` (`/#orders/<id>`) are resolved against the app's scope.
- `allowed_actions` names: `cancel`, `retry_matching`, `feedback`, `load`, `generate_survey`, `generate_spray` (as in `orders.py`). When the array is present it decides which actions are shown (plus the viewing context); §C.2 status rules are used only when it is absent.
- `GET /orders` returns the union of own orders and served orders; each item's `viewer_roles` decides whether it opens in the farmer, store, operator or admin view (`orderContext`).
- No store/operator profile = `404` or `403 {"code":"role_required"}` from `/stores/me` and `/operators/me`.
- Validation mirrors `schemas/drone.py`: phone `^\+?[0-9][0-9 -]{4,30}$`, address ≤ 1000, cancel reason ≤ 1000, log notes ≤ 4000, PX4 ↔ actuator output 1–4, ArduPilot ↔ servo (ch 1–16, PWM 800–2200) or relay 0–15, camera 64–20000 px, overlaps < 0.95, min segment ≤ 50 m. The server stays authoritative and its error text is shown.
- `POST /orders/{id}/load` is sent with `expected_version = order.version` (optional field in `ChemicalLoadCreate`).
- Flight log with a telemetry file is sent as multipart (the backend's `_parse_log_request`); without a file as JSON. An abort without telemetry uses `POST /missions/{id}/abort` (no `outcome` key, because `AbortRequest` forbids extra fields).
- `datetime-local` inputs are converted to ISO strings with `Z` (the API requires a timezone).
- Video results: `frame_summary.media.frames_sampled` (also accepts `frame_summary.frames_sampled`, as written in V1).
- Preflight checklist: only the items that apply to the mission type are sent (spray-only items are not sent for surveys).

## Security and privacy choices

- All server text is set with `textContent`; there is no `innerHTML`, `insertAdjacentHTML` or `eval` in `frontend/drone/*` (tested). Leaflet tooltips get DOM nodes. Source links are rendered as links only for `https:` URLs, with `rel="noopener noreferrer nofollow"`.
- Offers render only the allowed keys; nothing is dumped from the JSON. The admin queue shows all submitted fields (allowed for admins), as text.
- Locally stored data: ids only (spot map, log, push subscription) and the last preflight result, scoped by user id. Nothing with names, phones or coordinates.
- The service worker opens only same-scope hash routes; any other `url` in a push payload falls back to the app root.
- OSM tiles: no prefetch, no bulk download, no caching (the service worker has no fetch handler). Production must switch `tileUrl` to a permitted provider (§J.4).

## Tests

- `tests/frontend/drone_logic.test.mjs`: status labels and tones, stepper states for every §C.2 state, actions per context, the exact KVK text, dose ranges, https-only links, video limits, abstained video result, plan-hash binding of the approve request, `.plan` and take-off gates, spray-mode banner, cell colours and selection, checklist, role-based nav, all form validators, order routing by `viewer_roles`.
- `tests/frontend/drone_api.test.mjs`: every new request path/method/body against §E, multipart uploads, machine error codes, raw responses and safe download names.
- `tests/frontend/drone_ui_contract.test.mjs`: i18n coverage of every key used, no HTML sinks, `index.html` wiring and no CDN, vendored Leaflet and its licence, OSM attribution and configurable tiles, VAPID key decoding, and the service worker in a VM (push display, URL sanitising, notification click).

Run: `node --test tests/frontend/*.test.mjs` (Node 22 no longer accepts a bare directory, so `node --test tests/frontend/` fails with "Cannot find module" even for the pre-existing test; use the glob).
