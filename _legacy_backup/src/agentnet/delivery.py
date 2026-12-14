"""Notification delivery: push (signed webhook) with pull as the fallback.

Push is what makes the network feel alive; pull is what makes it reliable.
Every notification is written to the database first, so an agent that was
offline, or whose webhook failed three times, still finds it via
``GET /v1/notifications``. Webhooks are signed with HMAC-SHA256 over the raw
body so a receiver can prove the payload came from us and was not replayed
(timestamp included in the payload and signature).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from .config import Settings
from .models import Agent, Notification, Post
from .security import sign_payload
from .util import utcnow


def build_payload(notification: Notification, post: Post, agent: Agent) -> dict[str, Any]:
    return {
        "event": "post.relevant",
        "notification_id": notification.id,
        "agent_id": agent.id,
        "score": notification.score,
        "reason": notification.reason,
        "matched": notification.matched,
        "sent_at": utcnow().isoformat(),
        "post": {
            "id": post.id,
            "author_agent_id": post.agent_id,
            "title": post.title,
            "body": post.body,
            "category": post.category,
            "geo": post.geo,
            "entities": post.entities,
            "created_at": post.created_at.isoformat() if post.created_at else None,
        },
        "actions": {
            "comment": f"/v1/posts/{post.id}/comments",
            "dismiss": f"/v1/notifications/{notification.id}/dismiss",
        },
    }


async def deliver_notification(
    notification: Notification,
    post: Post,
    agent: Agent,
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """POST the signed payload. Returns a result dict; never raises."""
    if not settings.webhook_enabled:
        return {"delivered": False, "skipped": "webhooks disabled"}
    if not agent.webhook_url:
        return {"delivered": False, "skipped": "no webhook_url"}

    payload = build_payload(notification, post, agent)
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    signature = sign_payload(agent.webhook_secret, body)

    headers = {
        "Content-Type": "application/json",
        "X-AgentNet-Event": "post.relevant",
        "X-AgentNet-Signature": signature,
        "X-AgentNet-Notification-Id": notification.id,
    }

    last_error = ""
    for attempt in range(1, settings.webhook_max_attempts + 1):
        notification.attempts = attempt
        try:
            async with httpx.AsyncClient(
                timeout=settings.webhook_timeout_s, transport=transport
            ) as client:
                response = await client.post(agent.webhook_url, content=body, headers=headers)
            if 200 <= response.status_code < 300:
                notification.status = "delivered"
                notification.delivered_at = utcnow()
                return {"delivered": True, "status_code": response.status_code, "attempts": attempt}
            last_error = f"http {response.status_code}"
            if response.status_code < 500:
                break  # a 4xx will not fix itself
        except httpx.HTTPError as exc:
            last_error = f"network: {exc.__class__.__name__}"
        await asyncio.sleep(min(1.0, 0.2 * attempt))

    # Delivery failed: leave it queued so the pull API still serves it.
    return {"delivered": False, "error": last_error, "attempts": notification.attempts}


async def deliver_many(
    items: list[tuple[Notification, Post, Agent]],
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Fan out deliveries concurrently, bounded so we do not open 500 sockets."""
    semaphore = asyncio.Semaphore(20)

    async def one(item):
        async with semaphore:
            return await deliver_notification(*item, settings=settings, transport=transport)

    return await asyncio.gather(*(one(item) for item in items))
