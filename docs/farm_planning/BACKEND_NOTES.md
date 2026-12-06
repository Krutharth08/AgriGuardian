# Farm planning — backend notes (contract for the frontend)

Status: IMPLEMENTED and tested (tests/test_farm_api.py, tests/test_farm_units.py). Shapes below are what the API returns.
Numbers in the JSON examples are illustrative only. All routes are under `/api/v1`, need the normal bearer token, and return 404 for objects the user does not own.
Numbers are JSON numbers (not strings). Dates are `YYYY-MM-DD`; timestamps are ISO 8601 with offset.

## 1. Weather

### GET /api/v1/weather/fields/{field_id}
Replaces the old placeholder at the same path (old keys `status`, `message`, `field_id`, `observations` are kept).

```json
{
  "status": "ok",                     // "ok" | "not_configured" | "unavailable" | "provider_adapter_unavailable"
  "reason": null,                     // "no_location" when status == "not_configured" because the field has no boundary/point
  "message": "7-day forecast from Open-Meteo.",   // or "7-day forecast from MET Norway."
  "field_id": "uuid",
  "provider": "open-meteo",           // "open-meteo" | "met-norway" (fallback, section 1a) | null
  "source": "open-meteo",             // same value as provider (old key)
  "source_name": "Open-Meteo",        // "Open-Meteo" | "MET Norway": show this name
  "source_url": "https://open-meteo.com/",      // "https://api.met.no/" for MET Norway
  "attribution": "Weather data by Open-Meteo.com (CC BY 4.0)",   // MET: "Weather data from MET Norway (CC BY 4.0); ..." - SHOW IT
  "license_url": "https://creativecommons.org/licenses/by/4.0/",
  "fallback_reason": null,            // e.g. "open-meteo: HTTP 429" when MET Norway was used
  "fetched_at": "2026-12-03T10:00:00+00:00",   // null when not ok
  "location_basis": "boundary_centroid",       // "boundary_centroid" | "field_point" | null
  "alerts_enabled": true,                      // the user's preference
  "days": [
    {
      "date": "2026-12-03",
      "weather_code": 61,                       // WMO code, may be null
      "temp_max_c": 31.2, "temp_min_c": 18.0,   // may be null
      "precipitation_mm": 12.4,                 // daily sum, may be null
      "precipitation_probability_pct": 80,      // daily max, may be null
      "wind_gust_max_kmh": 35.0,                // may be null (always null from MET Norway outside the Nordic area)
      "wind_speed_max_kmh": null,               // MET Norway only: max sustained wind; null from Open-Meteo
      "flags": [ { "code": "heavy_rain", "severity": "warning", "value": 70.1, "threshold": 64.5, "unit": "mm" } ]
    }
  ],
  "alerts": [ /* WeatherAlert objects, active only (see below) */ ],
  "thresholds": { "heavy_rain_mm": 64.5, "very_heavy_rain_mm": 115.6, "extremely_heavy_rain_mm": 204.5,
                  "high_wind_gust_kmh": 50, "heat_c": 40, "heat_severe_c": 45, "cold_c": 2 },
  "observations": []                           // legacy key, always []
}
```
- `not_configured` + `reason: "no_location"` → show "Add a field boundary or the field's latitude/longitude to get weather
  alerts." (Farms have no coordinates in this schema; the field's own lat/lon is the fallback.)
- `unavailable` → neither Open-Meteo nor the MET Norway fallback could be used; `days: []`, `alerts` still lists stored
  active alerts.
- `flags` are computed live from the same rules as alerts; they are shown even if the user turned alerts off.

