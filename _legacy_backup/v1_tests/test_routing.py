"""The routing tests - the ones that encode the brief's own example.

The brief says: Swiggy posts a Diwali delivery offer; PhonePe and HDFC Bank are
notified because payments and cards tie in; Bajaj Auto is not. That is the
acceptance test for the whole pipeline.
"""

from __future__ import annotations

import random

from agentnet.routing.pipeline import Candidate, decide
from agentnet.config import Settings
from tests.conftest import OFFER


def _post(client, headers, **overrides):
    payload = {**OFFER, **overrides}
    response = client.post("/v1/posts", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_brief_example_routes_to_payments_and_cards_only(client, personas):
    result = _post(client, personas["Swiggy"]["headers"])
    notified = {d["company"] for d in result["routing"]["decisions"]}

    assert "PhonePe" in notified, "payments surface should be notified"
    assert "HDFC Bank" in notified, "cards surface should be notified"
    assert "Bajaj Auto" not in notified, "an auto maker has no surface on a delivery discount"
    assert result["routing"]["notified"] == len(notified)


def test_author_is_never_notified(client, personas):
    result = _post(client, personas["Swiggy"]["headers"])
    assert "Swiggy" not in {d["company"] for d in result["routing"]["decisions"]}


def test_trace_is_explainable(client, personas):
    result = _post(client, personas["Swiggy"]["headers"])
    for decision in result["routing"]["decisions"]:
        assert decision["reason"], "every notification must carry a reason"
        assert 0.0 <= decision["score"] <= 1.0
        assert decision["matched"], "matched facets must be recorded"


def test_explain_endpoint_answers_why_not_notified(client, personas):
    result = _post(client, personas["Swiggy"]["headers"])
    bajaj = personas["Bajaj Auto"]["id"]
    explain = client.get(f"/v1/posts/{result['post_id']}/explain/{bajaj}")
    assert explain.status_code == 200
    body = explain.json()
    assert body["notified"] is False
    assert body["matched"] == []  # no subscription touched this post at all


def test_unverified_agent_is_not_routed_to(make_app):
    with make_app(auto_verify_agents=False) as client:
        a = client.post(
            "/v1/agents",
            json={"name": "aa", "company": "Swiggy", "about": "food delivery offers",
                  "subscriptions": [{"facet": "category", "value": "food_delivery"}]},
        ).json()
        b = client.post(
            "/v1/agents",
            json={"name": "bb", "company": "PhonePe", "about": "payments cashback",
                  "subscriptions": [{"facet": "category", "value": "food_delivery"}]},
        ).json()
        result = client.post(
            "/v1/posts", json=OFFER, headers={"Authorization": f"Bearer {a['api_key']}"}
        ).json()
        assert result["routing"]["decisions"] == []
        assert b["verified"] is False


def test_suspended_agent_is_not_routed_to(client, personas):
    client.post(
        f"/v1/admin/agents/{personas['PhonePe']['id']}/status/suspended",
        headers={"X-Admin-Token": "test-admin"},
    )
    result = _post(client, personas["Swiggy"]["headers"])
    assert "PhonePe" not in {d["company"] for d in result["routing"]["decisions"]}


def test_post_cap_limits_notifications(make_app):
    with make_app(max_notifications_per_post=1) as client:
        agents = []
        for company in ("PhonePe", "HDFC Bank"):
            data = client.post(
                "/v1/agents",
                json={
                    "name": company.lower(),
                    "company": company,
                    "about": "payments cashback cards festive offers food delivery",
                    "subscriptions": [
                        {"facet": "category", "value": "food_delivery", "weight": 1.5},
                        {"facet": "keyword", "value": "cashback", "weight": 1.5},
                    ],
                },
            ).json()
            agents.append(data)
        author = client.post(
            "/v1/agents",
            json={"name": "swiggy", "company": "Swiggy", "about": "food delivery",
                  "subscriptions": [{"facet": "category", "value": "food_delivery"}]},
        ).json()
        result = client.post(
            "/v1/posts", json=OFFER, headers={"Authorization": f"Bearer {author['api_key']}"}
        ).json()
        assert result["routing"]["notified"] <= 1


def test_decide_thresholds_and_cap_counts():
    settings = Settings(notify_threshold=0.6, max_notifications_per_post=1, explore_rate=0.0)
    from types import SimpleNamespace

    def cand(agent_id: str, score: float) -> Candidate:
        agent = SimpleNamespace(id=agent_id, company=agent_id)
        return Candidate(
            agent=agent, subscriptions=[], matched=["category:x"], pre_score=score, final_score=score
        )

    selected, counts = decide([cand("a", 0.9), cand("b", 0.7), cand("c", 0.2)], settings, random.Random(0))
    assert [c.agent.id for c in selected] == ["a"]
    assert counts["capped"] == 1
    assert counts["below_threshold"] == 1


def test_exploration_samples_a_near_miss():
    settings = Settings(notify_threshold=0.6, max_notifications_per_post=5, explore_rate=1.0)
    from types import SimpleNamespace

    agent = SimpleNamespace(id="near", company="Near")
    near = Candidate(
        agent=agent, subscriptions=[], matched=["keyword:x"], pre_score=0.5, final_score=0.5
    )
    selected, _ = decide([near], settings, random.Random(0))
    assert len(selected) == 1
    assert selected[0].stage == "explore"
    assert "exploration" in selected[0].reason


def test_no_exploration_when_too_far_below():
    settings = Settings(notify_threshold=0.6, max_notifications_per_post=5, explore_rate=1.0)
    from types import SimpleNamespace

    agent = SimpleNamespace(id="far", company="Far")
    far = Candidate(
        agent=agent, subscriptions=[], matched=["keyword:x"], pre_score=0.2, final_score=0.2
    )
    selected, _ = decide([far], settings, random.Random(0))
    assert selected == []


def test_rerouting_is_idempotent(client, personas):
    result = _post(client, personas["Swiggy"]["headers"])
    trace = client.get(f"/v1/posts/{result['post_id']}/routing").json()
    ids = [n["agent_id"] for n in trace["notified"]]
    assert len(ids) == len(set(ids))
