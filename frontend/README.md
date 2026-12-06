# AgriGuardian frontend

A static, dependency-free frontend (plain ES modules) for the AgriGuardian FastAPI service. There is no demo mode: every farm, field, crop cycle, analysis, recommendation, and notification shown after sign-in comes from the API. Signed-out pages show only neutral placeholders.

## Run

Serve from the repository root:

```powershell
python -m http.server 4173 --directory frontend
```

Then open `http://127.0.0.1:4173/`. The FastAPI service must be running and must allow this origin through CORS.

## Configure

Edit `frontend/config.js`:

- `apiBaseUrl`: the AgriGuardian API address, for example `http://127.0.0.1:8000`.
- `supabaseUrl`: your Supabase project URL.
- `supabaseAnonKey`: the Supabase **public** anon or publishable key only. Never put a service-role or secret key in this file; it is served to every browser.

## Sign-in

Sign-in uses Supabase Auth: email and password, Google (OAuth with PKCE), and SMS one-time codes. Google and SMS need the matching provider configured in Supabase. The API checks the Supabase access token on every request. If the session expires, the app returns to the sign-in page. Signing out reloads the page so that no previous account data remains on screen.

## Notes

- Image analysis results are AI observations with uncalibrated confidence. They are not confirmed diagnoses and need agronomic review.
- The language selector covers English and the 22 languages in the Eighth Schedule of the Constitution of India. Some longer dashboard text still falls back to English.
- Drone spraying screens (video analysis, treatment options, spray orders, store, operator and admin verification) live in `drone/`. Maps use Leaflet 1.9.4 vendored in `vendor/leaflet/` (no CDN); set `tileUrl` and `tileAttribution` in `config.js` (the OpenStreetMap default is for light use only). Web Push uses `sw.js` and appears only when the API has VAPID keys. See [`docs/drone/FRONTEND_NOTES.md`](../docs/drone/FRONTEND_NOTES.md).
- See [`docs/frontend-backend-integration.md`](../docs/frontend-backend-integration.md) for the API surface.
