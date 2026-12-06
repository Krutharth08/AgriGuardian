"""MET Norway fallback for Open-Meteo (backend/app/services/met_norway.py + weather.py).

Both providers are mocked at the HTTP layer (httpx.MockTransport on weather._transport, routed by host);
nothing goes online. Covers: 429/5xx/timeout -> fallback, both down -> unavailable (fail closed),
symbol -> WMO mapping, m/s -> km/h, IST day aggregation across the UTC/IST boundary and the 1 h -> 6 h
switch, ToS behaviour (User-Agent, coordinate decimals, Expires / If-Modified-Since cache, 429 back-off,
no off-host redirects), the preflight gate with values MET does not provide, and alert rules from MET data.
"""
from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx

from backend.app.services import met_norway, weather, weather_alerts


IST = met_norway.IST
DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def entry(moment, *, temp=25.0, wind=2.0, gust=None, rh=60.0, one=None, six=None, twelve=None) -> dict:
    """One MET timeseries entry. one/six/twelve: (symbol, precip_mm[, extra details dict])."""
    instant = {"air_temperature": temp, "wind_speed": wind, "relative_humidity": rh, "air_pressure_at_sea_level": 1010.0}
    if gust is not None:
        instant["wind_speed_of_gust"] = gust
    data = {"instant": {"details": instant}}
    for name, block in (("next_1_hours", one), ("next_6_hours", six), ("next_12_hours", twelve)):
        if block is None:
            continue
        symbol, precip, *extra = block
        details = {} if precip is None else {"precipitation_amount": precip}
        details.update(extra[0] if extra else {})
        data[name] = {"summary": {"symbol_code": symbol}, "details": details}
    return {"time": stamp(moment), "data": data}


def met_body(timeseries: list[dict]) -> dict:
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [75.85, 30.9, 250]},
            "properties": {"meta": {"updated_at": "2026-12-06T10:00:00Z",
                                    "units": {"air_temperature": "celsius", "precipitation_amount": "mm", "wind_speed": "m/s"}},
                           "timeseries": timeseries}}


def realistic_series(start: datetime, values, *, hourly_hours: int = 60, total_hours: int = 9 * 24) -> list[dict]:
    """Hourly steps for `hourly_hours`, then 6-hourly steps on 00/06/12/18 UTC, like Locationforecast.

    values(moment) -> dict(precip=mm per hour, symbol=..., temp=..., wind=m/s, gust=m/s|None, prob=%|None).
    """
    series = []
    for hour in range(hourly_hours):
        moment = start + timedelta(hours=hour)
        v = values(moment)
        six_total = sum(values(moment + timedelta(hours=k))["precip"] for k in range(6))
        prob = {"probability_of_precipitation": v["prob"]} if v.get("prob") is not None else {}
        series.append(entry(moment, temp=v["temp"], wind=v["wind"], gust=v.get("gust"),
                            one=(v["symbol"], v["precip"], prob), six=(v["symbol"], six_total)))
    moment = start + timedelta(hours=hourly_hours)
    while moment.hour % 6:
        moment += timedelta(hours=1)
    # the last hourly step's next_6_hours bridges to the first 6-hourly step; the adapter clips the overlap
    while moment < start + timedelta(hours=total_hours):
        v = values(moment)
        six_total = sum(values(moment + timedelta(hours=k))["precip"] for k in range(6))
        series.append(entry(moment, temp=v["temp"], wind=v["wind"], gust=v.get("gust"),
                            six=(v["symbol"], six_total, {"air_temperature_max": v["temp"], "air_temperature_min": v["temp"]})))
        moment += timedelta(hours=6)
    return series


def calm(_moment):
    return {"precip": 0.0, "symbol": "clearsky_day", "temp": 25.0, "wind": 2.0, "gust": None, "prob": None}


def routed(open_meteo, met, log=None):
    """MockTransport routing by host; `log` collects every request."""
    def handler(request):
        if log is not None:
            log.append(request)
        if request.url.host == "api.open-meteo.com":
            return open_meteo(request)
        if request.url.host == "api.met.no":
            return met(request)
        raise AssertionError(f"unexpected host {request.url.host}")
    return httpx.MockTransport(handler)


def met_ok(timeseries, *, expires_in=1800, last_modified="Sun, 06 Dec 2026 10:00:00 GMT"):
    def respond(_request):
        expires = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=expires_in), usegmt=True)
        return httpx.Response(200, json=met_body(timeseries), headers={"Expires": expires, "Last-Modified": last_modified})
    return respond


