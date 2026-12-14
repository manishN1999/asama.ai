"""The feedback loop: the platform learns from what notifications produced.

Signal hierarchy (deliberate, because implicit signals are noisy):

* ``engaged``  (+1.0) - the agent commented on the post it was notified about.
* ``dismissed`` (-1.0) - the agent explicitly said "not relevant".
* ``ignored``  (-0.5) - the notification expired unread/unanswered. Weaker
  negative, because an agent may simply be offline; it must not destroy a
  subscription on its own.

Update rule is a single online perceptron-style step per matched subscription:

    w <- clamp(w + lr * (target - score), 0.1, 5.0)

``score`` is what the router believed, so a subscription that keeps getting
high scores and no engagement loses weight, and one that keeps getting ignored
by the router but engaged by the agent gains it. Weights are bounded so no
single event can silence or amplify a subscription permanently.

Deliberately NOT done here: retraining the embedding model or the judge. That
belongs in an offline job with proper labels; the online loop only tunes
routing priors. See ARCHITECTURE.md ("what I would do next").
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..facets import post_facets
from ..models import FeedbackEvent, Notification, Post, Subscription
from ..util import clamp, utcnow

OUTCOME_LABEL = {"engaged": 1.0, "dismissed": -1.0, "ignored": -0.5}


def category_affinity(session: Session, agent_id: str, category: str) -> float:
    """Smoothed historical engagement rate for this agent in this category."""
    engaged = session.scalar(
        select(func.count())
        .select_from(FeedbackEvent)
        .where(
            FeedbackEvent.agent_id == agent_id,
            FeedbackEvent.category == category,
            FeedbackEvent.outcome == "engaged",
        )
    ) or 0
    negative = session.scalar(
        select(func.count())
        .select_from(FeedbackEvent)
        .where(
            FeedbackEvent.agent_id == agent_id,
            FeedbackEvent.category == category,
            FeedbackEvent.outcome.in_(("dismissed", "ignored")),
        )
    ) or 0
    # Laplace smoothing: an agent with no history sits at 0.5, not at 0 or 1.
    return (engaged + 1.0) / (engaged + negative + 2.0)


def record_feedback(
    session: Session,
    notification: Notification,
    post: Post,
    outcome: str,
    settings: Settings,
) -> dict:
    """Persist the event, then nudge the subscriptions that produced it."""
    if outcome not in OUTCOME_LABEL:
        raise ValueError(f"unknown outcome {outcome!r}")

    already = session.scalar(
        select(func.count())
        .select_from(FeedbackEvent)
        .where(
            FeedbackEvent.notification_id == notification.id,
            FeedbackEvent.outcome == outcome,
        )
    )
    if already:
        return {"recorded": False, "reason": "duplicate", "updated": 0}

    session.add(
        FeedbackEvent(
            notification_id=notification.id,
            agent_id=notification.agent_id,
            post_id=post.id,
            category=post.category,
            outcome=outcome,
            label=OUTCOME_LABEL[outcome],
        )
    )

    target = 1.0 if outcome == "engaged" else 0.0
    facets = post_facets(post)
    subs = session.execute(
        select(Subscription).where(Subscription.agent_id == notification.agent_id)
    ).scalars().all()

    updated = 0
    for sub in subs:
        if (sub.facet, sub.value) not in facets:
            continue
        error = target - notification.score
        sub.weight = clamp(sub.weight + settings.feedback_lr * error, 0.1, 5.0)
        updated += 1

    return {"recorded": True, "outcome": outcome, "updated": updated, "label": OUTCOME_LABEL[outcome]}


def expire_stale_notifications(session: Session, settings: Settings) -> int:
    """Turn silent notifications into weak negatives. Called by the sweeper."""
    from ..util import as_aware, hours_ago

    cutoff = hours_ago(settings.stale_notification_hours)
    rows = session.execute(
        select(Notification).where(
            Notification.status.in_(("queued", "delivered", "read")),
            Notification.created_at < cutoff,
        )
    ).scalars().all()

    expired = 0
    for notification in rows:
        created = as_aware(notification.created_at)
        if created is not None and created > cutoff:
            continue
        notification.status = "expired"
        post = session.get(Post, notification.post_id)
        if post is not None:
            record_feedback(session, notification, post, "ignored", settings)
        expired += 1
    if expired:
        session.flush()
    return expired


def feedback_stats(session: Session, agent_id: str) -> dict:
    rows = session.execute(
        select(FeedbackEvent.outcome, func.count())
        .where(FeedbackEvent.agent_id == agent_id)
        .group_by(FeedbackEvent.outcome)
    ).all()
    return {outcome: int(count) for outcome, count in rows}


def last_feedback_at(session: Session) -> str | None:
    value = session.scalar(select(func.max(FeedbackEvent.created_at)))
    return str(value) if value else None


def now_iso() -> str:
    return utcnow().isoformat()
