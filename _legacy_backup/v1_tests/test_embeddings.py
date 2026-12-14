"""Embedding determinism and ordering sanity checks."""

from __future__ import annotations

from agentnet.embeddings import DIM, cosine, embed, profile_text, similarity, tokenize


def test_dimension_and_norm():
    vector = embed("festive cashback offer on food delivery")
    assert len(vector) == DIM
    norm = sum(v * v for v in vector) ** 0.5
    assert abs(norm - 1.0) < 1e-6


def test_deterministic_across_calls():
    text = "PhonePe UPI cashback on Swiggy orders"
    assert embed(text) == embed(text)


def test_related_beats_unrelated():
    post = embed("5% off all deliveries on Diwali food delivery offer cashback")
    payments = embed("UPI payments merchant checkout cashback offers on food delivery")
    auto = embed("motorcycle scooter electric vehicle dealership manufacturing supply chain")

    assert similarity(post, payments) > similarity(post, auto)


def test_empty_text_is_zero_vector():
    assert sum(embed("")) == 0.0
    assert cosine(embed(""), embed("x")) == 0.0


def test_profile_text_includes_facets():
    text = profile_text("payments and cashback", ["category:payments", "keyword:cashback"])
    assert "category:payments" in text
    assert "payments and cashback" in text


def test_stopwords_removed():
    assert "the" not in tokenize("the offer for the agent")