def now_hour() -> datetime:
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)


class Base(unittest.TestCase):
    def setUp(self):
        met_norway.reset_state()
        weather_alerts.clear_cache()
        self.interval = patch.object(met_norway, "MIN_INTERVAL_S", 0.0)
        self.interval.start()

    def tearDown(self):
        self.interval.stop()
        weather._transport = None
        weather._met_transport = None
        met_norway.reset_state()
        weather_alerts.clear_cache()


# ------------------------------------------------------------------ pure mapping / conversion
class SymbolMappingTests(unittest.TestCase):
    def test_symbols_map_to_closest_wmo_codes(self):
        cases = {
            "clearsky_day": 0, "clearsky_night": 0, "clearsky_polartwilight": 0, "fair_day": 1, "partlycloudy_night": 2,
            "cloudy": 3, "fog": 45, "lightrain": 61, "rain": 63, "heavyrain": 65,
            "lightrainshowers_day": 80, "rainshowers_night": 81, "heavyrainshowers_day": 82,
            "lightsnow": 71, "snow": 73, "heavysnow": 75, "snowshowers_day": 85, "heavysnowshowers_night": 86,
            "lightsleet": 71, "sleet": 73, "heavysleet": 75, "sleetshowers_day": 85,
            "heavyrainandthunder": 95, "rainandthunder": 95, "lightrainandthunder": 95,
            "rainshowersandthunder_day": 95, "heavysleetandthunder": 95, "snowandthunder": 95,
            "lightssleetshowersandthunder_day": 95, "lightssnowshowersandthunder_night": 95,  # MET's own spelling
        }
        for symbol, code in cases.items():
            with self.subTest(symbol=symbol):
                self.assertEqual(met_norway.symbol_to_wmo(symbol), code)

    def test_every_thunder_symbol_is_95_never_hail(self):
        for symbol, code in met_norway.SYMBOL_TO_WMO.items():
            if "thunder" in symbol:
                self.assertEqual(code, 95, symbol)
            self.assertNotIn(code, (96, 99), "MET symbols carry no hail")
        self.assertEqual(met_norway.symbol_to_wmo("extremerainandthunder_day"), 95, "unknown thunder symbol is still thunder")

    def test_unknown_or_bad_symbols_are_not_guessed(self):
        for bad in (None, "", 42, "sandstorm", "partly cloudy"):
            self.assertIsNone(met_norway.symbol_to_wmo(bad))

    def test_all_codes_are_known_to_the_ui_table(self):
        known = {0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99}
        self.assertLessEqual(set(met_norway.SYMBOL_TO_WMO.values()), known)

    def test_wind_unit_conversion(self):
        self.assertEqual(met_norway.ms_to_kmh(10), 36.0)
        self.assertEqual(met_norway.ms_to_kmh(13.9), 50.0)
        self.assertEqual(met_norway.ms_to_kmh(0), 0.0)
        for bad in (None, "5", True):
            self.assertIsNone(met_norway.ms_to_kmh(bad))

    def test_coordinates_never_exceed_four_decimals(self):
        for value, expected in ((30.123456, "30.12"), (-0.005, "-0.01"), (75.0, "75.00"), (12.3449999, "12.34")):
            text = met_norway.coordinate(value)
            self.assertEqual(text, expected)
            self.assertLessEqual(len(text.split(".")[1]), 4)


