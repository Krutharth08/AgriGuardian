> **Historical planning note (5 October 2026).** It describes the original demo-mode prototype and a proposed API plan. The demo mode it mentions has since been removed; see `docs/SETUP.md` for current setup and behaviour.

# AgriGuardian frontend ↔ backend/model integration plan

## Inspection snapshot — 5 October 2026

The AgriGuardian project currently has an empty `frontend/` directory and a small FastAPI backend. Its entry point is `backend/app/main.py`; it exposes `/`, `/health`, `/health/db`, and includes v1 routers. `backend/app/api/v1/farms.py` implements farm list/detail/create/update/delete at `/api/v1/farms`. `backend/app/api/v1/fields.py` implements field create/detail/update/delete and field listing at `/api/v1/farms/{farm_id}/fields`. Pydantic response schemas live in `backend/app/schemas/`. SQLAlchemy models in `database/models/` include Farm, Field, and CropCycle; database session/configuration are in `backend/app/database.py` and `database/`. No crop-cycle route, image inference route, frontend package manifest, model-serving contract, weather/satellite integration, or recommendation/history/report endpoints were found. The source checkout does not contain a Git repository, so changes are additive and should be backed up/versioned before future major edits.

## What was added

`frontend/index.html`, `frontend/styles.css`, and `frontend/app.js` form an original responsive investor-demo experience, borrowing only broad agricultural cues (deep greens, field patterns, calm editorial layout) from the supplied Agrios reference. No theme code or proprietary assets are used. `frontend/api.js` centralizes the current farm/field routes and planned inference route. Demo Mode is the default; example values, field geometry, weather, health indices, history, and recommendations are labelled illustrative. Image upload validates common image formats and 10 MB size, previews locally, and explicitly does not claim inference in Demo Mode. No model accuracy or diagnosis is claimed.

The public landing and demo sign-in pages were added, with a persistent language selector for English and the 22 Eighth Schedule languages. The main entry flow and primary navigation have localized strings in `frontend/i18n.js`; longer dashboard and agronomy descriptions currently fall back to English. Login remains a non-authenticating preview until a real identity endpoint and session flow are implemented. The Eighth Schedule is the defined supported set here; India has additional languages and varieties beyond this set.

## Backend and model work sequence for parallel development

