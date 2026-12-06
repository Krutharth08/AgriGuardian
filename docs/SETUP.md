# AgriGuardian — local setup and verification

This is the single place for running AgriGuardian locally. Commands are run from the repository root (`C:\Users\Krutharth's PC\AgriGuardian` on the development machine).

## 1. Requirements

- Python 3.13 or 3.14 in a project-local virtual environment (`.venv`).
- PostgreSQL 14+ with the PostGIS extension installed on the server (the migration runs `CREATE EXTENSION IF NOT EXISTS postgis`, so the database user needs permission to create extensions, or a DBA must enable PostGIS once).
- A Supabase project (email/password, optionally Google OAuth and SMS OTP).
- The existing model checkpoints (not in Git):
  - `models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth`
  - `models/vision/v2_1/D/convnext_tiny/best.pth`

## 2. Install (PowerShell)

```powershell
python -m venv .venv            # only if .venv does not exist yet
.\.venv\Scripts\Activate.ps1
# PyTorch first, from the index matching your CUDA build (the existing .venv uses +cu132), or the CPU index:
pip install torch==2.14.1 torchvision==0.29.1 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
pip install -r requirements-dev.txt   # tests and training tools (optional)
```

## 3. Configure

Copy `.env.example` to `.env` and fill in:

| Variable | Required | Purpose |
|---|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB` | yes | Database connection (the API will not start without user and password). |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY` | yes for sign-in | The API verifies every bearer token at `SUPABASE_URL/auth/v1/user`. Without them every protected route returns 503. Use the public anon/publishable key, never the service-role key. |
| `WEATHER_PROVIDER`/`WEATHER_API_KEY` | no | Leave empty: field forecasts and weather alerts use Open-Meteo (free, no key). Any value other than `open-meteo` makes `/weather/fields/{id}` report `provider_adapter_unavailable`. |
| `SATELLITE_PROVIDER`/`SATELLITE_API_KEY` | no | Reserved. No provider adapter exists yet, so the satellite route reports `not_configured` or `provider_adapter_unavailable` and returns no readings. |
| `DATA_GOV_IN_API_KEY` | no | Free data.gov.in key for Agmarknet mandi prices in season estimates (sign in at data.gov.in → My Account → API key). Without it, estimates use the MSP table and say so. |
| `AGRIGUARDIAN_*` | no | Optional overrides listed in `.env.example` (CORS origins, checkpoint paths, abstention thresholds, upload directory, stale-job timeout). These are read from the process environment. |

Set the same Supabase URL and public key in `frontend/config.js` (`apiBaseUrl`, `supabaseUrl`, `supabaseAnonKey`). In Supabase, add `http://127.0.0.1:4173/**` to the redirect URL allow list. See `docs/supabase-auth-setup.md` for provider details.

**Admin access:** there is no self-service admin role. After a user has signed in once (which creates their row), an operator promotes them in SQL:

```sql
UPDATE users SET role = 'admin' WHERE email = 'person@example.org';
```

## 4. Database

```powershell
python -m alembic upgrade head
```

Migrations are linear and every one has a downgrade. Upgrades only add tables/columns/indexes or seed catalog rows. Do not run `alembic downgrade` on a database with real records: downgrading removes the corresponding columns/tables.

## 5. Run

Quickest path: check everything, migrate, and start API, worker and frontend in their own windows:

```powershell
.\.venv\Scripts\python.exe scripts\preflight.py --models   # read-only checklist; never prints secrets
powershell -ExecutionPolicy Bypass -File scripts\start_local.ps1
```

Or start each part manually:


Terminal 1 — API (loads both models once at startup; CUDA is used when available):

