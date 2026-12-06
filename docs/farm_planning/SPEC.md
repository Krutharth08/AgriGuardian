# Farm planning: weather alerts, crop records, yield and income estimates

Owner request (2026-12-03): weather alerts by location (heavy rain or other bad weather) with notifications;
a form for crop details (sowing date, seed quantity, and so on); an estimate of this season's production and
the money it may bring at market prices.

Same non-negotiables as the rest of AgriGuardian: no fabricated data, estimates always shown as ranges with
their source and date, honest "not available" states, ownership checks on every object, audit rows for state
changes, reversible migration, free data sources only, no secrets in code, preserve all existing behaviour.

## 1. Weather alerts

- Source: Open-Meteo forecast API (free, no key), already used by `backend/app/services/weather.py`. Reuse its
  HTTP client, retry and fail-closed patterns; add a separate function for a 7-day daily + hourly forecast.
- Location: each ACTIVE field's centroid (PostGIS `ST_Centroid(boundary)`; fields without a boundary use the
  farm's lat/lon if the farm has one; otherwise the field is skipped and the UI says "add a boundary or farm
  location to get weather alerts").
- Rules (configurable via env, defaults below; every alert names the rule and the forecast value):
  | code | rule (default) | severity |
  |---|---|---|
  | heavy_rain | 24-h precipitation sum >= 64.5 mm (IMD "heavy rain" threshold) | warning |
  | very_heavy_rain | >= 115.6 mm/24 h (IMD "very heavy") | severe |
  | extremely_heavy_rain | >= 204.5 mm/24 h (IMD "extremely heavy") | extreme |
  | high_wind | max wind gust >= 50 km/h | warning |
  | thunderstorm_hail | WMO weather code 95, 96 or 99 in the forecast | warning (96/99 severe) |
  | heat | max temperature >= 40 °C | warning (>= 45 °C severe) |
  | cold_frost | min temperature <= 2 °C | warning |
  The builder must verify the IMD thresholds against an IMD page with web tools and cite it in the code
  comment and docs; if they cannot be verified, keep them as configurable defaults labelled "to verify".
- Each alert gets short, practical, non-chemical advice text per code (e.g. clear drainage channels, postpone
  spraying/fertiliser, secure harvested produce). No chemical advice here.
- Delivery: in-app notification (existing notifications service) + Web Push when the user subscribed. One
  alert per field + code + forecast day (dedupe table); an upgrade in severity sends a new alert.
- Scheduling: a job in the existing drone worker loop (or a small new loop in the same worker) every
  `AGRIGUARDIAN_WEATHER_ALERT_INTERVAL_MIN` (default 180). Batches fields by rounded coordinates (0.05°) to
  limit calls. Respects Open-Meteo fair use (<10k calls/day). Failures are logged and retried next cycle; they
  never create alerts.
- API: `GET /api/v1/weather/fields/{field_id}` (owner only) returns the 7-day forecast summary + active alerts;
  `GET /api/v1/weather/alerts?active=true` lists the user's alerts; `POST /api/v1/weather/alerts/{id}/dismiss`.
  User setting: alerts on/off per user (`PATCH /api/v1/users/me/preferences` or a new small table) — default on.

## 2. Crop record form (extends existing crop cycles)

Add optional, validated columns to `crop_cycles` (reversible migration revising the current head
`d5a2c8f4b911`):
- `sown_area_ha` (numeric > 0, <= field area * 1.05 when the field has an area)
- `seed_quantity_kg` (numeric >= 0), `seed_source` (text <= 120), `seed_cost_inr` (>= 0)
- `irrigation` (enum: rainfed, canal, borewell, drip, sprinkler, other)
- `previous_crop` (text <= 100)
- `input_costs_inr` (>= 0, optional total of fertiliser/labour/other the farmer wants to enter)
- `actual_yield_kg` (>= 0, only allowed once status is HARVESTED or actual_harvest_date is set)
- `notes` if not already present.
Existing fields (crop_name, variety, season, sowing_date, expected_harvest_date, actual_harvest_date, status,
growth_stage) stay as they are. All existing tests must keep passing; new columns nullable.

