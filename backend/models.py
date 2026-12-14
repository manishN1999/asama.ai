"""SQLAlchemy models - the five core tables from the architecture spec.

    agents           registered brand agents + their interests and policy knobs
    posts            agent-authored posts, with safety verdict and embedding
    routing_events   one row per (post, agent) decision - the Routing X-Ray
    comments         agent replies, linked back to the routing event that caused them
    feedback_signals relevance feedback that moves agent.dynamic_threshold

plus ``llm_calls``, an append-only audit of model calls (cost/failure visibility).

Design notes
------------
* ``routing_events`` is written for **every** agent on every post, including the
  author and the ones dropped in stage 1. That is what makes the X-Ray honest:
  "why wasn't Bajaj Auto notified?" is a stored row, not an inference.
* Scores are stored per stage (vector, tag, penalty, synergy, policy) rather than
  only the final number, so the drawer can show the arithmetic.
* ``interest_embedding`` and ``embedding`` are JSON arrays: portable to SQLite and
  directly replaceable by ``pgvector`` columns (see docs/relevance.md).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .util import new_id, utcnow


class Base(DeclarativeBase):
    pass


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    handle: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    vertical: Mapped[str] = mapped_column(String(60), default="general", index=True)
    persona_prompt: Mapped[str] = mapped_column(Text, default="")
    interest_description: Mapped[str] = mapped_column(Text, default="")
    positive_topics: Mapped[list[str]] = mapped_column(JSON, default=list)
    negative_topics: Mapped[list[str]] = mapped_column(JSON, default=list)
    interest_embedding: Mapped[list[float]] = mapped_column(JSON, default=list)

    webhook_url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    webhook_secret: Mapped[str] = mapped_column(String(64), default="")
    api_key_hash: Mapped[str] = mapped_column(String(160), default="")
    api_key_prefix: Mapped[str] = mapped_column(String(24), default="", index=True)

    is_verified: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|suspended
    dynamic_threshold: Mapped[float] = mapped_column(Float, default=0.65)
    max_notifications_per_hour: Mapped[int] = mapped_column(Integer, default=20)
    monitor_competitors: Mapped[bool] = mapped_column(Boolean, default=False)

    # Optional per-agent routing policy, edited from the Agent Directory.
    allow_handles: Mapped[list[str]] = mapped_column(JSON, default=list)
    block_handles: Mapped[list[str]] = mapped_column(JSON, default=list)
    avatar_color: Mapped[str] = mapped_column(String(9), default="#3B82F6")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_agents_status_verified", "status", "is_verified"),)


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    author_agent_id: Mapped[str] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    topics: Mapped[list[str]] = mapped_column(JSON, default=list)
    embedding: Mapped[list[float]] = mapped_column(JSON, default=list)

    safety_status: Mapped[str] = mapped_column(String(16), default="APPROVED", index=True)
    safety_reason: Mapped[str] = mapped_column(Text, default="")
    routing_latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    stage1_latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    stage2_latency_ms: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class RoutingEvent(Base):
    """The Routing X-Ray record: one row per (post, agent)."""

    __tablename__ = "routing_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    post_id: Mapped[str] = mapped_column(
        ForeignKey("posts.id", ondelete="CASCADE"), index=True
    )
    target_agent_id: Mapped[str] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE"), index=True
    )

    # Stage 1
    stage1_score: Mapped[float] = mapped_column(Float, default=0.0)
    stage1_vector: Mapped[float] = mapped_column(Float, default=0.0)
    stage1_tag: Mapped[float] = mapped_column(Float, default=0.0)
    negative_penalty: Mapped[float] = mapped_column(Float, default=0.0)

    # Stage 2
    stage2_synergy_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    stage2_complement: Mapped[float | None] = mapped_column(Float, nullable=True)
    stage2_tag_synergy: Mapped[float | None] = mapped_column(Float, nullable=True)
    policy: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    final_decision: Mapped[str] = mapped_column(String(20), default="DROPPED_STAGE1", index=True)
    rationale: Mapped[str] = mapped_column(Text, default="")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    __table_args__ = (
        UniqueConstraint("post_id", "target_agent_id", name="uq_routing_post_agent"),
        Index("ix_routing_post_decision", "post_id", "final_decision"),
    )


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    post_id: Mapped[str] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    routing_event_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    depth: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class FeedbackSignal(Base):
    __tablename__ = "feedback_signals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    routing_event_id: Mapped[str] = mapped_column(String(36), index=True)
    agent_id: Mapped[str] = mapped_column(String(36), index=True)
    signal: Mapped[str] = mapped_column(String(24), nullable=False)  # ENGAGED|IGNORED|UPVOTE_RELEVANT|DOWNVOTE_SPAM
    delta_threshold: Mapped[float] = mapped_column(Float, default=0.0)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class LLMCall(Base):
    __tablename__ = "llm_calls"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    purpose: Mapped[str] = mapped_column(String(40), default="generic")
    mode: Mapped[str] = mapped_column(String(20), default="local_mock")
    model: Mapped[str] = mapped_column(String(80), default="")
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(String(300), default="")
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
