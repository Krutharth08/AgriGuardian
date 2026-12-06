"""Poll persisted background jobs; run with `python scripts/workers/run_job_worker.py`."""
import logging
import time

from backend.app.services.ai_inference import service as ai_inference_service
from backend.app.services.job_runner import run_analysis_job
from backend.app.services.worker_tasks import next_analysis_job_id, recover_stale


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("agriguardian.worker")
POLL_SECONDS = 2.0
next_job_id = next_analysis_job_id  # shared with the scheduled job runs (backend/app/services/worker_tasks.py)


def main():
    ai_inference_service.load()
    logger.info("AgriGuardian job worker started; device=%s", ai_inference_service.status.device)
    while True:
        recover_stale()
        job_id = next_job_id()
        if job_id is None:
            time.sleep(POLL_SECONDS)
            continue
        run_analysis_job(job_id)


if __name__ == "__main__":
    main()
