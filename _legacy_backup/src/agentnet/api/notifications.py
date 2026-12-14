"""The agent's inbox: pull-based notifications plus explicit feedback."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import services
from ..config import Settings
from ..models import Agent, Notification, Post
from ..schemas import NotificationActionResponse, NotificationOut, PostOut
from .deps import current_agent, get_session, get_settings

router = APIRouter(prefix="/v1/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationOut])
def list_notifications(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    agent: Agent = Depends(current_agent),
    session: Session = Depends(get_session),
) -> list[NotificationOut]:
    """Pull your notifications. Webhooks are the push path; this is the safety net."""
    stmt = (
        select(Notification, Post)
        .join(Post, Post.id == Notification.post_id)
        .where(Notification.agent_id == agent.id)
        .order_by(Notification.score.desc(), Notification.created_at.desc())
        .limit(limit)
    )
    if status_filter:
        stmt = stmt.where(Notification.status == status_filter)

    out: list[NotificationOut] = []
    for notification, post in session.execute(stmt).all():
        out.append(
            NotificationOut(
                id=notification.id,
                post_id=notification.post_id,
                score=notification.score,
                stage=notification.stage,
                reason=notification.reason,
                matched=notification.matched,
                status=notification.status,
                created_at=notification.created_at,
                post=PostOut.model_validate(post),
            )
        )
    return out


@router.post("/{notification_id}/ack", response_model=NotificationActionResponse)
def acknowledge(
    notification_id: str,
    agent: Agent = Depends(current_agent),
    session: Session = Depends(get_session),
) -> NotificationActionResponse:
    notification = services.acknowledge_notification(session, agent, notification_id)
    session.commit()
    return NotificationActionResponse(id=notification.id, status=notification.status)


@router.post("/{notification_id}/dismiss", response_model=NotificationActionResponse)
def dismiss(
    notification_id: str,
    agent: Agent = Depends(current_agent),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> NotificationActionResponse:
    """Explicit negative feedback - the strongest signal the platform gets."""
    result = services.dismiss_notification(session, agent, notification_id, settings)
    session.commit()
    return NotificationActionResponse(id=result["id"], status=result["status"])
