"""The LLM seam: Sarvam client behaviour, batch rerank, and graceful fallback.

No network and no key: every Sarvam call is exercised through an httpx
MockTransport, so the contract (headers, paths, retries, JSON parsing) is tested
without spending credits.
"""

from __future__ import annotations

import httpx
import pytest

from backend.config import Settings
from backend.services.llm_provider import (
    LLMProvider,
    SarvamChatClient,
    extract_json,
)

MESSAGES = [{"role": "user", "content": "hi"}]


def _ok(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}]})


def _client(handler, **kwargs) -> SarvamChatClient:
    return SarvamChatClient(
        api_key="sk_test_key",
        base_url="https://api.sarvam.ai",
        model="sarvam-m",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
def test_successful_call_uses_the_subscription_key_header():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("api-subscription-key")
        seen["model"] = request.read().decode()
        return _ok("ready")

    result = _client(handler).complete(MESSAGES)
    assert result.ok and result.text == "ready"
    assert seen["url"].endswith("/v2/chat/completions")
    assert seen["key"] == "sk_test_key"
    assert "sarvam-m" in seen["model"]


def test_retries_on_429_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429, json={}) if calls["n"] == 1 else _ok("ok")

    result = _client(handler, max_retries=1).complete(MESSAGES)
    assert result.ok
    assert calls["n"] == 2


def test_400_is_not_retried():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"detail": "bad prompt"})

    result = _client(handler, max_retries=3).complete(MESSAGES)
    assert result.ok is False
    assert "400" in result.error
    assert calls["n"] == 1


def test_falls_back_to_v1_when_v2_is_404():
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.startswith("/v2"):
            return httpx.Response(404, json={})
        return _ok("legacy")

    result = _client(handler).complete(MESSAGES)
    assert result.ok and result.text == "legacy"
    assert paths == ["/v2/chat/completions", "/v1/chat/completions"]


def test_malformed_body_is_an_error_not_a_crash():
    result = _client(lambda request: httpx.Response(200, json={"nope": True})).complete(MESSAGES)
    assert result.ok is False
    assert "malformed" in result.error


# --------------------------------------------------------------------------- #
# JSON extraction
# --------------------------------------------------------------------------- #
def test_extract_json_handles_arrays_fences_and_prose():
    assert extract_json('[{"agent_id": "a"}]') == [{"agent_id": "a"}]
    assert extract_json('```json\n{"score": 0.7}\n```') == {"score": 0.7}
    assert extract_json('Sure: [{"agent_id": "x", "synergy_score": 0.9}] done') == [
        {"agent_id": "x", "synergy_score": 0.9}
    ]
    assert extract_json('{"engage": true, "comment": "Use [DIWALI5] for 5% off"}') == {
        "engage": True,
        "comment": "Use [DIWALI5] for 5% off",
    }
    assert extract_json("no json here") is None


def test_sarvam_105b_sends_reasoning_effort_none_and_handles_length_truncation():
    captured = {}

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.read().decode()
        return _ok("ready")

    result = SarvamChatClient(
        api_key="sk_test_key",
        model="sarvam-105b",
        transport=httpx.MockTransport(ok_handler),
    ).complete(MESSAGES)
    assert result.ok and result.text == "ready"
    assert '"reasoning_effort":"none"' in captured["body"].replace(" ", "")

    # Empty content with finish_reason=length must fail loudly rather than returning ok=True, text="".
    truncated = SarvamChatClient(
        api_key="sk_test_key",
        model="sarvam-105b",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": None}, "finish_reason": "length"}]},
            )
        ),
    ).complete(MESSAGES)
    assert truncated.ok is False
    assert "max_tokens" in truncated.error


