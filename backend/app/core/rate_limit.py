"""In-process sliding-window rate limiter keyed by user + route (spec §I.5).

Known limit: state lives in this process only, so it assumes a single API
process (documented in docs/drone/BACKEND_NOTES.md). Exceeding a limit raises
429 {"code": "rate_limited"} with a Retry-After header.
"""
import math
import threading
import time
from collections import deque

from fastapi import HTTPException, status


class SlidingWindowLimiter:
    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque] = {}

    def hit(self, key: str, limit: int, window_seconds: int) -> None:
        now = self._clock()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                retry_after = max(1, math.ceil(hits[0] + window_seconds - now))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={"code": "rate_limited", "message": "Too many requests. Try again later."},
                    headers={"Retry-After": str(retry_after)},
                )
            hits.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()

HOUR = 3600
DAY = 86400
# (limit, window seconds) per spec §I.5
LIMITS = {
    "video_upload": (10, HOUR),
    "order_create": (10, DAY),
    "retry_matching": (5, DAY),
    "registration": (5, DAY),
    "offer_response": (60, HOUR),
    "survey_upload": (40, HOUR),
    "weather": (30, HOUR),
    "csv_export": (20, HOUR),
    "push_subscribe": (10, DAY),
    # Added by the security review (docs/drone/SECURITY_REVIEW.md S-08, S-09): not in §I.5 but
    # each call notifies every admin / queues a model job over up to 1000 images.
    "drone_registration": (20, DAY),
    "spot_map": (10, HOUR),
    "soil_check": (30, HOUR),
    "agronomist_contact": (30, HOUR),
}


def enforce(name: str, *key_parts) -> None:
    limit, window = LIMITS[name]
    limiter.hit(":".join([name, *map(str, key_parts)]), limit, window)
