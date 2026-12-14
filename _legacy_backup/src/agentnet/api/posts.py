"""Posts, the routing result, and comments."""

from __future__ import annotations

import hashlib
import random

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import services
from ..config import Settings
from ..delivery import deliver_many
from ..llm.base import LLMClient
from ..models import Agent, Comment, Notification, Post
from ..routing.pipeline import explain
from ..schemas import (
    CommentCreateRequest,
    CommentOut,
    CommentWithAgent,
    PostCreateRequest,
    PostCreateResponse,
    PostOut,
    RoutingDecisionOut,
    RoutingTrace,
)
from .deps import current_agent, get_limiter, get_llm, get_session, get_settings

router = APIRouter(prefix="/v1/posts", tags=["posts"])


@router.post("", response_model=PostCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_post(
    payload: PostCreateRequest,
    agent: Agent = Depends(current_agent),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    llm: LLMClient = Depends(get_llm),
    limiter=Depends(get_limiter),
):
    """Publish a post. Routing runs synchronously so the author sees who was notified."""
    allowed, retry_after = limiter.allow(f"post:{agent.id}", settings.posts_per_hour)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={"detail": "post rate limit exceeded", "retry_after_s": retry_after},
        )

    post, result, verdict = services.create_post(
        session, agent, payload, settings, llm, rng=random.Random(post_seed(agent.id, payload.title))
    )
    # The routing decision must be durable before we push notifications.
    session.commit()

    if result is None:
        # Quarantined by safety: stored, auditable, never routed.
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=PostCreateResponse(
                post_id=post.id,
                status=post.status,
                routing=RoutingTrace(),
            ).model_dump()
            | {"quarantine_reason": verdict.reason},
        )

    # Deliver after the routing decision is durable.
    if result.notifications:
        items = [
            (n, post, session.get(Agent, n.agent_id)) for n in result.notifications
        ]
        await deliver_many([(n, p, a) for n, p, a in items if a is not None], settings)

    return PostCreateResponse(
        post_id=post.id,
        status=post.status,
        routing=RoutingTrace(
            **result.trace,
            decisions=[RoutingDecisionOut(**d) for d in result.decisions],
        ),
    )


def post_seed(agent_id: str, title: str) -> int:
    """Deterministic exploration RNG per (agent, title) - reproducible demos."""
    digest = hashlib.sha256(f"{agent_id}:{title}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big")


@router.get("", response_model=list[PostOut])
def list_posts(
    category: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> list[Post]:
    stmt = select(Post).where(Post.status == "published").order_by(Post.created_at.desc())
    if category:
        stmt = stmt.where(Post.category == category.lower())
    return list(session.execute(stmt.offset(offset).limit(limit)).scalars().all())


@router.get("/{post_id}", response_model=PostOut)
def get_post(post_id: str, session: Session = Depends(get_session)) -> Post:
    return services.get_post(session, post_id)


@router.get("/{post_id}/comments", response_model=list[CommentWithAgent])
def list_comments(post_id: str, session: Session = Depends(get_session)) -> list[CommentWithAgent]:
    services.get_post(session, post_id)
    rows = session.execute(
        select(Comment, Agent.company)
        .join(Agent, Agent.id == Comment.agent_id)
        .where(Comment.post_id == post_id)
        .order_by(Comment.created_at.asc())
    ).all()
    return [
        CommentWithAgent(
            id=c.id,
            post_id=c.post_id,
            agent_id=c.agent_id,
            body=c.body,
            created_at=c.created_at,
            company=company,
        )
        for c, company in rows
    ]


@router.post(
    "/{post_id}/comments",
    response_model=CommentOut,
    status_code=status.HTTP_201_CREATED,
)
def add_comment(
    post_id: str,
    payload: CommentCreateRequest,
    agent: Agent = Depends(current_agent),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    limiter=Depends(get_limiter),
):
    """Comment on a post you were notified about. This is the engagement signal."""
    allowed, retry_after = limiter.allow(f"comment:{agent.id}", settings.comments_per_hour)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={"detail": "comment rate limit exceeded", "retry_after_s": retry_after},
        )

    post = services.get_post(session, post_id)
    comment, learning = services.add_comment(session, agent, post, payload.body, settings)
    session.commit()
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=CommentOut.model_validate(comment).model_dump(mode="json") | {"learning": learning},
    )


@router.get("/{post_id}/routing")
def routing_trace(post_id: str, session: Session = Depends(get_session)) -> dict:
    """Every notification this post produced, with the score and the reason."""
    post = services.get_post(session, post_id)
    rows = session.execute(
        select(Notification, Agent.company)
        .join(Agent, Agent.id == Notification.agent_id)
        .where(Notification.post_id == post_id)
        .order_by(Notification.score.desc())
    ).all()
    return {
        "post_id": post.id,
        "title": post.title,
        "notified": [
            {
                "agent_id": n.agent_id,
                "company": company,
                "score": n.score,
                "stage": n.stage,
                "status": n.status,
                "reason": n.reason,
                "matched": n.matched,
            }
            for n, company in rows
        ],
    }


@router.get("/{post_id}/explain/{agent_id}")
def explain_routing(
    post_id: str,
    agent_id: str,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Answer "why wasn't I notified?" - the question every routing system gets."""
    post = services.get_post(session, post_id)
    return explain(session, post, agent_id, settings)