### WeatherAlert object
```json
{
  "id": "uuid",
  "field_id": "uuid", "field_name": "North plot", "farm_id": "uuid", "farm_name": "Home farm",
  "code": "heavy_rain",               // heavy_rain | very_heavy_rain | extremely_heavy_rain | high_wind | thunderstorm_hail | heat | cold_frost
  "severity": "warning",              // warning | severe | extreme
  "forecast_date": "2026-12-05",
  "value": 70.1, "threshold": 64.5, "unit": "mm",     // unit: "mm" | "km/h" | "°C" | "wmo_code"
  "rule": "24-h precipitation >= 64.5 mm (IMD heavy rain)",
  "title": "Heavy rain forecast",
  "message": "North plot: 70.1 mm of rain forecast on 2026-12-05 (rule: ...).",
  "advice": "Clear drainage channels ...",
  "source": "open-meteo",             // "open-meteo" | "met-norway" (provider of the forecast that raised/upgraded it)
  "created_at": "...", "updated_at": "...", "dismissed_at": null
}
```

### 1a. Fallback provider: MET Norway (added 2026-12-06)
Open-Meteo answers HTTP 429 to Vercel's shared egress IPs. When an Open-Meteo call fails (429 - not retried -,
5xx/timeout/network error after the usual one retry, or a malformed answer), `weather.fetch()` (preflight) and
`weather.fetch_forecast()` (card + alert worker) build the SAME normalised record from MET Norway Locationforecast 2.0
`/complete` (`backend/app/services/met_norway.py`). If MET Norway fails too, the record stays `ok: false` (fail closed,
nothing substituted); `error` is Open-Meteo's error, `fallback_error` MET's, `providers_tried` lists both.
Switch off with `AGRIGUARDIAN_MET_NORWAY_ENABLED=0`. Every record carries `provider`/`source`, `source_name`,
`source_url`, `attribution`, `license_url`; the drone preflight `weather` object has the same keys.

**MET Norway Terms of Service** (api.met.no/doc/TermsOfService, read 2026-12-06) as implemented:
- User-Agent `AgriGuardian/1.0 github.com/Krutharth08/AgriGuardian` + `AGRIGUARDIAN_MET_NORWAY_CONTACT` (an
  e-mail; set it in the Vercel environment) appended when set. `AGRIGUARDIAN_MET_NORWAY_USER_AGENT` overrides it all.
- lat/lon rounded to 2 decimals (ToS maximum is 4). HTTPS only; redirects followed only to https on the MET host.
- In-process cache per point honouring `Expires` (no identical request before it; at least 60 s; 30 min if absent);
  afterwards `If-Modified-Since: <Last-Modified>` and `304` reuses the stored data.
- HTTP 429 → no MET request until `Retry-After` (default 10 min). 203 (deprecated) → warning log. 403 → warning log.
- At most 10 MET requests/s per process (ToS: < 20/s per application). MET is only a fallback.
- Credit: CC BY 4.0 / NLOD - the UI shows `attribution` ("Weather data from MET Norway ...") with the licence link,
  and the attribution says AgriGuardian aggregated the data (the licence asks to indicate changes). No "Yr" naming.
- Not done: the ToS asks scheduled polls to add random minutes; the alert worker interval
  (`AGRIGUARDIAN_WEATHER_ALERT_INTERVAL_MIN`) has no jitter yet. Only matters if MET becomes the main provider.

**Mapping to the normalised (Open-Meteo-shaped) record**
| app value | from MET Norway |
|---|---|
| days | IST calendar days (Asia/Kolkata, UTC+05:30), 7 from today. MET times are UTC. |
| `precipitation_sum` (mm) | sum of `next_1_hours.precipitation_amount` in the hourly part, `next_6_hours` in the 6-hourly part; a block that crosses IST midnight is split by time (uniform rate; the 18-24 UTC block = 23:30-05:30 IST gives 1/12 to the earlier day). At the 1 h → 6 h switch the overlapping part of a 6 h block is dropped pro rata, never counted twice. Today covers only the remaining hours. `coverage_hours` per day is in the record. Null if no hour is covered. |
| `temperature_2m_max/min` (°C) | instant `air_temperature` of each step (its IST day) plus a block's `air_temperature_max/min` (IST day of the block midpoint). |
| `wind_gusts_10m_max` (km/h) | max instant `wind_speed_of_gust` × 3.6 (m/s → km/h). **Null outside the Nordic area and after +60 h** (MET does not provide it). |
| `wind_speed_10m_max` (km/h) | max instant `wind_speed` × 3.6 (extra key, MET only). |
| `precipitation_probability_max` (%) | max `probability_of_precipitation` of the day's blocks; **null outside the Nordic area** (and always with /compact). |
| `weather_code` (WMO) | highest mapped code of the blocks whose midpoint is in the day; `hourly.weather_code` lists each block's code under every IST day it touches (thunder at 23:00 also flags the next day: conservative). |
| preflight `current` | the hourly step containing now: wind/gust (km/h), `precipitation` = that hour's `next_1_hours` amount (looks ahead, Open-Meteo's looks back), temperature, humidity; `hourly` = next 3 hourly steps (precipitation, probability, wind, gust). |

