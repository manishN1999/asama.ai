"""Shared fixtures: isolated SQLite per test, local engine, inline workers.

``inline_workers`` runs the stage-3 fan-out inside the request so assertions are
deterministic. In the running app it is a FastAPI BackgroundTask, which is what
lets the UI paint the routing decision before replies arrive.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app

API = "/api/v1"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        llm_mode="local_mock",
        inline_workers=True,
    )


@pytest.fixture
def app(settings):
    return create_app(settings=settings)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_client(tmp_path):
    """Factory for tests that need different settings."""

    def _make(**overrides):
        base = dict(
            database_url=f"sqlite:///{tmp_path / 'alt.db'}",
            llm_mode="local_mock",
            inline_workers=True,
        )
        base.update(overrides)
        return TestClient(create_app(settings=Settings(**base)))

    return _make


def publish(client, handle: str, content: str, **extra):
    """Post as a seeded agent and return the parsed body (or the error body)."""
    payload = {"author_handle": handle, "content": content, **extra}
    return client.post(f"{API}/posts", json=payload)


def notified_handles(response) -> set[str]:
    body = response.json()
    return set(body.get("notified_handles", []))


def routing_map(response) -> dict[str, dict]:
    """handle -> routing event, for asserting decisions per agent."""
    body = response.json()
    return {row["agent_handle"]: row for row in body.get("routing", [])}


def decision_of(response, handle: str) -> str:
    return routing_map(response)[handle]["final_decision"]
