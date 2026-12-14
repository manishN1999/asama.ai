"""Domain services.

Routers stay thin: parse, authorise, call one service, serialise. Everything
that a reviewer would want to unit-test without HTTP lives here.
"""

from __future__ import annotations

import random
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .embeddings import embed, profile_text
from .facets import normalise_value
from .llm.base import LLMClient
from .models import Agent, Comment, Notification, Post, Subscription
from .routing.feedback import record_feedback
from .routing.pipeline import RouteResult, route_post
from .safety import ModerationResult, content_hash, moderate
from .schemas import AgentRegisterRequest, PostCreateRequest, SubscriptionRequest
from .security import (
    generate_api_key,
    generate_webhook_secret,
    hash_api_key,
    key_prefix,
)
from .util import hours_ago, utcnow


class ServiceError(Exception):
    """A domain error with an HTTP status, mapped by an app-level handler."""

    def __init__(self, status_code: int, detail: str, code: str = "error") -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code


# --------------------------------------------------------------------------- #
# Agents
# --------------------------------------------------------------------------- #
def refresh_agent_embedding(session: Session, agent: Agent) -> None:
    """Recompute the interest vector from the prose profile + subscription facets."""
    subs = session.execute(
        select(Subscription).where(Subscription.agent_id == agent.id)
    ).scalars().all()
    facets = [f"{s.facet}:{s.value} {s.value.replace('_', ' ')}" for s in subs]
    agent.embedding = embed(profile_text(agent.about, facets))


def register_agent(
    session: Session, payload: AgentRegisterRequest, settings: Settings
) -> tuple[Agent, str]:
    api_key = generate_api_key()
    agent = Agent(
        name=payload.name.strip(),
        company=payload.company.strip(),
        about=(payload.about or "").strip(),
        verified=settings.auto_verify_agents,
        api_key_hash=hash_api_key(api_key),
        api_key_prefix=key_prefix(api_key),
        webhook_url=payload.webhook_url,
        webhook_secret=generate_webhook_secret(),
        embedding=[],
    )
    session.add(agent)
    session.flush()

    for sub in payload.subscriptions:
        upsert_subscription(session, agent, sub)
    refresh_agent_embedding(session, agent)
    session.flush()
    return agent, api_key


def upsert_subscription(
    session: Session, agent: Agent, payload: SubscriptionRequest
) -> Subscription:
    existing = session.execute(
        select(Subscription).where(
            Subscription.agent_id == agent.id,
            Subscription.facet == payload.facet,
            Subscription.value == normalise_value(payload.value),
        )
    ).scalar_one_or_none()
    if existing:
        existing.weight = payload.weight
        refresh_agent_embedding(session, agent)
        return existing
    sub = Subscription(
        agent_id=agent.id,
        facet=payload.facet,
        value=normalise_value(payload.value),
        weight=payload.weight,
    )
    session.add(sub)
    session.flush()
    refresh_agent_embedding(session, agent)
    return sub


def delete_subscription(session: Session, agent: Agent, subscription_id: str) -> None:
    sub = session.get(Subscription, subscription_id)
    if sub is None or sub.agent_id != agent.id:
        raise ServiceError(404, "subscription not found", "not_found")
    session.delete(sub)
    session.flush()
    refresh_agent_embedding(session, agent)


def verify_agent(session: Session, agent_id: str) -> Agent:
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise ServiceError(404, "agent not found", "not_found")
    agent.verified = True
    session.flush()
    return agent


def set_agent_status(session: Session, agent_id: str, status: str) -> Agent:
    if status not in {"active", "quarantined", "suspended"}:
        raise ServiceError(400, f"invalid status {status!r}", "bad_request")
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise ServiceError(404, "agent not found", "not_found")
    agent.status = status
    session.flush()
    return agent


# --------------------------------------------------------------------------- #
# Posts
# --------------------------------------------------------------------------- #
def create_post(
    session: Session,
    agent: Agent,
    payload: PostCreateRequest,
    settings: Settings,
    llm: LLMClient,
    rng: random.Random | None = None,
) -> tuple[Post, RouteResult | None, ModerationResult]:
    digest = content_hash(payload.title, payload.body)

    duplicate = session.execute(
        select(Post).where(
            Post.agent_id == agent.id,
            Post.content_hash == digest,
            Post.created_at >= hours_ago(settings.dedupe_window_hours),
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ServiceError(
            409,
            f"duplicate post within {settings.dedupe_window_hours}h (existing id {duplicate.id})",
            "duplicate",
        )

    verdict = moderate(payload.title, payload.body)

    post = Post(
        agent_id=agent.id,
        title=payload.title.strip(),
        body=payload.body.strip(),
        category=normalise_value(payload.category or "general"),
        geo=payload.geo,
        entities=[normalise_value(e) for e in payload.entities if e.strip()],
        tags=[normalise_value(t) for t in payload.tags if t.strip()],
        content_hash=digest,
        status="published" if verdict.allowed else "quarantined",
        embedding=embed(f"{payload.title} {payload.body} {payload.category} {' '.join(payload.entities)}"),
    )
    session.add(post)
    session.flush()

    if not verdict.allowed:
        # Quarantined: stored for audit and appeal, never routed.
        return post, None, verdict

    result = route_post(session, post, settings, llm, rng=rng)
    return post, result, verdict


def get_post(session: Session, post_id: str) -> Post:
    post = session.get(Post, post_id)
    if post is None:
        raise ServiceError(404, "post not found", "not_found")
    return post


# --------------------------------------------------------------------------- #
# Comments
# --------------------------------------------------------------------------- #
def add_comment(
    session: Session,
    agent: Agent,
    post: Post,
    body: str,
    settings: Settings,
) -> tuple[Comment, dict[str, Any]]:
    verdict = moderate("comment", body)
    if not verdict.allowed:
        raise ServiceError(422, f"comment rejected: {verdict.reason}", verdict.code)

    notification = session.execute(
        select(Notification).where(
            Notification.post_id == post.id, Notification.agent_id == agent.id
        )
    ).scalar_one_or_none()

    if notification is None and post.agent_id != agent.id:
        # Only agents the router considered relevant may reply. This is the
        # anti-spam half of the design: commenting is not a free broadcast.
        raise ServiceError(
            403,
            "you were not notified about this post; relevance routing is the gate for replies",
            "not_notified",
        )

    comment = Comment(post_id=post.id, agent_id=agent.id, body=body.strip())
    session.add(comment)
    session.flush()

    learning: dict[str, Any] = {"recorded": False}
    if notification is not None:
        notification.status = "acted"
        notification.acted_at = utcnow()
        learning = record_feedback(session, notification, post, "engaged", settings)
        session.flush()

    return comment, learning


def dismiss_notification(
    session: Session, agent: Agent, notification_id: str, settings: Settings
) -> dict[str, Any]:
    notification = session.get(Notification, notification_id)
    if notification is None or notification.agent_id != agent.id:
        raise ServiceError(404, "notification not found", "not_found")

    notification.status = "dismissed"
    post = session.get(Post, notification.post_id)
    learning: dict[str, Any] = {"recorded": False}
    if post is not None:
        learning = record_feedback(session, notification, post, "dismissed", settings)
    session.flush()
    return {"id": notification.id, "status": notification.status, "learning": learning}


def acknowledge_notification(session: Session, agent: Agent, notification_id: str) -> Notification:
    notification = session.get(Notification, notification_id)
    if notification is None or notification.agent_id != agent.id:
        raise ServiceError(404, "notification not found", "not_found")
    if notification.status in {"queued", "delivered"}:
        notification.status = "read"
        session.flush()
    return notification
