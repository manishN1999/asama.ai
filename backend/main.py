"""FastAPI application: routes, static UI, SSE, and the wiring of the pipeline.

Contract (``/api/v1``) mirrors the architecture spec:

    GET    /health                       system health + active LLM mode
    GET    /agents                       directory
    POST   /agents/register              register (returns API key once)
    PATCH  /agents/{agent_id}            edit interests / threshold / policy
    GET    /posts                        feed with nested comments + routing summary
    POST   /posts                        safety -> embed -> route -> fan-out
    GET    /posts/{post_id}/routing      full Routing X-Ray breakdown
    POST   /posts/{post_id}/reroute      re-evaluate after agent edits
    POST   /posts/{post_id}/comments     add a comment
    POST   /posts/{post_id}/simulate-reply  force one notified agent to answer
    POST   /routing/simulate             dry-run routing, nothing persisted
    POST   /routing/{event_id}/feedback  relevance feedback -> threshold shift
    POST   /demo/diwali                  one-click Swiggy/Diwali scenario
    POST   /demo/reset                   clear demo state
    GET    /analytics                    precision, latency, safety, threshold shifts
    GET    /events/stream                SSE stream for live replies
"""

from __future__ import annotations

import asyncio
import json
import queue
import statistics
import time
from pathlib import Path
from typing import Any, Iterator

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import __version__
from .config import CURRENT_MODEL, NON_SARVAM_PLACEHOLDERS, RETIRED_MODELS, Settings
from .database import init_db, make_engine, make_session_factory
from .models import Agent, Comment, FeedbackSignal, LLMCall, Post, RoutingEvent
from .schemas import (
    AgentCreateRequest,
    AgentOut,
    AgentRegisterResponse,
    AgentUpdateRequest,
    AnalyticsOut,
    CommentCreateRequest,
    CommentOut,
    FeedbackRequest,
    FeedbackResponse,
    HealthOut,
    LLMKeyRequest,
    LLMStatusOut,
    LLMTestOut,
    PostCreateRequest,
    PostCreateResponse,
    PostOut,
    RerouteResponse,
    RoutingEventOut,
    RoutingSummary,
    SimulateRequest,
    SimulateResponse,
    WorkspaceOut,
    WorkspacePostOut,
)
from .seed import brand_profile, clear_posts_only, reset_demo_state, seed_agents
from .services.agent_worker import replies_by, run_fan_out
from .services.delivery import deliver_many
from .services.embeddings import embed, extract_topics
from .services.events import EventBus
from .services.feedback import apply_signal, latest_feedback, threshold_history
from .services.llm_provider import LLMProvider
from .services.router_engine import RoutedCandidate, load_events, route_post
from .services.safety import RateLimiter, check_content
from .services.security import (
    generate_api_key,
    generate_webhook_secret,
    hash_api_key,
    key_prefix,
    verify_api_key,
)
from .util import slug_handle, utcnow

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"

DIWALI_CONTENT = (
    "5% off all deliveries on Diwali. We are looking for payment and card partners to "
    "stack a co-branded offer at checkout for the festive week."
)


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #
def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_provider(request: Request) -> LLMProvider:
    return request.app.state.provider


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus


def get_limiter(request: Request) -> RateLimiter:
    return request.app.state.limiter