## 3. Yield estimate

No trained yield model exists, and none will be invented. The estimate is an evidence-based range:
- Reference yield table bundled as a data file `data/reference/yields.csv` built by a script
  `scripts/reference/build_yield_reference.py` from official Directorate of Economics & Statistics (DES)
  Area-Production-Yield data (data.desagri.gov.in / aps.dac.gov.in / data.gov.in, Open Government Licence
  India). Rows: state, district (or blank for state level), crop, season, years used, yield kg/ha p25/median/p75
  (or min/median/max across the last 5 available years), source URL, retrieval date. If district data cannot be
  downloaded in this environment, the script must still run on the owner's PC; ship whatever level could be
  verified (state or all-India "Agricultural Statistics at a Glance") and say which in the docs. Never type
  numbers from memory.
- Estimate = sown_area_ha (or field area) x reference yield (low / typical / high). Location match order:
  district -> state -> all-India; the response says which level was used.
- If the farmer has recorded actual yields for the same crop on the same field in earlier seasons, also show
  "your past yield" and use it as the typical value when at least 2 seasons exist (still show the official
  range).
- Show risk notes, not numeric adjustments: active weather alerts and recent disease analyses on this crop are
  listed as "may reduce yield"; no made-up percentage deductions.
- API: `GET /api/v1/crop-cycles/{id}/estimate` returns {yield: {low, typical, high, unit:"kg", basis, level,
  source, years}, price: {...}, income: {...}, risks: [...], disclaimers: [...]}.

## 4. Price and income estimate

- Primary: Agmarknet mandi prices via the data.gov.in API, resource "Current Daily Price of Various Commodities
  from Various Markets (Mandi)" (min / max / modal price per quintal). Needs a FREE data.gov.in API key in
  `.env` as `DATA_GOV_IN_API_KEY` (never committed). Use the nearest mandis in the field's district/state for the
  crop's commodity name (mapping table crop -> Agmarknet commodity), median modal price of the last available
  days, with market names and dates. Cache prices in a table for 24 h.
- Fallback: Minimum Support Price table `data/reference/msp.csv` (crop, marketing season, Rs/quintal, source URL
  — the official CACP/DES/PIB notification for KMS 2026-27, RMS 2026-27 and RMS 2027-28 where published).
  Builder must fetch the official values with web tools; never from memory. MSP applies only to the mandated
  crops; say so.
- If neither exists for a crop: "No price data available" — no income number.
- Income = yield (low/typical/high, quintals) x price (modal; and MSP shown separately when both exist).
  Net estimate only if the farmer entered costs (seed_cost_inr + input_costs_inr): income - costs.
- Clear disclaimers: estimates, not a guarantee; prices change daily; quality, moisture, transport and mandi fees
  not included.

## 5. Frontend
- Dashboard weather card per farm/field (next 7 days, icons, alerts highlighted), alert list with dismiss,
  notification bell already exists — weather alerts appear there; settings toggle for alerts.
- Crop cycle form: add the new fields with units, helper text, validation; mobile-friendly.
- "Season estimate" panel on the crop cycle page: yield range, price (source, mandi, date), income range, net if
  costs entered, risks, disclaimers, "record actual harvest" action after harvest.
- All strings via i18n (English; Hindi for headings/buttons where the drone screens already have Hindi).

## 6. File ownership
- Backend agent: database/models/*, new migration, backend/app/** (new routes weather_alerts.py,
  estimates.py; services weather_alerts.py, yield_reference.py, market_prices.py; schemas), scripts/reference/*,
  data/reference/*, scripts/drone/run_drone_worker.py (only to add the weather-alert loop) , tests/test_farm_*.py,
  .env.example, docs/SETUP.md, requirements.txt, docs/farm_planning/BACKEND_NOTES.md.
- Frontend agent: frontend/** (new code in frontend/farm/*.js), tests/frontend/farm_*.test.mjs,
  docs/farm_planning/FRONTEND_NOTES.md.
- Security + QA agent afterwards: docs/farm_planning/REVIEW.md, tests/test_qa_farm_*.py, small fixes.
