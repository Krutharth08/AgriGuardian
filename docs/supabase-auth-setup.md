# Supabase authentication setup

AgriGuardian now verifies access tokens against the configured Supabase Auth project. The browser uses the Supabase public anon key for email/password, Google OAuth (PKCE), and SMS OTP; the API verifies each bearer token with Supabase before creating a local profile or accessing owned records.

## Configure the provider

1. In Supabase, enable email/password authentication and decide whether email confirmation is required.
2. Configure Google OAuth credentials in Supabase and add `http://127.0.0.1:4173/**` to the Supabase redirect URL allow list.
3. Configure an SMS provider in Supabase before enabling phone OTP. Phone numbers must include their country code.
4. Set `SUPABASE_URL` and `SUPABASE_ANON_KEY` in the backend `.env` using the values from the Supabase project.
5. Set the same project URL and public anon key in `frontend/config.js`.
6. Run `python -m alembic upgrade head` from the repository root.
7. Serve the frontend over HTTP and open `http://127.0.0.1:4173/`.

Field boundaries use PostGIS `geometry(Polygon, 4326)`. When a polygon is supplied, the API validates it with PostGIS and calculates hectares from its geodesic area; manually entered area is used only when no polygon is present.

The anon key is intended for browser use and must be restricted with Supabase Auth policies. Never put a service-role key in `frontend/config.js` or commit it.

## API contract

- `GET /api/v1/users/me` verifies the session and creates a local profile on first authenticated use.
- `PATCH /api/v1/users/me` updates the profile name, language, and location.
- `POST /api/v1/auth/session` and `/logout` record authenticated session events in the audit log.
- Farm, field, crop-cycle, and image-analysis routes require `Authorization: Bearer <access_token>` and enforce ownership through the farm relationship.
- Invalid or expired sessions return `401`. Missing Supabase configuration or an unavailable provider returns `503`; the API does not accept a local/demo identity as a fallback.
- `POST /api/v1/actions`, `/api/v1/outcomes`, `/api/v1/feedback`, and `/api/v1/analyses` save owner-scoped actions, outcomes, feedback, and inference results. `GET /api/v1/farm-memory` builds its timeline from saved records.
- Image inference creates a persisted `AI_INFERENCE` job and returns `202` with its job ID. The API runs it after the response; an optional polling worker can recover queued work with `python scripts/workers/run_job_worker.py`. Users can read only their own jobs at `/api/v1/jobs`.
- Farms and fields can be archived with `PATCH {"archived": true}` and restored with `{"archived": false}`; archived records are hidden from lists unless `?include_archived=true`, and new fields, crop cycles or analyses cannot be added to them. `DELETE` on a farm, field or crop cycle that has saved analyses or actions returns `409` so history is never erased or orphaned.
- `/api/v1/weather/fields/{field_id}` and `/api/v1/satellite/fields/{field_id}` return explicit configuration/provider states. No synthetic readings or imagery are returned.
- Users get the `farmer` role on first sign-in. Promote an administrator in SQL after their first sign-in (`UPDATE users SET role = 'admin' WHERE email = ...`); see `docs/SETUP.md`.
- Admin-only `/api/v1/admin/models`, `/monitoring`, `/reviews`, `/audit`, and `/training` expose deployed-artifact status and production records. Training jobs remain unavailable until a job runner is configured.

Local user IDs are the UUIDs issued by Supabase. `farms.owner_id` is nullable to preserve legacy records during migration. Legacy farms have no known authenticated owner and are therefore not returned to any account. Assign them only after their rightful owner has been verified; the migration deliberately does not claim them for the first user who signs in.

## Provider configuration still required

Real signup, Google sign-in, and phone OTP cannot complete until valid Supabase settings and provider credentials are supplied. Email delivery and SMS delivery are handled by the configured Supabase providers. Google and phone providers can be disabled in Supabase if their credentials are not ready; their UI actions will return the provider's actual configuration error.

Weather and satellite providers are not integrated yet. `WEATHER_PROVIDER`, `WEATHER_API_KEY`, `SATELLITE_PROVIDER`, and `SATELLITE_API_KEY` are reserved configuration settings; setting them alone does not activate a provider adapter.
