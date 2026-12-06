"""Drone worker: runs VIDEO_INFERENCE and AERIAL_SPOT_MAP jobs, the order sweeper and weather alerts.

Usage (from the repository root):
    python scripts/drone/run_drone_worker.py            # poll forever
    python scripts/drone/run_drone_worker.py --once     # one sweep + drain the queue, then exit

The existing AI_INFERENCE worker (scripts/workers/run_job_worker.py) is unchanged and
must keep running for photo analyses. Assumes a single worker process (spec §J.9).

Farm planning (docs/farm_planning/SPEC.md section 1): every AGRIGUARDIAN_WEATHER_ALERT_INTERVAL_MIN
minutes (default 180) the same loop checks the Open-Meteo forecast for active fields and creates
weather alerts. --no-weather-alerts turns that off; --once runs one alert pass as well.
"""
import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.services import weather_alerts, worker_tasks  # noqa: E402


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("agriguardian.drone_worker")
POLL_SECONDS = 2.0
SWEEP_EVERY_SECONDS = 30.0

# One unit of work each; the same functions serve the scheduled job runs on Vercel (backend/app/api/v1/internal.py).
drain = worker_tasks.drain_drone_jobs


def sweep_once() -> None:
    worker_tasks.sweep_orders()


def weather_alerts_once() -> None:
    worker_tasks.weather_alerts_once()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="sweep and drain once, then exit")
    parser.add_argument("--no-weather-alerts", action="store_true", help="do not run the weather alert job")
    args = parser.parse_args()
    try:
        from backend.app.services.ai_inference import service

        service.load()
        logger.info("Photo models loaded for video inference; device=%s", service.status.device)
    except Exception:  # noqa: BLE001 - video jobs then fail with the generic reason, nothing is fabricated
        logger.exception("Could not load the photo models; video jobs will fail until they are available")
    last_sweep = 0.0
    last_weather = None
    weather_every = weather_alerts.interval_minutes() * 60
    while True:
        if time.monotonic() - last_sweep >= SWEEP_EVERY_SECONDS or args.once:
            sweep_once()
            last_sweep = time.monotonic()
        if not args.no_weather_alerts and (args.once or last_weather is None or time.monotonic() - last_weather >= weather_every):
            weather_alerts_once()
            last_weather = time.monotonic()
        processed = drain()
        if args.once:
            logger.info("Processed %s job(s)", processed)
            return
        if not processed:
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
