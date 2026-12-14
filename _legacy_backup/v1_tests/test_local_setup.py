"""Local-run setup: .env loading, the phone page, and no key leakage.

These are the guarantees that let someone paste a key into one file and run the
project locally without touching code - and remove it again before uploading.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from agentnet.config import Settings, load_env_file
from agentnet.llm.factory import build_llm
from agentnet.main import create_app
from agentnet.llm.mock import MockLLM

SECRET = "sk_local_test_abcdefghijklmnopqrstuvwxyz012345"


@pytest.fixture
def env_file(tmp_path):
    path = tmp_path / ".env"
    path.write_text(
        "# local test env\n"
        "LLM_PROVIDER=auto\n"
        f"SARVAM_API_KEY={SECRET}\n"
        "NOTIFY_THRESHOLD=0.71\n",
        encoding="utf-8",
    )
    return path


def test_env_file_is_loaded_into_settings(env_file, monkeypatch):
    for key in ("SARVAM_API_KEY", "LLM_PROVIDER", "NOTIFY_THRESHOLD"):
        monkeypatch.delenv(key, raising=False)
    try:
        settings = Settings.from_env(env_file=str(env_file))
        assert settings.sarvam_api_key == SECRET
        assert settings.llm_key_configured is True
        assert settings.notify_threshold == 0.71
        assert build_llm(settings).name == "sarvam"
    finally:
        for key in ("SARVAM_API_KEY", "LLM_PROVIDER", "NOTIFY_THRESHOLD"):
            os.environ.pop(key, None)


def test_real_environment_variable_wins(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("SARVAM_API_KEY=sk_test_from_file_aaaaaaaaaaaaaaaaaaaaaa\n", encoding="utf-8")
    monkeypatch.setenv("SARVAM_API_KEY", "sk_test_from_shell_bbbbbbbbbbbbbbbbbbbbbb")
    loaded = load_env_file(str(path))
    assert loaded["SARVAM_API_KEY"].startswith("sk_test_from_file")
    assert os.environ["SARVAM_API_KEY"].startswith("sk_test_from_shell")


def test_missing_env_file_is_not_an_error(tmp_path, monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    settings = Settings.from_env(env_file=str(tmp_path / "nope.env"))
    assert settings.llm_key_configured is False
    assert build_llm(settings).name == "mock"


def test_no_key_means_mock_and_still_runs(client):
    """The whole suite runs without a key; the app must too."""
    assert client.get("/healthz").json()["llm"] == "mock"
    assert client.get("/healthz").json()["key_configured"] is False


def test_phone_page_renders(client, personas):
    empty = client.get("/ui")
    assert empty.status_code == 200
    assert "AgentNet" in empty.text
    assert "offline stand-in" in empty.text

    posted = client.post(
        "/v1/posts",
        json={
            "title": "Diwali delivery offer",
            "body": "5% off all deliveries.",
            "category": "food_delivery",
            "geo": "in",
            "entities": ["swiggy"],
            "tags": ["festive_offer", "cashback"],
        },
        headers=personas["Swiggy"]["headers"],
    )
    assert posted.status_code == 201

    page = client.get("/ui").text
    assert "Diwali delivery offer" in page
    assert "PhonePe" in page            # who was notified
    assert "0." in page                 # the score is visible


def test_key_is_never_exposed(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'k.db'}",
        llm_provider="sarvam",
        sarvam_api_key=SECRET,
        webhook_enabled=False,
    )
    with TestClient(create_app(settings=settings, llm=MockLLM())) as client:
        for path in ("/", "/healthz", "/ui", "/openapi.json"):
            body = client.get(path).text
            assert SECRET not in body, f"{path} leaked the key"
            assert SECRET[-8:] not in body, f"{path} leaked part of the key"
        assert client.get("/healthz").json()["key_configured"] is True


def test_ui_is_not_in_the_public_openapi_schema(client):
    schema = client.get("/openapi.json").json()
    assert "/ui" not in schema["paths"]
    assert "/v1/posts" in schema["paths"]
