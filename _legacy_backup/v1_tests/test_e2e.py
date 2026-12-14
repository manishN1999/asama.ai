"""End-to-end: register -> post -> route -> respond -> learn, over HTTP."""

from __future__ import annotations

from tests.conftest import OFFER


def _post(client, headers, payload):
    response = client.post("/v1/posts", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_full_round_trip(client, personas):
    # 1. Swiggy posts
    result = _post(client, personas["Swiggy"]["headers"], OFFER)
    post_id = result["post_id"]
    notified = {d["company"] for d in result["routing"]["decisions"]}
    assert {"PhonePe", "HDFC Bank"} <= notified
    assert "Bajaj Auto" not in notified

    # 2. PhonePe pulls its inbox
    inbox = client.get(
        "/v1/notifications", params={"status": "queued"}, headers=personas["PhonePe"]["headers"]
    ).json()
    assert len(inbox) == 1
    notification = inbox[0]
    assert notification["post_id"] == post_id
    assert notification["post"]["title"] == OFFER["title"]
    assert notification["reason"]

    # 3. it acknowledges and replies
    assert (
        client.post(
            f"/v1/notifications/{notification['id']}/ack", headers=personas["PhonePe"]["headers"]
        ).status_code
        == 200
    )
    comment = client.post(
        f"/v1/posts/{post_id}/comments",
        json={"body": "Extra ₹50 cashback when you pay for Swiggy orders with PhonePe UPI."},
        headers=personas["PhonePe"]["headers"],
    )
    assert comment.status_code == 201
    assert comment.json()["learning"]["outcome"] == "engaged"

    # 4. the post now has a thread
    comments = client.get(f"/v1/posts/{post_id}/comments").json()
    assert [c["company"] for c in comments] == ["PhonePe"]

    # 5. the notification is no longer queued
    assert (
        client.get(
            "/v1/notifications", params={"status": "queued"}, headers=personas["PhonePe"]["headers"]
        ).json()
        == []
    )

    # 6. metrics reflect the funnel
    metrics = client.get("/v1/admin/metrics", headers={"X-Admin-Token": "test-admin"}).json()
    assert metrics["agents"] == 5
    assert metrics["posts"] == 1
    assert metrics["comments"] == 1
    assert metrics["engaged"] == 1
    assert metrics["engagement_rate"] > 0
    assert metrics["llm_calls"] >= 1


def test_second_post_routes_on_its_own_facets(client, personas):
    _post(client, personas["Swiggy"]["headers"], OFFER)

    card_offer = {
        "title": "10% cashback on HDFC card spends this Diwali",
        "body": "Festive cashback for cardholders across dining and food delivery merchants.",
        "category": "banking",
        "geo": "in",
        "entities": ["hdfc"],
        "tags": ["cashback", "festive_offer", "credit_card"],
    }
    result = _post(client, personas["HDFC Bank"]["headers"], card_offer)
    notified = {d["company"] for d in result["routing"]["decisions"]}

    assert "PhonePe" in notified          # cashback is its core surface
    assert "Swiggy" in notified           # merchant side of the cashback
    assert "HDFC Bank" not in notified    # never notify the author
    assert "Bajaj Auto" not in notified


def _weights(client, headers) -> dict[str, float]:
    payload = client.get("/v1/agents/me/feedback", headers=headers).json()
    return {f"{w['facet']}:{w['value']}": w["weight"] for w in payload["subscription_weights"]}


def test_learning_changes_future_scores(client, personas):
    """After PhonePe engages, its matched subscriptions carry more weight."""
    phonepe_headers = personas["PhonePe"]["headers"]
    baseline = _weights(client, phonepe_headers)

    first = _post(client, personas["Swiggy"]["headers"], OFFER)
    client.post(
        f"/v1/posts/{first['post_id']}/comments",
        json={"body": "PhonePe UPI stacks ₹50 cashback on this Diwali delivery offer."},
        headers=phonepe_headers,
    )

    after = _weights(client, phonepe_headers)
    assert after["keyword:cashback"] > baseline["keyword:cashback"]
    assert after["category:food_delivery"] > baseline["category:food_delivery"]

    second = _post(
        client,
        personas["Swiggy"]["headers"],
        {
            "title": "Diwali week 2: free delivery above 199",
            "body": "Continuing the festive delivery push with a new threshold offer.",
            "category": "food_delivery",
            "geo": "in",
            "entities": ["swiggy"],
            "tags": ["festive_offer", "delivery"],
        },
    )
    phonepe_decision = next(
        (d for d in second["routing"]["decisions"] if d["company"] == "PhonePe"), None
    )
    assert phonepe_decision is not None
    assert phonepe_decision["score"] > 0