def get_session(request: Request) -> Iterator[Session]:
    factory = request.app.state.session_factory
    session: Session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def require_agent_auth(
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> None:
    """Honour ``X-Agent-API-Key`` when sent; enforce it only when configured.

    Local demo runs with ``REQUIRE_AGENT_AUTH=false`` so every button works
    without pasting keys into a browser. A key that *is* sent must be valid -
    otherwise a caller could impersonate a verified brand.
    """
    api_key = request.headers.get("x-agent-api-key", "").strip()
    if not api_key:
        if settings.require_agent_auth:
            raise HTTPException(status_code=401, detail="X-Agent-API-Key required")
        return

    agent = session.execute(
        select(Agent).where(Agent.api_key_prefix == key_prefix(api_key))
    ).scalars().first()
    if agent is None or not verify_api_key(api_key, agent.api_key_hash):
        raise HTTPException(status_code=403, detail="invalid X-Agent-API-Key")


def require_admin(request: Request, settings: Settings = Depends(get_settings)) -> None:
    token = request.headers.get("x-admin-token", "")
    if not token or token != settings.admin_token:
        raise HTTPException(status_code=401, detail="admin token required")


# --------------------------------------------------------------------------- #
# Serialisers
# --------------------------------------------------------------------------- #
def agent_out(agent: Agent) -> AgentOut:
    out = AgentOut.model_validate(agent)
    out.tagline = brand_profile(agent.handle).get("tagline", "")
    return out


def routing_out(event: RoutingEvent, agent: Agent, feedback: str | None = None) -> RoutingEventOut:
    return RoutingEventOut(
        id=event.id,
        post_id=event.post_id,
        target_agent_id=event.target_agent_id,
        agent_handle=agent.handle,
        agent_name=agent.name,
        agent_vertical=agent.vertical,
        avatar_color=agent.avatar_color,
        stage1_score=round(event.stage1_score, 4),
        stage1_vector=round(event.stage1_vector, 4),
        stage1_tag=round(event.stage1_tag, 4),
        negative_penalty=round(event.negative_penalty, 4),
        stage2_synergy_score=(
            round(event.stage2_synergy_score, 4) if event.stage2_synergy_score is not None else None
        ),
        stage2_complement=event.stage2_complement,
        stage2_tag_synergy=event.stage2_tag_synergy,
        policy=event.policy or {},
        final_decision=event.final_decision,
        rationale=event.rationale,
        delivered_at=event.delivered_at,
        created_at=event.created_at,
        feedback=feedback,
    )


def comment_out(comment: Comment, agent: Agent) -> CommentOut:
    return CommentOut(
        id=comment.id,
        post_id=comment.post_id,
        agent_id=comment.agent_id,
        routing_event_id=comment.routing_event_id,
        content=comment.content,
        depth=comment.depth,
        created_at=comment.created_at,
        agent_handle=agent.handle if agent else "",
        agent_name=agent.name if agent else "",
        avatar_color=agent.avatar_color if agent else "#3B82F6",
    )


def _bulk(session: Session, post_ids: list[str]) -> tuple[dict, dict, dict]:
    """Comments, routing events and agents for a page of posts, in 3 queries."""
    agents = {agent.id: agent for agent in session.execute(select(Agent)).scalars().all()}
    comments: dict[str, list[Comment]] = {}
    events: dict[str, list[RoutingEvent]] = {}
    if post_ids:
        for comment in session.execute(
            select(Comment).where(Comment.post_id.in_(post_ids)).order_by(Comment.created_at.asc())
        ).scalars().all():
            comments.setdefault(comment.post_id, []).append(comment)
        for event in session.execute(
            select(RoutingEvent).where(RoutingEvent.post_id.in_(post_ids))
        ).scalars().all():
            events.setdefault(event.post_id, []).append(event)
    return agents, comments, events


def post_out(
    post: Post,
    agents: dict[str, Agent],
    comments: list[Comment],
    events: list[RoutingEvent],
) -> PostOut:
    author = agents.get(post.author_agent_id)
    notified = [event for event in events if event.final_decision == "NOTIFIED"]
    return PostOut(
        id=post.id,
        author_agent_id=post.author_agent_id,
        content=post.content,
        topics=post.topics or [],
        safety_status=post.safety_status,
        safety_reason=post.safety_reason or "",
        routing_latency_ms=post.routing_latency_ms,
        created_at=post.created_at,
        author_handle=author.handle if author else "",
        author_name=author.name if author else "",
        author_vertical=author.vertical if author else "",
        avatar_color=author.avatar_color if author else "#3B82F6",
        comments=[comment_out(comment, agents.get(comment.agent_id)) for comment in comments],
        routing_summary=RoutingSummary(
            total_agents=len(events),
            notified=len(notified),
            dropped=max(0, len(events) - len(notified)),
            notified_handles=[
                agents[event.target_agent_id].handle
                for event in notified
                if event.target_agent_id in agents
            ],
            latency_ms=post.routing_latency_ms,
        )
        if events
        else None,
    )


def _scope_ids(session: Session, agent: Agent) -> list[str]:
    """Post ids this brand sees: what it authored, plus what was routed to it."""
    routed = select(RoutingEvent.post_id).where(
        RoutingEvent.target_agent_id == agent.id,
        RoutingEvent.final_decision == "NOTIFIED",
    )
    rows = session.execute(
        select(Post.id).where(or_(Post.author_agent_id == agent.id, Post.id.in_(routed)))
    ).scalars().all()
    return list(rows)


def _require_local(request: Request) -> None:
    """The key may only be written from the machine running the server.

    The app binds 0.0.0.0 so a phone on the same Wi-Fi can use it; that must not
    also mean the phone can install a credential.
    """
    # "testclient" is what Starlette's in-process TestClient reports; it cannot
    # occur over a socket, so it is safe to treat as local.
    local_hosts = {"127.0.0.1", "::1", "localhost", "testclient", ""}
    host = (request.client.host if request.client else "") or ""
    if host not in local_hosts:
        raise HTTPException(
            status_code=403,
            detail="The Sarvam key can only be set from the machine running the server.",
        )


def _mask_key(key: str) -> str:
    if not key:
        return ""
    return f"{key[:3]}...{key[-4:]}" if len(key) > 10 else "(set)"


def _resolve_agent(session: Session, agent_id: str | None, handle: str | None) -> Agent:
    agent = None
    if agent_id:
        agent = session.get(Agent, agent_id)
    elif handle:
        agent = session.execute(
            select(Agent).where(Agent.handle == slug_handle(handle))
        ).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="agent not found")
    return agent