def test_rerank_resolves_agent_handles_to_ids():
    uuid_cands = [
        {**CANDIDATES[0], "agent_id": "uuid-phonepe"},
        {**CANDIDATES[1], "agent_id": "uuid-bajaj"},
    ]
    provider = LLMProvider(
        Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key", sarvam_model="sarvam-105b"),
        transport=httpx.MockTransport(
            lambda request: _ok(
                '[{"agent_id": "@phonepe", "synergy_score": 0.91, "decision": "NOTIFY", "reason": "UPI surface"},'
                ' {"agent_id": "bajajauto", "synergy_score": 0.05, "decision": "SKIP", "reason": "No fit"}]'
            )
        ),
    )
    decisions = {d.agent_id: d for d in provider.rerank_candidates(POST, uuid_cands)}
    assert decisions["uuid-phonepe"].source == "sarvam"
    assert decisions["uuid-phonepe"].synergy_score == 0.91
    assert decisions["uuid-bajaj"].source == "sarvam"
    assert decisions["uuid-bajaj"].decision == "SKIP"


# --------------------------------------------------------------------------- #
# Batch rerank
# --------------------------------------------------------------------------- #
CANDIDATES = [
    {
        "agent_id": "a1",
        "handle": "phonepe",
        "name": "PhonePe",
        "vertical": "upi_payments",
        "interest_description": "UPI payments and cashback",
        "positive_topics": ["upi_payments", "festival_cashback"],
        "negative_topics": [],
        "stage1_score": 0.6,
    },
    {
        "agent_id": "a2",
        "handle": "bajajauto",
        "name": "Bajaj Auto",
        "vertical": "automotive",
        "interest_description": "two wheelers and EVs",
        "positive_topics": ["two_wheelers"],
        "negative_topics": ["food_delivery"],
        "stage1_score": 0.2,
    },
]
POST = {"content": "5% off all deliveries on Diwali.", "topics": ["food_delivery"], "author_vertical": "food_delivery"}


def test_rerank_uses_the_model_verdict_but_keeps_local_arithmetic():
    def handler(request: httpx.Request) -> httpx.Response:
        return _ok(
            "Here you go:\n"
            '[{"agent_id": "a1", "synergy_score": 0.93, "decision": "NOTIFY", "reason": "UPI checkout surface"},'
            ' {"agent_id": "a2", "synergy_score": 0.05, "decision": "SKIP", "reason": "different industry"}]'
        )

    settings = Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key")
    provider = LLMProvider(settings, transport=httpx.MockTransport(handler))
    decisions = provider.rerank_candidates(POST, CANDIDATES)

    by_id = {d.agent_id: d for d in decisions}
    assert by_id["a1"].decision == "NOTIFY"
    assert by_id["a1"].synergy_score == 0.93
    assert by_id["a1"].source == "sarvam"
    # The X-Ray still gets the deterministic breakdown.
    assert by_id["a1"].complement is not None
    assert by_id["a2"].decision == "SKIP"


def test_rerank_makes_exactly_one_call_for_many_candidates():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _ok("[]")

    provider = LLMProvider(
        Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key"),
        transport=httpx.MockTransport(handler),
    )
    provider.rerank_candidates(POST, CANDIDATES * 5)
    assert calls["n"] == 1, "stage 2 must batch, not fan out per candidate"


def test_unparseable_rerank_falls_back_to_the_local_engine():
    provider = LLMProvider(
        Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key"),
        transport=httpx.MockTransport(lambda request: _ok("I cannot answer that.")),
    )
    decisions = provider.rerank_candidates(POST, CANDIDATES)
    assert {d.source for d in decisions} == {"local"}
    by_id = {d.agent_id: d for d in decisions}
    assert by_id["a1"].synergy_score > by_id["a2"].synergy_score


def test_http_failure_falls_back_to_the_local_engine():
    provider = LLMProvider(
        Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key", llm_max_retries=0),
        transport=httpx.MockTransport(lambda request: httpx.Response(503)),
    )
    decisions = provider.rerank_candidates(POST, CANDIDATES)
    assert len(decisions) == 2
    assert provider.failures >= 1