```powershell
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Terminal 2 — frontend:

```powershell
python -m http.server 4173 --directory frontend
```

Optional terminal 3 — job worker. The API runs each analysis right after the upload request; the worker additionally picks up jobs left `QUEUED` by an API restart and requeues/fails jobs stuck in `RUNNING`:

```powershell
python scripts/workers/run_job_worker.py
```

Open `http://127.0.0.1:4173/`. Check `http://127.0.0.1:8000/api/v1/health/ready` (503 until the database and both models are ready) and `http://127.0.0.1:8000/docs`.

## 6. Tests

Fast checks (no database, no server):

```powershell
python -m pytest tests -q
```

Database API checks against a **disposable** PostGIS database (the test refuses to run unless the database name contains `test`; it runs migrations and inserts test users and records):

```powershell
$env:POSTGRES_DB = "agriguardian_test"; $env:AGRIGUARDIAN_DB_TESTS = "1"
python -m pytest tests/test_api_hardening.py -q
```

Migration round trip on another disposable database (it downgrades to base, which empties it):

```powershell
$env:AGRIGUARDIAN_MIGRATION_TEST_DB = "agriguardian_migration_test"
python -m pytest tests/test_migrations.py -q
```

Live server checks (start the API and frontend first). Three of these need a real Supabase session and are skipped otherwise; sign in through the app, then copy the access token from the browser's `localStorage["agriguardian.auth.session"]` into your own shell (never commit it or paste it into chat):

```powershell
$env:AGRIGUARDIAN_TEST_ACCESS_TOKEN = "<your access token>"
python -m pytest tests/test_live_ai_inference.py -q
```

Frontend API-client checks (Node 20+):

```powershell
node --test tests/frontend/api_client.test.mjs
```

`tests/test_api_hardening.py` replaces only the Supabase token lookup with fixed test users; it does not prove real Supabase sign-in. Only the token-gated cases in `tests/test_live_ai_inference.py` exercise a real Supabase session end to end.

## 7. Model versions

Production uses the V2 Health Gate and the V2.1 D condition classifier. A fine-tuned v3 condition classifier trained with extra CC BY 4.0 data is available as an opt-in (`AGRIGUARDIAN_CONDITION_CHECKPOINT=models/vision/v3_finetuned/condition_classifier/best.pth`); results, the reason it is not the default, and data attribution are in `docs/ml/v3_results.md`. The version shown in results and on the admin page is read from each checkpoint.

The optional **Crop Validator** (`scripts/v3/train_crop_validator.py`) identifies the crop in a photo and flags a confident mismatch with the selected crop cycle. It loads only if its `evaluation.json` says it met the pre-registered bar (field-photo test accuracy ≥ 85% and Macro F1 ≥ 75%); otherwise analyses run without a crop check. It never blocks an analysis.

Planned models that cannot be trained from the available labelled data are shown on the admin page as `BLOCKED_NO_DATA` with the data each needs. To grow the training data from real use, export admin-reviewed feedback (only CONFIRMED/CORRECTED reviews; requires that users consented to training use):

```powershell
.\.venv\Scripts\python.exe scripts\export_reviewed_feedback.py --users-consented
```

## 8. What is intentionally not available

- **Weather and satellite data.** No provider adapter is implemented; the API never returns placeholder readings.
- **Training jobs** from the admin page. `/api/v1/admin/training` reports `not_configured`.
- **Verified accuracy and drift monitoring.** These need reviewed production labels and a reference baseline; the admin page says so. The offline test metrics shown there come from the checked-in evaluation files and are labelled as such.
- **Calibrated confidence.** Scores are raw softmax values. A result below the configured threshold is shown as an abstention, never as a diagnosis.
- **Optional NVIDIA text assistant.** Not implemented, because no existing screen or document asks for text explanations. If added later, keep it server-side, read `NVIDIA_API_KEY` from the environment, create the client with `OpenAI(base_url="https://integrate.api.nvidia.com/v1", api_key=os.environ["NVIDIA_API_KEY"])`, add `openai` to `requirements.txt`, return "not configured" when the key is absent, and send only the persisted classifier output (labels, scores, abstention flag), never images or personal data. It must never replace the local image models.

