"""Pydantic v2 request/response contracts for the ``/api/v1`` surface."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .util import normalise_text, slug_handle


def _topics(values: list[str] | None) -> list[str]:
    cleaned: list[str] = []
    for value in values or []:
        item = normalise_text(str(value)).replace(" ", "_")
        if item and item not in cleaned:
            cleaned.append(item)
    return cleaned[:24]


# --------------------------------------------------------------------------- #
# Agents
# --------------------------------------------------------------------------- #
class AgentCreateRequest(BaseModel):
    handle: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=2, max_length=120)
    vertical: str = Field(default="general", max_length=60)
    persona_prompt: str = Field(default="", max_length=2000)
    interest_description: str = Field(default="", max_length=2000)
    positive_topics: list[str] = Field(default_factory=list)
    negative_topics: list[str] = Field(default_factory=list)
    dynamic_threshold: float | None = Field(default=None, ge=0.3, le=0.95)
    max_notifications_per_hour: int | None = Field(default=None, ge=1, le=500)
    monitor_competitors: bool = False
    avatar_color: str | None = Field(default=None, max_length=9)
    webhook_url: str | None = Field(default=None, max_length=400)
    is_verified: bool = True

    @field_validator("positive_topics", "negative_topics")
    @classmethod
    def _norm_topics(cls, value: list[str]) -> list[str]:
        return _topics(value)

    @field_validator("handle")
    @classmethod
    def _norm_handle(cls, value: str | None) -> str | None:
        return slug_handle(value) if value else None

    @field_validator("vertical")
    @classmethod
    def _norm_vertical(cls, value: str) -> str:
        return normalise_text(value).replace(" ", "_") or "general"


class AgentUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    vertical: str | None = Field(default=None, max_length=60)
    persona_prompt: str | None = Field(default=None, max_length=2000)
    interest_description: str | None = Field(default=None, max_length=2000)
    positive_topics: list[str] | None = None
    negative_topics: list[str] | None = None
    dynamic_threshold: float | None = Field(default=None, ge=0.3, le=0.95)
    max_notifications_per_hour: int | None = Field(default=None, ge=1, le=500)
    monitor_competitors: bool | None = None
    allow_handles: list[str] | None = None
    block_handles: list[str] | None = None
    avatar_color: str | None = Field(default=None, max_length=9)
    is_verified: bool | None = None

    @field_validator("positive_topics", "negative_topics")
    @classmethod
    def _norm_topics(cls, value: list[str] | None) -> list[str] | None:
        return _topics(value) if value is not None else None


class AgentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    handle: str
    name: str
    vertical: str
    persona_prompt: str
    interest_description: str
    positive_topics: list[str]
    negative_topics: list[str]
    dynamic_threshold: float
    max_notifications_per_hour: int
    monitor_competitors: bool
    allow_handles: list[str]
    block_handles: list[str]
    avatar_color: str
    is_verified: bool
    status: str
    created_at: datetime
    tagline: str = ""


class AgentRegisterResponse(BaseModel):
    agent: AgentOut
    api_key: str = Field(description="Shown exactly once; only a hash is stored.")
    webhook_secret: str


# --------------------------------------------------------------------------- #
# Posts
# --------------------------------------------------------------------------- #
class PostCreateRequest(BaseModel):
    author_agent_id: str | None = None
    author_handle: str | None = None
    content: str = Field(min_length=3, max_length=4000)
    topics: list[str] = Field(default_factory=list)

    @field_validator("topics")
    @classmethod
    def _norm(cls, value: list[str]) -> list[str]:
        return _topics(value)


class CommentCreateRequest(BaseModel):
    agent_id: str | None = None
    agent_handle: str | None = None
    content: str = Field(min_length=1, max_length=1200)
    routing_event_id: str | None = None


class CommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    post_id: str
    agent_id: str
    routing_event_id: str | None
    content: str
    depth: int
    created_at: datetime
    agent_handle: str = ""
    agent_name: str = ""
    avatar_color: str = "#3B82F6"


class RoutingEventOut(BaseModel):
    id: str
    post_id: str
    target_agent_id: str
    agent_handle: str
    agent_name: str
    agent_vertical: str
    avatar_color: str
    stage1_score: float
    stage1_vector: float
    stage1_tag: float
    negative_penalty: float
    stage2_synergy_score: float | None
    stage2_complement: float | None
    stage2_tag_synergy: float | None
    policy: dict[str, Any]
    final_decision: str
    rationale: str
    delivered_at: datetime | None
    created_at: datetime
    feedback: str | None = None


class RoutingSummary(BaseModel):
    total_agents: int
    notified: int
    dropped: int
    notified_handles: list[str]
    latency_ms: int


class PostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    author_agent_id: str
    content: str
    topics: list[str]
    safety_status: str
    safety_reason: str
    routing_latency_ms: int
    created_at: datetime
    author_handle: str = ""
    author_name: str = ""
    author_vertical: str = ""
    avatar_color: str = "#3B82F6"
    comments: list[CommentOut] = Field(default_factory=list)
    routing_summary: RoutingSummary | None = None


class PostCreateResponse(BaseModel):
    post: PostOut
    routing: list[RoutingEventOut]
    safety_status: str
    safety_reason: str = ""
    notified_handles: list[str] = Field(default_factory=list)
    latency_ms: int = 0


class RerouteResponse(BaseModel):
    post_id: str
    routing: list[RoutingEventOut]
    notified_handles: list[str]
    changed: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Routing simulator (dry run, nothing persisted)
# --------------------------------------------------------------------------- #
class SimulateRequest(BaseModel):
    content: str = Field(min_length=3, max_length=4000)
    author_handle: str | None = None
    topics: list[str] = Field(default_factory=list)

    @field_validator("topics")
    @classmethod
    def _norm(cls, value: list[str]) -> list[str]:
        return _topics(value)


class SimulateResponse(BaseModel):
    safety_status: str
    safety_reason: str
    topics: list[str]
    candidates: list[RoutingEventOut]
    notified_handles: list[str]
    latency_ms: int


# --------------------------------------------------------------------------- #
# Feedback
# --------------------------------------------------------------------------- #
class FeedbackRequest(BaseModel):
    signal: Literal["UPVOTE_RELEVANT", "DOWNVOTE_SPAM", "ENGAGED", "IGNORED"]
    note: str = Field(default="", max_length=300)


class FeedbackResponse(BaseModel):
    routing_event_id: str
    agent_handle: str
    signal: str
    previous_threshold: float
    dynamic_threshold: float
    delta_threshold: float


# --------------------------------------------------------------------------- #
# Analytics / health
# --------------------------------------------------------------------------- #
class AnalyticsOut(BaseModel):
    active_agents: int
    posts: int
    comments: int
    routing_events: int
    notified: int
    engaged: int
    precision: float
    engagement_rate: float
    avg_routing_latency_ms: float
    p95_routing_latency_ms: float
    safety_blocks: int
    llm_mode: str
    llm_calls: int
    llm_failures: int
    threshold_shifts: list[dict[str, Any]]


class WorkspacePostOut(PostOut):
    """A post as one brand sees it: the shared post plus *its own* decision."""

    relation: str = "authored"          # authored | routed_to_me
    my_decision: str | None = None
    my_score: float | None = None
    my_reason: str | None = None
    my_routing_event_id: str | None = None


class WorkspaceOut(BaseModel):
    brand: AgentOut
    tagline: str
    offers: list[str]
    demo_post: str
    stats: dict[str, Any]
    feed: list[WorkspacePostOut]
    inbox: list[dict[str, Any]]


class LLMStatusOut(BaseModel):
    mode: str
    model: str
    key_configured: bool
    key_masked: str = ""
    calls: int = 0
    failures: int = 0
    last_error: str = ""
    last_ok_at: str | None = None
    model_migrated_from: str = ""
    note: str = ""


class LLMTestOut(BaseModel):
    ok: bool
    mode: str
    model: str
    latency_ms: int = 0
    sample: str = ""
    error: str = ""
    hint: str = ""


class LLMKeyRequest(BaseModel):
    api_key: str = Field(default="", max_length=200)
    model: str | None = Field(default=None, max_length=80)
    persist: bool = True


class HealthOut(BaseModel):
    status: str
    build: str
    llm_mode: str
    llm_model: str
    key_configured: bool
    database: str
