"""FastAPI dependencies: session, auth, config, rate limiter."""

from __future__ import annotations

from typing import Iterator

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..llm.base import LLMClient
from ..models import Agent
from ..safety import RateLimiter
from ..security import key_prefix, verify_api_key


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_llm(request: Request) -> LLMClient:
    return request.app.state.llm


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


def _extract_api_key(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.headers.get("x-api-key", "").strip()


def current_agent(
    request: Request, session: Session = Depends(get_session)
) -> Agent:
    api_key = _extract_api_key(request)
    if not api_key:
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="missing API key")

    agent = session.execute(
        select(Agent).where(Agent.api_key_prefix == key_prefix(api_key))
    ).scalars().first()

    if agent is None or not verify_api_key(api_key, agent.api_key_hash):
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="invalid API key")

    if agent.status != "active":
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail=f"agent is {agent.status}")

    return agent


def require_admin(request: Request, settings: Settings = Depends(get_settings)) -> None:
    from fastapi import HTTPException

    token = request.headers.get("x-admin-token", "")
    if not token or token != settings.admin_token:
        raise HTTPException(status_code=401, detail="admin token required")
