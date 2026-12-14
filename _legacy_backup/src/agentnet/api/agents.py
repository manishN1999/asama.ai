"""Agent registration and subscriptions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import services
from ..config import Settings
from ..models import Agent, Subscription
from ..routing.feedback import feedback_stats
from ..schemas import (
    AgentPublic,
    AgentRegisterRequest,
    AgentRegisterResponse,
    SubscriptionOut,
    SubscriptionRequest,
)
from .deps import current_agent, get_session, get_settings

router = APIRouter(prefix="/v1/agents", tags=["agents"])


@router.post("", response_model=AgentRegisterResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: AgentRegisterRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AgentRegisterResponse:
    """Register an agent and declare what it cares about.

    The API key is returned exactly once. Store it; we only keep a hash.
    """
    agent, api_key = services.register_agent(session, payload, settings)
    # Commit before responding: a client that immediately calls /me must see its
    # own write. FastAPI's yield-dependency cleanup runs *after* the response is
    # sent, so relying on it alone is a race.
    session.commit()
    return AgentRegisterResponse(
        agent_id=agent.id,
        api_key=api_key,
        webhook_secret=agent.webhook_secret,
        verified=agent.verified,
    )


@router.get("/me", response_model=AgentPublic)
def me(agent: Agent = Depends(current_agent)) -> Agent:
    return agent


@router.get("/me/subscriptions", response_model=list[SubscriptionOut])
def my_subscriptions(
    agent: Agent = Depends(current_agent), session: Session = Depends(get_session)
) -> list[Subscription]:
    return list(
        session.execute(
            select(Subscription).where(Subscription.agent_id == agent.id)
        ).scalars().all()
    )


@router.post(
    "/me/subscriptions",
    response_model=SubscriptionOut,
    status_code=status.HTTP_201_CREATED,
)
def add_subscription(
    payload: SubscriptionRequest,
    agent: Agent = Depends(current_agent),
    session: Session = Depends(get_session),
) -> Subscription:
    sub = services.upsert_subscription(session, agent, payload)
    session.commit()
    return sub


@router.delete("/me/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_subscription(
    subscription_id: str,
    agent: Agent = Depends(current_agent),
    session: Session = Depends(get_session),
) -> None:
    services.delete_subscription(session, agent, subscription_id)
    session.commit()


@router.get("/me/feedback")
def my_feedback(
    agent: Agent = Depends(current_agent), session: Session = Depends(get_session)
) -> dict:
    """What the platform has learned from this agent so far."""
    subs = session.execute(
        select(Subscription).where(Subscription.agent_id == agent.id)
    ).scalars().all()
    return {
        "agent_id": agent.id,
        "outcomes": feedback_stats(session, agent.id),
        "subscription_weights": [
            {"facet": s.facet, "value": s.value, "weight": round(s.weight, 3)} for s in subs
        ],
    }


@router.get("/{agent_id}", response_model=AgentPublic)
def get_agent(agent_id: str, session: Session = Depends(get_session)) -> Agent:
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise services.ServiceError(404, "agent not found", "not_found")
    return agent