# ------------------------------------------------------------------ IST day aggregation
class DayAggregationTests(unittest.TestCase):
    def test_6h_block_across_ist_midnight_is_split_by_time(self):
        # 16Z and 17Z hourly (21:30-23:30 IST on Dec 7), then 18-24Z = 23:30-05:30 IST, then 00-06Z = 05:30-11:30 IST.
        series = [
            entry(utc("2026-12-07T16:00:00"), temp=20, one=("rain", 1.0), six=("rain", 99.0)),
            entry(utc("2026-12-07T17:00:00"), temp=19, one=("rain", 1.0), six=("rain", 99.0)),
            entry(utc("2026-12-07T18:00:00"), temp=18, one=("rain", 1.0), six=("heavyrainandthunder", 6.0)),
            entry(utc("2026-12-08T00:00:00"), temp=15, six=("rain", 6.0, {"air_temperature_min": 12.0, "air_temperature_max": 17.0})),
        ]
        built = met_norway.daily(series, start_day=utc("2026-12-07T00:00:00").date(), days=2)
        daily = built["daily"]
        self.assertEqual(daily["time"], ["2026-12-07", "2026-12-08"])
        # Dec 7: 1 + 1 + 6 * 0.5/6 = 2.5 ; Dec 8: 6 * 5.5/6 + 6 = 11.5 ; total conserved (14 mm).
        self.assertEqual(daily["precipitation_sum"], [2.5, 11.5])
        self.assertEqual(daily["coverage_hours"], [2.5, 11.5])
        self.assertEqual(daily["temperature_2m_max"], [20.0, 17.0])
        self.assertEqual(daily["temperature_2m_min"], [18.0, 12.0])
        self.assertEqual(daily["weather_code"], [63, 95], "the thunder block's midpoint (02:30 IST) is on Dec 8")
        # hourly codes put the thunder block under BOTH IST days it touches (conservative for alerts)
        thunder_days = {t[:10] for t, c in zip(built["hourly"]["time"], built["hourly"]["weather_code"]) if c == 95}
        self.assertEqual(thunder_days, {"2026-12-07", "2026-12-08"})
        self.assertEqual(daily["precipitation_probability_max"], [None, None], "compact-like data: no probability")
        self.assertEqual(daily["wind_gusts_10m_max"], [None, None])

    def test_hourly_to_6h_switch_does_not_double_count(self):
        # last hourly step at 13Z, next step at 18Z: 13Z uses its 6 h block (13-19Z); 18Z's block is clipped to 19-24Z.
        series = [
            entry(utc("2026-12-07T12:00:00"), one=("rain", 1.0), six=("rain", 50.0)),
            entry(utc("2026-12-07T13:00:00"), one=("rain", 1.0), six=("rain", 6.0)),
            entry(utc("2026-12-07T18:00:00"), six=("rain", 6.0)),
        ]
        periods = met_norway.intervals(series)
        self.assertEqual([(p["start"].hour, p["end"].hour) for p in periods], [(12, 13), (13, 19), (19, 0)])
        self.assertAlmostEqual(sum(p["precipitation_mm"] for p in periods), 1 + 6 + 5)

    def test_realistic_series_gives_7_days_with_full_coverage_after_today(self):
        start = utc("2026-12-06T10:00:00")  # 15:30 IST
        series = realistic_series(start, lambda m: {**calm(m), "precip": 0.5})
        built = met_norway.daily(series, start_day=start.astimezone(IST).date(), days=7)
        daily = built["daily"]
        self.assertEqual(len(daily["time"]), 7)
        self.assertEqual(daily["coverage_hours"][0], 8.5, "today only from 15:30 IST")
        self.assertEqual(daily["coverage_hours"][1:], [24.0] * 6)
        self.assertEqual(daily["precipitation_sum"][1:], [12.0] * 6, "0.5 mm/h x 24 h, hourly and 6-hourly parts alike")

    def test_days_without_data_are_null_not_zero(self):
        series = [entry(utc("2026-12-07T06:00:00"), one=("cloudy", 0.0))]
        daily = met_norway.daily(series, start_day=utc("2026-12-07T00:00:00").date(), days=3)["daily"]
        self.assertEqual(daily["precipitation_sum"], [0.0, None, None])
        self.assertEqual(daily["temperature_2m_max"], [25.0, None, None])

    def test_gusts_and_wind_converted_to_kmh(self):
        series = [entry(utc("2026-12-07T06:00:00"), wind=10.0, gust=15.0, one=("cloudy", 0.0)),
                  entry(utc("2026-12-07T07:00:00"), wind=12.0, one=("cloudy", 0.0))]
        daily = met_norway.daily(series, start_day=utc("2026-12-07T00:00:00").date(), days=1)["daily"]
        self.assertEqual(daily["wind_gusts_10m_max"], [54.0])
        self.assertEqual(daily["wind_speed_10m_max"], [43.2])


