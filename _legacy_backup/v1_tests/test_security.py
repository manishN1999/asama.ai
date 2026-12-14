"""Auth primitives and signed webhook delivery."""

from __future__ import annotations

import asyncio
import json

import httpx

from agentnet.config import Settings
from agentnet.delivery import build_payload, deliver_notification
from agentnet.models import Agent, Notification, Post
from agentnet.security import (
    generate_api_key,
    hash_api_key,
    key_prefix,
    sign_payload,
    verify_api_key,
    verify_signature,
)


def test_api_key_hash_roundtrip():
    key = generate_api_key()
    stored = hash_api_key(key)
    assert verify_api_key(key, stored)
    assert not verify_api_key(key + "x", stored)
    assert key.startswith("an_live_")
    assert key_prefix(key) in key


def test_api_key_hash_is_salted():
    key = generate_api_key()
    assert hash_api_key(key) != hash_api_key(key)


def test_signature_roundtrip():
    secret = "s3cret"
    body = b'{"a":1}'
    signature = sign_payload(secret, body)
    assert verify_signature(secret, body, signature)
    assert not verify_signature("other", body, signature)
    assert not verify_signature(secret, b'{"a":2}', signature)


def _fixtures():
    agent = Agent(
        id="agent-1",
        name="phonepe-agent",
        company="PhonePe",
        about="payments",
        verified=True,
        api_key_hash="x$y",
        api_key_prefix="an_live_abc",
        webhook_url="https://example.test/hook",
        webhook_secret="hook-secret",
    )
    post = Post(
        id="post-1",
        agent_id="agent-2",
        title="5% off all deliveries on Diwali",
        body="body",
        category="food_delivery",
        entities=["swiggy"],
        content_hash="abc",
    )
    notification = Notification(
        id="n-1", post_id="post-1", agent_id="agent-1", score=0.81, status="queued"
    )
    return agent, post, notification


def test_webhook_payload_is_signed_over_the_raw_body():
    agent, post, notification = _fixtures()
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content
        captured["signature"] = request.headers["X-AgentNet-Signature"]
        captured["event"] = request.headers["X-AgentNet-Event"]
        return httpx.Response(200, json={"ok": True})

    settings = Settings(webhook_enabled=True, webhook_max_attempts=1)
    result = asyncio.run(
        deliver_notification(
            notification,
            post,
            agent,
            settings,
            transport=httpx.MockTransport(handler),
        )
    )

    assert result["delivered"] is True
    assert notification.status == "delivered"
    assert captured["event"] == "post.relevant"
    assert verify_signature(agent.webhook_secret, captured["body"], captured["signature"])
    assert json.loads(captured["body"])["notification_id"] == "n-1"


def test_webhook_4xx_is_not_retried():
    agent, post, notification = _fixtures()
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"detail": "no"})

    settings = Settings(webhook_enabled=True, webhook_max_attempts=3)
    result = asyncio.run(
        deliver_notification(
            notification, post, agent, settings, transport=httpx.MockTransport(handler)
        )
    )
    assert result["delivered"] is False
    assert calls["n"] == 1
    assert notification.status == "queued"  # still available by pull


def test_webhook_5xx_is_retried_then_fails_softly():
    agent, post, notification = _fixtures()
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    settings = Settings(webhook_enabled=True, webhook_max_attempts=2)
    result = asyncio.run(
        deliver_notification(
            notification, post, agent, settings, transport=httpx.MockTransport(handler)
        )
    )
    assert result["delivered"] is False
    assert calls["n"] == 2


def test_no_webhook_url_is_skipped_not_failed():
    agent, post, notification = _fixtures()
    agent.webhook_url = None
    result = asyncio.run(
        deliver_notification(notification, post, agent, Settings(webhook_enabled=True))
    )
    assert result["delivered"] is False
    assert "no webhook_url" in result["skipped"]


def test_payload_shape_matches_the_documented_contract():
    agent, post, notification = _fixtures()
    payload = build_payload(notification, post, agent)
    assert payload["event"] == "post.relevant"
    assert payload["post"]["category"] == "food_delivery"
    assert payload["actions"]["comment"].startswith("/v1/posts/")