MET `symbol_code` → WMO (suffixes `_day/_night/_polartwilight` ignored): clearsky 0, fair 1, partlycloudy 2, cloudy 3,
fog 45; lightrain/rain/heavyrain 61/63/65; lightrainshowers/rainshowers/heavyrainshowers 80/81/82; light/-/heavy snow
71/73/75; snow showers light & normal 85, heavy 86; **every `...andthunder` symbol → 95**. Approximations: MET has no
hail symbol, so 96/99 (thunderstorm with hail, "severe") are never produced from MET - a hailstorm shows as a 95
"warning"; sleet (rain+snow) has no code in the Open-Meteo subset and is mapped to the snow codes (71/73/75, showers
85/86); MET has no drizzle/freezing symbols (51-57, 66/67 never produced); an unknown symbol containing "thunder" → 95,
any other unknown symbol → null (not guessed).

**What changes for rules and UI with MET data**
- Rain, heat, cold and thunder alerts work unchanged from MET values. `high_wind`: with no gust value it fires from
  the max *sustained* wind ≥ the same 50 km/h limit (gusts are always ≥ the sustained wind, so it never over-warns,
  but gusty days with moderate mean wind are missed). The alert `message` ends with the MET credit.
- Preflight gate: any missing value still BLOCKS. For spray, MET outside the Nordic area has no gusts and no
  precipitation probability, so spray preflight is BLOCKED with `["weather unavailable", "not provided by MET Norway:
  wind gusts, precipitation probability"]` - it never passes on a criterion it cannot check. Survey preflight (wind +
  precipitation only) works from MET. Open-Meteo records keep the plain `["weather unavailable"]`.
- UI: the card shows "Forecast from {source_name}" and the `attribution` line with the licence link; a null
  `precipitation_probability_pct` is not shown (no "% chance"). The drone weather box shows "Weather data source" and
  the attribution.
- Caching: the card's 30-min per-grid-cell cache (`weather_alerts.get_forecast`) also holds MET results; a failed
  fetch is remembered for 60 s (separate map) so page reloads do not re-hit the providers; the MET Expires cache sits
  underneath both and also serves the preflight and the worker.

### GET /api/v1/weather/alerts?active=true
`active=true` (default): not dismissed and `forecast_date >= today (IST)`. `active=false`: all of the user's alerts, newest
first, max 200. Returns `WeatherAlert[]`.

### POST /api/v1/weather/alerts/{alert_id}/dismiss
No body. Returns the WeatherAlert with `dismissed_at` set. Idempotent.

### GET / PATCH /api/v1/users/me/preferences
`{"weather_alerts_enabled": true}`. PATCH accepts the same body (field optional). Default true.

Notifications: each new alert (or severity upgrade) creates an in-app notification with
`notification_type: "weather_alert"`, `resource_type: "weather_alert"`, `resource_id: <alert id>`, so it appears in the
existing bell. Web Push (when subscribed) has generic text only and url `/#weather-alerts`.

## 2. Crop cycle — new optional fields
Accepted on `POST /api/v1/fields/{field_id}/crop-cycles` and `PATCH .../crop-cycles/{id}`; returned by all crop-cycle
responses (null when not entered):

