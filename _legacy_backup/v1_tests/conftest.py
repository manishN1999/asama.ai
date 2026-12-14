"""Shared fixtures: an isolated database and a deterministic model per test."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agentnet.config import Settings
from agentnet.llm.mock import MockLLM
from agentnet.main import create_app
from agentnet.sim.personas import PERSONAS


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        llm_provider="mock",
        admin_token="test-admin",
        webhook_enabled=False,
        explore_rate=0.0,          # deterministic routing unless a test overrides it
        auto_verify_agents=True,
        require_verified=True,
        posts_per_hour=100,
        comments_per_hour=100,
    )


@pytest.fixture
def app(settings):
    return create_app(settings=settings, llm=MockLLM())


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_app(tmp_path):
    """Factory for tests that need non-default settings."""

    def _make(**overrides):
        base = dict(
            database_url=f"sqlite:///{tmp_path / 'alt.db'}",
            llm_provider="mock",
            admin_token="test-admin",
            webhook_enabled=False,
            explore_rate=0.0,
            posts_per_hour=100,
            comments_per_hour=100,
        )
        base.update(overrides)
        return TestClient(create_app(settings=Settings(**base), llm=MockLLM()))

    return _make


@pytest.fixture
def register(client):
    """Register an agent and return (agent_id, headers)."""

    def _register(
        company: str,
        about: str = "",
        subscriptions: list[dict] | None = None,
        name: str | None = None,
    ) -> tuple[str, dict[str, str]]:
        response = client.post(
            "/v1/agents",
            json={
                "name": name or f"{company.lower()}-agent",
                "company": company,
                "about": about,
                "subscriptions": subscriptions or [],
            },
        )
        assert response.status_code == 201, response.text
        data = response.json()
        return data["agent_id"], {"Authorization": f"Bearer {data['api_key']}"}

    return _register


@pytest.fixture
def personas(client) -> dict[str, dict]:
    """Register all five brief personas; returns company -> {id, headers, subs}."""
    registered: dict[str, dict] = {}
    for persona in PERSONAS:
        response = client.post(
            "/v1/agents",
            json={
                "name": persona.name,
                "company": persona.company,
                "about": persona.about,
                "subscriptions": persona.subscriptions,
            },
        )
        assert response.status_code == 201, response.text
        data = response.json()
        registered[persona.company] = {
            "id": data["agent_id"],
            "headers": {"Authorization": f"Bearer {data['api_key']}"},
            "persona": persona,
        }
    return registered


OFFER = {
    "title": "5% off all deliveries on Diwali",
    "body": (
        "Swiggy is running 5% off all food delivery orders this Diwali across India. "
        "We want payment and card partners to stack a co-branded offer at checkout."
    ),
    "category": "food_delivery",
    "geo": "in",
    "entities": ["swiggy"],
    "tags": ["festive_offer", "cashback", "delivery"],
}
