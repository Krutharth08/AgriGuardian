"""Entry point for hosting on a Hugging Face Space (Docker, one long-lived container).

Serves the API (backend.app.main:app) and the static frontend from one origin, adds the security headers
that vercel.json used to add, and runs the scheduled work that Vercel Schedules used to trigger
(job queue, order sweep, weather alerts, daily workflows) in a background thread.

Run: uvicorn backend.app.space_app:app --host 0.0.0.0 --port 7860
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from fastapi.staticfiles import StaticFiles

from backend.app.main import app

logger = logging.getLogger("agriguardian.space")
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
API_PREFIXES = ("/api/", "/health", "/docs", "/openapi.json", "/redoc")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob: https://tile.openstreetmap.org; "
       "media-src 'self' blob:; connect-src 'self' https://jztjggxiiieydslvxckt.supabase.co; worker-src 'self'; "
       "manifest-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
       "frame-ancestors https://huggingface.co; upgrade-insecure-requests")
STATIC_HEADERS = {
    "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(self), payment=(), usb=(), interest-cohort=()",
    "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
}


@app.middleware("http")
async def frontend_security_headers(request, call_next):
    response = await call_next(request)
    if not request.url.path.startswith(API_PREFIXES):
        # The API's own middleware (inner) already set API-only headers; pages need their own policy.
        for name in ("X-Frame-Options", "Cross-Origin-Resource-Policy"):
            if name in response.headers:
                del response.headers[name]
        for name, value in STATIC_HEADERS.items():
            response.headers[name] = value
        if request.url.path in ("/", "/index.html", "/sw.js", "/config.js"):
            response.headers["Cache-Control"] = "no-cache"
    return response


# The API's JSON status route at "/" would hide the app's home page; the same information is at /health.
app.router.routes[:] = [route for route in app.router.routes if getattr(route, "path", None) != "/"]
# Registered last so every API route above keeps priority; "/" serves frontend/index.html.
app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


def _every(seconds: float, name: str, func) -> None:
    def loop():
        time.sleep(30)  # let the server start and the first requests warm the database pool
        while True:
            started = time.monotonic()
            try:
                result = func()
                logger.info("scheduled %s: %s", name, result)
            except Exception:  # noqa: BLE001 - keep the scheduler alive; the next pass retries
                logger.exception("scheduled %s failed", name)
            time.sleep(max(5.0, seconds - (time.monotonic() - started)))
    threading.Thread(target=loop, name=f"schedule-{name}", daemon=True).start()


@app.on_event("startup")
def start_scheduler() -> None:
    if os.getenv("AGRIGUARDIAN_INPROCESS_SCHEDULER", "1") != "1":
        return
    if not (os.getenv("DATABASE_URL") or os.getenv("POSTGRES_USER")):
        logger.warning("DATABASE_URL is not set: scheduled work is off until it is added as a Space secret.")
        return
    from backend.app.services import worker_tasks
    _every(120, "jobs", lambda: worker_tasks.run_queued_jobs(100.0, 0.0))
    _every(900, "orders", worker_tasks.sweep_orders)
    _every(3 * 3600, "weather", worker_tasks.weather_alerts_once)
    _every(24 * 3600, "workflows", worker_tasks.workflows_once)