## 9. Drone spraying feature (simulation only)

Specification: `docs/drone/PRODUCT_SPEC.md`. Backend notes and deviations: `docs/drone/BACKEND_NOTES.md`.

1. Install the extra API dependencies (already in `requirements.txt`): `av`, `shapely`, `numpy`, `pywebpush`, `jsonschema`.
2. Migrate: `alembic upgrade head` (adds migration `d5a2c8f4b911`; `alembic downgrade c3f8a1d6e2b7` removes it).
3. Run the drone worker next to the existing job worker. It runs video analyses and spot maps and enforces order timeouts (offer expiry, auto-close, reminders):

```powershell
python scripts/drone/run_drone_worker.py
```

4. Optional Web Push: `python scripts/drone/generate_vapid_keys.py` prints `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT`. Set them in the API process environment only (never in a committed file). Push is off when they are missing; in-app notifications always work.
5. Roles: users register a store (`POST /api/v1/stores/register`) or an operator profile (`POST /api/v1/operators/register`); an admin approves them at `/api/v1/admin/drone/...` after checking the licence/RPC/UIN documents manually.
6. Treatments: the knowledge base in `data/treatments/` ships with **no verified entries**, so every treatment lookup shows "No verified recommendation — contact your local KVK/agriculture officer." and no order can be created until a qualified reviewer verifies entries (see `data/treatments/README.md`).
7. Flight software is tested only in simulation: see `docs/drone/SITL.md`. The app never connects to, arms or starts a vehicle.

Drone tests (part of the normal suite; the API ones need the disposable test DB described above):

```powershell
python -m pytest tests -q -k drone
```

## Farm planning: weather alerts, crop records, season estimates

Spec: `docs/farm_planning/SPEC.md`; API shapes: `docs/farm_planning/BACKEND_NOTES.md`.

- **Weather alerts** run inside the drone worker (`scripts/drone/run_drone_worker.py`), every
  `AGRIGUARDIAN_WEATHER_ALERT_INTERVAL_MIN` minutes (default 180), one Open-Meteo call per 0.05° grid cell
  (at most `AGRIGUARDIAN_WEATHER_MAX_CALLS_PER_CYCLE`, default 400). A field needs a boundary or its own
  latitude/longitude. Users switch alerts off with `PATCH /api/v1/users/me/preferences`. Start the worker with
  `--no-weather-alerts` to disable the job.
- **Rain thresholds** are IMD's categories (verified 2026-12-03 in the legend of IMD press release
  https://internal.imd.gov.in/press_release/20240816_pr_3159.pdf). Wind/heat/cold limits are product defaults.
- **Prices**: set `DATA_GOV_IN_API_KEY` for Agmarknet mandi prices (cached 24 h in `market_price_cache`). MSP
  fallback: `data/reference/msp.csv` (PIB releases for KMS 2026-27, RMS 2026-27, RMS 2027-28).
- **Yield reference**: `data/reference/yields.csv` currently has **all-India** rows only (Agricultural Statistics at
  a Glance 2021, 2016-17 to 2020-21). To add district and state rows from DES Area-Production-Yield data:

  ```powershell
  # Export "Crop Wise Area Production Yield" as CSV from https://data.desagri.gov.in/website/crops-apy-report-web
  .\.venv\Scripts\python.exe scripts\reference\build_yield_reference.py --apy-csv C:\data\apy.csv
  # or try the India Data Portal mirror of the same DES table (about 64 MB):
  .\.venv\Scripts\python.exe scripts\reference\build_yield_reference.py --download-apy
  ```
  The API reads the file at each request (cached by modification time); no restart needed.

## Cloud preview (Vercel)

Deployment to Vercel (Supabase database, Vercel Blob uploads, scheduled job runs) is described in `docs/deploy/VERCEL.md`. It is opt-in through environment variables; nothing above changes.
