# Farm planning — frontend notes

Built against `SPEC.md` §5 and the JSON shapes in `BACKEND_NOTES.md` (draft dated 2026-12-03). Plain JavaScript,
no build step, same structure as the drone screens (`frontend/drone/*`).

## Files

New (`frontend/farm/`):
- `logic.js` — pure, DOM-free logic: WMO code → icon/label key, alert severity ordering, Indian number / rupee
  formatting, kg ↔ quintal, crop record validation (mirrors BACKEND_NOTES §2), forecast and estimate view models.
- `strings.js` — English strings (complete) and Hindi (headings, buttons, alert names, severities, field labels).
- `api-farm.js` — `FarmApi` wrapper around the existing `ApiClient` (auth, refresh and error text unchanged).
- `weather.js` — overview weather card, `#weather-alerts` page, alert card with dismiss, alerts on/off toggle.
- `crop-form.js` — crop cycle create/edit form with the new crop record fields.
- `estimate.js` — "Season estimate" panel.
- `cycle.js` — crop cycle page `#crop-cycle/<fieldId>/<cycleId>` (details, estimate panel, edit form).
- `index.js` — entry point used by `app.js`; `farm.css` — styles (mobile first).

Wiring only in existing files:
- `app.js`: import; route labels; `showFarmRoute()` in `navigate()`; overview weather card (when the account has
  fields); crop cycle create form now built by `createCropCycleForm()` (the catalog unavailable/empty messages are
  unchanged); each crop cycle row gets an "Open crop record" link; `setFarmRecords()` in `loadWorkspace()`;
  `setupFarm()` after `setupDrone()`; weather alerts toggle in the profile dialog; weather notifications in the bell
  get a tag and an "Open weather" link.
- `i18n.js`: merges `farmEnglish` / `farmHindi` like the drone strings.
- `index.html`: `farm/farm.css`, a "Weather alerts" sidebar entry, and `weather-alerts` / `crop-cycle` sections.

Tests: `tests/frontend/farm_logic.test.mjs`, `tests/frontend/farm_ui_contract.test.mjs`, helper
`tests/frontend/farm_fake_dom.mjs` (a tiny DOM stand-in so the renderers run under `node --test` without jsdom; it
throws on `innerHTML`).

## Screens
1. Overview → "Weather and alerts" card: up to 3 fields (button to show all); 7 days per field (day, WMO icon and
   label, rain mm and % chance, max/min °C, max gust km/h, live rule flags per day); active alerts sorted by
   severity then date, with rule, forecast value + unit, advice, Dismiss. Empty states: no fields; "Add a field
   boundary or the field's location (latitude and longitude) to get weather alerts." (`reason: "no_location"`; worded
   "field" not "farm" because farms have no coordinates in this schema, see BACKEND_NOTES §1); "Weather service unavailable right
   now." (`status != ok` or request failed). Stored alerts are still listed when the provider is down.
2. `#weather-alerts` (sidebar "Weather alerts"; also the Web Push target `/#weather-alerts`): alerts on/off toggle,
   the existing Web Push opt-in (reused from `drone/push.js`, same subscription/storage key), active alerts across
   fields, forecast per field, recent alerts including dismissed.
3. Profile dialog: the same alerts on/off toggle.
4. Farms & fields: crop cycle create form with the extra fields in a collapsible "Seed, irrigation and costs
   (optional)" section and a "Harvest" group; "Open crop record" per cycle.
5. `#crop-cycle/<fieldId>/<cycleId>`: details list, Season estimate panel, edit form. "Record actual harvest"
   (shown when status is HARVESTED or an actual harvest date is set) scrolls to and focuses the actual yield input.

## Assumptions and decisions
- **No numbers are computed** except kg → quintal (÷100) and formatting. Income, MSP income and net are shown only
  when the API sends them, and only when `price.available` and `yield.available` are true; net is shown only when
  `income.costs` is non-null (a net sent without costs is ignored). Rupees are shown as whole rupees with Indian
  grouping (₹1,25,000); negative net as `-₹73,600` with a note.