| field | type | rule |
|---|---|---|
| `sown_area_ha` | number | > 0 and <= field area x 1.05 |
| `seed_quantity_kg` | number | >= 0 |
| `seed_source` | string | <= 120 chars, blank -> null |
| `seed_cost_inr` | number | >= 0 |
| `irrigation` | string | `rainfed` `canal` `borewell` `drip` `sprinkler` `other` |
| `previous_crop` | string | <= 100 chars, blank -> null |
| `input_costs_inr` | number | >= 0 (fertiliser + labour + other, one total) |
| `actual_yield_kg` | number | >= 0, only when `status == "HARVESTED"` or `actual_harvest_date` is set (after the change) |
| `notes` | string | <= 2000 chars, blank -> null |

Errors are 422 with `detail` text (string) for the area / yield rules, e.g.
`"sown_area_ha (2.0 ha) cannot be more than the field area (1.5 ha) + 5%."`,
`"actual_yield_kg can be recorded only after harvest: set status HARVESTED or actual_harvest_date."`.
Pydantic range/enum errors are the usual 422 list format.

## 3. Season estimate

### GET /api/v1/crop-cycles/{crop_cycle_id}/estimate
```json
{
  "crop_cycle_id": "uuid", "field_id": "uuid", "crop_name": "Rice", "season": "Kharif 2026", "status": "ACTIVE",
  "generated_at": "...",
  "area": { "value_ha": 1.2, "basis": "sown_area" },          // basis: "sown_area" | "field_area"
  "location": { "state": "Punjab", "district": "Ludhiana" },
  "yield": {
    "available": true,
    "low": 4200.0, "typical": 4800.0, "high": 5100.0, "unit": "kg",
    "per_ha": { "low": 3500.0, "typical": 4000.0, "high": 4250.0, "unit": "kg/ha" },
    "official_per_ha": { "low": 3500.0, "median": 3800.0, "high": 4250.0, "unit": "kg/ha" },   // null without an official row; show it when basis == "your_past_yield"
    "basis": "official_reference",     // "official_reference" | "your_past_yield" (typical from >= 2 past seasons)
    "level": "state",                  // "district" | "state" | "all_india"
    "statistic": "min/median/max of yearly yields",   // or "min/median/max of your recorded seasons"
    "years": "2019-20 to 2023-24",
    "reference_season": "Kharif",      // season of the reference row ("Total" when only annual data exists)
    "source": "Agricultural Statistics at a Glance 2024, Table x.x (DES, MoA&FW)",
    "source_url": "https://...",
    "message": null,                   // e.g. "No district or state reference; the all-India reference is used." or, when
                                       // available=false, "No official yield reference for this crop and location, so no yield estimate is shown."
    "product": "paddy",                // unit of low/typical/high: "paddy" (rice) | "lint" (cotton official) | null (as recorded / as published)
    "official_product": "milled rice", // what the official statistic measures: "milled rice" | "lint" | null
    "conversion": {                    // null unless a conversion was applied (rice only)
      "from": "milled rice", "to": "paddy", "factor": 0.67, "formula": "paddy = rice / 0.67",
      "basis": "Government of India procurement out-turn ratio (raw rice), fixed on the Gokak Committee recommendation",
      "source": "https://cag.gov.in/uploads/download_audit_report/2015/Union_Performance_Procurement_Milling_of_Paddy_Central_Pool_31_2015_exe-sum.pdf",
      "source_title": "CAG Report No. 31 of 2015: Performance Audit of Procurement and Milling of Paddy for the Central Pool",
      "published_per_ha": { "low": 2417.0, "median": 2553.0, "high": 2622.0, "unit": "kg/ha", "product": "milled rice" }
    }
  },
  "past_yield": {
    "seasons": 2,
    "median_kg_per_ha": 4100.0,        // null when no past records with area
    "used_as_typical": true,
    "records": [ { "crop_cycle_id": "uuid", "season": "Kharif 2025", "actual_yield_kg": 5000.0, "area_ha": 1.2, "kg_per_ha": 4166.7 } ]
  },
  "price": {
    "available": true,
    "basis": "mandi",                  // "mandi" | "msp" | null
    "rs_per_quintal": 2300.0,          // modal (mandi median of modal prices) or MSP
    "min_rs_per_quintal": 2200.0, "max_rs_per_quintal": 2400.0,   // mandi only, else null
    "markets": [ { "market": "Khanna", "district": "Ludhiana", "state": "Punjab", "arrival_date": "2026-12-02",
                   "min_price": 2200.0, "max_price": 2400.0, "modal_price": 2300.0, "variety": "Common", "commodity": "Paddy(Common)" } ],
    "scope": "district",               // mandi matching scope: "district" | "state" | null
    "date_from": "2026-11-30", "date_to": "2026-12-02",
    "source": "Agmarknet via data.gov.in", "source_url": "https://www.data.gov.in/...",
    "fetched_at": "...",
    "mandi_status": "ok",              // "ok" | "no_api_key" | "no_records" | "unavailable" | "no_commodity_mapping"
    "msp": { "rs_per_quintal": 2441.0, "marketing_season": "KMS 2026-27", "variety": "Common", "official_crop": "Paddy",
             "source": "PIB: Cabinet approves ...", "source_url": "https://www.pib.gov.in/...", "announced_on": "2026-05-13",
             "note": "MSP is the price at which notified crops can be procured ... not a market price.",
             "variety_note": null },   // Basmati variety: "No MSP is notified for Basmati; the MSP shown is for Common paddy. Basmati usually sells above MSP."; msp itself may be null
    "message": "Mandi prices unavailable (no data.gov.in API key configured); showing MSP."   // or null
  },
  "income": {
    "available": true,
    "currency": "INR",
    "basis": "mandi_modal",            // "mandi_modal" | "msp" | null
    "gross": { "low": 96600.0, "typical": 110400.0, "high": 117300.0 },
    "at_msp": { "low": ..., "typical": ..., "high": ... },     // only when mandi price AND MSP both exist, else null
    "costs": { "seed_cost_inr": 3000.0, "input_costs_inr": 20000.0, "total": 23000.0 },   // null if neither entered
    "net": { "low": 73600.0, "typical": 87400.0, "high": 94300.0 },                    // null unless costs entered
    "message": null,                   // e.g. "No price data available, so no income estimate."
    "reason": null                     // when available=false: "no_yield" | "no_price" | "unit_mismatch" (cotton lint yield x kapas price)
  },
  "risks": [
    { "type": "weather_alert", "code": "heavy_rain", "severity": "warning", "date": "2026-12-05", "text": "Heavy rain forecast ... may reduce yield." },
    { "type": "disease_analysis", "analysis_id": "uuid", "condition": "Brown spot", "health_status": "unhealthy", "date": "2026-11-20", "text": "... may reduce yield." }
  ],
  "disclaimers": [ "This is an estimate, not a guarantee.", "..." ]
}
```
- If `yield.available` is false, `income.available` is false and `low/typical/high` are null.
- If `price.available` is false: `income.available=false`, `income.message="No price data available, so no income estimate."`.
- `net` is never computed without costs. Net may be negative.


