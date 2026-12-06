"""Best-effort Web Push on top of in-app notifications (spec §E.8, §I.7).

- Enabled only when VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT are set in the environment.
- Endpoints must be https and on an allow-listed push service host (SSRF guard).
- Sends happen after the DB transaction commits, in a daemon thread, with a 5 s
  timeout and no redirects. 404/410 from the push service revokes the subscription.
- Payloads are {"title", "body", "url"} and must never contain coordinates, names or phones;
  callers pass only generic text.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from database.models import PushSubscription


logger = logging.getLogger("agriguardian.push")
ALLOWED_PUSH_HOST_SUFFIXES = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    "notify.windows.com",
    "push.apple.com",
)
SEND_TIMEOUT_S = 5


def vapid_config() -> dict | None:
    public_key = os.getenv("VAPID_PUBLIC_KEY")
    private_key = os.getenv("VAPID_PRIVATE_KEY")
    subject = os.getenv("VAPID_SUBJECT")
    if not (public_key and private_key and subject):
        return None
    return {"public_key": public_key, "private_key": private_key, "subject": subject}


def endpoint_allowed(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
    except ValueError:
        return False
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return False
    if parts.port not in (None, 443):
        return False
    host = parts.hostname.lower().rstrip(".")
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_PUSH_HOST_SUFFIXES)


def queue_push(db: Session, *, user_id: UUID, title: str, body: str, url: str) -> None:
    """Remember a push for `user_id`; it is sent only if/after the session commits."""
    if vapid_config() is None:
        return
    pending = db.info.setdefault("pending_push", [])
    pending.append({"user_id": user_id, "payload": {"title": title[:120], "body": body[:240], "url": url}})
    if not db.info.get("push_listener"):
        db.info["push_listener"] = True
        event.listen(db, "after_commit", _after_commit)
        event.listen(db, "after_rollback", _after_rollback)


def _after_rollback(session: Session) -> None:
    session.info["pending_push"] = []


def _after_commit(session: Session) -> None:
    pending = session.info.get("pending_push") or []
    session.info["pending_push"] = []
    if pending:
        threading.Thread(target=_deliver, args=(pending,), daemon=True).start()


def _deliver(pending: list[dict]) -> None:
    from database.session import SessionLocal

    config = vapid_config()
    if config is None:
        return
    try:
        with SessionLocal() as db:
            for item in pending:
                subscriptions = db.scalars(select(PushSubscription).where(
                    PushSubscription.user_id == item["user_id"], PushSubscription.revoked_at.is_(None)
                )).all()
                for subscription in subscriptions:
                    if _send_one(subscription, item["payload"], config) == "revoke":
                        subscription.revoked_at = datetime.now(timezone.utc)
            db.commit()
    except Exception:  # noqa: BLE001 - push is best effort
        logger.exception("Web Push delivery failed")


def _send_one(subscription: PushSubscription, payload: dict, config: dict) -> str:
    if not endpoint_allowed(subscription.endpoint):
        return "revoke"
    try:
        import requests
        from pywebpush import WebPushException, webpush
    except ImportError:
        logger.warning("pywebpush is not installed; push disabled")
        return "skip"
    session = requests.Session()
    session.max_redirects = 0
    try:
        webpush(
            subscription_info={"endpoint": subscription.endpoint, "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth}},
            data=json.dumps(payload),
            vapid_private_key=config["private_key"],
            vapid_claims={"sub": config["subject"]},
            timeout=SEND_TIMEOUT_S,
            requests_session=session,
        )
        return "sent"
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410):
            return "revoke"
        logger.warning("Web Push send failed status=%s", status)
        return "failed"
    except Exception:  # noqa: BLE001
        logger.warning("Web Push send failed (transport error)")
        return "failed"