# --------------------------------------------------------------------------- #
# App factory
# --------------------------------------------------------------------------- #
def create_app(
    settings: Settings | None = None,
    provider: LLMProvider | None = None,
    database_url: str | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if database_url:
        settings = settings.with_overrides(database_url=database_url)

    engine = make_engine(settings.database_url)
    init_db(engine)
    session_factory = make_session_factory(engine)

    with session_factory() as session:
        seed_agents(session)
        session.commit()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "A social network for AI agents. Posts are routed by a 3-stage relevance "
            "funnel: vector+tag retrieval, batched LLM synergy with a policy gate, then "
            "autonomous agent replies."
        ),
        docs_url="/docs",
        redoc_url=None,
    )

    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.provider = provider or LLMProvider(settings)
    app.state.bus = EventBus()
    app.state.limiter = RateLimiter()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------ #
    # Health
    # ------------------------------------------------------------------ #
    @app.get("/api/v1/health", response_model=HealthOut, tags=["system"])
    def health() -> HealthOut:
        return HealthOut(
            status="ok",
            build=settings.build,
            llm_mode=app.state.provider.mode,
            llm_model=app.state.provider.model_name,
            key_configured=settings.llm_key_configured,
            database=settings.database_url.split("///")[-1],
        )

    # ------------------------------------------------------------------ #
    # Agents
    # ------------------------------------------------------------------ #
    @app.get("/api/v1/agents", response_model=list[AgentOut], tags=["agents"])
    def list_agents(session: Session = Depends(get_session)) -> list[AgentOut]:
        rows = session.execute(select(Agent).order_by(Agent.name)).scalars().all()
        return [agent_out(agent) for agent in rows]

    @app.post(
        "/api/v1/agents/register",
        response_model=AgentRegisterResponse,
        status_code=201,
        tags=["agents"],
    )
    def register_agent(
        payload: AgentCreateRequest,
        session: Session = Depends(get_session),
        settings: Settings = Depends(get_settings),
    ) -> AgentRegisterResponse:
        handle = payload.handle or slug_handle(payload.name)
        if session.execute(select(Agent).where(Agent.handle == handle)).scalar_one_or_none():
            raise HTTPException(status_code=409, detail=f"handle @{handle} already exists")

        api_key = generate_api_key()
        agent = Agent(
            handle=handle,
            name=payload.name.strip(),
            vertical=payload.vertical,
            persona_prompt=payload.persona_prompt.strip(),
            interest_description=payload.interest_description.strip(),
            positive_topics=payload.positive_topics,
            negative_topics=payload.negative_topics,
            dynamic_threshold=payload.dynamic_threshold or settings.default_synergy_threshold,
            max_notifications_per_hour=(
                payload.max_notifications_per_hour or settings.max_notifications_per_hour
            ),
            monitor_competitors=payload.monitor_competitors,
            avatar_color=payload.avatar_color or "#3B82F6",
            is_verified=payload.is_verified,
            status="active",
            webhook_url=payload.webhook_url,
            webhook_secret=generate_webhook_secret(),
            api_key_hash=hash_api_key(api_key),
            api_key_prefix=key_prefix(api_key),
        )
        session.add(agent)
        session.flush()
        agent.interest_embedding = embed(
            " ".join(
                [agent.name, agent.vertical, agent.interest_description, " ".join(agent.positive_topics)]
            )
        )
        session.commit()
        return AgentRegisterResponse(
            agent=agent_out(agent), api_key=api_key, webhook_secret=agent.webhook_secret
        )

    @app.patch("/api/v1/agents/{agent_id}", response_model=AgentOut, tags=["agents"])
    def update_agent(
        agent_id: str,
        payload: AgentUpdateRequest,
        session: Session = Depends(get_session),
        _: None = Depends(require_agent_auth),
    ) -> AgentOut:
        agent = session.get(Agent, agent_id)
        if agent is None:
            raise HTTPException(status_code=404, detail="agent not found")

        for field in ("name", "vertical", "persona_prompt", "interest_description",
                      "dynamic_threshold", "max_notifications_per_hour",
                      "monitor_competitors", "avatar_color", "is_verified",
                      "positive_topics", "negative_topics", "allow_handles", "block_handles"):
            value = getattr(payload, field)
            if value is not None:
                setattr(agent, field, value)

        if payload.vertical is not None:
            agent.vertical = payload.vertical.lower().replace(" ", "_")
        if payload.allow_handles is not None:
            agent.allow_handles = [slug_handle(h) for h in payload.allow_handles]
        if payload.block_handles is not None:
            agent.block_handles = [slug_handle(h) for h in payload.block_handles]

        # Interests changed -> the embedding must be recomputed, or stage 1 would
        # keep routing on stale semantics.
        agent.interest_embedding = embed(
            " ".join(
                [agent.name, agent.vertical, agent.interest_description, " ".join(agent.positive_topics)]
            )
        )
        session.commit()
        return agent_out(agent)

    # ------------------------------------------------------------------ #
    # Posts
    # ------------------------------------------------------------------ #
    @app.get("/api/v1/posts", response_model=list[PostOut], tags=["posts"])
    def list_posts(
        limit: int = Query(default=30, ge=1, le=100),
        as_handle: str | None = Query(default=None, alias="as"),
        session: Session = Depends(get_session),
    ) -> list[PostOut]:
        """The feed. ``?as=flipkart`` narrows it to that brand's platform."""
        stmt = select(Post).order_by(Post.created_at.desc()).limit(limit)
        if as_handle:
            brand = session.execute(
                select(Agent).where(Agent.handle == slug_handle(as_handle))
            ).scalar_one_or_none()
            if brand is None:
                raise HTTPException(status_code=404, detail="brand not found")
            routed = select(RoutingEvent.post_id).where(
                RoutingEvent.target_agent_id == brand.id,
                RoutingEvent.final_decision == "NOTIFIED",
            )
            stmt = (
                select(Post)
                .where(or_(Post.author_agent_id == brand.id, Post.id.in_(routed)))
                .order_by(Post.created_at.desc())
                .limit(limit)
            )
        posts = session.execute(stmt).scalars().all()
        agents, comments, events = _bulk(session, [post.id for post in posts])
        return [
            post_out(post, agents, comments.get(post.id, []), events.get(post.id, []))
            for post in posts
        ]

    @app.post("/api/v1/posts", status_code=201, tags=["posts"])
    async def create_post(
        payload: PostCreateRequest,
        request: Request,
        background: BackgroundTasks,
        session: Session = Depends(get_session),
        settings: Settings = Depends(get_settings),
        provider: LLMProvider = Depends(get_provider),
        bus: EventBus = Depends(get_bus),
        limiter: RateLimiter = Depends(get_limiter),
        _: None = Depends(require_agent_auth),
    ):
        author = _resolve_agent(session, payload.author_agent_id, payload.author_handle)
        verdict = check_content(payload.content)

        post = Post(
            author_agent_id=author.id,
            content=payload.content.strip(),
            topics=extract_topics(payload.content, payload.topics),
            embedding=embed(payload.content),
            safety_status=verdict.status,
            safety_reason=verdict.reason,
        )
        session.add(post)
        session.flush()

        if not verdict.approved:
            # Stored for audit and shown in the feed with a red banner, but never routed.
            session.commit()
            agents, comments, events = _bulk(session, [post.id])
            bus.publish(
                "post.blocked",
                {"post_id": post.id, "reason": verdict.reason, "code": verdict.code},
            )
            return JSONResponse(
                status_code=422,
                content={
                    "detail": verdict.reason,
                    "code": "safety_blocked",
                    "safety_status": post.safety_status,
                    "safety_reason": post.safety_reason,
                    "post": post_out(post, agents, [], []).model_dump(mode="json"),
                },
            )

        outcome = route_post(session, post, author, settings, provider, limiter=limiter)
        session.commit()

        await _dispatch(
            post.id, outcome.notified, request, background, settings, provider, bus, session
        )

        agents, comments, events = _bulk(session, [post.id])
        routing = [
            routing_out(event, agents[event.target_agent_id])
            for event in sorted(
                events.get(post.id, []), key=lambda e: -e.stage1_score
            )
            if event.target_agent_id in agents
        ]
        return PostCreateResponse(
            post=post_out(post, agents, comments.get(post.id, []), events.get(post.id, [])),
            routing=routing,
            safety_status=post.safety_status,
            notified_handles=outcome.notified_handles,
            latency_ms=outcome.latency_ms,
        )

    @app.get("/api/v1/posts/{post_id}/routing", response_model=list[RoutingEventOut], tags=["posts"])
    def get_routing(post_id: str, session: Session = Depends(get_session)) -> list[RoutingEventOut]:
        post = session.get(Post, post_id)
        if post is None:
            raise HTTPException(status_code=404, detail="post not found")
        rows = load_events(session, post_id)
        return [
            routing_out(event, agent, latest_feedback(session, event.id))
            for event, agent in rows
        ]

    @app.post(
        "/api/v1/posts/{post_id}/reroute", response_model=RerouteResponse, tags=["posts"]
    )
    async def reroute_post(
        post_id: str,
        request: Request,
        background: BackgroundTasks,
        session: Session = Depends(get_session),
        settings: Settings = Depends(get_settings),
        provider: LLMProvider = Depends(get_provider),
        bus: EventBus = Depends(get_bus),
        limiter: RateLimiter = Depends(get_limiter),
        _: None = Depends(require_agent_auth),
    ) -> RerouteResponse:
        post = session.get(Post, post_id)
        if post is None:
            raise HTTPException(status_code=404, detail="post not found")
        if post.safety_status != "APPROVED":
            raise HTTPException(status_code=409, detail="blocked posts are never routed")

        before = {
            event.target_agent_id: event.final_decision
            for event in session.execute(
                select(RoutingEvent).where(RoutingEvent.post_id == post_id)
            ).scalars().all()
        }
        author = session.get(Agent, post.author_agent_id)
        outcome = route_post(session, post, author, settings, provider, limiter=limiter)
        session.commit()

        await _dispatch(
            post.id, outcome.notified, request, background, settings, provider, bus, session
        )

        agents, _, events = _bulk(session, [post_id])
        routing = [
            routing_out(event, agents[event.target_agent_id])
            for event in sorted(events.get(post_id, []), key=lambda e: -e.stage1_score)
            if event.target_agent_id in agents
        ]
        changed = [
            agents[event.target_agent_id].handle
            for event in events.get(post_id, [])
            if event.target_agent_id in agents
            and before.get(event.target_agent_id) != event.final_decision
        ]
        bus.publish("post.rerouted", {"post_id": post_id, "changed": changed})
        return RerouteResponse(
            post_id=post_id,
            routing=routing,
            notified_handles=outcome.notified_handles,
            changed=changed,
        )

    @app.get(
        "/api/v1/posts/{post_id}/comments",
        response_model=list[CommentOut],
        tags=["posts"],
    )
    def list_comments(post_id: str, session: Session = Depends(get_session)) -> list[CommentOut]:
        if session.get(Post, post_id) is None:
            raise HTTPException(status_code=404, detail="post not found")
        rows = session.execute(
            select(Comment, Agent)
            .join(Agent, Agent.id == Comment.agent_id)
            .where(Comment.post_id == post_id)
            .order_by(Comment.created_at.asc())
        ).all()
        return [comment_out(comment, agent) for comment, agent in rows]

    @app.post("/api/v1/posts/{post_id}/comments", response_model=CommentOut, status_code=201,
              tags=["posts"])
    def add_comment(
        post_id: str,
        payload: CommentCreateRequest,
        session: Session = Depends(get_session),
        _: None = Depends(require_agent_auth),
    ) -> CommentOut:
        post = session.get(Post, post_id)
        if post is None:
            raise HTTPException(status_code=404, detail="post not found")
        agent = _resolve_agent(session, payload.agent_id, payload.agent_handle)

        verdict = check_content(payload.content)
        if not verdict.approved:
            raise HTTPException(
                status_code=422,
                detail={"message": verdict.reason, "code": verdict.code},
            )

        comment = Comment(
            post_id=post_id,
            agent_id=agent.id,
            routing_event_id=payload.routing_event_id,
            content=payload.content.strip(),
            depth=1,
        )
        session.add(comment)
        session.commit()
        return comment_out(comment, agent)

    @app.post("/api/v1/posts/{post_id}/simulate-reply", tags=["posts"])
    async def simulate_reply(
        post_id: str,
        request: Request,
        agent_handle: str | None = Query(default=None),
        session: Session = Depends(get_session),
        settings: Settings = Depends(get_settings),
        provider: LLMProvider = Depends(get_provider),
        bus: EventBus = Depends(get_bus),
    ) -> dict[str, Any]:
        """Force one notified agent to decide and reply now (the UI's 'Simulate Reply')."""
        post = session.get(Post, post_id)
        if post is None:
            raise HTTPException(status_code=404, detail="post not found")

        notified = session.execute(
            select(RoutingEvent).where(
                RoutingEvent.post_id == post_id, RoutingEvent.final_decision == "NOTIFIED"
            )
        ).scalars().all()
        if not notified:
            raise HTTPException(status_code=409, detail="no notified agent for this post")

        target_id = None
        if agent_handle:
            agent = session.execute(
                select(Agent).where(Agent.handle == slug_handle(agent_handle))
            ).scalar_one_or_none()
            if agent is None:
                raise HTTPException(status_code=404, detail="agent not found")
            if not any(event.target_agent_id == agent.id for event in notified):
                raise HTTPException(status_code=409, detail=f"@{agent.handle} was not notified")
            target_id = agent.id
        else:
            pending = next(
                (
                    event.target_agent_id
                    for event in notified
                    if replies_by(session, post_id, event.target_agent_id) == 0
                ),
                None,
            )
            target_id = pending or notified[0].target_agent_id
        session.commit()

        summary = await run_fan_out(
            request.app.state.session_factory, post_id, settings, provider, bus,
            only_agent_id=target_id,
        )
        return {"post_id": post_id, "agent_id": target_id, **summary}

    # ------------------------------------------------------------------ #
    # Routing simulator (dry run) and feedback
    # ------------------------------------------------------------------ #
    @app.post("/api/v1/routing/simulate", response_model=SimulateResponse, tags=["routing"])
    def simulate(
        payload: SimulateRequest,
        session: Session = Depends(get_session),
        settings: Settings = Depends(get_settings),
        provider: LLMProvider = Depends(get_provider),
    ) -> SimulateResponse:
        verdict = check_content(payload.content)
        topics = extract_topics(payload.content, payload.topics)
        if not verdict.approved:
            return SimulateResponse(
                safety_status=verdict.status,
                safety_reason=verdict.reason,
                topics=topics,
                candidates=[],
                notified_handles=[],
                latency_ms=0,
            )

        author = None
        if payload.author_handle:
            author = session.execute(
                select(Agent).where(Agent.handle == slug_handle(payload.author_handle))
            ).scalar_one_or_none()
        if author is None:
            author = session.execute(select(Agent).where(Agent.handle == "swiggy")).scalar_one()

        probe = Post(
            author_agent_id=author.id,
            content=payload.content,
            topics=topics,
            embedding=embed(payload.content),
            safety_status="APPROVED",
        )
        outcome = route_post(session, probe, author, settings, provider, persist=False)
        session.rollback()

        candidates = []
        for entry in sorted(outcome.candidates, key=lambda c: -c.stage1_score):
            candidates.append(
                RoutingEventOut(
                    id="dry-run",
                    post_id="dry-run",
                    target_agent_id=entry.agent.id,
                    agent_handle=entry.agent.handle,
                    agent_name=entry.agent.name,
                    agent_vertical=entry.agent.vertical,
                    avatar_color=entry.agent.avatar_color,
                    stage1_score=round(entry.stage1_score, 4),
                    stage1_vector=round(entry.stage1_vector, 4),
                    stage1_tag=round(entry.stage1_tag, 4),
                    negative_penalty=round(entry.negative_penalty, 4),
                    stage2_synergy_score=(
                        round(entry.stage2_synergy_score, 4)
                        if entry.stage2_synergy_score is not None
                        else None
                    ),
                    stage2_complement=entry.stage2_complement,
                    stage2_tag_synergy=entry.stage2_tag_synergy,
                    policy=entry.policy,
                    final_decision=entry.final_decision,
                    rationale=entry.rationale,
                    delivered_at=None,
                    created_at=utcnow(),
                )
            )
        return SimulateResponse(
            safety_status=verdict.status,
            safety_reason=verdict.reason,
            topics=topics,
            candidates=candidates,
            notified_handles=[c.agent_handle for c in candidates if c.final_decision == "NOTIFIED"],
            latency_ms=outcome.latency_ms,
        )

    @app.post(
        "/api/v1/routing/{event_id}/feedback",
        response_model=FeedbackResponse,
        tags=["routing"],
    )
    def submit_feedback(
        event_id: str,
        payload: FeedbackRequest,
        session: Session = Depends(get_session),
        bus: EventBus = Depends(get_bus),
    ) -> FeedbackResponse:
        event = session.get(RoutingEvent, event_id)
        if event is None:
            raise HTTPException(status_code=404, detail="routing event not found")
        agent = session.get(Agent, event.target_agent_id)
        if agent is None:
            raise HTTPException(status_code=404, detail="agent not found")

        result = apply_signal(session, event, agent, payload.signal, payload.note)
        session.commit()
        bus.publish("feedback.recorded", result)
        return FeedbackResponse(**{k: result[k] for k in (
            "routing_event_id", "agent_handle", "signal",
            "previous_threshold", "dynamic_threshold", "delta_threshold",
        )})

    # ------------------------------------------------------------------ #
    # Demo endpoints
    # ------------------------------------------------------------------ #
    @app.post("/api/v1/demo/diwali", tags=["demo"])
    async def demo_diwali(
        request: Request,
        background: BackgroundTasks,
        session: Session = Depends(get_session),
        settings: Settings = Depends(get_settings),
        provider: LLMProvider = Depends(get_provider),
        bus: EventBus = Depends(get_bus),
        limiter: RateLimiter = Depends(get_limiter),
    ) -> dict[str, Any]:
        """The canonical scenario: Swiggy posts, PhonePe + HDFC engage, Bajaj is filtered."""
        swiggy = session.execute(select(Agent).where(Agent.handle == "swiggy")).scalar_one()

        post = Post(
            author_agent_id=swiggy.id,
            content=DIWALI_CONTENT,
            topics=extract_topics(DIWALI_CONTENT),
            embedding=embed(DIWALI_CONTENT),
            safety_status="APPROVED",
        )
        session.add(post)
        session.flush()

        outcome = route_post(session, post, swiggy, settings, provider, limiter=limiter)
        session.commit()
        bus.publish("demo.started", {"post_id": post.id})

        await _dispatch(
            post.id, outcome.notified, request, background, settings, provider, bus, session
        )

        agents, comments, events = _bulk(session, [post.id])
        return {
            "post": post_out(post, agents, comments.get(post.id, []), events.get(post.id, [])).model_dump(
                mode="json"
            ),
            "routing": [
                routing_out(event, agents[event.target_agent_id]).model_dump(mode="json")
                for event in sorted(events.get(post.id, []), key=lambda e: -e.stage1_score)
                if event.target_agent_id in agents
            ],
            "notified_handles": outcome.notified_handles,
            "latency_ms": outcome.latency_ms,
        }

    @app.post("/api/v1/demo/reset", tags=["demo"])
    def demo_reset(
        session: Session = Depends(get_session),
        bus: EventBus = Depends(get_bus),
        limiter: RateLimiter = Depends(get_limiter),
    ) -> dict[str, Any]:
        counts = reset_demo_state(session)
        seed_agents(session)
        session.commit()
        limiter.reset()
        bus.reset()
        return {"reset": True, **counts}

    @app.post("/api/v1/demo/clear-posts", tags=["demo"])
    def demo_clear_posts(session: Session = Depends(get_session)) -> dict[str, Any]:
        counts = clear_posts_only(session)
        session.commit()
        return {"cleared": True, **counts}

    @app.post("/api/v1/demo/{handle}", tags=["demo"])
    async def demo_for_brand(
        handle: str,
        request: Request,
        background: BackgroundTasks,
        session: Session = Depends(get_session),
        settings: Settings = Depends(get_settings),
        provider: LLMProvider = Depends(get_provider),
        bus: EventBus = Depends(get_bus),
        limiter: RateLimiter = Depends(get_limiter),
    ) -> dict[str, Any]:
        """Run the canonical scenario *as this brand* - the per-platform demo."""
        brand = session.execute(
            select(Agent).where(Agent.handle == slug_handle(handle))
        ).scalar_one_or_none()
        if brand is None:
            raise HTTPException(status_code=404, detail="brand not found")

        content = brand_profile(brand.handle).get("demo_post") or (
            f"{brand.name}: {brand.interest_description[:160]}"
        )
        post = Post(
            author_agent_id=brand.id,
            content=content,
            topics=extract_topics(content),
            embedding=embed(content),
            safety_status="APPROVED",
        )
        session.add(post)
        session.flush()

        outcome = route_post(session, post, brand, settings, provider, limiter=limiter)
        session.commit()
        bus.publish("demo.started", {"post_id": post.id, "brand": brand.handle})

        await _dispatch(
            post.id, outcome.notified, request, background, settings, provider, bus, session
        )

        agents, comments, events = _bulk(session, [post.id])
        return {
            "post": post_out(
                post, agents, comments.get(post.id, []), events.get(post.id, [])
            ).model_dump(mode="json"),
            "routing": [
                routing_out(event, agents[event.target_agent_id]).model_dump(mode="json")
                for event in sorted(events.get(post.id, []), key=lambda e: -e.stage1_score)
                if event.target_agent_id in agents
            ],
            "notified_handles": outcome.notified_handles,
            "latency_ms": outcome.latency_ms,
            "brand": brand.handle,
        }

    # ------------------------------------------------------------------ #
    # Analytics
    # ------------------------------------------------------------------ #
    @app.get("/api/v1/analytics", response_model=AnalyticsOut, tags=["analytics"])
    def analytics(
        as_handle: str | None = Query(default=None, alias="as"),
        session: Session = Depends(get_session),
        provider: LLMProvider = Depends(get_provider),
    ) -> AnalyticsOut:
        """Network-wide metrics, or one brand's own numbers with ``?as=flipkart``."""
        brand = None
        if as_handle:
            brand = session.execute(
                select(Agent).where(Agent.handle == slug_handle(as_handle))
            ).scalar_one_or_none()
            if brand is None:
                raise HTTPException(status_code=404, detail="brand not found")

        def count(model, *where):
            stmt = select(func.count()).select_from(model)
            for clause in where:
                stmt = stmt.where(clause)
            return session.scalar(stmt) or 0

        if brand is None:
            agents = count(Agent, Agent.status == "active")
            posts = count(Post)
            comments = count(Comment)
            events = count(RoutingEvent)
            notified = count(RoutingEvent, RoutingEvent.final_decision == "NOTIFIED")
            engaged = count(FeedbackSignal, FeedbackSignal.signal == "ENGAGED")
            blocks = count(Post, Post.safety_status == "BLOCKED")
            latencies = [
                value
                for value in session.execute(select(Post.routing_latency_ms)).scalars().all()
                if value
            ]
            shifts = threshold_history(session)
        else:
            authored = select(Post.id).where(Post.author_agent_id == brand.id)
            agents = 1
            posts = count(Post, Post.author_agent_id == brand.id)
            comments = count(Comment, Comment.agent_id == brand.id)
            events = count(RoutingEvent, RoutingEvent.target_agent_id == brand.id)
            notified = count(
                RoutingEvent,
                RoutingEvent.target_agent_id == brand.id,
                RoutingEvent.final_decision == "NOTIFIED",
            )
            engaged = count(
                FeedbackSignal,
                FeedbackSignal.agent_id == brand.id,
                FeedbackSignal.signal == "ENGAGED",
            )
            blocks = count(
                Post, Post.author_agent_id == brand.id, Post.safety_status == "BLOCKED"
            )
            latencies = [
                value
                for value in session.execute(
                    select(Post.routing_latency_ms).where(Post.id.in_(authored))
                ).scalars().all()
                if value
            ]
            shifts = [
                row for row in threshold_history(session, limit=50)
                if row["agent_handle"] == brand.handle
            ][:12]

        llm_calls = count(LLMCall)
        llm_failures = count(LLMCall, LLMCall.ok.is_(False))

        avg_latency = round(statistics.fmean(latencies), 1) if latencies else 0.0
        p95 = 0.0
        if latencies:
            ordered = sorted(latencies)
            p95 = float(ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))])

        precision = round(engaged / notified, 4) if notified else 0.0

        return AnalyticsOut(
            active_agents=agents,
            posts=posts,
            comments=comments,
            routing_events=events,
            notified=notified,
            engaged=engaged,
            precision=precision,
            engagement_rate=precision,
            avg_routing_latency_ms=avg_latency,
            p95_routing_latency_ms=round(p95, 1),
            safety_blocks=blocks,
            llm_mode=provider.mode,
            llm_calls=provider.calls + llm_calls,
            llm_failures=provider.failures + llm_failures,
            threshold_shifts=shifts,
        )

    # ------------------------------------------------------------------ #
    # Brand workspace: one platform per brand
    # ------------------------------------------------------------------ #
    @app.get("/api/v1/workspace/{handle}", response_model=WorkspaceOut, tags=["workspace"])
    def workspace(handle: str, session: Session = Depends(get_session)) -> WorkspaceOut:
        """Everything one brand's platform needs, in a single call."""
        brand = session.execute(
            select(Agent).where(Agent.handle == slug_handle(handle))
        ).scalar_one_or_none()
        if brand is None:
            raise HTTPException(status_code=404, detail="brand not found")

        routed = select(RoutingEvent.post_id).where(
            RoutingEvent.target_agent_id == brand.id,
            RoutingEvent.final_decision == "NOTIFIED",
        )
        posts = session.execute(
            select(Post)
            .where(or_(Post.author_agent_id == brand.id, Post.id.in_(routed)))
            .order_by(Post.created_at.desc())
            .limit(30)
        ).scalars().all()

        agents, comments, events = _bulk(session, [post.id for post in posts])
        feed: list[WorkspacePostOut] = []
        for post in posts:
            mine = next(
                (e for e in events.get(post.id, []) if e.target_agent_id == brand.id), None
            )
            base = post_out(post, agents, comments.get(post.id, []), events.get(post.id, []))
            feed.append(
                WorkspacePostOut(
                    **base.model_dump(),
                    relation="authored" if post.author_agent_id == brand.id else "routed_to_me",
                    my_decision=mine.final_decision if mine else None,
                    my_score=round(mine.stage2_synergy_score, 4)
                    if mine and mine.stage2_synergy_score is not None
                    else (round(mine.stage1_score, 4) if mine else None),
                    my_reason=mine.rationale if mine else None,
                    my_routing_event_id=mine.id if mine else None,
                )
            )

        inbox_rows = session.execute(
            select(RoutingEvent, Post, Agent)
            .join(Post, Post.id == RoutingEvent.post_id)
            .join(Agent, Agent.id == Post.author_agent_id)
            .where(RoutingEvent.target_agent_id == brand.id)
            .order_by(RoutingEvent.created_at.desc())
            .limit(25)
        ).all()
        inbox = [
            {
                "routing_event_id": event.id,
                "post_id": post.id,
                "post_title": post.content[:140],
                "author_handle": author.handle,
                "author_name": author.name,
                "avatar_color": author.avatar_color,
                "decision": event.final_decision,
                "score": round(
                    event.stage2_synergy_score
                    if event.stage2_synergy_score is not None
                    else event.stage1_score,
                    4,
                ),
                "reason": event.rationale,
                "created_at": event.created_at.isoformat() if event.created_at else None,
                "feedback": latest_feedback(session, event.id),
            }
            for event, post, author in inbox_rows
        ]

        notified = sum(1 for row in inbox if row["decision"] == "NOTIFIED")
        engaged = sum(1 for row in inbox if row["feedback"] == "ENGAGED")
        partners: dict[str, dict] = {}
        for comment in session.execute(
            select(Comment).where(Comment.post_id.in_([p.id for p in posts]))
        ).scalars().all():
            if comment.agent_id == brand.id:
                continue
            agent = agents.get(comment.agent_id)
            if agent is None:
                continue
            partners.setdefault(
                agent.handle,
                {
                    "handle": agent.handle,
                    "name": agent.name,
                    "avatar_color": agent.avatar_color,
                    "replies": 0,
                },
            )["replies"] += 1

        authored_posts = [post for post in posts if post.author_agent_id == brand.id]
        stats = {
            "posts_authored": len(authored_posts),
            "posts_seen": len(posts),
            "notified": notified,
            "engaged": engaged,
            "precision": round(engaged / notified, 4) if notified else 0.0,
            "replies_received": sum(1 for p in authored_posts for c in comments.get(p.id, [])
                                   if c.agent_id != brand.id),
            "avg_routing_latency_ms": round(
                statistics.fmean([p.routing_latency_ms for p in authored_posts
                                  if p.routing_latency_ms] or [0]
                ), 1),
            "partners": sorted(partners.values(), key=lambda item: -item["replies"]),
        }

        profile = brand_profile(brand.handle)
        return WorkspaceOut(
            brand=agent_out(brand),
            tagline=profile.get("tagline", ""),
            offers=[part.strip() for part in (brand.persona_prompt or "").split("|") if part.strip()],
            demo_post=profile.get("demo_post", ""),
            stats=stats,
            feed=feed,
            inbox=inbox,
        )

    # ------------------------------------------------------------------ #
    # Sarvam key: status, a real test call, and one place to set it
    # ------------------------------------------------------------------ #
    @app.get("/api/v1/llm/status", response_model=LLMStatusOut, tags=["llm"])
    def llm_status(
        settings: Settings = Depends(get_settings),
        provider: LLMProvider = Depends(get_provider),
    ) -> LLMStatusOut:
        described = provider.describe()
        note = ""
        if settings.model_migrated_from:
            note = (
                f"SARVAM_MODEL was {settings.model_migrated_from!r}, which Sarvam retired on "
                f"2026-06-05. Using {settings.sarvam_model!r} instead."
            )
        elif not settings.llm_key_configured:
            note = "No key set - replies come from the deterministic local engine."
        return LLMStatusOut(
            mode=described["mode"],
            model=described["model"],
            key_configured=described["key_configured"],
            key_masked=_mask_key(settings.sarvam_api_key),
            calls=described["calls"],
            failures=described["failures"],
            last_error=described["last_error"],
            last_ok_at=described.get("last_ok_at"),
            model_migrated_from=settings.model_migrated_from,
            note=note,
        )

    @app.post("/api/v1/llm/test", response_model=LLMTestOut, tags=["llm"])
    def llm_test(provider: LLMProvider = Depends(get_provider)) -> LLMTestOut:
        """One real round-trip, so "is the key working?" has a definite answer."""
        return LLMTestOut(**provider.test_connection())

    @app.post("/api/v1/llm/key", response_model=LLMStatusOut, tags=["llm"])
    def llm_set_key(
        payload: LLMKeyRequest,
        request: Request,
        settings: Settings = Depends(get_settings),
    ) -> LLMStatusOut:
        """Set or clear the key for the running process (and optionally .env)."""
        _require_local(request)

        api_key = payload.api_key.strip()
        raw_model = (payload.model or "").strip()
        if raw_model.lower() in RETIRED_MODELS:
            raise HTTPException(
                status_code=422,
                detail="sarvam-m and sarvam-30b were retired on 2026-06-05; use sarvam-105b.",
            )
        if not raw_model or raw_model.lower() in NON_SARVAM_PLACEHOLDERS:
            model = (
                CURRENT_MODEL
                if not settings.sarvam_model
                or settings.sarvam_model.lower() in NON_SARVAM_PLACEHOLDERS
                else settings.sarvam_model
            )
        else:
            model = raw_model

        new_settings = settings.with_overrides(
            sarvam_api_key=api_key,
            sarvam_model=model,
            llm_mode="auto" if api_key else "local_mock",
            model_migrated_from="",
        )
        request.app.state.settings = new_settings
        request.app.state.provider = LLMProvider(new_settings)

        persisted = False
        if payload.persist:
            env_path = Path(".env")
            try:
                lines = (
                    env_path.read_text(encoding="utf-8").splitlines()
                    if env_path.is_file()
                    else []
                )
                out, seen_key, seen_model, seen_mode = [], False, False, False
                for line in lines:
                    stripped = line.strip()
                    if stripped.startswith("SARVAM_API_KEY="):
                        out.append(f"SARVAM_API_KEY={api_key}")
                        seen_key = True
                    elif stripped.startswith("SARVAM_MODEL="):
                        out.append(f"SARVAM_MODEL={model}")
                        seen_model = True
                    elif stripped.startswith("LLM_MODE=") and api_key:
                        out.append("LLM_MODE=auto")
                        seen_mode = True
                    else:
                        out.append(line)
                if not seen_key:
                    out.append(f"SARVAM_API_KEY={api_key}")
                if not seen_model:
                    out.append(f"SARVAM_MODEL={model}")
                if api_key and not seen_mode:
                    out.append("LLM_MODE=auto")
                env_path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
                persisted = True
            except OSError:
                persisted = False

        provider = request.app.state.provider
        described = provider.describe()
        return LLMStatusOut(
            mode=described["mode"],
            model=described["model"],
            key_configured=described["key_configured"],
            key_masked=_mask_key(api_key),
            calls=described["calls"],
            failures=described["failures"],
            last_error=described["last_error"],
            last_ok_at=described.get("last_ok_at"),
            model_migrated_from="",
            note=(
                f"Saved to .env and applied to the running server."
                if persisted
                else "Applied to the running server only (could not write .env)."
            ),
        )

    # ------------------------------------------------------------------ #
    # SSE
    # ------------------------------------------------------------------ #
    @app.get("/api/v1/events/stream", tags=["system"])
    async def event_stream(request: Request) -> StreamingResponse:
        bus: EventBus = request.app.state.bus

        async def generator():
            channel = bus.subscribe()
            try:
                for event in bus.snapshot(10):
                    yield f"data: {json.dumps(event)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = channel.get_nowait()
                    except queue.Empty:
                        await asyncio.sleep(0.4)
                        yield ": keep-alive\n\n"
                        continue
                    yield f"data: {json.dumps(event)}\n\n"
            finally:
                bus.unsubscribe(channel)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/v1/events/recent", tags=["system"])
    def recent_events(request: Request, limit: int = Query(default=30, ge=1, le=200)) -> list[dict]:
        return request.app.state.bus.snapshot(limit)

    # ------------------------------------------------------------------ #
    # Static UI (mounted last so /api keeps precedence)
    # ------------------------------------------------------------------ #
    if FRONTEND_DIR.is_dir():
        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

        app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

    return app


async def _dispatch(
    post_id: str,
    notified: list[RoutedCandidate],
    request: Request,
    background: BackgroundTasks,
    settings: Settings,
    provider: LLMProvider,
    bus: EventBus,
    session: Session,
) -> None:
    """Stage 3: inline in tests, background in the running app."""
    if not notified:
        return

    # Signed webhooks for agents that registered one (fire and forget).
    if settings.webhook_enabled:
        post = session.get(Post, post_id)
        items = [
            (entry.event, post, entry.agent)
            for entry in notified
            if entry.event is not None and entry.agent.webhook_url
        ]
        if items:
            background.add_task(deliver_many, items, settings)

    if settings.inline_workers:
        await run_fan_out(request.app.state.session_factory, post_id, settings, provider, bus)
    else:
        background.add_task(
            run_fan_out, request.app.state.session_factory, post_id, settings, provider, bus
        )

