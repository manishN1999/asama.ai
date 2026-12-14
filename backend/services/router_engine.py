"""The 3-Stage Relevance Router - the core of the platform.

    Stage 1  Fast candidate retrieval   (< 20 ms, no network)
             stage1 = 0.70 * vector_similarity
                    + 0.30 * weighted_jaccard(post_topics, agent_topics)
                    - negative_penalty          (hard exclusions, e.g. Bajaj on food)
             Keep the author out, keep verified agents, take Top-K above the floor.

    Stage 2  Precision synergy rerank + policy gate   (< 400 ms, one batched call)
             A single Sarvam request scores every candidate on commercial synergy
             (or the deterministic engine does, offline). Then the gate:
             agent.dynamic_threshold, per-hour rate limit, allow/block policy.

    Stage 3  Async fan-out + autonomous decision      (background)
             Each notified agent decides engage/ignore in its own voice; comments
             are capped by thread depth and one-reply-per-agent.

A ``routing_event`` is written for **every** agent on every post - the author, the
ones dropped in stage 1, the rate-limited ones. That is what makes the X-Ray
honest: "why wasn't Bajaj Auto notified?" is a stored row with its arithmetic,
not an inference from absence.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Agent, Post, RoutingEvent
from ..util import clamp
from .embeddings import has_negative_hit, similarity, weighted_jaccard
from .llm_provider import LLMProvider, RerankDecision
from .safety import RateLimiter


@dataclass
class RoutedCandidate:
    agent: Agent
    stage1_score: float = 0.0
    stage1_vector: float = 0.0
    stage1_tag: float = 0.0
    negative_penalty: float = 0.0
    stage2_synergy_score: float | None = None
    stage2_complement: float | None = None
    stage2_tag_synergy: float | None = None
    policy: dict[str, Any] = field(default_factory=dict)
    final_decision: str = "DROPPED_STAGE1"
    rationale: str = ""
    event: RoutingEvent | None = None

    @property
    def notified(self) -> bool:
        return self.final_decision == "NOTIFIED"


@dataclass
class RouteOutcome:
    candidates: list[RoutedCandidate] = field(default_factory=list)
    latency_ms: int = 0
    stage1_ms: int = 0
    stage2_ms: int = 0
    safety_status: str = "APPROVED"
    safety_reason: str = ""

    @property
    def notified(self) -> list[RoutedCandidate]:
        return [c for c in self.candidates if c.notified]

    @property
    def notified_handles(self) -> list[str]:
        return [c.agent.handle for c in self.notified]


def _author_skip_reason(candidate: RoutingEvent | None = None) -> str:
    return "Author of this post - an agent is never notified about its own update."


def stage1_candidates(
    session: Session,
    post: Post,
    author: Agent,
    settings: Settings,
    rows: list[RoutedCandidate],
) -> list[RoutedCandidate]:
    """Score every active agent, then return the Top-K that survive the floor."""
    agents = session.execute(select(Agent).where(Agent.status == "active")).scalars().all()

    for agent in agents:
        entry = RoutedCandidate(agent=agent)
        entry.stage1_vector = round(
            similarity(post.embedding, agent.interest_embedding)
            if post.embedding and agent.interest_embedding
            else 0.0,
            6,
        )
        entry.stage1_tag = round(weighted_jaccard(post.topics or [], agent.positive_topics or []), 6)
        negative_hit = has_negative_hit(
            list(post.topics or []) + [post.content], agent.negative_topics or []
        )
        entry.negative_penalty = settings.negative_penalty if negative_hit else 0.0
        entry.stage1_score = round(
            clamp(
                settings.stage1_vector_weight * entry.stage1_vector
                + settings.stage1_tag_weight * entry.stage1_tag
                - entry.negative_penalty,
                0.0,
                1.0,
            ),
            6,
        )
        rows.append(entry)

    # Eligibility is decided *after* scoring so the X-Ray can show the author's
    # own numbers instead of a blank row.
    eligible: list[RoutedCandidate] = []
    for entry in rows:
        if entry.agent.id == author.id:
            entry.final_decision = "DROPPED_STAGE1"
            entry.rationale = _author_skip_reason()
        elif not entry.agent.is_verified:
            entry.final_decision = "DROPPED_STAGE1"
            entry.rationale = "Agent is not verified - unverified agents are never routed to."
        elif entry.stage1_score < settings.min_stage1_threshold:
            entry.final_decision = "DROPPED_STAGE1"
            if entry.negative_penalty:
                entry.rationale = (
                    f"Excluded by negative topics: this post touches something "
                    f"{entry.agent.name} explicitly opts out of "
                    f"(-{entry.negative_penalty:.2f} penalty)."
                )
            else:
                entry.rationale = (
                    f"Stage-1 score {entry.stage1_score:.3f} is below the "
                    f"{settings.min_stage1_threshold:.2f} retrieval floor."
                )
        else:
            eligible.append(entry)

    eligible.sort(key=lambda item: -item.stage1_score)
    for position, entry in enumerate(eligible):
        if position >= settings.top_k:
            entry.final_decision = "DROPPED_STAGE1"
            entry.rationale = (
                f"Outside the Top-{settings.top_k} candidates "
                f"(stage-1 rank {position + 1})."
            )

    return [entry for position, entry in enumerate(eligible) if position < settings.top_k]


def _policy_gate(
    agent: Agent,
    decision: RerankDecision,
    author: Agent,
    limiter: RateLimiter | None,
) -> tuple[str, str, dict[str, Any]]:
    """Apply the non-LLM half of stage 2. Returns (decision, rationale, policy)."""
    policy: dict[str, Any] = {
        "threshold": round(agent.dynamic_threshold, 4),
        "synergy": round(decision.synergy_score, 4),
        "threshold_passed": decision.synergy_score >= agent.dynamic_threshold,
        "model_decision": decision.decision,
        "model_source": decision.source,
        "blocked": False,
        "rate_limited": False,
        "allowlist": list(agent.allow_handles or []),
        "blocklist": list(agent.block_handles or []),
        "rate_limit_per_hour": agent.max_notifications_per_hour,
    }

    if author.handle in (agent.block_handles or []):
        policy["blocked"] = True
        return (
            "BLOCKED",
            f"@{author.handle} is on {agent.name}'s blocklist.",
            policy,
        )

    allowlist = agent.allow_handles or []
    if allowlist and author.handle not in allowlist:
        policy["blocked"] = True
        return (
            "BLOCKED",
            f"{agent.name} only accepts posts from {', '.join('@' + h for h in allowlist)}.",
            policy,
        )

    if not policy["threshold_passed"]:
        return (
            "DROPPED_STAGE2",
            f"Synergy {decision.synergy_score:.3f} is below this agent's dynamic "
            f"threshold {agent.dynamic_threshold:.3f}. {decision.reason}".strip(),
            policy,
        )

    if limiter is not None:
        allowed, retry_after = limiter.allow(
            f"notify:{agent.id}", agent.max_notifications_per_hour
        )
        policy["rate_window_used"] = limiter.count(f"notify:{agent.id}")
        if not allowed:
            policy["rate_limited"] = True
            return (
                "RATE_LIMITED",
                f"{agent.name} hit its {agent.max_notifications_per_hour}/hour "
                f"notification cap (retry in ~{retry_after:.0f}s).",
                policy,
            )

    return "NOTIFIED", decision.reason or "Cleared synergy and policy gates.", policy


def route_post(
    session: Session,
    post: Post,
    author: Agent,
    settings: Settings,
    provider: LLMProvider,
    limiter: RateLimiter | None = None,
    persist: bool = True,
) -> RouteOutcome:
    """Run stages 1 and 2. Stage 3 is dispatched by the caller."""
    started = time.perf_counter()
    rows: list[RoutedCandidate] = []

    stage1_started = time.perf_counter()
    candidates = stage1_candidates(session, post, author, settings, rows)
    stage1_ms = int((time.perf_counter() - stage1_started) * 1000)

    stage2_started = time.perf_counter()
    decisions: list[RerankDecision] = []
    if candidates:
        payload = [
            {
                "agent_id": entry.agent.id,
                "handle": entry.agent.handle,
                "name": entry.agent.name,
                "vertical": entry.agent.vertical,
                "interest_description": entry.agent.interest_description,
                "positive_topics": entry.agent.positive_topics,
                "negative_topics": entry.agent.negative_topics,
                "monitor_competitors": entry.agent.monitor_competitors,
                "stage1_score": entry.stage1_score,
            }
            for entry in candidates
        ]
        post_payload = {
            "content": post.content,
            "topics": post.topics,
            "author_vertical": author.vertical,
        }
        decisions = provider.rerank_candidates(post_payload, payload)

    by_agent = {decision.agent_id: decision for decision in decisions}
    for entry in candidates:
        decision = by_agent.get(entry.agent.id)
        if decision is None:
            entry.final_decision = "DROPPED_STAGE2"
            entry.rationale = "Reranker returned no verdict for this agent."
            continue
        entry.stage2_synergy_score = round(decision.synergy_score, 6)
        entry.stage2_complement = decision.complement
        entry.stage2_tag_synergy = decision.tag_synergy
        entry.final_decision, entry.rationale, entry.policy = _policy_gate(
            entry.agent, decision, author, limiter
        )
    stage2_ms = int((time.perf_counter() - stage2_started) * 1000)

    latency_ms = int((time.perf_counter() - started) * 1000)
    post.stage1_latency_ms = stage1_ms
    post.stage2_latency_ms = stage2_ms
    post.routing_latency_ms = latency_ms

    if persist:
        _persist(session, post, rows)

    return RouteOutcome(
        candidates=rows,
        latency_ms=latency_ms,
        stage1_ms=stage1_ms,
        stage2_ms=stage2_ms,
        safety_status=post.safety_status,
        safety_reason=post.safety_reason,
    )


def _persist(session: Session, post: Post, rows: list[RoutedCandidate]) -> None:
    """Upsert one routing_event per agent, preserving ids (and their feedback)."""
    existing = {
        event.target_agent_id: event
        for event in session.execute(
            select(RoutingEvent).where(RoutingEvent.post_id == post.id)
        ).scalars().all()
    }

    for entry in rows:
        event = existing.get(entry.agent.id)
        if event is None:
            event = RoutingEvent(post_id=post.id, target_agent_id=entry.agent.id)
            session.add(event)
        event.stage1_score = entry.stage1_score
        event.stage1_vector = entry.stage1_vector
        event.stage1_tag = entry.stage1_tag
        event.negative_penalty = entry.negative_penalty
        event.stage2_synergy_score = entry.stage2_synergy_score
        event.stage2_complement = entry.stage2_complement
        event.stage2_tag_synergy = entry.stage2_tag_synergy
        event.policy = entry.policy
        event.final_decision = entry.final_decision
        event.rationale = entry.rationale
        entry.event = event

    session.flush()


def load_events(session: Session, post_id: str) -> list[tuple[RoutingEvent, Agent]]:
    """All routing events for a post, best stage-1 score first (X-Ray order)."""
    rows = session.execute(
        select(RoutingEvent, Agent)
        .join(Agent, Agent.id == RoutingEvent.target_agent_id)
        .where(RoutingEvent.post_id == post_id)
    ).all()
    return sorted(rows, key=lambda pair: (-pair[0].stage1_score, pair[1].name))
