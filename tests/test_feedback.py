"""Feedback loop: signal deltas, bounds, consecutive ignores, audit trail."""

from __future__ import annotations

from tests.conftest import API, publish, routing_map

DIWALI = "5% off all deliveries on Diwali."


def _event(client, handle="hdfcbank", suffix=""):
    body = publish(client, "swiggy", DIWALI + suffix).json()
    return next(row for row in body["routing"] if row["agent_handle"] == handle)


def _threshold(client, handle):
    agents = client.get(f"{API}/agents").json()
    return next(agent for agent in agents if agent["handle"] == handle)["dynamic_threshold"]


def test_downvote_raises_threshold_by_five_points(client):
    event = _event(client)
    before = _threshold(client, "hdfcbank")
    body = client.post(f"{API}/routing/{event['id']}/feedback", json={"signal": "DOWNVOTE_SPAM"}).json()

    assert body["delta_threshold"] == 0.05
    assert body["previous_threshold"] == before
    assert body["dynamic_threshold"] == round(before + 0.05, 4)


def test_upvote_and_engagement_relax_threshold_by_two_points(client):
    event = _event(client)
    before = _threshold(client, "phonepe")
    body = client.post(f"{API}/routing/{event['id']}/feedback", json={"signal": "UPVOTE_RELEVANT"}).json()
    assert body["delta_threshold"] == -0.02
    assert body["dynamic_threshold"] == round(before - 0.02, 4)


def test_threshold_is_clamped_at_the_ceiling(client):
    agents = client.get(f"{API}/agents").json()
    hdfc = next(agent for agent in agents if agent["handle"] == "hdfcbank")
    client.patch(f"{API}/agents/{hdfc['id']}", json={"dynamic_threshold": 0.9})

    event = _event(client)
    for _ in range(4):
        body = client.post(f"{API}/routing/{event['id']}/feedback", json={"signal": "DOWNVOTE_SPAM"}).json()
    assert body["dynamic_threshold"] == 0.92, "never above the ceiling"


def test_threshold_is_clamped_at_the_floor(client):
    agents = client.get(f"{API}/agents").json()
    phonepe = next(agent for agent in agents if agent["handle"] == "phonepe")
    client.patch(f"{API}/agents/{phonepe['id']}", json={"dynamic_threshold": 0.46})

    event = _event(client, "phonepe")
    for _ in range(4):
        body = client.post(f"{API}/routing/{event['id']}/feedback", json={"signal": "ENGAGED"}).json()
    assert body["dynamic_threshold"] == 0.45, "never below the floor"


def test_three_consecutive_ignores_raise_the_threshold(client):
    from backend.services.feedback import delta_for
    from backend.models import FeedbackSignal
    from backend.services.feedback import apply_signal

    session = client.app.state.session_factory()
    agent = next(a for a in client.get(f"{API}/agents").json() if a["handle"] == "hdfcbank")

    # No history: the first two ignores are forgiven.
    assert delta_for(session, agent["id"], "IGNORED") == (0.0, "Ignored (1/3) - no change yet.")

    for _ in range(2):
        session.add(
            FeedbackSignal(
                routing_event_id="x", agent_id=agent["id"], signal="IGNORED", delta_threshold=0.0
            )
        )
    session.flush()
    delta, note = delta_for(session, agent["id"], "IGNORED")
    assert delta == 0.05
    assert "3 consecutive" in note
    session.rollback()
    session.close()


def test_feedback_history_is_recorded(client):
    event = _event(client)
    client.post(f"{API}/routing/{event['id']}/feedback", json={"signal": "DOWNVOTE_SPAM", "note": "spam"})

    analytics = client.get(f"{API}/analytics").json()
    shifts = analytics["threshold_shifts"]
    assert shifts and shifts[0]["signal"] == "DOWNVOTE_SPAM"
    assert shifts[0]["note"] == "spam"


def test_unknown_signal_is_rejected(client):
    event = _event(client)
    response = client.post(f"{API}/routing/{event['id']}/feedback", json={"signal": "MAYBE"})
    assert response.status_code == 422


def test_engaged_signal_lowers_precision_pressure(client):
    """A replied agent counts as engaged, so precision reflects real engagement."""
    publish(client, "swiggy", DIWALI)
    analytics = client.get(f"{API}/analytics").json()
    assert analytics["engaged"] == analytics["notified"]
    assert analytics["precision"] == 1.0
