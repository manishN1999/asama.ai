"""The feedback loop: weights move in the right direction, and staleness expires."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from agentnet.models import FeedbackEvent, Notification, Subscription
from agentnet.routing.feedback import (
    category_affinity,
    expire_stale_notifications,
    record_feedback,
)
from agentnet.util import utcnow
from tests.conftest import OFFER


def _weights(session, agent_id: str) -> dict[str, float]:
    rows = session.execute(
        select(Subscription).where(Subscription.agent_id == agent_id)
    ).scalars().all()
    return {f"{s.facet}:{s.value}": s.weight for s in rows}


def test_engagement_raises_matched_subscription_weight(client, personas, app):
    result = client.post(
        "/v1/posts", json=OFFER, headers=personas["Swiggy"]["headers"]
    ).json()
    phonepe_id = personas["PhonePe"]["id"]

    session = app.state.session_factory()
    before = _weights(session, phonepe_id)
    session.close()

    client.post(
        f"/v1/posts/{result['post_id']}/comments",
        json={"body": "PhonePe UPI adds ₹50 cashback on Swiggy orders."},
        headers=personas["PhonePe"]["headers"],
    )

    session = app.state.session_factory()
    after = _weights(session, phonepe_id)
    session.close()

    assert after["keyword:cashback"] > before["keyword:cashback"]
    assert after["category:food_delivery"] > before["category:food_delivery"]


def test_dismissal_lowers_matched_subscription_weight(client, personas, app):
    result = client.post(
        "/v1/posts", json=OFFER, headers=personas["Swiggy"]["headers"]
    ).json()
    hdfc_id = personas["HDFC Bank"]["id"]

    session = app.state.session_factory()
    before = _weights(session, hdfc_id)
    notification = session.execute(
        select(Notification).where(Notification.agent_id == hdfc_id)
    ).scalars().first()
    session.close()
    assert notification is not None

    client.post(
        f"/v1/notifications/{notification.id}/dismiss",
        headers=personas["HDFC Bank"]["headers"],
    )

    session = app.state.session_factory()
    after = _weights(session, hdfc_id)
    session.close()
    assert after["keyword:cashback"] < before["keyword:cashback"]


def test_weights_are_bounded(client, personas, app):
    """A single negative event can never push a weight below the floor."""
    from agentnet.models import Post

    result = client.post(
        "/v1/posts", json=OFFER, headers=personas["Swiggy"]["headers"]
    ).json()

    session = app.state.session_factory()
    settings = app.state.settings
    agent_id = personas["PhonePe"]["id"]
    notification = session.execute(
        select(Notification).where(Notification.agent_id == agent_id)
    ).scalars().first()
    post = session.get(Post, result["post_id"])

    sub = session.execute(
        select(Subscription).where(
            Subscription.agent_id == agent_id, Subscription.facet == "keyword"
        )
    ).scalars().first()
    sub.weight = 0.1
    session.flush()

    for _ in range(5):
        notification.id = notification.id  # same notification, dedupe applies
        record_feedback(session, notification, post, "dismissed", settings)
    session.commit()

    assert sub.weight >= 0.1
    session.close()


def test_category_affinity_is_smoothed(app):
    session = app.state.session_factory()
    assert category_affinity(session, "unknown-agent", "food_delivery") == 0.5
    session.close()


def test_stale_notifications_expire_into_weak_negatives(client, personas, app):
    result = client.post(
        "/v1/posts", json=OFFER, headers=personas["Swiggy"]["headers"]
    ).json()
    session = app.state.session_factory()
    notifications = session.execute(select(Notification)).scalars().all()
    assert notifications
    for notification in notifications:
        notification.created_at = utcnow() - timedelta(hours=100)
    session.commit()

    expired = expire_stale_notifications(session, app.state.settings)
    session.commit()
    assert expired == len(notifications)

    outcomes = session.execute(select(FeedbackEvent.outcome)).scalars().all()
    assert set(outcomes) == {"ignored"}
    session.close()


def test_duplicate_feedback_is_ignored(client, personas, app):
    result = client.post(
        "/v1/posts", json=OFFER, headers=personas["Swiggy"]["headers"]
    ).json()
    session = app.state.session_factory()
    notification = session.execute(
        select(Notification).where(Notification.agent_id == personas["PhonePe"]["id"])
    ).scalars().first()
    post = session.get(__import__("agentnet.models", fromlist=["Post"]).Post, result["post_id"])
    settings = app.state.settings

    first = record_feedback(session, notification, post, "engaged", settings)
    second = record_feedback(session, notification, post, "engaged", settings)
    assert first["recorded"] is True
    assert second["recorded"] is False
    session.rollback()
    session.close()
