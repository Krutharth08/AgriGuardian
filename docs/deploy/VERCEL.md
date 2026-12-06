# AgriGuardian on Vercel (preview)

Status on 2026-12-06: the code, configuration and Supabase schema are ready. No Vercel deployment exists
yet; section 8 lists the two owner actions that are still needed and why they could not be done from the
agent environment. Nothing here changes the local Windows workflow (`Start_AgriGuardian.bat`,
`scripts/start_local.ps1`, `docs/SETUP.md`): every cloud behaviour is switched on only by environment
variables that a local `.env` does not set.

## 1. Architecture

One Vercel project, one deployment, two [Services](https://vercel.com/docs/services) (beta on all plans),
configured in `vercel.json`:

| Service | Root | What it is |
|---|---|---|
| `web` | `frontend/` | The static frontend, served from the CDN. No build step. |
| `api` | repository root | The FastAPI app (`backend.app.main:app`) as one Python 3.13 Vercel Function (Fluid compute), CPU-only PyTorch, region `bom1` (Mumbai, next to the Supabase project in ap-south-1). |

Routing (top-level rewrites, evaluated in order): `/api/*`, `/health`, `/health/db`, `/docs`,
`/openapi.json` go to `api`; everything else goes to `web`. The frontend therefore calls the API on its own
origin: `frontend/config.js` uses `location.origin` on a deployment and keeps `http://127.0.0.1:8000` when the
page is served locally (localhost, 127.0.0.1, a file, or the local static-server ports 4173/5500). CORS is not
needed for same-origin calls.

| Concern | Local (unchanged) | Vercel |
|---|---|---|
| Database | `POSTGRES_*` in `.env` | `DATABASE_URL` = Supabase **transaction pooler** (port 6543). Prepared statements are turned off for that port (`prepare_threshold=None`) and the API uses `NullPool` (`database/session.py`). |
| Uploads | `uploads/` folder | Private **Vercel Blob** store (`AGRIGUARDIAN_STORAGE=blob`). Files are written to `/tmp` exactly as before (same path checks and size limits), copied to Blob, and fetched back by whichever instance runs the job (`backend/app/services/storage.py`). Blob objects are never exposed by URL. |
| Model checkpoints | `models/vision/...` on disk | Private Blob objects `models/vision/...` (`AGRIGUARDIAN_MODEL_SOURCE=blob`), downloaded once per instance to `/tmp` and loaded lazily on the first analysis or readiness check. Checkpoints are not in the deployment bundle. |
| Photo analysis job | API background task + `run_job_worker.py` | `wait_until` right after the upload, plus the scheduled job run as fallback |
| Video / spot-map jobs, order timeouts, weather alerts | `run_drone_worker.py` loop | `wait_until` after enqueue (video, spot map) plus three Vercel Schedules (below) |

All scheduled work calls the same functions as the local workers (`backend/app/services/worker_tasks.py`,
used by both `scripts/workers/run_job_worker.py`, `scripts/drone/run_drone_worker.py` and
`backend/app/api/v1/internal.py`). Stale-job recovery (`AGRIGUARDIAN_STALE_JOB_MINUTES`, default 15) runs at
the start of every scheduled job run and order sweep, so a job cut off by a function timeout is requeued (up
to 3 attempts) and never gets a made-up result.

### Why not Daemons or Queues

- **Daemons** (beta) run only for the production deployment and never for previews, and on Hobby they draw
  from a monthly Active CPU / Provisioned Memory quota. This is a preview deployment, so they cannot be used.
  After promotion to production on Pro, the existing worker loops could run as a daemon instead of the
  schedules (`python scripts/drone/run_drone_worker.py` and `scripts/workers/run_job_worker.py` in a
  container); the job table already supports several workers (`SELECT ... FOR UPDATE SKIP LOCKED`).
- **Queues** would add a second job store next to the `background_jobs` table. The table stays the single
  source of truth; `wait_until` gives the immediate start and the schedule gives the retry.

## 2. Schedules (`vercel.json`)

| Name | Cron (UTC) | Path | Work |
|---|---|---|---|
| `agriguardian-jobs` | `*/15 * * * *` | `/api/v1/internal/jobs/run` | Stale-job recovery, then queued photo, video and spot-map jobs oldest first, for at most `AGRIGUARDIAN_JOB_RUN_BUDGET_S` (240 s); a new job starts only while `AGRIGUARDIAN_JOB_RESERVE_S` (75 s = video budget + 15 s) is left, so a run ends before the 300 s limit. |
| `agriguardian-order-sweep` | `*/15 * * * *` | `/api/v1/internal/orders/sweep` | Stale-job recovery and the drone order sweeper (offer expiry, auto-close, long-flight alerts, reporting reminders). |
| `agriguardian-weather-alerts` | `0 */3 * * *` | `/api/v1/internal/weather-alerts/run` | One weather-alert pass (Open-Meteo), every 3 h as locally. Set `AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS=240` so a pass fits in one function run. |

- Every 15 minutes is the most frequent schedule Hobby allows, and Hobby always applies a 15-minute jitter.
  Order timeouts are therefore enforced up to about 30 minutes late on Hobby (locally: every 30 s). Pro allows
  every minute with a 1-minute jitter.
- The paths are public routes protected by `CRON_SECRET`: Vercel sends `Authorization: Bearer <CRON_SECRET>`;
  the API compares it in constant time and answers 401 otherwise. Without a `CRON_SECRET` of at least 16
  characters the routes answer 404 (that is the local default). They are not in the OpenAPI document.
- New static schedules start **inactive on Preview** deployments. To test them on a preview, enable them in
  the project's **Schedules** tab (or `vercel schedules enable agriguardian-jobs --git-branch <branch> --for 2h`).
  Users are not blocked meanwhile: uploads start their job immediately with `wait_until`.
- Run once by hand: `vercel schedules invoke agriguardian-jobs` (production) or the **Run Schedule** button.

## 3. Environment variables

Set for **Preview** (and later Production). `vercel env add NAME --environment preview` or Project →
Settings → Environment Variables.

### The owner sets these (secrets)

| Variable | Value | Where to find it |
|---|---|---|
| `DATABASE_URL` | Supabase **Transaction pooler** connection string, port **6543**, with the database password filled in | Supabase dashboard → project `jztjggxiiieydslvxckt` → **Connect** button (top of the page) → **Connection String** tab → Method **Transaction pooler** → copy the URI (`postgresql://postgres.jztjggxiiieydslvxckt:[YOUR-PASSWORD]@aws-…-ap-south-1.pooler.supabase.com:6543/postgres`) and replace `[YOUR-PASSWORD]` with the database password (Project Settings → Database → *Reset database password* only if it is lost; resetting breaks other users of the old password). Add it as type **Secret**. |
| `CRON_SECRET` | Random string, at least 16 characters, e.g. `python -c "import secrets;print(secrets.token_urlsafe(32))"` | Generate locally; add as **Secret**. Vercel sends it on every scheduled request. |
| `DATA_GOV_IN_API_KEY` | optional | data.gov.in → My Account (mandi prices; without it the MSP table is used) |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` | optional | `python scripts/drone/generate_vapid_keys.py` (Web Push; off when missing) |

`BLOB_STORE_ID` (and Vercel's OIDC token) are injected by Vercel when the Blob store is connected to the
project; never copy a Blob read-write token into the project by hand.

### Non-secret configuration (type Config)

| Variable | Value | Purpose |
|---|---|---|
| `AGRIGUARDIAN_RUNTIME` | `vercel` | Lazy model loading, `NullPool`, `wait_until` dispatch, Blob request context |
| `AGRIGUARDIAN_STORAGE` | `blob` | Uploads in the private Blob store |
| `AGRIGUARDIAN_MODEL_SOURCE` | `blob` | Checkpoints from the private Blob store |
| `AGRIGUARDIAN_UPLOAD_DIR` | `/tmp/agriguardian/uploads/analyses` | Writable per-instance cache (the bundle is read-only) |
| `AGRIGUARDIAN_DRONE_UPLOAD_DIR` | `/tmp/agriguardian/uploads/drone` | Same, drone uploads |
| `AGRIGUARDIAN_MODEL_CACHE_DIR` | `/tmp/agriguardian/models` | Downloaded checkpoints |
| `AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS` | `240` | Fit one alert pass into a 300 s function |
| `SUPABASE_URL` | `https://jztjggxiiieydslvxckt.supabase.co` | Token verification |
| `SUPABASE_ANON_KEY` | the project's publishable key (`sb_publishable_…`, the same public value as in `frontend/config.js`) | Token verification |
| `AGRIGUARDIAN_CORS_ORIGINS` | the preview origin, e.g. `https://<project>-git-<branch>-<team>.vercel.app` | Only needed if another origin calls the API; same-origin calls need no CORS |
| `VERCEL_SUPPORT_LARGE_FUNCTIONS` | `1` | Large-function beta (see section 5); new projects have it on by default |

Supabase Auth: add the preview URL pattern (`https://*-<team>.vercel.app/**` or the exact preview URL) to
Authentication → URL Configuration → Redirect URLs, otherwise sign-in redirects back to localhost.

## 4. Database (Supabase project `jztjggxiiieydslvxckt`)

Applied on 2026-12-06 with the Supabase MCP (`apply_migration`), after confirming the `public` schema was
empty (auth lives in the `auth` schema and was not touched):

1. `agriguardian_enable_postgis`: `create extension postgis with schema extensions` (Supabase's recommended
   schema; keeps `spatial_ref_sys` out of the API-exposed `public` schema). `extensions` is on the `postgres`
   role's search path, so the unqualified `geometry` type in the models and migrations resolves.
2. `agriguardian_schema_f8c1a2b3d4e5_tables`, `_seed`, `_constraints`: the 31 tables of Alembic head
   `f8c1a2b3d4e5`, its seed rows (24 crops, 13 model-registry rows) and `alembic_version = f8c1a2b3d4e5`. The
   SQL is a `pg_dump` of a scratch database built with `alembic upgrade head` (PostGIS in `extensions`, like
   Supabase), because Alembic's offline mode cannot render the JSON seed rows. Verified afterwards: column,
   seed-data and (cast-normalised) constraint/index fingerprints match the Alembic-built database exactly
   (242 constraints and indexes).

**Protection from the Data API.** Supabase serves `public` through PostgREST to anyone holding the public
anon key (which is in `frontend/config.js`). Chosen protection: every AgriGuardian table has **row level
security enabled with no policies** and **all privileges revoked from `anon` and `authenticated`** (done in
the same transaction that created the tables). Two independent layers: without privileges the API roles
cannot even name the table, and RLS denies all rows if a grant is ever added by mistake. The API connects as
the table owner (`postgres` via the pooler), which is not subject to RLS. A separate non-exposed schema was
not chosen because it would need a `search_path` per connection, which Supavisor's transaction mode does not
reliably carry, and it would change every Alembic migration.

Future migrations: `database/migrations/env.py` re-applies the same lock-down after every `alembic upgrade`
when the database has `anon`/`authenticated` roles (Supabase), so new tables are never exposed. It is a no-op
on local PostgreSQL. Run future migrations against Supabase with the **session pooler** or direct
connection (DDL with the transaction pooler works but is not recommended):

```powershell
$env:DATABASE_URL = "<session pooler URI, port 5432>"; python -m alembic upgrade head
```

Advisor result after the change (`get_advisors security`): only `rls_enabled_no_policy` (INFO, 31 tables:
intended deny-all) and `auth_leaked_password_protection` (WARN, an Auth setting unrelated to this change; turn
it on under Authentication → Providers → Email → Leaked password protection). No table is exposed:
`has_table_privilege('anon', …)` is false for every table and there are 0 grants to `anon`/`authenticated`.

Admin role: as locally, after the first sign-in run in the Supabase SQL editor
`UPDATE users SET role = 'admin' WHERE email = '…';`.

## 5. Hobby plan limits and what needs Pro

| Limit (Hobby) | Effect on AgriGuardian | Pro |
|---|---|---|
| Function max duration 300 s | Job runs are budgeted to 240 s; video jobs keep their 60 s budget | 800 s (1800 s beta) |
| Memory 2 GB / 1 vCPU, not configurable | Enough for EfficientNet-B0 + ConvNeXt-Tiny on CPU (≈0.5 GB); inference is CPU-only | Performance 4 GB / 2 vCPU |
| **Request body 4.5 MB** | Uploads above 4.5 MB are rejected by the platform with `413 FUNCTION_PAYLOAD_TOO_LARGE` before the API sees them, although the API allows 10 MB photos, 25 MB survey images, larger videos and 200 MB telemetry. Phone photos are usually below 4.5 MB; videos and telemetry mostly are not. Fix options: browser → Blob client uploads (code change), or Pro with the 20 MiB request-body beta (`VERCEL_SUPPORT_LARGE_REQUEST_BODY=1` + Performance memory). | 20 MiB beta |
| Bundle size 500 MB (Python); larger needs the large-functions beta | The API bundle is ~240 MB without PyTorch (PyAV, numpy, shapely, pillow) and well above 500 MB with CPU PyTorch, so it **requires large functions (up to 5 GB)**; `vercel build` enables it automatically when `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` or for new projects. Expect slow cold starts (torch import + checkpoint download, several seconds). | same |
| Schedules: every 15 min, 15 min jitter | See section 2 | every minute, 1 min jitter |
| Daemons | Production only, quota-limited; not usable for a preview | larger quotas |
| Runtime logs kept 1 hour | Check logs soon after a failure | longer |
| One region | `bom1` | up to 5 |

Costs: on Hobby there is no bill; when an included allotment (function Active CPU/memory, Blob storage and
operations, data transfer) is used up, the feature pauses until the next cycle. Watch Project → Usage.
Model checkpoints in Blob use ≈160 MB of storage; every cold start reads them once (Blob data transfer).

## 6. Promote to production, roll back

- Promote a tested preview: Project → Deployments → the preview → **Promote**, or `vercel promote <url>`.
  Promoting a preview **rebuilds it with Production environment variables**, so first copy every variable in
  section 3 to the Production environment (a separate `CRON_SECRET` is recommended). Schedules become active
  in production automatically.
- Roll back: Project → Deployments → a previous production deployment → **Instant Rollback**, or
  `vercel rollback <deployment-url>`. Rollback disables automatic promotion until you run `vercel promote`
  again. The database is not rolled back; migrations only add tables/columns, so an older build keeps working.
- Remove a preview: `vercel remove <deployment-url>`.

## 7. What still runs only locally

- Model training, evaluation and dataset scripts (`scripts/training`, `scripts/v3`, `scripts/aerial`,
  `scripts/dataset`), feedback export, preflight (`scripts/preflight.py`).
- The drone SITL simulator (`scripts/drone/sitl_run_mission.py`, `docs/drone/SITL.md`).
- The crop validator and aerial spot model (not released; the deployment reports them as unavailable, as
  locally when their release bar is not met).
- `uvicorn` and the two worker loops (replaced on Vercel by the function and the schedules).

## 8. Owner steps to finish the preview (in order)

These could not be done from the agent environment: its network blocks `vercel.com`/`api.vercel.com`, the
Vercel CLI cannot log in without the owner, the Vercel MCP connection has no grant for the team
(`team_nkkJHiAC1sr5xAvoNgWaZkRk` answers 403 until the owner approves access), and the source (≈1.4 MB) and
checkpoints (≈160 MB) are too large to send through the MCP upload tool.

From `C:\Users\Krutharth's PC\AgriGuardian` (with these changes synced), in PowerShell, Node 20+:

```powershell
npx vercel@latest login                      # once, in the browser
npx vercel@latest link --yes                 # creates/links the project (name: agriguardian) in your Hobby team
# Region: Project → Settings → Functions → Function Region → Mumbai (bom1) (vercel.json also sets it)

# Private Blob store in Mumbai, connected to the project (injects BLOB_STORE_ID for all environments)
npx vercel@latest blob create-store agriguardian-files --access private --region bom1 --yes

# Upload the two production checkpoints (pathnames must match exactly)
npx vercel@latest blob put models\vision\v2\health_gate\checkpoints\agriguardian_v2_health_gate_best.pth --pathname models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth --access private
npx vercel@latest blob put models\vision\v2_1\D\convnext_tiny\best.pth --pathname models/vision/v2_1/D/convnext_tiny/best.pth --access private
```

Then set the variables of section 3 for **Preview** (dashboard, or `npx vercel@latest env add NAME --environment preview`),
including `DATABASE_URL` and `CRON_SECRET` as Secrets, and deploy a preview (never `--prod`):

```powershell
npx vercel@latest deploy                     # preview; prints the URL
```

Check: open the URL (frontend), `<url>/health` → `{"status":"healthy"}`, `<url>/api/v1/health/ready` →
`"database": "ok"` and both models `"ready"` (the first call loads the models; allow ~30 s). If the preview
is protected by Vercel Authentication, open it while signed in to Vercel. Logs: Project → Logs (kept 1 h on
Hobby) or `npx vercel@latest logs <url>`.
