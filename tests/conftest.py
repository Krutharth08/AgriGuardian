"""Shared pytest hooks.

The MET Norway fallback keeps an in-process cache (Expires/Last-Modified) and a 429 back-off, as its
Terms of Service require. Reset both before every test so one test's mocked answers never leak into another.
"""
import pytest


@pytest.fixture(autouse=True)
def _reset_weather_provider_state():
    try:
        from backend.app.services import met_norway
    except Exception:  # noqa: BLE001 - tests that do not import the backend must still run
        yield
        return
    met_norway.reset_state()
    yield
    met_norway.reset_state()