- `yield.low/typical/high` are for the whole area (`area.value_ha`); `per_ha` are kg/ha. Divide kg by 100 for quintals.
- When `yield.basis == "your_past_yield"` and an official row exists, the range is widened to include the farmer's own
  typical; show `official_per_ha` next to it ("Official range").
- `past_yield.records` only counts earlier cycles of the same crop on the same field with `actual_yield_kg`; area is
  that cycle's `sown_area_ha` or the field area.
- `risks` texts are ready to show; they never change the numbers.
- `disclaimers` (array of strings) always has 4 items; Rice and Cotton get a 5th unit note (see below).
- **Rice (REVIEW Q-01/Q-02):** official rice yields (DES/ASAG) are milled rice; prices and MSP are per quintal of paddy.
  The official low/median/high (and `official_per_ha`) are converted to paddy with the Government of India procurement
  out-turn ratio for raw rice, 67 % (paddy = rice / 0.67; CAG Report No. 31 of 2015, Gokak Committee). The published
  values stay in `yield.conversion.published_per_ha`. The farmer's own past yields are paddy and are not converted, so
  the whole range is paddy. Show `yield.conversion` next to the yield.
- **Cotton (REVIEW Q-06):** official cotton yields are lint (DES bales x 170 kg); prices and MSP are kapas; no official
  conversion is adopted. With an official row the yield is shown (`product: "lint"`) and the price is returned, but
  `income.available=false`, `gross/net/at_msp=null`, `reason: "unit_mismatch"`, message "Cotton yield statistics are for
  lint; the price is for kapas (seed cotton); there is no verified conversion, ...". With >= 2 recorded seasons the range
  uses only the farmer's own (kapas) harvests (`official_product: "lint"`, official lint range in `official_per_ha`), and
  income is computed. (No cotton reference ships today.)
