# Farm planning — security and QA review (2026-12-03)

Scope: SPEC.md, BACKEND_NOTES.md, FRONTEND_NOTES.md; `database/models/{farm_planning,crop_cycle,user}.py`; migration
`f8c1a2b3d4e5`; `backend/app/services/{weather_alerts,yield_reference,market_prices,estimates,weather}.py`; routes
`backend/app/api/v1/{weather_alerts,estimates,crop_cycles,users,field_services}.py`; `scripts/drone/run_drone_worker.py`;
`scripts/reference/build_yield_reference.py`; `data/reference/*`; `frontend/farm/*.js` and the wiring in `app.js`, `index.html`, `i18n.js`.

New tests: `tests/test_security_farm_unit.py` (11), `tests/test_security_farm_api.py` (7, DB), `tests/test_qa_farm_flows.py`
(9 + 1 expected failure documenting Q-01, DB), `tests/frontend/farm_review.test.mjs` (2). One existing frontend test
(`farm_logic.test.mjs`, upper bound) was updated for the Q-04 fix.

## 1. Security findings

| ID | Severity | Finding | Status |
|---|---|---|---|
| S-01 | Medium | **data.gov.in API key in logs.** The key is a query parameter, and httpx logs every request URL at INFO (`HTTP Request: GET ...?api-key=<key>`). Any process with INFO logging (for example `logging.basicConfig(level=INFO)` as the worker does, or an INFO log config for uvicorn) wrote the key to logs. Confirmed by reproduction. The service's own logging was already careful (exception type only). | **Fixed**: a logging filter on the `httpx`/`httpcore` loggers in `market_prices.py` replaces `api-key=...` with `[REDACTED]`. Test: `test_api_key_is_redacted_from_httpx_info_logs`. |
| S-02 | Info (verified OK) | SSRF / URL injection: the host and path are fixed (env override only); state/district/coordinates go through httpx `params` (encoded), and coordinates are floats rounded to 2 decimals. Injected `&api-key=`/`filters[...]`/`#`/`../` stay inside one parameter value. Redirects are not followed. | OK. Tests: `test_place_strings_cannot_inject_query_parameters_or_change_host`, `test_forecast_request_has_fixed_host_and_numeric_coordinates_only`. |
| S-03 | Medium | **Unbounded in-process forecast cache.** Each new 0.05° grid cell (a user can PATCH a field's lat/lon and call the forecast endpoint repeatedly) added an entry forever (memory growth). | **Fixed**: `_store()` caps the cache at 5,000 entries, dropping expired then oldest entries. Test: `test_forecast_cache_is_bounded`. |
| S-04 | Medium | **No back-off after data.gov.in failures.** Failures are (correctly) not cached, so every estimate request called the API again: up to 6 pages x 15 s per scope, two scopes, i.e. a request could block for minutes and each page view re-hits the provider. | **Fixed**: a 10-minute per-place back-off after an `unavailable` result (in-process, bounded). Test: `test_failed_fetch_backs_off_instead_of_calling_on_every_request`. |
| S-05 | Medium | **Worker call cap starves the same cells.** With more than `AGRIGUARDIAN_WEATHER_MAX_CALLS_PER_CYCLE` (400) grid cells, cells were always processed in sorted order, so cells after the 400th never received alerts. | **Fixed**: the start cell rotates; the skipped cells go first next cycle. Test: `test_call_cap_rotates_so_no_cell_is_starved`. |
| S-06 | Low | **Build script download** (`--download-apy`) from a third-party mirror had no size limit and accepted a redirect to plain http. | **Fixed**: 512 MB cap (partial file removed) and the final URL must be https. Tests: `BuildScriptDownloadTests`. CSV parsing itself is safe (stdlib `csv`, numbers parsed with `float`, rows with bad units / non-positive area / unknown crops skipped, no paths taken from data, no zip handling). |
| S-07 | Low | Worker resource limits: Open-Meteo calls are 5 s timeout x 2 attempts and stop after 3 consecutive failures, but a slow-but-successful provider (e.g. 4.9 s per call x 400 cells) can occupy the shared drone worker loop for ~30 min per pass, delaying drone jobs. | **Fixed** (2026-12-04): per-pass wall-clock budget `AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS` (default 600 s); the pass stops between cells (each processed cell already committed) and the remaining cells go first next cycle; counts report `time_budget_hit`. Test: `test_pass_time_budget_stops_cleanly_and_resumes_next_cycle`. |
| S-08 | Low | `yields.csv` built from the APY download copies state/district names verbatim; a value starting with `=`/`+`/`@` would be a formula if the owner opens the CSV in Excel. Not used in the API except for matching. | **Fixed** (2026-12-04): `write_rows()` in the build script prefixes text cells starting with `=`, `+`, `-`, `@`, tab or CR with `'` (numeric columns untouched; lookup matching ignores it). Test: `test_formula_prefixes_are_escaped_in_yields_csv`. |
| S-09 | Info (verified OK) | Authn: all new routes return 401 without a token. IDOR: weather forecast, alert dismiss, alert lists, estimate, crop-cycle get/patch/create via another user's field (or via one's own field with another user's cycle id) all return 404 and change nothing; preferences are per user. | OK. Tests in `test_security_farm_api.py`. |
| S-10 | Info (verified OK) | Mass assignment: crop-cycle create/patch ignore `id`, `field_id`, `created_at`; `PATCH /users/me` ignores `role` and `weather_alerts_enabled`; `PATCH /users/me/preferences` forbids extra keys. | OK. Tests. |
| S-11 | Info (verified OK) | API key never returned or stored: not in estimate responses (success or 403 error), not in `market_price_cache` (normalised fields only), not in exception logs. | OK. Test `test_api_key_never_in_estimate_responses_or_cache` + S-01. |
| S-12 | Info (verified OK) | Notification/push content: Web Push is generic ("Open AgriGuardian for the field, date and advice.", url `/#weather-alerts`), no field name or coordinates; in-app notifications go only to the farm owner. | OK. Test `test_push_is_generic_and_notifications_go_only_to_the_owner`. |
| S-13 | Info (verified OK) | Frontend XSS: all server/provider text is set via `textContent` (`drone/dom.js el()`); links only for `https:` URLs (`safeHttpsUrl` / `sourceLink`, `rel=noopener noreferrer`); route params are `encodeURIComponent`-ed into API paths. Headless Chrome with hostile mandi names, advice, seed source, notes and `javascript:` source URLs: no script ran, no unsafe link, no injected element. | OK. Browser run + `farm_review.test.mjs`. |
| S-14 | Info | Cache poisoning: the forecast cache is keyed by grid cell and filled only from Open-Meteo; the mandi cache is keyed by normalised state/district and every record is re-checked against the place before caching, so a user cannot inject records into another user's estimate. Shared cache across users is public data. | OK. |

## 2. QA matrix

| Area | Case | Result |
|---|---|---|
| Fields | create with boundary (centroid used), with lat/lon, without location, with only latitude | PASS |
| Forecast endpoint | ok (boundary_centroid / field_point), not_configured+no_location, add lat/lon later -> ok | PASS |
| Forecast endpoint | unavailable on HTTP 503, non-JSON, JSON list, missing daily; provider_adapter_unavailable | PASS |
| Worker thresholds | rain 64.4 none / 64.5 heavy / 115.5 heavy / 115.6 very heavy / 204.4 very heavy / 204.5 extreme | PASS |
| Worker thresholds | gust 49.9/50; heat 39.9/40/44.9/45 (severe); cold 2.1/2.0; WMO 82 none, 95 warning, 96/99 severe, hourly 99 picked up; nulls never alert | PASS |
| Worker | every alert has rule, advice, tomorrow's date; one notification per alert | PASS |
| Dedupe / upgrade | same forecast twice -> 1 alert, 1 notification; heavy -> extreme upgrades same row, re-opens a dismissed alert, notifies again ("extreme" in title) | PASS |
| Dismiss | dismiss is idempotent; same-severity re-run keeps it dismissed | PASS |
| Preference off | no alerts/notifications for new forecasts; forecast flags still shown with `alerts_enabled: false` | PASS |
| Crop record | all 9 new fields round-trip; each irrigation value; limits 120/100/2000 chars; 0 values; sown = field x 1.05 exactly | PASS (after Q-03, Q-04 fixes) |
| Crop record | 422 for sown 0/negative/above +5%, negative kg/₹, ₹ ≥ 10^12, over-long text, bad enum case, yield before harvest, harvest before sowing, null crop_name; PATCH clears with null/blank | PASS |
| Estimate wheat | shipped all-India reference, MSP RMS 2027-28, per-ha x area = total, gross = kg/100 x ₹/q, net only with costs (incl. decimals) | PASS |
| Estimate rice | Kharif reference converted to paddy (÷ 0.67), paddy MSP 2441, `yield.conversion`, 5th unit note | PASS (Q-01 fixed) |
| Estimate tomato | no reference, no MSP -> no yield/no income; with 2 past harvests -> own-yield range, still no price | PASS |
| Estimate potato | reference but no MSP and no key -> no price, no income | PASS |
| Mandi | success (median of modal, inverted min/max row dropped, case-insensitive keys, at_msp shown), no key, 403, HTML body, bad records type, timeout -> MSP or "no price" | PASS |
| Numeric sanity | rice income in paddy terms | PASS (Q-01 fixed) |
| Estimate cotton / basmati | lint yield + kapas price -> no income; basmati -> Common paddy MSP note | PASS (Q-06, Q-07) |
| Frontend | `node --test tests/frontend/*.test.mjs` | PASS (82) |
| Browser | overview, weather alerts, crop cycle + estimate (rice, tomato), farms form; desktop + 390 px; Hindi; dismiss + toggle | PASS after Q-05 fix; no page errors |
| Live providers | real Open-Meteo / data.gov.in calls | NOT RUN (no network use by design; no API key) |
| Migration | upgrade/downgrade of f8c1a2b3d4e5 | PASS via existing `tests/test_migrations.py` in the full suite |

Screenshots: `/tmp/qa/farm_shots/*.png` (report `/tmp/qa/farm_shots/report.json`, script `/tmp/qa/farm_browser.py`).

## 3. Bugs

| ID | Severity | Bug | Status |
|---|---|---|---|
| Q-01 | High (numbers) | **Rice income is understated by about one third.** DES/ASAG rice yields are milled rice; mandi prices and MSP are per quintal of paddy. Income = rice kg x paddy price. Example (1 ha, Kharif, MSP): 2,553 kg x ₹2,441/q = ₹62,319, while the paddy equivalent at the Government's 67 % out-turn ratio is about 3,810 kg = ₹93,000. A disclaimer is shown, but the headline range is wrong in one direction. **Recommendation:** convert official rice yield to paddy with the Government of India out-turn ratio for raw rice, 67 % (paddy = rice / 0.67). Source: CAG Report No. 31 of 2015 (Performance Audit of Procurement, Milling of Paddy for Central Pool), which records the 67 % OTR for raw rice fixed per the Gokak Committee recommendation (https://cag.gov.in/uploads/download_audit_report/2015/Union_Performance_Procurement_Milling_of_Paddy_Central_Pool_31_2015_exe-sum.pdf). Label it as a procurement norm. | **Fixed** (2026-12-04, PM decision): official low/median/high converted to paddy at 67 % (paddy = rice / 0.67), labelled in `yield.conversion` (source re-checked in the CAG report: "67 per cent out-turn ratio for raw rice", Gokak Committee recommendation); published values kept in `conversion.published_per_ha`; the old "may be understated" caveat replaced by an accurate note. `test_bug_rice_income_should_use_paddy_equivalent_yield` now passes (expectedFailure removed, assertions extended to low/high). |
| Q-02 | Medium | **Rice: mixed units when past harvests exist.** The farmer records paddy kg; with ≥ 2 seasons the typical becomes the farmer's paddy yield while low/high stay official milled-rice values, so the range is e.g. low 2,417 / typical 4,100 / high 4,100 kg/ha (typical = high). Resolving Q-01 (convert the official range to paddy) also fixes this. | **Fixed** with Q-01: farmer paddy yields are not converted; the range is all paddy (e.g. 3,607.5 / 4,100 / 4,100 kg/ha). Test `test_rice_past_paddy_yields_are_not_converted_and_range_is_all_paddy`. |
| Q-03 | Low | Sown area exactly field area + 5 % was rejected for many areas (e.g. 0.57 ha -> 0.5985 ha) because `0.57 * 1.05` rounds below 0.5985 in floating point (913 of 20,000 two-decimal areas affected). Server and client. | **Fixed** (1e-9 slack in `crop_cycles.py` and `farm/logic.js`); tests. |
| Q-04 | Medium | ₹ fields accepted up to 10^12 but the column is NUMERIC(14,2) (< 10^12) -> HTTP 500 (`numeric field overflow`) for 1e12. | **Fixed**: limit 999,999,999,999 in the schema and client; tests updated. |
| Q-05 | Medium | Opening `/#weather-alerts` directly (the Web Push target) rendered before the workspace loaded and showed "Add a field to see its weather forecast" for accounts with fields; it never refreshed. | **Fixed**: `setFarmRecords()` re-renders the alerts page once when the first records arrive. Verified in headless Chrome. |
| Q-06 | Medium | **Cotton (latent):** if the owner builds district/state rows with the APY script, cotton yields are lint (bales x 170 kg) while prices and MSP are for kapas, so income would be roughly 3x too low. Today no cotton reference ships, so cotton shows no estimate. No explicit official ginning out-turn factor was found (the Ministry of Textiles cotton note gives bale weight 170 kg only); do not invent one. Recommendation: suppress the income for cotton from official lint yields (or exclude cotton from the reference build) until an official factor is adopted. | **Fixed** (2026-12-04): with an official lint row the price is returned but income is null (`reason: "unit_mismatch"`, message "Cotton yield statistics are for lint; the price is for kapas ...; no verified conversion"); with >= 2 recorded seasons only the farmer's kapas yields are used. Test `test_cotton_lint_reference_with_kapas_price_has_no_income`. |
| Q-07 | Low | MSP fallback for a Basmati variety uses the Common paddy MSP (basmati is not an MSP-notified variety and trades well above it). | **Fixed** (2026-12-04): `msp.variety_note` (and `price.message` when MSP is the basis): "No MSP is notified for Basmati; the MSP shown is for Common paddy. Basmati usually sells above MSP." No number invented. Test `test_basmati_variety_says_msp_is_for_common_paddy`. |
| Q-08 | Low | Alerts for archived fields stay in the active list and keep being shown until their date passes (the worker stops creating new ones). | **Fixed** (2026-12-04): active lists exclude alerts of archived fields and farms; history (`active=false`) keeps them. Test `test_alerts_of_archived_fields_and_farms_leave_active_lists`. |
| Q-09 | Low | IMD rain categories are 24 h from 08:30 IST; Open-Meteo daily sums are calendar days. Documented in the code; borderline days may differ from IMD bulletins. | Accepted (documented). |

## 4. Changed files
- `backend/app/services/market_prices.py` (S-01 log redaction, S-04 back-off, `clear_failure_backoff()`)
- `backend/app/services/weather_alerts.py` (S-03 bounded cache, S-05 rotation)
- `scripts/reference/build_yield_reference.py` (S-06)
- `backend/app/api/v1/crop_cycles.py` (Q-03), `backend/app/schemas/crop_cycle.py` (Q-04) — CRLF preserved
- `frontend/farm/logic.js` (Q-03, Q-04), `frontend/farm/index.js` (Q-05), `tests/frontend/farm_logic.test.mjs` (bound)
- Follow-up fixes (2026-12-04, PM decisions): `backend/app/services/estimates.py` (Q-01/Q-02 rice paddy conversion,
  Q-06 cotton income), `market_prices.py` (Q-07 basmati note), `weather_alerts.py` (Q-08 archived, S-07 pass budget),
  `scripts/reference/build_yield_reference.py` (S-08), `frontend/farm/estimate.js` + `strings.js` (show conversion,
  cotton and basmati messages), tests in `test_qa_farm_flows.py`, `test_security_farm_unit.py`, `farm_ui_contract.test.mjs`.

## 5. Test runs (final)
- 2026-12-04 after the follow-up fixes: `python3 -m pytest -q tests --ignore=tests/test_live_ai_inference.py`:
  **291 passed, 0 xfailed**, 258 subtests (Q-01 test now passes; +5 new tests). `node --test tests/frontend/*.test.mjs`:
  **85 passed** (+3 estimate panel tests).
- Review run (2026-12-03): 285 passed, 1 xfailed (Q-01); 82 frontend tests.

## 6. Verdict
**Ship.** No Critical issues; authz, IDOR, mass assignment, XSS and key handling hold. All Medium/High findings are
fixed with tests, including the rice paddy conversion (Q-01/Q-02) and cotton income suppression (Q-06). Q-09 is
accepted and documented.
