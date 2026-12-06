"""Where the API runs: "local" (default; uvicorn plus the worker scripts) or "vercel"
(AGRIGUARDIAN_RUNTIME=vercel; serverless functions, scheduled job runs, no long-lived workers)."""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable

logger = logging.getLogger("agriguardian.runtime")


def name() -> str:
    return os.getenv("AGRIGUARDIAN_RUNTIME", "local").strip().lower() or "local"


def is_vercel() -> bool:
    return name() == "vercel"


def _vercel_wait_until():
    """vercel.functions.wait_until when the current request runs inside a Vercel Function, else None."""
    try:
        from vercel.cache.context import get_context
        from vercel.functions import wait_until
    except ImportError:
        return None
    try:
        if get_context().wait_until is None:
            return None
    except Exception:  # noqa: BLE001 - no request context
        return None
    return wait_until


def _in_event_loop() -> bool:
    """wait_until must be called from the request's event loop thread (async endpoints); sync endpoints run
    in a worker thread and use BackgroundTasks instead."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def run_after_response(background_tasks, func: Callable, *args) -> None:
    """Run func(*args) after the response is sent.

    Locally this is FastAPI's BackgroundTasks (unchanged behaviour). On Vercel the work is handed to
    wait_until() so the instance stays alive for it; the scheduled job run picks up anything that does
    not finish (the job stays QUEUED, or RUNNING until stale-job recovery requeues it).
    """
    if is_vercel():
        wait_until = _vercel_wait_until()
        if wait_until is not None and _in_event_loop():
            wait_until(asyncio.to_thread(func, *args))
            return
    if background_tasks is not None:
        background_tasks.add_task(func, *args)