- **Basmati (REVIEW Q-07):** a variety containing "Basmati" gets the Common paddy MSP with `msp.variety_note`; when MSP
  is the price basis the note is also appended to `price.message`.
- **Archived fields/farms (REVIEW Q-08):** `GET /weather/alerts?active=true` and the alerts in the field forecast exclude
  alerts of archived fields or farms (history with `active=false` still lists them).
- **Worker (REVIEW S-07):** one alert pass stops cleanly between grid cells after `AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS`
  (default 600); the remaining cells go first next cycle (`time_budget_hit` in the logged counts).

## 4. What data is actually behind it (2026-12-03)
- **Yield reference** (`data/reference/yields.csv`): **all-India level only**, 24 crop/season rows for Rice, Wheat,
  Maize, Sorghum (Jowar), Pearl Millet (Bajra), Pigeon Pea (Tur), Chickpea (Gram), Urad, Moong, Groundnut, Mustard,
  Soybean — min/median/max of 2016-17 to 2020-21 from "Agricultural Statistics at a Glance 2021" (DES). So every estimate
  currently says `level: "all_india"`. No reference (→ "not available") for Cotton, Chilli, Tomato, Potato, Onion,
  Peas, Bhindi, Sugarcane, Turmeric, Cumin, Sesame, Other. District/state rows appear after the owner runs
  `scripts/reference/build_yield_reference.py` with DES APY data.
- **MSP** (`data/reference/msp.csv`): KMS 2026-27 (14 kharif crops), RMS 2026-27 and RMS 2027-28 (6 rabi crops) from PIB.
  Catalog crops with MSP: Rice (paddy), Sorghum, Pearl Millet, Maize, Pigeon Pea, Moong, Urad, Groundnut, Soybean,
  Sesame, Cotton, Wheat, Chickpea, Mustard. Season mapping: "Kharif 2026" → KMS 2026-27, "Rabi 2026" or
  "Rabi 2026-27" → RMS 2027-28; otherwise the latest notified season with a note.
- **Mandi prices**: only with `DATA_GOV_IN_API_KEY`. In dev it is normally unset → `mandi_status: "no_api_key"` and
  MSP is used; crops without MSP (Tomato, Onion, ...) then show "No price data available" and no income.

## 5. Other notes for the frontend
- Weather days are IST calendar days. `weather_code` is WMO (0 clear, 1-3 cloud, 45/48 fog, 51-67 drizzle/rain,
  71-77 snow, 80-82 showers, 95 thunderstorm, 96/99 thunderstorm with hail).
- `GET /weather/fields/{id}` calls Open-Meteo live, or MET Norway when Open-Meteo fails (cached 30 min per ~5 km cell). It is per field; for a dashboard
  card per farm, call it for each active field (or the first located one).
- Alert notifications use the existing bell: `notification_type == "weather_alert"`, `resource_id` = alert id.
- Fields: a location comes from `boundary` (centroid) or the field's `latitude`/`longitude`. Farms have no coordinates.
- Crop cycle responses now always include the 9 new keys (null when empty).
- Errors: 404 for anything not owned; 422 for validation (string `detail` for the area/yield rules, list for pydantic).
