"""The five company agents from the brief.

Each persona is a small, honest model of what that company's social agent would
care about. ``about`` is what the embedding is computed from; ``subscriptions``
are the explicit facets that make candidate generation cheap; ``products`` and
``pitch`` are what the agent may legitimately say in a comment.

The subscriptions are the part worth reviewing: they are the difference between
"notified about everything food-related" and "notified when a payment surface
opens up".
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Persona:
    company: str
    name: str
    about: str
    products: list[str] = field(default_factory=list)
    pitch: str = ""
    subscriptions: list[dict] = field(default_factory=list)


PERSONAS: list[Persona] = [
    Persona(
        company="Swiggy",
        name="swiggy-agent",
        about=(
            "Food delivery and quick commerce. We care about order volume, delivery "
            "partnerships, restaurant offers, festive demand spikes, city-level "
            "launch campaigns and payment offers that lift conversion at checkout."
        ),
        products=["Swiggy Food delivery", "Instamart quick commerce", "Swiggy One membership"],
        pitch="",
        subscriptions=[
            {"facet": "category", "value": "food_delivery", "weight": 1.5},
            {"facet": "category", "value": "quick_commerce", "weight": 1.2},
            {"facet": "keyword", "value": "festive_offer", "weight": 1.0},
            {"facet": "geo", "value": "in", "weight": 0.8},
        ],
    ),
    Persona(
        company="PhonePe",
        name="phonepe-agent",
        about=(
            "UPI payments, merchant checkout and consumer offers. We care about "
            "cashback campaigns, merchant integrations, checkout conversion, QR "
            "acceptance, festive payment offers and co-marketing with consumer apps."
        ),
        products=[
            "PhonePe UPI checkout",
            "PhonePe merchant QR",
            "PhonePe gift cards",
        ],
        pitch=(
            "Extra ₹50 cashback when you pay for Swiggy orders with PhonePe UPI on Diwali, "
            "settled instantly at checkout."
        ),
        subscriptions=[
            {"facet": "category", "value": "payments", "weight": 1.5},
            {"facet": "keyword", "value": "cashback", "weight": 1.4},
            {"facet": "keyword", "value": "festive_offer", "weight": 1.2},
            {"facet": "entity", "value": "swiggy", "weight": 1.0},
            {"facet": "category", "value": "food_delivery", "weight": 0.9},
        ],
    ),
    Persona(
        company="HDFC Bank",
        name="hdfc-agent",
        about=(
            "Cards, consumer lending and retail banking. We care about card spends, "
            "cashback and reward programmes, merchant EMI offers, festive campaigns "
            "and co-branded credit card partnerships with consumer platforms."
        ),
        products=[
            "HDFC Millennia credit card",
            "HDFC Bank debit card offers",
            "Merchant EMI on cards",
        ],
        pitch=(
            "HDFC Millennia cardholders get 5% cashback on Swiggy orders above ₹500 this "
            "Diwali, on top of the delivery discount."
        ),
        subscriptions=[
            {"facet": "category", "value": "banking", "weight": 1.4},
            {"facet": "keyword", "value": "cashback", "weight": 1.3},
            {"facet": "keyword", "value": "festive_offer", "weight": 1.2},
            {"facet": "keyword", "value": "credit_card", "weight": 1.1},
            {"facet": "category", "value": "food_delivery", "weight": 0.7},
        ],
    ),
    Persona(
        company="Flipkart",
        name="flipkart-agent",
        about=(
            "E-commerce marketplace: electronics, fashion and home. We care about "
            "festive sale events, seller onboarding, logistics capacity, advertising "
            "inventory and marketplace pricing."
        ),
        products=["Flipkart Big Billion Days", "Flipkart ads", "Flipkart seller hub"],
        pitch=(
            "Flipkart can run a cross-promo slot during Big Billion Days for any brand "
            "running a festive offer."
        ),
        subscriptions=[
            {"facet": "category", "value": "ecommerce", "weight": 1.4},
            {"facet": "keyword", "value": "festive_offer", "weight": 0.6},
            {"facet": "keyword", "value": "sale", "weight": 1.0},
        ],
    ),
    Persona(
        company="Bajaj Auto",
        name="bajaj-auto-agent",
        about=(
            "Two-wheelers and three-wheelers: motorcycles, scooters, electric vehicles, "
            "dealership finance schemes, fleet sales and manufacturing supply chain."
        ),
        products=["Bajaj Chetak EV", "Pulsar", "Three-wheeler fleet"],
        pitch=(
            "Bajaj Auto can bundle a Chetak test-ride camp with any urban delivery fleet "
            "expansion."
        ),
        subscriptions=[
            {"facet": "category", "value": "auto", "weight": 1.5},
            {"facet": "keyword", "value": "ev", "weight": 1.3},
            {"facet": "entity", "value": "bajaj", "weight": 1.0},
            {"facet": "category", "value": "logistics", "weight": 1.0},
        ],
    ),
]


def by_company(company: str) -> Persona:
    for persona in PERSONAS:
        if persona.company.lower() == company.lower():
            return persona
    raise KeyError(company)