class CurrentConditionsTests(unittest.TestCase):
    def test_current_hour_and_next_hours(self):
        series = [entry(utc("2026-12-07T09:00:00"), wind=9.0, one=("rain", 3.0)),
                  entry(utc("2026-12-07T10:00:00"), wind=5.0, temp=31.0, rh=40.0, one=("cloudy", 0.0)),
                  entry(utc("2026-12-07T11:00:00"), wind=6.0, one=("lightrain", 0.2)),
                  entry(utc("2026-12-07T12:00:00"), wind=7.0, one=("cloudy", 0.0)),
                  entry(utc("2026-12-07T13:00:00"), wind=8.0, one=("cloudy", 0.0))]
        current, hourly = met_norway.current(series, now=utc("2026-12-07T10:20:00"))
        self.assertEqual(current["time"], "2026-12-07T15:30")
        self.assertEqual((current["wind_speed_10m"], current["temperature_2m"], current["relative_humidity_2m"]), (18.0, 31.0, 40.0))
        self.assertIsNone(current["wind_gusts_10m"])
        self.assertEqual(current["precipitation"], 0.0)
        self.assertEqual(hourly["precipitation"], [0.0, 0.2, 0.0])
        self.assertEqual(hourly["precipitation_probability"], [None, None, None])
        self.assertEqual(hourly["wind_speed_10m"], [18.0, 21.6, 25.2])

    def test_stale_or_future_only_data_gives_no_current_values(self):
        series = [entry(utc("2026-12-07T15:00:00"), one=("cloudy", 0.0))]
        current, hourly = met_norway.current(series, now=utc("2026-12-07T10:20:00"))
        self.assertTrue(all(value is None for value in current.values()))
        self.assertEqual(hourly["time"], [])


