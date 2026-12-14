"""The relevance router - the core of the platform.

Four stages, each cheap enough to run on every post, with the expensive one
fenced off:

  Stage 1  CANDIDATES  (SQL, microseconds)
           Posts advertise (facet, value) pairs. Agents subscribe to pairs.
           One indexed lookup on ``subscriptions.value`` gives every agent that
           has any possible interest. Nothing vectorised yet, nothing O(all
           agents) - this is what makes thousands of agents affordable.

  Stage 2  CHEAP SCORE  (in-process arithmetic, no I/O)
           blended = semantic_weight * cosine(post, agent_profile)
                   + facet_weight    * min(1, sum(matched weights) / 3)
           then mixed with the agent's learned category affinity. This is a
           recall-oriented score: it is allowed to over-include, because the
           next stage removes false positives.

  Stage 3  LLM JUDGE  (only the ambiguous band, budgeted, cached)
           Candidates scoring in [judge_low, judge_high) go to the model, which
           returns a calibrated score plus a one-line reason. Final score blends
           cheap and judged. Failures fall back to the cheap score.

  Stage 4  DECIDE + EXPLORE  (pure policy)
           Notify above threshold, cap per post, then with probability
           ``explore_rate`` also send the single best near-miss so the feedback
           loop keeps getting data from the boundary it is unsure about.

Every skip is recorded with a reason, so "why didn't I get notified?" has an
answer: below_threshold / judge_rejected / capped.
"""

from __future__ import annotations

import random
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..embeddings import similarity
from ..facets import facet_values, post_facets
from ..llm.base import LLMClient
from ..models import Agent, Notification, Post, Subscription
from .feedback import category_affinity
from .judge import Judgement, RelevanceJudge


@dataclass
class Candidate:
    agent: Agent
    subscriptions: list[Subscription]
    matched: list[str]
    semantic: float = 0.0
    facet_score: float = 0.0
    affinity: float = 0.5
    pre_score: float = 0.0
    final_score: float = 0.0
    judge_score: float | None = None
    reason: str = ""
    stage: str = "scored"


@dataclass
class RouteResult:
    post_id: str
    notifications: list[Notification] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    trace: dict[str, Any] = field(default_factory=dict)


def gather_candidates(session: Session, post: Post, settings: Settings) -> list[Candidate]:
    """Stage 1: indexed facet lookup, then load the agents."""
    facets = post_facets(post)
    values = facet_values(facets)
    if not values:
        return []

    subs = session.execute(
        select(Subscription).where(Subscription.value.in_(values))
    ).scalars().all()

    by_agent: dict[str, list[Subscription]] = defaultdict(list)
    for sub in subs:
        if (sub.facet, sub.value) in facets and sub.agent_id != post.agent_id:
            by_agent[sub.agent_id].append(sub)
    if not by_agent:
        return []

    agents = session.execute(
        select(Agent).where(Agent.id.in_(list(by_agent.keys())))
    ).scalars().all()

    eligible: list[Agent] = []
    for agent in agents:
        if agent.status != "active":
            continue
        if settings.require_verified and not agent.verified:
            continue
        if agent.id == post.agent_id:  # never notify the author
            continue
        eligible.append(agent)

    # Highest total subscription weight first, so the cap keeps the best matches.
    eligible.sort(key=lambda a: -sum(s.weight for s in by_agent[a.id]))
    eligible = eligible[: settings.candidate_limit]

    candidates: list[Candidate] = []
    for agent in eligible:
        matched = sorted(f"{s.facet}:{s.value}" for s in by_agent[agent.id])
        candidates.append(Candidate(agent=agent, subscriptions=by_agent[agent.id], matched=matched))
    return candidates


def score_candidates(session: Session, post: Post, candidates: list[Candidate], settings: Settings) -> None:
    """Stage 2: cheap blended score, no network calls."""
    for cand in candidates:
        cand.semantic = (
            similarity(post.embedding, cand.agent.embedding)
            if post.embedding and cand.agent.embedding
            else 0.0
        )
        weight_sum = sum(s.weight for s in cand.subscriptions)
        cand.facet_score = min(1.0, weight_sum / 3.0)
        cand.affinity = category_affinity(session, cand.agent.id, post.category)

        base = settings.semantic_weight * cand.semantic + settings.facet_weight * cand.facet_score
        cand.pre_score = round(
            (1.0 - settings.affinity_weight) * base + settings.affinity_weight * cand.affinity, 6
        )


def judge_candidates(
    session: Session,
    post: Post,
    candidates: list[Candidate],
    settings: Settings,
    llm: LLMClient,
) -> int:
    """Stage 3: spend the model only on the ambiguous band. Returns calls made."""
    band = [
        c for c in candidates if settings.judge_low <= c.pre_score < settings.judge_high
    ]
    band.sort(key=lambda c: -c.pre_score)
    budget = min(settings.judge_top_k, settings.judge_budget_per_post)
    band = band[:budget]
    if not band:
        return 0

    judge = RelevanceJudge(llm, settings, session=session)
    made = 0
    for cand in band:
        judgement: Judgement | None = judge.judge(
            post, cand.agent, cand.subscriptions, cand.matched
        )
        made = judge.calls
        if judgement is None:
            continue
        cand.judge_score = judgement.score
        cand.reason = judgement.reason
        cand.stage = "judged"
    return made


