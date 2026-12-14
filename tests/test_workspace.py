"""Per-brand platforms and the Sarvam key surface.

These tests cover the two things that make the app feel like five products rather
than one: each brand's workspace is scoped to its own perspective, and the LLM
layer reports honestly whether it is live instead of silently degrading.
"""

from __future__ import annotations

import httpx
import pytest

from backend.config import Settings
from backend.services.llm_provider import LLMProvider
from tests.conftest import API

BRANDS = ["swiggy", "flipkart", "phonepe", "hdfcbank", "bajajauto"]


# --------------------------------------------------------------------------- #
# Platforms
# --------------------------------------------------------------------------- #
def test_every_brand_has_a_workspace(client):
    for handle in BRANDS:
        response = client.get(f"{API}/workspace/{handle}")
        assert response.status_code == 200, handle
        body = response.json()
        assert body["brand"]["handle"] == handle
        assert body["tagline"], f"{handle} needs a tagline to feel like its own platform"
        assert body["demo_post"], f"{handle} needs its own demo post"
        assert isinstance(body["offers"], list)
        assert "stats" in body and "feed" in body and "inbox" in body


def test_unknown_brand_is_404(client):
    assert client.get(f"{API}/workspace/nosuchbrand").status_code == 404
    assert client.post(f"{API}/demo/nosuchbrand").status_code == 404


def test_each_brand_demo_posts_as_that_brand(client):
    """The whole point: the demo belongs to the platform you are standing on."""
    expected_notified = {
        "swiggy": {"phonepe", "hdfcbank"},
        "flipkart": {"phonepe", "hdfcbank"},
        "bajajauto": {"hdfcbank"},
    }
    for handle, expected in expected_notified.items():
        response = client.post(f"{API}/demo/{handle}")
        assert response.status_code == 200, handle
        body = response.json()
        assert body["brand"] == handle
        assert body["post"]["author_handle"] == handle
        assert set(body["notified_handles"]) == expected, (handle, body["notified_handles"])
        # never notifies itself
        assert handle not in body["notified_handles"]


def test_workspace_feed_is_scoped_to_the_brand(client):
    client.post(f"{API}/demo/swiggy")
    client.post(f"{API}/demo/bajajauto")

    flipkart = client.get(f"{API}/workspace/flipkart").json()
    authors = {post["author_handle"] for post in flipkart["feed"]}
    # Its own post, plus anything it was actually notified about - never everything.
    assert "flipkart" in authors or not flipkart["feed"]
    for post in flipkart["feed"]:
        assert post["relation"] in {"authored", "routed_to_me"}
        if post["relation"] == "routed_to_me":
            assert post["my_decision"] == "NOTIFIED"


def test_workspace_inbox_explains_drops(client):
    client.post(f"{API}/demo/swiggy")
    inbox = client.get(f"{API}/workspace/bajajauto").json()["inbox"]
    assert inbox, "Bajaj was evaluated on the Swiggy post"
    row = next(item for item in inbox if item["author_handle"] == "swiggy")
    assert row["decision"] in {"DROPPED_STAGE1", "DROPPED_STAGE2", "NOTIFIED"}
    assert row["reason"], "every inbox row explains itself"
    assert 0.0 <= row["score"] <= 1.0


def test_scoped_feed_and_analytics(client):
    client.post(f"{API}/demo/swiggy")

    scoped_posts = client.get(f"{API}/posts?as=swiggy").json()
    assert all(
        post["author_handle"] == "swiggy"
        or "swiggy" in (post.get("routing_summary") or {}).get("notified_handles", [])
        for post in scoped_posts
    )

    scoped = client.get(f"{API}/analytics?as=swiggy").json()
    network = client.get(f"{API}/analytics").json()
    assert scoped["active_agents"] == 1
    assert scoped["posts"] == 1
    assert network["active_agents"] == 5
    assert scoped["routing_events"] <= network["routing_events"]


def test_agents_expose_a_tagline_for_the_picker(client):
    agents = client.get(f"{API}/agents").json()
    assert all(agent["tagline"] for agent in agents)


# --------------------------------------------------------------------------- #
# Sarvam surface
# --------------------------------------------------------------------------- #
def test_status_is_honest_without_a_key(client):
    body = client.get(f"{API}/llm/status").json()
    assert body["mode"] == "local_mock"
    assert body["key_configured"] is False
    assert "no key" in body["note"].lower()


def test_status_never_leaks_the_key(make_client):
    with make_client(sarvam_api_key="sk_secret_value_should_not_appear_123456") as client:
        body = client.get(f"{API}/llm/status").json()
        assert body["key_configured"] is True
        assert "should_not_appear" not in str(body)
        assert body["key_masked"].startswith("sk_")


def test_test_endpoint_without_a_key_explains_itself(client):
    body = client.post(f"{API}/llm/test").json()
    assert body["ok"] is False
    assert "no sarvam key" in body["error"].lower()
    assert body["hint"]


def test_retired_model_is_rejected_and_migrated():
    """sarvam-m was retired on 2026-06-05; an old .env must not silently fail."""
    settings = Settings.from_env(env_file="/nonexistent/.env").with_overrides(sarvam_model="sarvam-m")
    assert settings.sarvam_model == "sarvam-m"  # explicit override is respected

    import os
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / ".env"
        env.write_text("SARVAM_MODEL=sarvam-m\nSARVAM_API_KEY=sk_test_x\n", encoding="utf-8")
        for key in ("SARVAM_MODEL", "SARVAM_API_KEY"):
            os.environ.pop(key, None)
        try:
            migrated = Settings.from_env(env_file=str(env))
            assert migrated.sarvam_model == "sarvam-105b"
            assert migrated.model_migrated_from == "sarvam-m"
        finally:
            for key in ("SARVAM_MODEL", "SARVAM_API_KEY"):
                os.environ.pop(key, None)


