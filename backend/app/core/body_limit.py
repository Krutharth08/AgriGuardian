"""Request-body size caps for the drone upload routes (docs/drone/SECURITY_REVIEW.md S-04).

Starlette spools every multipart file part to a temporary file before the route runs and has no
per-file size limit, so the per-file checks in the routes alone do not stop a client from
streaming gigabytes to disk. This pure ASGI middleware caps the whole request body per route:
a declared Content-Length above the cap is refused before any byte is read, and a chunked body
is counted while it streams and aborted with 413 as soon as it passes the cap.
"""
from __future__ import annotations

import json
import re

from fastapi import HTTPException

MB = 1024 * 1024


def _video_cap() -> int:
    from backend.app.api.v1.video_analyses import max_bytes

    return max_bytes() + MB  # multipart framing and form fields


def _survey_cap() -> int:
    from backend.app.api.v1.missions import MAX_IMAGES_PER_REQUEST, MAX_SURVEY_IMAGE_BYTES

    return MAX_IMAGES_PER_REQUEST * MAX_SURVEY_IMAGE_BYTES + 2 * MB


def _log_cap() -> int:
    from backend.app.api.v1.missions import MAX_TELEMETRY_BYTES

    return MAX_TELEMETRY_BYTES + MB


# (method, path pattern, name of the cap function; looked up at call time so limits follow env/config)
ROUTE_CAPS = (
    ("POST", re.compile(r"^/api/v1/video-analyses/?$"), "_video_cap"),
    ("POST", re.compile(r"^/api/v1/missions/[^/]+/survey-images/?$"), "_survey_cap"),
    ("POST", re.compile(r"^/api/v1/missions/[^/]+/log/?$"), "_log_cap"),
)


def cap_for(method: str, path: str) -> int | None:
    for route_method, pattern, cap_name in ROUTE_CAPS:
        if method == route_method and pattern.match(path):
            return globals()[cap_name]()
    return None


def _too_large_body(cap: int) -> bytes:
    return json.dumps({"detail": {"code": "too_large", "message": f"The request body exceeds {cap // MB} MB."},
                       "request_id": None}).encode("utf-8")


class BodySizeLimitMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cap = cap_for(scope.get("method", ""), scope.get("path", ""))
        if cap is None:
            await self.app(scope, receive, send)
            return
        declared = None
        for name, value in scope.get("headers") or []:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                break
        if declared is not None and declared > cap:
            body = _too_large_body(cap)
            await send({"type": "http.response.start", "status": 413,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                    (b"connection", b"close")]})
            await send({"type": "http.response.body", "body": body})
            return
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > cap:
                    raise HTTPException(status_code=413, detail={"code": "too_large",
                                                                 "message": f"The request body exceeds {cap // MB} MB."})
            return message

        await self.app(scope, limited_receive, send)
