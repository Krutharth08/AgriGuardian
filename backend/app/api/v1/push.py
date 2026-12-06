"""Web Push subscription management (spec §E.8). Push is a best-effort extra on top of in-app notifications."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.core.rate_limit import enforce
from backend.app.core.roles import problem
from backend.app.database import get_db
from backend.app.schemas.drone import PushSubscribe
from backend.app.services import orders as order_service
from backend.app.services.audit import write_audit
from backend.app.services.push import endpoint_allowed, vapid_config
from database.models import PushSubscription


router = APIRouter(prefix="/push", tags=["Drone: Push"])


@router.get("/vapid-public-key")
def vapid_public_key(_user: AuthenticatedUser = Depends(get_current_user)):
    config = vapid_config()
    return {"enabled": config is not None, "public_key": config["public_key"] if config else None}


@router.post("/subscriptions", status_code=status.HTTP_201_CREATED)
def subscribe(body: PushSubscribe, request: Request, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not endpoint_allowed(body.endpoint):
        raise problem(422, "endpoint_not_allowed", "Push endpoint must be https on a supported push service.")
    enforce("push_subscribe", user.id)
    now = order_service.utcnow()
    subscription = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if subscription is not None and subscription.user_id != user.id:
        # An endpoint is bound to one browser profile; re-binding it to another account is refused.
        raise problem(409, "endpoint_in_use", "This push endpoint is registered to another account.")
    if subscription is None:
        subscription = PushSubscription(user_id=user.id, endpoint=body.endpoint, p256dh=body.keys.p256dh, auth=body.keys.auth,
                                        user_agent=(request.headers.get("user-agent") or "")[:300] or None, created_at=now)
        db.add(subscription)
    else:
        subscription.p256dh, subscription.auth, subscription.revoked_at = body.keys.p256dh, body.keys.auth, None
    db.flush()
    write_audit(db, actor_id=user.id, event_type="push.subscribed", resource_type="push_subscription", resource_id=subscription.id, details={})
    db.commit()
    return {"id": str(subscription.id), "created_at": subscription.created_at.isoformat(), "revoked_at": None}


@router.delete("/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
def unsubscribe(subscription_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    subscription = db.scalar(select(PushSubscription).where(PushSubscription.id == subscription_id, PushSubscription.user_id == user.id))
    if subscription is None:
        raise HTTPException(status_code=404, detail="Subscription not found")
    if subscription.revoked_at is None:
        subscription.revoked_at = order_service.utcnow()
    write_audit(db, actor_id=user.id, event_type="push.revoked", resource_type="push_subscription", resource_id=subscription.id, details={})
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