def test_default_model_is_a_served_model():
    assert Settings().sarvam_model == "sarvam-105b"


def test_set_key_rejects_a_retired_model(client):
    response = client.post(
        f"{API}/llm/key", json={"api_key": "sk_test_x", "model": "sarvam-m", "persist": False}
    )
    assert response.status_code == 422
    assert "retired" in response.json()["detail"]


def test_set_key_switches_the_running_provider(client, monkeypatch, tmp_path):
    """Saving a key must hot-swap the provider without a restart."""
    monkeypatch.chdir(tmp_path)  # keep .env out of the repo
    response = client.post(
        f"{API}/llm/key",
        json={"api_key": "sk_test_hotswap_1234567890", "model": "sarvam-105b", "persist": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "sarvam"
    assert body["key_configured"] is True

    assert client.get(f"{API}/health").json()["llm_mode"] == "sarvam"
    assert client.get(f"{API}/llm/status").json()["mode"] == "sarvam"
    assert (tmp_path / ".env").is_file()
    assert "sk_test_hotswap" in (tmp_path / ".env").read_text()


def test_clear_key_returns_to_the_local_engine(client, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    client.post(f"{API}/llm/key", json={"api_key": "sk_test_x_1234567890", "persist": True})
    cleared = client.post(f"{API}/llm/key", json={"api_key": "", "persist": True})
    assert cleared.status_code == 200
    assert cleared.json()["mode"] == "local_mock"
    assert client.get(f"{API}/health").json()["llm_mode"] == "local_mock"


def test_a_real_sarvam_round_trip_through_the_test_endpoint(client):
    """Mocked transport: proves the panel's Test button exercises the real client."""
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["key"] = request.headers.get("api-subscription-key")
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "ready"}}]}
        )

    settings = Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key", sarvam_model="sarvam-105b")
    provider = LLMProvider(settings, transport=httpx.MockTransport(handler))
    result = provider.test_connection()

    assert result["ok"] is True
    assert result["sample"] == "ready"
    assert captured["url"].endswith("/v2/chat/completions")
    assert captured["key"] == "sk_test_key"


def test_a_404_names_the_retired_model():
    provider = LLMProvider(
        Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key", sarvam_model="sarvam-m"),
        transport=httpx.MockTransport(lambda request: httpx.Response(404, json={})),
    )
    result = provider.test_connection()
    assert result["ok"] is False
    assert "404" in result["error"]
    assert "sarvam-105b" in result["error"], "the error must say what to use instead"


def test_key_cannot_be_set_from_another_machine(client):
    """The app binds 0.0.0.0 for phones; that must not let a phone install a key."""
    from backend.main import _require_local
    from fastapi import HTTPException

    class FakeRequest:
        class client:  # noqa: N801 - mimic starlette's shape
            host = "192.168.1.50"

    with pytest.raises(HTTPException) as excinfo:
        _require_local(FakeRequest())
    assert excinfo.value.status_code == 403


def test_deterministic_engine_placeholder_model_is_normalized(client, monkeypatch, tmp_path):
    """Saving a key while the UI still held 'deterministic-engine' must normalize to sarvam-105b."""
    monkeypatch.chdir(tmp_path)
    response = client.post(
        f"{API}/llm/key",
        json={"api_key": "sk_test_norm_1234567890", "model": "deterministic-engine", "persist": True},
    )
    assert response.status_code == 200
    assert response.json()["model"] == "sarvam-105b"
    assert "SARVAM_MODEL=sarvam-105b" in (tmp_path / ".env").read_text()

    # Settings.from_env must also normalize a stale SARVAM_MODEL=deterministic-engine in .env.
    import os

    env = tmp_path / "stale.env"
    env.write_text("SARVAM_MODEL=deterministic-engine\nSARVAM_API_KEY=sk_test_x\n", encoding="utf-8")
    for key in ("SARVAM_MODEL", "SARVAM_API_KEY"):
        os.environ.pop(key, None)
    try:
        loaded = Settings.from_env(env_file=str(env))
        assert loaded.sarvam_model == "sarvam-105b"
    finally:
        for key in ("SARVAM_MODEL", "SARVAM_API_KEY"):
            os.environ.pop(key, None)


def test_real_discount_posts_across_all_platforms_pass_and_route(client):
    """Every seeded platform can publish real discount offers without false-positive safety blocks."""
    offers = [
        ("swiggy", "Give free delivery on all restaurant orders above ₹199 this Diwali.", {"phonepe", "hdfcbank"}),
        ("flipkart", "You are now eligible for flat 10% instant discount on smartphones and laptops.", {"hdfcbank", "phonepe"}),
        ("phonepe", "Extra ₹50 cashback when you pay with PhonePe UPI on Swiggy and Flipkart this Diwali.", {"swiggy", "flipkart"}),
        ("hdfcbank", "We approve 100% digital credit card discounts on Flipkart and Swiggy this Diwali.", {"flipkart", "swiggy"}),
        ("bajajauto", "Chetak EV scooter with zero down-payment EMI and free bikes service checkup.", {"hdfcbank"}),
    ]
    for handle, text, expected in offers:
        resp = client.post(f"{API}/posts", json={"author_handle": handle, "content": text})
        assert resp.status_code == 201, (handle, resp.text)
        body = resp.json()
        assert body["safety_status"] == "APPROVED"
        notified = set(body["notified_handles"])
        assert expected <= notified, (handle, notified, expected)
        assert handle not in notified