def decide(
    candidates: list[Candidate],
    settings: Settings,
    rng: random.Random,
) -> tuple[list[Candidate], dict[str, int]]:
    """Stage 4: threshold, cap, exploration. Pure function - easy to test."""
    counts = {"below_threshold": 0, "judge_rejected": 0, "capped": 0}

    for cand in candidates:
        if cand.judge_score is not None:
            cand.final_score = round(
                (1.0 - settings.judge_weight) * cand.pre_score
                + settings.judge_weight * cand.judge_score,
                6,
            )
        else:
            cand.final_score = cand.pre_score
            if not cand.reason:
                cand.reason = f"cheap score {cand.pre_score:.2f} on {', '.join(cand.matched[:3])}"

    above = [c for c in candidates if c.final_score >= settings.notify_threshold]
    below = [c for c in candidates if c.final_score < settings.notify_threshold]

    above.sort(key=lambda c: -c.final_score)
    selected = above[: settings.max_notifications_per_post]
    counts["capped"] = max(0, len(above) - len(selected))
    for cand in above[len(selected) :]:
        cand.reason = cand.reason or f"score {cand.final_score:.2f} but post cap reached"

    counts["below_threshold"] = len(below)
    counts["judge_rejected"] = sum(
        1 for c in below if c.judge_score is not None and c.pre_score >= settings.notify_threshold
    )

    # Epsilon exploration: keep a trickle of near-misses flowing so the feedback
    # loop learns about the boundary, not just the confident region.
    if below and rng.random() < settings.explore_rate:
        below.sort(key=lambda c: -c.final_score)
        near = below[0]
        if near.final_score >= settings.notify_threshold - 0.15:
            near.stage = "explore"
            near.reason = f"exploration near-miss ({near.final_score:.2f}); sampled to learn"
            selected.append(near)

    return selected, counts


def route_post(
    session: Session,
    post: Post,
    settings: Settings,
    llm: LLMClient,
    rng: random.Random | None = None,
) -> RouteResult:
    """Run the full pipeline for one post and materialise notifications."""
    started = time.perf_counter()
    rng = rng or random.Random(0)

    candidates = gather_candidates(session, post, settings)
    score_candidates(session, post, candidates, settings)
    judged = judge_candidates(session, post, candidates, settings, llm)
    selected, counts = decide(candidates, settings, rng)

    # Idempotency: a re-routed post must not double-notify.
    already = set(
        session.execute(
            select(Notification.agent_id).where(Notification.post_id == post.id)
        ).scalars().all()
    )

    created: list[Notification] = []
    for cand in selected:
        if cand.agent.id in already:
            continue
        notification = Notification(
            post_id=post.id,
            agent_id=cand.agent.id,
            score=round(cand.final_score, 4),
            stage=cand.stage,
            reason=cand.reason[:500],
            matched=cand.matched,
            status="queued",
        )
        session.add(notification)
        created.append(notification)

    if created:
        session.flush()

    provider = getattr(llm, "last_provider", getattr(llm, "name", "unknown"))
    trace = {
        "candidates": len(candidates),
        "judged": judged,
        "notified": len(created),
        "below_threshold": counts["below_threshold"],
        "judge_rejected": counts["judge_rejected"],
        "capped": counts["capped"],
        "llm_used": provider != "mock",
        "llm_provider": provider,
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }
    decisions = [
        {
            "agent_id": c.agent.id,
            "company": c.agent.company,
            "score": round(c.final_score, 4),
            "stage": c.stage,
            "reason": c.reason,
            "matched": c.matched,
        }
        for c in selected
    ]

    return RouteResult(post_id=post.id, notifications=created, decisions=decisions, trace=trace)


def explain(session: Session, post: Post, agent_id: str, settings: Settings) -> dict[str, Any]:
    """Debug helper: why was (or wasn't) this agent notified for this post?"""
    facets = post_facets(post)
    subs = session.execute(
        select(Subscription).where(Subscription.agent_id == agent_id)
    ).scalars().all()
    matched = sorted(f"{s.facet}:{s.value}" for s in subs if (s.facet, s.value) in facets)
    notification = session.execute(
        select(Notification).where(
            Notification.post_id == post.id, Notification.agent_id == agent_id
        )
    ).scalar_one_or_none()
    agent = session.get(Agent, agent_id)
    return {
        "agent_id": agent_id,
        "company": agent.company if agent else None,
        "post_facets": sorted(f"{f}:{v}" for f, v in facets),
        "matched": matched,
        "notified": notification is not None,
        "score": notification.score if notification else None,
        "stage": notification.stage if notification else None,
        "reason": notification.reason if notification else "no matching subscription, or below threshold",
    }
