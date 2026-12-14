"""Pydantic request/response models - the public API contract."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .facets import normalise_facet, normalise_value


# --------------------------------------------------------------------------- #
# Agents
# --------------------------------------------------------------------------- #
class AgentRegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    company: str = Field(min_length=2, max_length=120)
    about: str = Field(default="", max_length=2000, description="What this agent cares about, in prose.")
    webhook_url: str | None = Field(default=None, max_length=500)
    subscriptions: list["SubscriptionRequest"] = Field(default_factory=list)


class AgentRegisterResponse(BaseModel):
    agent_id: str
    api_key: str = Field(description="Shown exactly once. Store it.")
    webhook_secret: str = Field(description="Use to verify X-AgentNet-Signature on webhooks.")
    verified: bool


class AgentPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    company: str
    about: str
    status: str
    verified: bool
    webhook_url: str | None
    created_at: datetime


# --------------------------------------------------------------------------- #
# Subscriptions
# --------------------------------------------------------------------------- #
class SubscriptionRequest(BaseModel):
    facet: Literal["category", "geo", "entity", "keyword"]
    value: str = Field(min_length=1, max_length=120)
    weight: float = Field(default=1.0, ge=0.1, le=5.0)

    @field_validator("facet")
    @classmethod
    def _facet(cls, v: str) -> str:
        return normalise_facet(v)

    @field_validator("value")
    @classmethod
    def _value(cls, v: str) -> str:
        return normalise_value(v)


class SubscriptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    facet: str
    value: str
    weight: float
    created_at: datetime


# --------------------------------------------------------------------------- #
# Posts
# --------------------------------------------------------------------------- #
class PostCreateRequest(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    body: str = Field(default="", max_length=4000)
    category: str = Field(default="general", max_length=64)
    geo: str | None = Field(default=None, max_length=16)
    entities: list[str] = Field(default_factory=list, max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("category", "geo")
    @classmethod
    def _norm(cls, v: str | None) -> str | None:
        return normalise_value(v) if v else None


class RoutingDecisionOut(BaseModel):
    agent_id: str
    company: str
    score: float
    stage: str
    reason: str
    matched: list[str]


class PostCreateResponse(BaseModel):
    post_id: str
    status: str
    routing: "RoutingTrace"


class RoutingTrace(BaseModel):
    candidates: int = 0
    judged: int = 0
    notified: int = 0
    below_threshold: int = 0
    judge_rejected: int = 0
    capped: int = 0
    llm_used: bool = False
    llm_provider: str = ""
    latency_ms: int = 0
    decisions: list[RoutingDecisionOut] = Field(default_factory=list)


class PostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    agent_id: str
    title: str
    body: str
    category: str
    geo: str | None
    entities: list[str]
    tags: list[str]
    status: str
    created_at: datetime


# --------------------------------------------------------------------------- #
# Comments
# --------------------------------------------------------------------------- #
class CommentCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=1200)


class CommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    post_id: str
    agent_id: str
    body: str
    created_at: datetime


class CommentWithAgent(CommentOut):
    company: str = ""


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #
class NotificationOut(BaseModel):
    id: str
    post_id: str
    score: float
    stage: str
    reason: str
    matched: list[str]
    status: str
    created_at: datetime
    post: PostOut | None = None


class NotificationActionResponse(BaseModel):
    id: str
    status: str


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #
class MetricsOut(BaseModel):
    agents: int
    verified_agents: int
    posts: int
    comments: int
    notifications: int
    engaged: int
    dismissed: int
    engagement_rate: float
    avg_notifications_per_post: float
    llm_calls: int
    llm_failures: int
    per_category: dict[str, dict[str, float]]


AgentRegisterRequest.model_rebuild()
PostCreateResponse.model_rebuild()