1. **Stabilize existing resources:** keep FastAPI, SQLAlchemy, PostgreSQL and PostGIS. Publish the OpenAPI schema at `/docs`. Add `GET /api/v1/health/ready` that checks database and model availability independently. Add explicit CORS origins for the local frontend host; avoid wildcard origins with credentials.
2. **Finish farm context:** retain `GET/POST /api/v1/farms`, `GET/PATCH/DELETE /api/v1/farms/{farm_id}`, `POST /api/v1/fields`, `GET /api/v1/fields/{field_id}`, and `GET /api/v1/farms/{farm_id}/fields`. Add a farm summary endpoint or let the frontend aggregate farm and field lists. Add crop-cycle CRUD/list APIs using the existing `CropCycle` entity. Return ISO-8601 dates, UUIDs as strings, hectares as numbers, and nullable coordinates consistently.
3. **Define the inference boundary:** add `POST /api/v1/analyses` as multipart form data with `image` (required), `field_id` (optional UUID), `crop_cycle_id` (optional UUID), and `notes` (optional string). Enforce file MIME/size limits and return `202 Accepted` plus an `analysis_id` if inference is asynchronous, or `200 OK` for synchronous inference. Do not return HTTP success until the image is stored safely and an analysis record/job is durable.
4. **Normalize model output:** `GET /api/v1/analyses/{analysis_id}` returns `{id,status,created_at,field_id,crop_cycle_id,model:{name,version},result:{crop,condition,severity,confidence,uncertainty,regions?},evaluation:{dataset,metrics,updated_at}?}`. Keep `status` among `queued|processing|completed|failed|needs_review`. `confidence` is a probability only when calibrated; disclose class coverage and evaluation scope. Use `needs_review`/abstention when the image is out of scope or uncertainty is high. Keep recommendations distinguishable from predictions and include their source.
5. **Persist evidence:** store image/object reference, observation metadata, model version, normalized output, evaluation metadata, timestamps, and errors in PostgreSQL; store image bytes in object storage or a managed media store, not a database byte column. Link analysis to `field_id` and `crop_cycle_id`. Keep inference behind a service adapter so runtime implementation can change without changing the API.
6. **Add derived intelligence separately:** provide field health observations/time series, risk assessments, and recommendations as distinct resources. Example routes: `GET /api/v1/fields/{field_id}/health?from=&to=`, `GET /api/v1/fields/{field_id}/risk`, `GET /api/v1/fields/{field_id}/recommendations`, and `POST /api/v1/recommendations/{id}/feedback`. Include `source`, `generated_at`, `model_version` where applicable, confidence/uncertainty, and evidence references. Never relabel a demo index as AI.
7. **Integrate external data with provenance:** weather and satellite responses should identify provider, observation/forecast time, coverage and stale/missing state. Suggested routes: `GET /api/v1/farms/{farm_id}/weather` and `GET /api/v1/fields/{field_id}/imagery`. The frontend should show unavailable/stale data without inventing a fallback reading.
8. **Enable memory and reporting:** provide `GET /api/v1/farms/{farm_id}/timeline?cursor=&limit=` as a paginated feed of human observations, analyses, crop-cycle events and recommendations. Provide `GET /api/v1/farms/{farm_id}/reports/season?season_id=` returning a snapshot tied to source records and a generated timestamp. Do not silently include demo data in a live report.
9. **Connect incrementally:** run the frontend in Demo Mode first. When farm/field APIs are ready, set `?mode=live&api=http://127.0.0.1:8000`; implement live loading, empty, error and retry states for each resource. Then connect analysis polling and result provenance. Connect health, recommendations, weather, timeline and reports only as each route becomes available. Treat a missing optional route as “not connected yet,” not as a zero value.
10. **Investor demo readiness:** seed a clearly synthetic, internally consistent demo tenant; verify the full investor journey on one farm and field; check responsive layout, local image validation, backend-offline behavior, empty tenant behavior, and model-offline behavior. Investor-facing live claims must be traceable to evaluated model and data. Demo health values and recommendations remain illustrative until backed by real sources.
11. **Authentication and localization:** choose the authentication/session provider and expose sign-in, sign-out, session refresh and password recovery routes before making login real. Do not send or persist passwords in the static demo. Continue translating and reviewing dashboard, validation, toast and agronomy copy with native-language reviewers; keep language preference user-specific and verify right-to-left layouts for Urdu, Sindhi and Kashmiri. Add state/tribal languages based on deployment needs rather than implying the 22 scheduled languages cover every language spoken in India.

## Current frontend contract map

| Area | Current or planned contract | Status |
|---|---|---|
| API readiness | `GET /health`, `GET /health/db` | Exists |
| Farms | `/api/v1/farms` and `/{farm_id}` CRUD | Exists |
| Fields | `/api/v1/fields` and `/api/v1/farms/{farm_id}/fields` | Exists |
| Crop cycles | Existing ORM model, routes/schema absent | Needed |
| Image analysis | `POST /api/v1/analyses` + status/result route | Needed |
| Health/risk/recommendations | Field-level derived resources | Needed |
| Weather/satellite | Provider-stamped farm/field resources | Needed |
| Farm memory | Paginated farm timeline | Needed |
| Reports | Provenance-bearing season snapshot | Needed |

## Running locally

From the repository root, serve the static frontend with `python -m http.server 4173 --directory frontend`, then open `http://127.0.0.1:4173/`. Demo Mode is the default and needs no backend. To try the current API integration, open `http://127.0.0.1:4173/?mode=live&api=http://127.0.0.1:8000` after starting FastAPI and configuring CORS. The inference request is isolated in `frontend/api.js` so it can be aligned once the backend endpoint is implemented.
