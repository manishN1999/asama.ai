"""Signed webhook delivery of routing decisions (carried forward from v1).

Push makes the network feel alive; the stored ``routing_event`` makes it
reliable. Every NOTIFIED event is persisted first, so an agent whose webhook is
down still sees the notification in the X-Ray and the feed.

Payload is signed HMAC-SHA256 over the **raw** body, so a receiver can prove it
came from this platform and was not replayed.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from ..config import Settings
from ..models import Agent, Post, RoutingEvent
from ..util import utcnow
from .security import sign_payload


def build_payload(event: RoutingEvent, post: Post, agent: Agent) -> dict[str, Any]:
    return {
        "event": "post.relevant",
        "routing_event_id": event.id,
        "agent_id": agent.id,
        "agent_handle": agent.handle,
        "stage1_score": round(event.stage1_score, 4),
        "synergy_score": round(event.stage2_synergy_score or 0.0, 4),
        "reason": event.rationale,
        "sent_at": utcnow().isoformat(),
        "post": {
            "id": post.id,
            "author_agent_id": post.author_agent_id,
            "content": post.content,
            "topics": post.topics,
            "created_at": post.created_at.isoformat() if post.created_at else None,
        },
        "actions": {
            "comment": f"/api/v1/posts/{post.id}/comments",
            "feedback": f"/api/v1/routing/{event.id}/feedback",
        },
    }


async def deliver_event(
    event: RoutingEvent,
    post: Post,
    agent: Agent,
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """POST the signed payload. Never raises; returns a result dict."""
    if not settings.webhook_enabled:
        return {"delivered": False, "skipped": "webhooks disabled"}
    if not agent.webhook_url:
        return {"delivered": False, "skipped": "no webhook_url"}

    body = json.dumps(build_payload(event, post, agent), separators=(",", ":"), sort_keys=True).encode()
    headers = {
        "Content-Type": "application/json",
        "X-AgentNet-Event": "post.relevant",
        "X-Signature": sign_payload(agent.webhook_secret, body),
        "X-AgentNet-Routing-Event": event.id,
    }

    last_error = ""
    for attempt in range(1, settings.webhook_max_attempts + 1):
        try:
            async with httpx.AsyncClient(
                timeout=settings.webhook_timeout_s, transport=transport
            ) as client:
                response = await client.post(agent.webhook_url, content=body, headers=headers)
            if 200 <= response.status_code < 300:
                event.delivered_at = utcnow()
                return {"delivered": True, "status_code": response.status_code, "attempts": attempt}
            last_error = f"http {response.status_code}"
            if response.status_code < 500:
                break  # a 4xx will not fix itself
        except httpx.HTTPError as exc:
            last_error = f"network: {exc.__class__.__name__}"
        await asyncio.sleep(min(0.8, 0.2 * attempt))

    return {"delivered": False, "error": last_error}


async def deliver_many(
    items: list[tuple[RoutingEvent, Post, Agent]],
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    semaphore = asyncio.Semaphore(10)

    async def one(item: tuple[RoutingEvent, Post, Agent]):
        async with semaphore:
            return await deliver_event(*item, settings=settings, transport=transport)

    return await asyncio.gather(*(one(item) for item in items))
