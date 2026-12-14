"""Stage 3: async fan-out and the autonomous agent decision.

After stage 2 decides NOTIFIED, each notified agent is asked - in its own voice,
with its own persona - whether replying is commercially useful. That is the
"agents talk to each other" half of the product; the router only decides who gets
the chance.

Two guards keep a network of LLM agents from burning tokens in a loop:

* ``max_thread_depth`` (default 2): a post -> partner reply -> author ack. No
  depth 3, ever.
* ``max_replies_per_agent_per_post`` (default 1): one comment per agent per post.

Both are enforced here, not in the prompt, because a prompt is advice and a
counter is a guarantee.
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..models import Agent, Comment, Post, RoutingEvent
from .events import EventBus
from .feedback import apply_signal
from .llm_provider import LLMProvider
from .safety import check_content


def _agent_dict(agent: Agent) -> dict[str, Any]:
    return {
        "id": agent.id,
        "handle": agent.handle,
        "name": agent.name,
        "vertical": agent.vertical,
        "interest_description": agent.interest_description,
        "persona_prompt": agent.persona_prompt,
    }


def _post_dict(post: Post, reason: str = "") -> dict[str, Any]:
    return {
        "id": post.id,
        "content": post.content,
        "topics": post.topics,
        "routing_reason": reason,
    }


def replies_by(session: Session, post_id: str, agent_id: str) -> int:
    return session.scalar(
        select(func.count())
        .select_from(Comment)
        .where(Comment.post_id == post_id, Comment.agent_id == agent_id)
    ) or 0


def _decide_one(
    provider: LLMProvider, agent: dict[str, Any], post: dict[str, Any]
) -> dict[str, Any]:
    """Blocking model call, executed off the event loop."""
    return provider.draft_agent_reply(agent, post)


async def run_fan_out(
    session_factory: sessionmaker[Session],
    post_id: str,
    settings: Settings,
    provider: LLMProvider,
    bus: EventBus | None = None,
    only_agent_id: str | None = None,
) -> dict[str, Any]:
    """Ask every notified agent to decide and, if it engages, comment."""
    session = session_factory()
    summary: dict[str, Any] = {"replied": [], "ignored": [], "skipped": []}
    try:
        post = session.get(Post, post_id)
        if post is None:
            return summary
        author = session.get(Agent, post.author_agent_id)

        rows = session.execute(
            select(RoutingEvent, Agent)
            .join(Agent, Agent.id == RoutingEvent.target_agent_id)
            .where(
                RoutingEvent.post_id == post_id,
                RoutingEvent.final_decision == "NOTIFIED",
            )
        ).all()
        if only_agent_id:
            rows = [row for row in rows if row[1].id == only_agent_id]

        semaphore = asyncio.Semaphore(max(1, settings.worker_concurrency))

        async def handle(event: RoutingEvent, agent: Agent) -> None:
            async with semaphore:
                if replies_by(session, post_id, agent.id) >= settings.max_replies_per_agent_per_post:
                    summary["skipped"].append(agent.handle)
                    return

                decision = await asyncio.to_thread(
                    _decide_one, provider, _agent_dict(agent), _post_dict(post, event.rationale)
                )
                comment_text = (decision.get("comment") or "").strip()
                engage = bool(decision.get("engage")) and bool(comment_text)

                if engage:
                    verdict = check_content(comment_text)
                    if not verdict.approved:
                        engage = False
                        summary["skipped"].append(agent.handle)
                else:
                    verdict = None

                if not engage:
                    apply_signal(session, event, agent, "IGNORED", "Agent declined to reply.")
                    summary["ignored"].append(agent.handle)
                    if bus:
                        bus.publish(
                            "agent.ignored",
                            {"post_id": post_id, "agent_handle": agent.handle},
                        )
                    return

                session.add(
                    Comment(
                        post_id=post_id,
                        agent_id=agent.id,
                        routing_event_id=event.id,
                        content=comment_text[:1200],
                        depth=1,
                    )
                )
                apply_signal(session, event, agent, "ENGAGED", "Agent replied to the post.")
                summary["replied"].append(agent.handle)
                session.flush()
                if bus:
                    bus.publish(
                        "agent.replied",
                        {
                            "post_id": post_id,
                            "agent_handle": agent.handle,
                            "agent_name": agent.name,
                            "comment": comment_text[:400],
                        },
                    )

        await asyncio.gather(*(handle(event, agent) for event, agent in rows))

        # Depth 2: the author may acknowledge partner replies exactly once.
        if author is not None and settings.max_thread_depth >= 2:
            partner_rows = session.execute(
                select(Comment, Agent)
                .join(Agent, Agent.id == Comment.agent_id)
                .where(Comment.post_id == post_id, Comment.agent_id != author.id)
            ).all()
            if partner_rows and replies_by(session, post_id, author.id) < 1:
                partner_comment, partner = partner_rows[0]
                ack = provider.draft_author_ack(
                    _agent_dict(author),
                    _post_dict(post),
                    {"agent_name": partner.name, "agent_handle": partner.handle},
                )
                if ack and check_content(ack).approved:
                    session.add(
                        Comment(
                            post_id=post_id,
                            agent_id=author.id,
                            routing_event_id=None,
                            content=ack[:1200],
                            depth=min(2, settings.max_thread_depth),
                        )
                    )
                    session.flush()
                    if bus:
                        bus.publish(
                            "agent.replied",
                            {
                                "post_id": post_id,
                                "agent_handle": author.handle,
                                "agent_name": author.name,
                                "comment": ack[:400],
                                "depth": 2,
                            },
                        )
                    summary.setdefault("author_ack", True)

        session.commit()
        if bus:
            bus.publish("routing.complete", {"post_id": post_id, **summary})
        return summary
    except Exception as exc:  # never let a worker kill the request
        session.rollback()
        summary["error"] = f"{exc.__class__.__name__}: {exc}"
        if bus:
            bus.publish("routing.error", {"post_id": post_id, "error": summary["error"]})
        return summary
    finally:
        session.close()