# ------------------------------------------------------------------ HTTP layer: fallback + ToS
class FallbackHttpTests(Base):
    def series(self, values=calm):
        return realistic_series(now_hour(), values)

    def test_open_meteo_429_uses_met_norway_once_without_retry(self):
        log = []
        weather._transport = routed(lambda r: httpx.Response(429), met_ok(self.series()), log)
        record = weather.fetch_forecast(30.123456, 75.987654)
        self.assertTrue(record["ok"])
        self.assertEqual((record["source"], record["provider"], record["source_name"]), ("met-norway", "met-norway", "MET Norway"))
        self.assertIn("Weather data from MET Norway", record["attribution"])
        self.assertEqual(record["license_url"], "https://creativecommons.org/licenses/by/4.0/")
        self.assertEqual(record["fallback_reason"], "open-meteo: HTTP 429")
        self.assertEqual([r.url.host for r in log], ["api.open-meteo.com", "api.met.no"], "no Open-Meteo retry after 429")
        met_request = log[1]
        self.assertEqual(met_request.url.path, "/weatherapi/locationforecast/2.0/complete")
        self.assertEqual(met_request.url.scheme, "https")
        self.assertEqual(dict(met_request.url.params), {"lat": "30.12", "lon": "75.99"})
        self.assertTrue(met_request.headers["User-Agent"].startswith("AgriGuardian/1.0 github.com/Krutharth08/AgriGuardian"))
        self.assertNotIn("If-Modified-Since", met_request.headers)
        daily = record["daily"]
        self.assertEqual(len(daily["time"]), 7)
        self.assertEqual(daily["time"][0], datetime.now(timezone.utc).astimezone(IST).date().isoformat())
        self.assertEqual(daily["precipitation_probability_max"], [None] * 7)

    def test_contact_from_environment_is_added_to_user_agent(self):
        log = []
        weather._transport = routed(lambda r: httpx.Response(429), met_ok(self.series()), log)
        with patch.dict(os.environ, {"AGRIGUARDIAN_MET_NORWAY_CONTACT": "ops@example.test"}):
            weather.fetch_forecast(30.1, 75.9)
        self.assertEqual(log[-1].headers["User-Agent"], "AgriGuardian/1.0 github.com/Krutharth08/AgriGuardian ops@example.test")

    def test_5xx_and_timeouts_fall_back(self):
        def timeout(request):
            raise httpx.ReadTimeout("slow", request=request)

        for name, failing in (("503", lambda r: httpx.Response(503)), ("500", lambda r: httpx.Response(500)), ("timeout", timeout),
                              ("connect", lambda r: (_ for _ in ()).throw(httpx.ConnectError("down", request=r)))):
            with self.subTest(failure=name):
                met_norway.reset_state()
                log = []
                weather._transport = routed(failing, met_ok(self.series()), log)
                record = weather.fetch_forecast(30.5, 75.5)
                self.assertTrue(record["ok"])
                self.assertEqual(record["provider"], "met-norway")
                self.assertEqual([r.url.host for r in log].count("api.open-meteo.com"), 2, "Open-Meteo keeps its one retry for 5xx/timeouts")

    def test_open_meteo_ok_never_calls_met(self):
        log = []
        today = datetime.now(timezone.utc).astimezone(IST).date()
        body = {"daily": {"time": [(today + timedelta(days=i)).isoformat() for i in range(7)], "precipitation_sum": [0] * 7}}
        weather._transport = routed(lambda r: httpx.Response(200, json=body), met_ok(self.series()), log)
        record = weather.fetch_forecast(30.5, 75.5)
        self.assertEqual((record["ok"], record["provider"], record["source_name"]), (True, "open-meteo", "Open-Meteo"))
        self.assertEqual([r.url.host for r in log], ["api.open-meteo.com"])

    def test_both_fail_is_unavailable(self):
        for name, met in (("met 500", lambda r: httpx.Response(500)), ("met 429", lambda r: httpx.Response(429)),
                          ("met 403", lambda r: httpx.Response(403)), ("met not json", lambda r: httpx.Response(200, text="<html>")),
                          ("met no timeseries", lambda r: httpx.Response(200, json={"properties": {"timeseries": []}})),
                          ("met list", lambda r: httpx.Response(200, json=[1, 2])),
                          ("met data far in the past", met_ok([entry(utc("2020-01-01T00:00:00"), one=("rain", 1.0))]))):
            with self.subTest(failure=name):
                met_norway.reset_state()
                weather._transport = routed(lambda r: httpx.Response(429), met)
                record = weather.fetch_forecast(30.5, 75.5)
                self.assertFalse(record["ok"])
                self.assertEqual(record["error"], "HTTP 429")
                self.assertTrue(record["fallback_error"])
                self.assertEqual(record["providers_tried"], ["open-meteo", "met-norway"])
                self.assertIsNone(record["daily"])
                self.assertEqual(weather_alerts.summarize(record), [])
                pre = weather.fetch(30.5, 75.5)
                self.assertEqual(weather.evaluate(pre, "survey")[:2], (False, [weather.UNAVAILABLE]))

    def test_fallback_can_be_switched_off(self):
        log = []
        weather._transport = routed(lambda r: httpx.Response(429), met_ok(self.series()), log)
        with patch.dict(os.environ, {"AGRIGUARDIAN_MET_NORWAY_ENABLED": "0"}):
            self.assertFalse(weather.fetch_forecast(30.5, 75.5)["ok"])
        self.assertEqual([r.url.host for r in log], ["api.open-meteo.com"])

    def test_expires_cache_then_if_modified_since_and_304(self):
        log = []
        responses = [met_ok(self.series())]
        weather._transport = routed(lambda r: httpx.Response(429), lambda r: responses[-1](r), log)
        first = weather.fetch_forecast(30.5, 75.5)
        second = weather.fetch_forecast(30.5, 75.5)
        self.assertTrue(first["ok"] and second["ok"])
        self.assertEqual([r.url.host for r in log].count("api.met.no"), 1, "no identical MET request before Expires")
        responses.append(lambda r: httpx.Response(304, headers={"Expires": format_datetime(datetime.now(timezone.utc) + timedelta(hours=1), usegmt=True)}))
        with patch.object(met_norway, "_wall", lambda: datetime.now(timezone.utc).timestamp() + 3600):
            third = weather.fetch_forecast(30.5, 75.5)
        self.assertTrue(third["ok"])
        self.assertEqual(third["daily"], first["daily"], "304 keeps using the stored data")
        met_requests = [r for r in log if r.url.host == "api.met.no"]
        self.assertEqual(len(met_requests), 2)
        self.assertEqual(met_requests[1].headers["If-Modified-Since"], "Sun, 06 Dec 2026 10:00:00 GMT")

    def test_met_429_backs_off(self):
        log = []
        weather._transport = routed(lambda r: httpx.Response(429), lambda r: httpx.Response(429, headers={"Retry-After": "120"}), log)
        self.assertFalse(weather.fetch_forecast(30.5, 75.5)["ok"])
        self.assertFalse(weather.fetch_forecast(31.5, 76.5)["ok"])
        self.assertEqual([r.url.host for r in log].count("api.met.no"), 1, "stop MET traffic after a 429")
        with patch.object(met_norway, "_wall", lambda: datetime.now(timezone.utc).timestamp() + 121):
            weather.fetch_forecast(30.5, 75.5)
        self.assertEqual([r.url.host for r in log].count("api.met.no"), 2, "and resume after Retry-After")

    def test_redirects_only_on_the_met_host(self):
        log = []

        def met(request):
            if request.url.path.endswith("/complete"):
                return httpx.Response(301, headers={"Location": "https://evil.example/steal"})
            return httpx.Response(500)

        weather._transport = routed(lambda r: httpx.Response(429), met, log)
        self.assertFalse(weather.fetch_forecast(30.5, 75.5)["ok"])
        self.assertNotIn("evil.example", [r.url.host for r in log])

        series = self.series()

        def met_moved(request):
            if request.url.path.endswith("/complete"):
                return httpx.Response(308, headers={"Location": "https://api.met.no/weatherapi/locationforecast/2.0/complete-new?lat=30.50&lon=75.50"})
            return met_ok(series)(request)

        met_norway.reset_state()
        weather._transport = routed(lambda r: httpx.Response(429), met_moved, log)
        self.assertTrue(weather.fetch_forecast(30.5, 75.5)["ok"])

    def test_separate_met_transport_hook(self):
        weather._transport = httpx.MockTransport(lambda r: httpx.Response(429))
        weather._met_transport = httpx.MockTransport(met_ok(self.series()))
        self.assertEqual(weather.fetch_forecast(30.5, 75.5)["provider"], "met-norway")


