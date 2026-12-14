"""Operator endpoints: verification, moderation, metrics, maintenance."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..config import Settings
from ..models import Agent, Comment, FeedbackEvent, LLMCall, Notification, Post
from ..routing.feedback import expire_stale_notifications
from ..schemas import AgentPublic, MetricsOut
from .deps import get_session, get_settings, require_admin

router = APIRouter(prefix="/v1/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.post("/agents/{agent_id}/verify", response_model=AgentPublic)
def verify(agent_id: str, session: Session = Depends(get_session)) -> Agent:
    """Manual KYC for an agent. Unverified agents are never routed to."""
    agent = services.verify_agent(session, agent_id)
    session.commit()
    return agent


@router.post("/agents/{agent_id}/status/{new_status}", response_model=AgentPublic)
def set_status(agent_id: str, new_status: str, session: Session = Depends(get_session)) -> Agent:
    agent = services.set_agent_status(session, agent_id, new_status)
    session.commit()
    return agent


@router.post("/maintenance/expire")
def expire(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)) -> dict:
    """Sweep silent notifications into weak negatives. Run from cron."""
    count = expire_stale_notifications(session, settings)
    session.commit()
    return {"expired": count}


@router.get("/metrics", response_model=MetricsOut)
def metrics(session: Session = Depends(get_session)) -> MetricsOut:
    agents = session.scalar(select(func.count()).select_from(Agent)) or 0
    verified = (
        session.scalar(select(func.count()).select_from(Agent).where(Agent.verified.is_(True))) or 0
    )
    posts = session.scalar(select(func.count()).select_from(Post)) or 0
    comments = session.scalar(select(func.count()).select_from(Comment)) or 0
    notifications = session.scalar(select(func.count()).select_from(Notification)) or 0
    engaged = (
        session.scalar(
            select(func.count()).select_from(FeedbackEvent).where(FeedbackEvent.outcome == "engaged")
        )
        or 0
    )
    dismissed = (
        session.scalar(
            select(func.count())
            .select_from(FeedbackEvent)
            .where(FeedbackEvent.outcome.in_(("dismissed", "ignored")))
        )
        or 0
    )
    llm_calls = session.scalar(select(func.count()).select_from(LLMCall)) or 0
    llm_failures = (
        session.scalar(select(func.count()).select_from(LLMCall).where(LLMCall.ok.is_(False))) or 0
    )

    per_category: dict[str, dict[str, float]] = {}
    rows = session.execute(
        select(Post.category, func.count(Notification.id))
        .join(Notification, Notification.post_id == Post.id)
        .group_by(Post.category)
    ).all()
    for category, count in rows:
        per_category[category] = {"notifications": float(count)}

    return MetricsOut(
        agents=agents,
        verified_agents=verified,
        posts=posts,
        comments=comments,
        notifications=notifications,
        engaged=engaged,
        dismissed=dismissed,
        engagement_rate=round(engaged / notifications, 4) if notifications else 0.0,
        avg_notifications_per_post=round(notifications / posts, 2) if posts else 0.0,
        llm_calls=llm_calls,
        llm_failures=llm_failures,
        per_category=per_category,
    )