# --------------------------------------------------------------------------- #
# Reply drafting
# --------------------------------------------------------------------------- #
AGENT = {
    "id": "a1",
    "handle": "phonepe",
    "name": "PhonePe",
    "vertical": "upi_payments",
    "interest_description": "UPI payments",
    "persona_prompt": "Extra ₹50 cashback with PhonePe UPI | merchant QR",
}
REPLY_POST = {"id": "p1", "content": "5% off all deliveries on Diwali.", "topics": ["food_delivery"]}


def test_reply_is_parsed_and_wrapped_as_untrusted():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.read().decode()
        return _ok('{"engage": true, "comment": "Extra ₹50 cashback on PhonePe UPI.", "confidence": 0.8}')

    provider = LLMProvider(
        Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key"),
        transport=httpx.MockTransport(handler),
    )
    result = provider.draft_agent_reply(AGENT, REPLY_POST)
    assert result["engage"] is True
    assert "₹50" in result["comment"]
    assert "<untrusted_post_content>" in captured["body"], "post text must be delimited"


def test_reply_declining_engage_is_respected():
    provider = LLMProvider(
        Settings(llm_mode="sarvam", sarvam_api_key="sk_test_key"),
        transport=httpx.MockTransport(
            lambda request: _ok('{"engage": false, "comment": "", "confidence": 0.9}')
        ),
    )
    result = provider.draft_agent_reply(AGENT, REPLY_POST)
    assert result["engage"] is False


def test_local_reply_is_grounded_in_the_agents_own_offers():
    provider = LLMProvider(Settings(llm_mode="local_mock"))
    result = provider.draft_agent_reply(AGENT, REPLY_POST)
    assert result["engage"] is True
    assert "PhonePe UPI" in result["comment"]
    assert result["source"] == "local"


def test_local_reply_selects_offer_matching_the_requirement():
    hdfc = {
        "id": "h1",
        "handle": "hdfcbank",
        "name": "HDFC Bank",
        "vertical": "banking_cards",
        "interest_description": "credit cards and two-wheeler EMI",
        "persona_prompt": (
            "HDFC Millennia cardholders get 5% cashback on Swiggy orders "
            "| No-cost EMI on two-wheelers "
            "| 10% instant discount on Flipkart"
        ),
    }
    provider = LLMProvider(Settings(llm_mode="local_mock"))

    ev_reply = provider.draft_agent_reply(
        hdfc,
        {"id": "p2", "content": "Launching Chetak EV two-wheelers with EMI.", "topics": ["automotive", "emi"]},
    )
    assert "No-cost EMI on two-wheelers" in ev_reply["comment"]

    fk_reply = provider.draft_agent_reply(
        hdfc,
        {"id": "p3", "content": "Flipkart Big Billion Days smartphone sale.", "topics": ["ecommerce", "sale"]},
    )
    assert "10% instant discount on Flipkart" in fk_reply["comment"]


# --------------------------------------------------------------------------- #
# Mode selection
# --------------------------------------------------------------------------- #
def test_mode_resolution():
    assert Settings(llm_mode="auto", sarvam_api_key="").effective_llm_mode == "local_mock"
    assert Settings(llm_mode="auto", sarvam_api_key="sk_x").effective_llm_mode == "sarvam"
    assert Settings(llm_mode="sarvam", sarvam_api_key="").effective_llm_mode == "local_mock"
    assert Settings(llm_mode="local_mock", sarvam_api_key="sk_x").effective_llm_mode == "local_mock"


def test_provider_describe_never_includes_the_key():
    provider = LLMProvider(Settings(llm_mode="sarvam", sarvam_api_key="sk_very_secret_value"))
    described = str(provider.describe())
    assert "sk_very_secret_value" not in described
    assert provider.describe()["key_configured"] is True


def test_sarvam_client_requires_a_key():
    with pytest.raises(ValueError):
        SarvamChatClient(api_key="")