# ------------------------------------------------------------------ preflight gate with MET data
class PreflightGateTests(Base):
    def run_fetch(self, values):
        weather._transport = routed(lambda r: httpx.Response(429), met_ok(realistic_series(now_hour() - timedelta(hours=1), values)))
        record = weather.fetch(30.5, 75.5)
        self.assertTrue(record["ok"])
        self.assertEqual(record["provider"], "met-norway")
        return record

    def test_spray_blocks_when_gusts_and_probability_are_missing(self):
        record = self.run_fetch(calm)
        ok, reasons, _ = weather.evaluate(record, "spray")
        self.assertFalse(ok)
        self.assertEqual(reasons[0], weather.UNAVAILABLE)
        self.assertEqual(reasons[1], "not provided by MET Norway: wind gusts, precipitation probability")

    def test_survey_passes_on_calm_data_and_blocks_on_wind_or_rain(self):
        self.assertEqual(weather.evaluate(self.run_fetch(calm), "survey")[:2], (True, []))
        met_norway.reset_state()
        ok, reasons, _ = weather.evaluate(self.run_fetch(lambda m: {**calm(m), "wind": 10.0}), "survey")
        self.assertFalse(ok)
        self.assertIn("wind 36 km/h > 20 km/h", reasons)
        met_norway.reset_state()
        ok, reasons, _ = weather.evaluate(self.run_fetch(lambda m: {**calm(m), "precip": 1.2, "symbol": "rain"}), "survey")
        self.assertFalse(ok)
        self.assertTrue(any(r.startswith("precipitation 1.2 mm > 0.5 mm") for r in reasons), reasons)

    def test_spray_with_full_data_applies_gust_and_rain_thresholds(self):
        full = lambda m: {**calm(m), "gust": 3.0, "prob": 10.0}  # noqa: E731 - Nordic-like data has both
        self.assertEqual(weather.evaluate(self.run_fetch(full), "spray")[:2], (True, []))
        met_norway.reset_state()
        ok, reasons, _ = weather.evaluate(self.run_fetch(lambda m: {**full(m), "gust": 5.0}), "spray")
        self.assertFalse(ok)
        self.assertIn("gusts 18 km/h > 15 km/h", reasons)
        met_norway.reset_state()
        ok, reasons, _ = weather.evaluate(self.run_fetch(lambda m: {**full(m), "prob": 60.0}), "spray")
        self.assertIn("precipitation probability 60% > 30% (next 2 h)", reasons)
        self.assertFalse(ok)

    def test_open_meteo_missing_values_keep_the_plain_reason(self):
        record = {"ok": True, "provider": "open-meteo", "current": {"wind_speed_10m": 1, "precipitation": 0}, "hourly": {}}
        self.assertEqual(weather.evaluate(record, "spray")[1], [weather.UNAVAILABLE])


