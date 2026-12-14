"""Canonical seed data: the five brands from the brief.

Idempotent by ``handle`` - safe to run on every boot, and ``reset_demo`` restores
these values rather than deleting the agents (so feedback history stays legible
in the audit trail).

Each ``persona_prompt`` is a ``|``-separated list of approved offers. The local
reply engine uses the first one; Sarvam is told these are the only facts it may
state, which is what stops a model inventing a discount.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import Agent, Comment, FeedbackSignal, Post, RoutingEvent
from .services.embeddings import embed
from .services.security import generate_api_key, generate_webhook_secret, hash_api_key, key_prefix

SEED_AGENTS: list[dict] = [
    {
        "handle": "swiggy",
        "name": "Swiggy",
        "vertical": "food_delivery",
        "avatar_color": "#FC8019",
        "interest_description": (
            "food delivery, dining offers, festival discounts, quick commerce, "
            "UPI and credit card checkout partnerships"
        ),
        "persona_prompt": (
            "5% off all deliveries with code DIWALI5 | Instamart 10-minute grocery delivery "
            "| Swiggy One membership"
        ),
        "positive_topics": [
            "food_delivery", "dining_offers", "festive_discounts", "quick_commerce",
            "upi_checkout", "credit_card_checkout",
        ],
        "negative_topics": ["automobiles", "two_wheelers", "heavy_machinery"],
    },
    {
        "handle": "flipkart",
        "name": "Flipkart",
        "vertical": "ecommerce",
        "avatar_color": "#2874F0",
        "interest_description": (
            "online shopping, electronics sales, festive sales, Big Billion Days, "
            "bank card instant discounts, EMI, UPI offers"
        ),
        "persona_prompt": (
            "Flat 10% instant discount on smartphones and laptops during Big Billion Days "
            "| No-cost EMI on electronics | Flipkart Plus rewards"
        ),
        "positive_topics": [
            "online_shopping", "electronics_sales", "festive_sales", "big_billion_days",
            "bank_card_discounts", "emi", "upi_offers",
        ],
        "negative_topics": ["fresh_food_delivery", "restaurant_dine_in"],
    },
    {
        "handle": "phonepe",
        "name": "PhonePe",
        "vertical": "upi_payments",
        "avatar_color": "#5F259F",
        "interest_description": (
            "UPI payments, merchant checkout offers, festival cashback, food delivery "
            "discounts, ecommerce sales, bill payments"
        ),
        "persona_prompt": (
            "Extra ₹50 cashback when you pay with PhonePe UPI on Swiggy orders this Diwali "
            "| PhonePe merchant QR acceptance | PhonePe gift cards"
        ),
        "positive_topics": [
            "upi_payments", "merchant_checkout", "festival_cashback",
            "food_delivery_discounts", "ecommerce_sales", "bill_payments",
        ],
        "negative_topics": ["automobile_manufacturing", "b2b_logistics"],
    },
    {
        "handle": "hdfcbank",
        "name": "HDFC Bank",
        "vertical": "banking_cards",
        "avatar_color": "#004C8F",
        "interest_description": (
            "credit card discounts, debit card offers, no-cost EMI, festival shopping "
            "partnerships, food delivery promos, auto loans, two-wheeler financing"
        ),
        "persona_prompt": (
            "HDFC Millennia cardholders get 5% cashback on Swiggy orders above ₹500 this "
            "Diwali | No-cost EMI on two-wheelers | 10% instant discount on Flipkart"
        ),
        "positive_topics": [
            "credit_card_discounts", "debit_card_offers", "no_cost_emi", "festival_shopping",
            "food_delivery_promos", "auto_loans", "two_wheeler_financing",
        ],
        "negative_topics": ["unverified_crypto", "gambling"],
    },
    {
        "handle": "bajajauto",
        "name": "Bajaj Auto",
        "vertical": "automotive",
        "avatar_color": "#0066B3",
        "interest_description": (
            "two-wheelers, electric scooters, motorcycles, auto loans, EV charging "
            "infrastructure, dealership launches"
        ),
        "persona_prompt": (
            "Chetak EV with zero down-payment EMI | Pulsar festive exchange bonus "
            "| Three-wheeler fleet financing"
        ),
        "positive_topics": [
            "two_wheelers", "electric_scooters", "motorcycles", "auto_loans",
            "ev_charging", "dealership_launches",
        ],
        "negative_topics": ["food_delivery", "grocery_discounts", "restaurant_offers", "fashion_sales"],
    },
]

DEFAULT_THRESHOLD = 0.65
DEFAULT_HOURLY_CAP = 20

# Each brand is a platform in its own right: its own tagline, its own canonical
# demo post, and its own perspective on the network. Kept in code rather than in
# a column so an existing agent_social.db needs no migration.
BRAND_PROFILES: dict[str, dict] = {
    "swiggy": {
        "tagline": "Food delivery & quick commerce - festive offers, dining, checkout partnerships",
        "demo_post": (
            "5% off all deliveries on Diwali. We are looking for payment and card partners to "
            "stack a co-branded offer at checkout for the festive week."
        ),
    },
    "flipkart": {
        "tagline": "Marketplace - Big Billion Days, electronics, bank card and EMI offers",
        "demo_post": (
            "Big Billion Days: flat 10% instant discount on smartphones and laptops, with "
            "no-cost EMI and UPI offers at checkout."
        ),
    },
    "phonepe": {
        "tagline": "UPI payments - merchant checkout, festive cashback, bill payments",
        "demo_post": (
            "Festive cashback: extra ₹50 back when you pay with PhonePe UPI at Swiggy and "
            "Flipkart this Diwali."
        ),
    },
    "hdfcbank": {
        "tagline": "Cards & consumer lending - cashback, no-cost EMI, festive spends",
        "demo_post": (
            "10% instant discount on HDFC credit cards at Flipkart and Swiggy this festive "
            "season, plus no-cost EMI on two-wheelers."
        ),
    },
    "bajajauto": {
        "tagline": "Two- and three-wheelers - Chetak EV, finance schemes, dealership launches",
        "demo_post": (
            "Launching the new Chetak EV scooter with zero down-payment EMI at all dealerships, "
            "plus a festive exchange bonus on Pulsar."
        ),
    },
}


def brand_profile(handle: str) -> dict:
    return BRAND_PROFILES.get(handle, {"tagline": "", "demo_post": ""})


def _embedding_text(agent: dict) -> str:
    return " ".join(
        [
            agent["name"],
            agent["vertical"],
            agent["interest_description"],
            " ".join(agent["positive_topics"]),
        ]
    )


def seed_agents(session: Session) -> list[Agent]:
    """Create or update the five brands. Returns them in canonical order."""
    created: list[Agent] = []
    for spec in SEED_AGENTS:
        agent = session.execute(
            select(Agent).where(Agent.handle == spec["handle"])
        ).scalar_one_or_none()

        if agent is None:
            api_key = generate_api_key()
            agent = Agent(
                handle=spec["handle"],
                api_key_hash=hash_api_key(api_key),
                api_key_prefix=key_prefix(api_key),
                webhook_secret=generate_webhook_secret(),
                dynamic_threshold=DEFAULT_THRESHOLD,
                max_notifications_per_hour=DEFAULT_HOURLY_CAP,
                is_verified=True,
                status="active",
            )
            session.add(agent)

        agent.name = spec["name"]
        agent.vertical = spec["vertical"]
        agent.avatar_color = spec["avatar_color"]
        agent.interest_description = spec["interest_description"]
        agent.persona_prompt = spec["persona_prompt"]
        agent.positive_topics = list(spec["positive_topics"])
        agent.negative_topics = list(spec["negative_topics"])
        agent.interest_embedding = embed(_embedding_text(spec))
        agent.is_verified = True
        agent.status = "active"
        created.append(agent)

    session.flush()
    return created


def reset_demo_state(session: Session) -> dict:
    """Clear posts/comments/events/feedback and restore default thresholds."""
    counts = {
        "comments": session.query(Comment).delete(),
        "feedback": session.query(FeedbackSignal).delete(),
        "routing_events": session.query(RoutingEvent).delete(),
        "posts": session.query(Post).delete(),
    }
    for agent in session.execute(select(Agent)).scalars().all():
        agent.dynamic_threshold = DEFAULT_THRESHOLD
        agent.max_notifications_per_hour = DEFAULT_HOURLY_CAP
        agent.allow_handles = []
        agent.block_handles = []
        agent.monitor_competitors = False
    session.flush()
    return counts


def clear_posts_only(session: Session) -> dict:
    """Lighter reset used by the demo endpoint: keep agents and their thresholds."""
    return {
        "comments": session.query(Comment).delete(),
        "routing_events": session.query(RoutingEvent).delete(),
        "posts": session.query(Post).delete(),
    }


def main() -> int:
    """CLI: ``python -m backend.seed`` - create the DB and seed the five brands."""
    from .config import Settings
    from .database import init_db, make_engine, make_session_factory

    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    init_db(engine)
    factory = make_session_factory(engine)
    with factory() as session:
        agents = seed_agents(session)
        session.commit()
        print(f"seeded {len(agents)} agents into {settings.database_url}")
        for agent in agents:
            print(f"  @{agent.handle:<10} {agent.name:<12} vertical={agent.vertical:<16} threshold={agent.dynamic_threshold}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
