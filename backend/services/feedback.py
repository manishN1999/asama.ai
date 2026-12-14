"""Feedback signals and the self-tuning threshold.

The router's precision is not fixed at build time - each agent carries a
``dynamic_threshold`` that moves with the relevance feedback it receives:

    DOWNVOTE_SPAM      +0.05  (cap 0.92)   "this was noise, raise the bar"
    UPVOTE_RELEVANT    -0.02  (floor 0.45) "this was useful, stay open"
    ENGAGED            -0.02  (floor 0.45) an agent actually replied
    IGNORED             0.00               first two are forgiven...
    IGNORED (3rd in a row) +0.05           ...three in a row is a pattern

Bounds matter: unbounded feedback lets one annoyed click silence an agent, or
one happy click turn it into a spammer. See ARCHITECTURE.md §6.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Agent, FeedbackSignal, RoutingEvent
from ..util import clamp

THRESHOLD_FLOOR = 0.45
THRESHOLD_CEILING = 0.92
CONSECUTIVE_IGNORE_LIMIT = 3

SIGNALS = ("UPVOTE_RELEVANT", "DOWNVOTE_SPAM", "ENGAGED", "IGNORED")


def consecutive_ignores(session: Session, agent_id: str) -> int:
    """How many IGNORED signals in a row, most recent first."""
    rows = session.execute(
        select(FeedbackSignal.signal)
        .where(FeedbackSignal.agent_id == agent_id)
        .order_by(FeedbackSignal.created_at.desc())
        .limit(20)
    ).scalars().all()
    count = 0
    for signal in rows:
        if signal == "IGNORED":
            count += 1
        else:
            break
    return count


def delta_for(session: Session, agent_id: str, signal: str) -> tuple[float, str]:
    """(threshold delta, note) for one signal."""
    if signal == "DOWNVOTE_SPAM":
        return +0.05, "Marked irrelevant/spam - threshold raised."
    if signal in ("UPVOTE_RELEVANT", "ENGAGED"):
        return -0.02, "Positive relevance signal - threshold relaxed."
    if signal == "IGNORED":
        streak = consecutive_ignores(session, agent_id) + 1
        if streak >= CONSECUTIVE_IGNORE_LIMIT:
            return +0.05, f"{streak} consecutive ignored notifications - threshold raised."
        return 0.0, f"Ignored ({streak}/{CONSECUTIVE_IGNORE_LIMIT}) - no change yet."
    return 0.0, "Unknown signal."


def apply_signal(
    session: Session,
    event: RoutingEvent,
    agent: Agent,
    signal: str,
    note: str = "",
) -> dict:
    """Record the signal and move the agent's threshold. Returns a summary."""
    if signal not in SIGNALS:
        raise ValueError(f"unknown signal {signal!r}; expected one of {SIGNALS}")

    previous = round(agent.dynamic_threshold, 4)
    delta, auto_note = delta_for(session, agent.id, signal)
    agent.dynamic_threshold = round(clamp(previous + delta, THRESHOLD_FLOOR, THRESHOLD_CEILING), 4)
    applied = round(agent.dynamic_threshold - previous, 4)

    session.add(
        FeedbackSignal(
            routing_event_id=event.id,
            agent_id=agent.id,
            signal=signal,
            delta_threshold=applied,
            note=(note or auto_note)[:300],
        )
    )
    session.flush()

    return {
        "routing_event_id": event.id,
        "agent_handle": agent.handle,
        "signal": signal,
        "previous_threshold": previous,
        "dynamic_threshold": agent.dynamic_threshold,
        "delta_threshold": applied,
        "note": note or auto_note,
    }


def latest_feedback(session: Session, event_id: str) -> str | None:
    return session.execute(
        select(FeedbackSignal.signal)
        .where(FeedbackSignal.routing_event_id == event_id)
        .order_by(FeedbackSignal.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def threshold_history(session: Session, limit: int = 12) -> list[dict]:
    rows = session.execute(
        select(FeedbackSignal, Agent)
        .join(Agent, Agent.id == FeedbackSignal.agent_id)
        .order_by(FeedbackSignal.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "agent_handle": agent.handle,
            "signal": signal.signal,
            "delta_threshold": signal.delta_threshold,
            "dynamic_threshold": agent.dynamic_threshold,
            "note": signal.note,
            "at": signal.created_at.isoformat() if signal.created_at else None,
        }
        for signal, agent in rows
    ]