- Three disclaimers (estimate not a guarantee; prices change daily; quality/moisture/transport/fees excluded) are
  always shown on the panel, including on error, plus any `disclaimers` from the API (deduplicated).
- Source links are rendered only for `https:` URLs; anything else is shown as text. All server text is set with
  `textContent` (via `drone/dom.js` `el()`), never parsed as HTML.
- Client validation mirrors BACKEND_NOTES §2: sown area > 0 and ≤ field area × 1.05 (field `area_hectares` from the
  field record), non-negative kg/₹ values, irrigation enum, seed source ≤ 120, previous crop ≤ 100, notes ≤ 2000,
  actual yield only when status is HARVESTED or an actual harvest date is entered, harvest dates not before sowing.
  The same absurd-input upper bounds as `backend/app/schemas/crop_cycle.py` (≤ 100,000 ha, ≤ 10^9 kg, ≤ ₹10^12); the server stays
  authoritative and its 422 text is shown under the form. Numeric inputs accept "1,25,000".
- Create sends only filled optional fields; edit sends only changed fields (PATCH), with `null` to clear a value.
- Weather card re-fetches forecasts each time the workspace reloads (after saving records). Only up to 3 fields
  are fetched on the overview to limit calls; the alerts page fetches all fields.
- The alerts toggle reads/writes `GET/PATCH /api/v1/users/me/preferences` `{weather_alerts_enabled}`. When it is
  off, forecast flags are still shown with a note that no notifications are sent.
- Notifications with `notification_type: "weather_alert"` appear in the existing bell unchanged, plus a
  "Weather alert" tag and an "Open weather" link. On narrow screens the bell is hidden by existing CSS, so the
  sidebar "Weather alerts" entry is the mobile path.
- `yield.level` labels: district / state / all_india; `yield.basis == "your_past_yield"` is shown as "Typical value
  from your own past harvests (N seasons); low and high are the official range" and the past records are listed.
- Hindi: headings, buttons, alert names, severities and the form field labels. Helper text, disclaimers and
  advice fall back to English (advice text comes from the server in English).

## Reconciliation with the backend (route code read on 2026-12-03)
Checked against `backend/app/api/v1/weather_alerts.py`, `estimates.py`, `users.py` (preferences),
`crop_cycles.py`, `schemas/crop_cycle.py`, `services/weather_alerts.py` and `services/estimates.py`.
- Weather, alerts, dismiss, preferences: match BACKEND_NOTES exactly. Day `flags` have no `rule` text, so the
  forecast strip shows the alert name + value; the full rule comes with the stored alert.
- Crop cycle fields and limits match the schema (notes ≤ 2000; kg ≤ 10^9, ₹ ≤ 10^12, area ≤ 100,000 ha are the
  server's absurd-input bounds and are mirrored). The area/yield 422 `detail` strings are shown as-is.
- Estimate: the service returns some things the notes did not list, now handled:
  `yield.official_per_ha` {low, median, high} (shown when the typical value is from the farmer's own seasons);
  `yield.message` is also set when a yield *is* available (state / all-India fallback, own-yields-only) and is
  shown as a note; `basis: "your_past_yield"` with `level: null` (no official reference at all) gets its own
  wording; `price.msp.official_crop` and `announced_on` are shown.
- Disclaimers: the service always sends four; the panel shows the API list and uses its own three built-in
  disclaimers only when the API sends none or the request failed (so they are always visible, never duplicated).
- Mismatch with the original task wording: "add a field boundary or farm location" — farms have no coordinates,
  so the UI says "field boundary or the field's location (latitude and longitude)" and offers a small form that
  PATCHes `latitude`/`longitude` on `/fields/{id}` (the existing field create form only takes a boundary).
- Push opens `/#weather-alerts`, which is a real route; `sw.js` already allows it (tested).
- Browser smoke test (headless Chrome, API mocked with these shapes, desktop and 390 px mobile): overview card,
  alerts page, crop record page, Hindi, notification bell — no script errors.