# ------------------------------------------------------------------ alert rules from MET data
class AlertsFromMetTests(Base):
    def stormy_tomorrow(self):
        tomorrow = (datetime.now(timezone.utc).astimezone(IST) + timedelta(days=1)).date()

        def values(moment):
            if moment.astimezone(IST).date() == tomorrow:
                return {"precip": 4.0, "symbol": "heavyrainandthunder", "temp": 41.0, "wind": 15.0, "gust": None, "prob": None}
            return calm(moment)
        return tomorrow, values

    def test_heavy_rain_thunder_heat_and_sustained_wind_fire(self):
        tomorrow, values = self.stormy_tomorrow()
        weather._transport = routed(lambda r: httpx.Response(503), met_ok(realistic_series(now_hour(), values)))
        record = weather_alerts.get_forecast(30.5, 75.5)
        self.assertEqual(record["provider"], "met-norway")
        days = {day["date"]: day for day in weather_alerts.summarize(record)}
        day = days[tomorrow.isoformat()]
        # MET hours start at :00 UTC = :30 IST. The mock rains 4 mm in each UTC hour that STARTS tomorrow (IST):
        # 23 whole hours + the 23:30-00:30 hour split by time (2 mm tomorrow, 2 mm the day after) = 94 mm.
        self.assertEqual(day["precipitation_mm"], 94.0)
        self.assertEqual(days[(tomorrow + timedelta(days=1)).isoformat()]["precipitation_mm"], 2.0)
        self.assertIsNone(day["precipitation_probability_pct"])
        self.assertIsNone(day["wind_gust_max_kmh"])
        self.assertEqual(day["wind_speed_max_kmh"], 54.0)
        flags = {flag["code"]: flag for flag in day["flags"]}
        self.assertEqual(flags["heavy_rain"]["value"], day["precipitation_mm"])
        self.assertEqual((flags["thunderstorm_hail"]["severity"], flags["thunderstorm_hail"]["value"]), ("warning", 95.0))
        self.assertEqual(flags["heat"]["severity"], "warning")
        self.assertEqual((flags["high_wind"]["value"], flags["high_wind"]["unit"]), (54.0, "km/h"))
        calm_day = days[(tomorrow + timedelta(days=3)).isoformat()]
        self.assertEqual(calm_day["flags"], [])

    def test_sustained_wind_rule_only_without_gusts(self):
        limits = weather_alerts.thresholds()
        hits = weather_alerts.evaluate_day({"wind_gust_max_kmh": None, "wind_speed_max_kmh": 50.0}, limits)
        self.assertEqual([h["code"] for h in hits], ["high_wind"])
        self.assertIn("sustained", hits[0]["rule"])
        self.assertEqual(weather_alerts.evaluate_day({"wind_gust_max_kmh": None, "wind_speed_max_kmh": 49.9}, limits), [])
        self.assertEqual(weather_alerts.evaluate_day({"wind_gust_max_kmh": 30.0, "wind_speed_max_kmh": 55.0}, limits), [],
                         "a real gust value wins over the lower bound")

    def test_page_loads_reuse_cached_forecast_and_failures(self):
        log = []
        _tomorrow, values = self.stormy_tomorrow()
        weather._transport = routed(lambda r: httpx.Response(429), met_ok(realistic_series(now_hour(), values)), log)
        for _ in range(3):
            self.assertTrue(weather_alerts.get_forecast(30.5, 75.5)["ok"])
        self.assertEqual(len(log), 2, "one Open-Meteo + one MET request, then the 30 min cache")
        log.clear()
        weather._transport = routed(lambda r: httpx.Response(429), lambda r: httpx.Response(500), log)
        for _ in range(3):
            self.assertFalse(weather_alerts.get_forecast(10.5, 70.5)["ok"])
        self.assertEqual(len(log), 2, "failures are remembered for a minute")

    def test_worker_passes_met_source_to_alerts(self):
        _tomorrow, values = self.stormy_tomorrow()
        weather._transport = routed(lambda r: httpx.Response(429), met_ok(realistic_series(now_hour(), values)))
        targets = [{"field_id": uuid4(), "field_name": "North", "owner_id": uuid4(), "grid": (30.5, 75.5)}]
        seen = []

        class Dummy:
            def commit(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def apply(db, **kwargs):
            seen.append(kwargs)
            hits = sum(len(weather_alerts.evaluate_day({**d, "weather_codes": d.get("_codes", [])})) for d in kwargs["days"])
            return {"created": hits, "upgraded": 0, "unchanged": 0}

        with patch.object(weather_alerts, "alert_targets", lambda db: targets), patch.object(weather_alerts, "apply_forecast", apply):
            counts = weather_alerts.run_cycle(lambda: Dummy())
        self.assertEqual((counts["calls"], counts["failed_calls"]), (1, 0))
        self.assertEqual(seen[0]["source"], "met-norway")
        self.assertGreaterEqual(counts["created"], 4)

    def test_alert_message_credits_the_provider(self):
        hit = {"code": "heavy_rain", "value": 96.0, "unit": "mm", "rule": "24-h precipitation >= 64.5 mm (IMD heavy rain)"}
        text = weather_alerts._message("North", hit, "2026-12-07", "met-norway")
        self.assertIn("Source: MET Norway forecast.", text)
        self.assertIn("Weather data from MET Norway (CC BY 4.0).", text)
        self.assertIn("Source: Open-Meteo forecast.", weather_alerts._message("North", hit, "2026-12-07"))


# ------------------------------------------------------------------ API + worker with the database
@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class FallbackApiTests(Base):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        from alembic import command
        from alembic.config import Config
        from fastapi.testclient import TestClient

        from backend.app.main import app

        command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
        cls.app = app
        cls.client = TestClient(app)

    def setUp(self):
        super().setUp()
        from backend.app.core.auth import AuthenticatedUser, get_current_user
        from database.models import User
        from database.session import SessionLocal

        now = datetime.now(timezone.utc)
        self.owner = uuid4()
        with SessionLocal() as db:
            db.add(User(id=self.owner, email=f"{self.owner}@example.test", role="farmer", language="en", created_at=now, updated_at=now))
            db.commit()
        principal = AuthenticatedUser(self.owner, f"{self.owner}@example.test", None, None, None)
        self.app.dependency_overrides[get_current_user] = lambda: principal
        self.env = patch.dict(os.environ, {"AGRIGUARDIAN_WEATHER_MAX_CALLS_PER_CYCLE": "100000"})
        self.env.start()
        weather_alerts._next_cell_offset = 0

    def tearDown(self):
        from backend.app.core.auth import get_current_user

        self.env.stop()
        self.app.dependency_overrides.pop(get_current_user, None)
        weather_alerts._next_cell_offset = 0
        super().tearDown()

    def make_field(self, lat, lon):
        farm = self.client.post("/api/v1/farms", json={"name": "Fallback farm", "owner_name": "QA", "state": "Punjab", "district": "Ludhiana"})
        self.assertEqual(farm.status_code, 201, farm.text)
        field = self.client.post("/api/v1/fields", json={"farm_id": farm.json()["id"], "name": f"Plot {uuid4().hex[:4]}",
                                                          "area_hectares": 1.0, "latitude": lat, "longitude": lon})
        self.assertEqual(field.status_code, 201, field.text)
        return field.json()

    def test_field_forecast_and_worker_alerts_from_met_when_open_meteo_429(self):
        from sqlalchemy import select

        from database.models import WeatherAlert
        from database.session import SessionLocal

        lat, lon = -33.85, -70.15  # a grid cell no other test uses
        field = self.make_field(lat, lon)
        tomorrow = (datetime.now(timezone.utc).astimezone(IST) + timedelta(days=1)).date()
        stormy = lambda m: ({"precip": 4.0, "symbol": "heavyrain", "temp": 30.0, "wind": 2.0, "gust": None, "prob": None}  # noqa: E731
                            if m.astimezone(IST).date() == tomorrow else calm(m))
        met_series = realistic_series(now_hour(), stormy)
        grid = weather_alerts.grid_point(lat, lon)

        def met(request):
            here = (float(request.url.params["lat"]), float(request.url.params["lon"]))
            return met_ok(met_series if here == grid else realistic_series(now_hour(), calm))(request)

        weather._transport = routed(lambda r: httpx.Response(429), met)
        body = self.client.get(f"/api/v1/weather/fields/{field['id']}").json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual((body["provider"], body["source"], body["source_name"]), ("met-norway", "met-norway", "MET Norway"))
        self.assertEqual(body["source_url"], "https://api.met.no/")
        self.assertIn("Weather data from MET Norway", body["attribution"])
        self.assertEqual(body["message"], "7-day forecast from MET Norway.")
        self.assertEqual(body["fallback_reason"], "open-meteo: HTTP 429")
        self.assertEqual(len(body["days"]), 7)
        self.assertTrue(all(day["precipitation_probability_pct"] is None for day in body["days"]))
        day = next(d for d in body["days"] if d["date"] == tomorrow.isoformat())
        self.assertEqual(day["flags"][0]["code"], "heavy_rain")

        weather_alerts.run_cycle(SessionLocal)
        with SessionLocal() as db:
            alerts = db.scalars(select(WeatherAlert).where(WeatherAlert.field_id == UUID(field["id"]))).all()
        self.assertEqual([(a.code, a.source) for a in alerts], [("heavy_rain", "met-norway")])
        self.assertIn("MET Norway", alerts[0].message)

        weather_alerts.clear_cache()
        weather._transport = routed(lambda r: httpx.Response(429), lambda r: httpx.Response(503))
        body = self.client.get(f"/api/v1/weather/fields/{field['id']}").json()
        self.assertEqual((body["status"], body["days"]), ("unavailable", []))
        self.assertEqual(len(body["alerts"]), 1, "stored alerts are still listed when both providers are down")


if __name__ == "__main__":
    unittest.main()
