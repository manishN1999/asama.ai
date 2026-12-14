"""Sarvam client behaviour, tested against a mocked transport (no network, no key)."""

from __future__ import annotations

import httpx
import pytest

from agentnet.llm.base import extract_json
from agentnet.llm.factory import FallbackLLM, build_llm
from agentnet.llm.mock import MockLLM
from agentnet.llm.sarvam import SarvamLLM
from agentnet.config import Settings

MESSAGES = [{"role": "user", "content": "hi"}]


def _ok_response(text: str = '{"score": 0.8}') -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": text}}],
            "model": "sarvam-105b",
        },
    )


def test_successful_completion():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("api-subscription-key")
        return _ok_response()

    llm = SarvamLLM(
        api_key="test-key",
        base_url="https://api.sarvam.ai",
        transport=httpx.MockTransport(handler),
    )
    result = llm.complete(MESSAGES, purpose="judge")

    assert result.ok and result.text == '{"score": 0.8}'
    assert seen["url"].endswith("/v2/chat/completions")
    assert seen["key"] == "test-key"


def test_retries_on_429_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"detail": "slow down"})
        return _ok_response("ok")

    llm = SarvamLLM(
        api_key="k", transport=httpx.MockTransport(handler), max_retries=1
    )
    result = llm.complete(MESSAGES)
    assert result.ok
    assert calls["n"] == 2


def test_400_is_not_retried():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"detail": "bad prompt"})

    llm = SarvamLLM(api_key="k", transport=httpx.MockTransport(handler), max_retries=3)
    result = llm.complete(MESSAGES)
    assert result.ok is False
    assert calls["n"] == 1
    assert "400" in result.error


def test_falls_back_to_v1_when_v2_is_404():
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.startswith("/v2"):
            return httpx.Response(404, json={"detail": "not found"})
        return _ok_response("legacy")

    llm = SarvamLLM(api_key="k", transport=httpx.MockTransport(handler))
    result = llm.complete(MESSAGES)
    assert result.ok
    assert paths == ["/v2/chat/completions", "/v1/chat/completions"]


def test_fallback_llm_degrades_instead_of_failing():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={})

    primary = SarvamLLM(api_key="k", transport=httpx.MockTransport(handler), max_retries=0)
    llm = FallbackLLM(primary, MockLLM())
    result = llm.complete(
        [{"role": "user", "content": 'judge this\nCONTEXT_JSON: {"post": {}, "agent": {}}'}],
        purpose="judge",
    )
    assert result.ok
    assert llm.last_provider == "mock"


def test_extract_json_handles_fences_and_prose():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! {"score": 0.7, "relevant": true} hope that helps') == {
        "score": 0.7,
        "relevant": True,
    }
    assert extract_json("not json at all") is None


def test_provider_selection(monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    auto = build_llm(Settings(llm_provider="auto", sarvam_api_key=""))
    assert auto.name == "mock"

    with_key = build_llm(Settings(llm_provider="auto", sarvam_api_key="sk_test"))
    assert with_key.name == "sarvam"

    with pytest.raises(ValueError):
        build_llm(Settings(llm_provider="sarvam", sarvam_api_key=""))
