"""Embeddings, topic extraction and overlap maths.

Why hashed bag-of-words instead of a transformer? Three reasons that matter for
this assessment:

1. **Zero GPU, zero download.** The whole platform must boot on a laptop with
   ``pip install -r requirements.txt`` and route in milliseconds.
2. **Deterministic.** Routing assertions in the test suite are stable across
   processes and machines, which is what makes the T1-T5 benchmark meaningful.
3. **One seam.** ``embed()`` is the only function to replace when moving to
   Sarvam/OpenAI embeddings or ``all-MiniLM-L6-v2``; nothing else in the router
   needs to know. See docs/relevance.md for the pgvector migration.

Topic extraction is a curated commercial vocabulary rather than a free-for-all
keyword dump: routing is an explainable decision, so the topics it reads should
be a closed, reviewable set.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Iterable, Sequence

from ..util import tokens as _tokens

DIM = 384

# --------------------------------------------------------------------------- #
# Vectors
# --------------------------------------------------------------------------- #
_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "in",
    "is", "it", "its", "of", "on", "or", "that", "the", "to", "was", "were",
    "will", "with", "we", "you", "your", "our", "all", "any", "can", "this",
}


def _bucket(token: str) -> tuple[int, float]:
    """Stable hash -> (dimension, sign). blake2b keeps it identical across runs."""
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % DIM, 1.0 if (value >> 63) & 1 == 0 else -1.0


def tokens(text: str) -> list[str]:
    return [word for word in _tokens(text) if word not in _STOP]


def embed(text: str) -> list[float]:
    """Project text into a fixed-width, L2-normalised vector."""
    vector = [0.0] * DIM
    for word in tokens(text):
        idx, sign = _bucket("w:" + word)
        vector[idx] += sign
        padded = f"^{word}$"
        for i in range(len(padded) - 2):
            idx, sign = _bucket("c:" + padded[i : i + 3])
            vector[idx] += 0.35 * sign
    norm = math.sqrt(sum(v * v for v in vector))
    return vector if norm == 0.0 else [v / norm for v in vector]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    return max(-1.0, min(1.0, sum(a[i] * b[i] for i in range(n))))


def similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine mapped to [0, 1] - what the router consumes as ``vector_score``."""
    return (cosine(a, b) + 1.0) / 2.0


# --------------------------------------------------------------------------- #
# Topic extraction
# --------------------------------------------------------------------------- #
# canonical topic -> phrases that imply it. Matching is stem-tolerant: a keyword
# of 6+ characters matches as a substring ("delive" finds "deliveries"), short
# keywords match on word boundaries.
TOPIC_VOCAB: dict[str, tuple[str, ...]] = {
    "food_delivery": ("delivery", "food delivery", "restaurant", "dining", "swiggy", "zomato", "order"),
    "quick_commerce": ("quick commerce", "instamart", "grocery", "10-minute", "dark store"),
    "festive_offer": ("diwali", "festive", "festival", "holiday", "navratri", "christmas", "pongal"),
    "cashback": ("cashback", "cash back", "rewards", "reward points"),
    "discount": ("discount", "off", "deal", "flat", "coupon", "promo"),
    "ecommerce": ("shopping", "ecommerce", "marketplace", "seller", "online store", "big billion days", "prime day", "flipkart"),
    "electronics": ("smartphone", "phone", "laptop", "electronic", "electronics", "television", "appliance", "gadget", "tablet"),
    "sale": ("sale", "big billion days", "prime day", "mega sale", "black friday"),
    "emi": ("emi", "installment", "no-cost", "down payment", "down-payment", "finance scheme"),
    "upi": ("upi", "payment", "checkout", "wallet", "qr code", "phonepe"),
    "credit_card": ("credit card", "debit card", "card", "bank", "loan"),
    "automotive": ("scooter", "bike", "motorcycle", "two-wheeler", "two wheeler", "ev", "electric vehicle",
                   "chetak", "car", "vehicle", "dealership", "showroom"),
    "logistics": ("logistics", "fleet", "supply chain", "warehouse", "shipping"),
    "ev_charging": ("charging", "charger", "battery", "swap station"),
    "travel": ("travel", "flight", "hotel", "booking", "ticket"),
    "insurance": ("insurance", "policy", "premium", "cover"),
}

_WORD_BOUNDARY = re.compile(r"[^a-z0-9]")


def _keyword_hit(keyword: str, text: str) -> bool:
    if " " in keyword or "-" in keyword:
        # Multi-word phrases must match the full phrase (plural-tolerant at the end),
        # so "electric vehicle" does not stem-match "electronics".
        return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}s?(?![a-z0-9])", text) is not None
    if keyword == "payment":
        # Avoid matching "down-payment" as UPI payment.
        return re.search(r"(?<!down[- ])(?<![a-z0-9])payments?(?![a-z0-9])", text) is not None
    if keyword in {"electronic", "electronics"}:
        return re.search(r"(?<![a-z0-9])electronics?(?![a-z0-9])", text) is not None
    if len(keyword) >= 6:
        stem = keyword[:6]
        return stem in text
    return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", text) is not None


def extract_topics(content: str, extra: Iterable[str] | None = None) -> list[str]:
    """Derive canonical topics from post text, plus any explicitly supplied ones."""
    text = (content or "").lower()
    found: list[str] = []
    for topic, keywords in TOPIC_VOCAB.items():
        if any(_keyword_hit(keyword, text) for keyword in keywords):
            found.append(topic)
    for value in extra or []:
        item = re.sub(r"\s+", "_", str(value).strip().lower())
        if item and item not in found:
            found.append(item)
    return found


def _topic_tokens(topics: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for topic in topics or []:
        out.update(_tokens(str(topic).replace("_", " ")))
    return out


def token_match(a: str, b: str) -> bool:
    """Equal, or sharing a 4-character stem ('festive' / 'festival')."""
    if a == b:
        return True
    if len(a) >= 4 and len(b) >= 4:
        return a[:4] == b[:4]
    return False


def weighted_jaccard(post_topics: Iterable[str], agent_topics: Iterable[str]) -> float:
    """Symmetric overlap used as ``tag_overlap`` in stage 1."""
    a, b = _topic_tokens(post_topics), _topic_tokens(agent_topics)
    if not a or not b:
        return 0.0
    matched = sum(1 for token in a if any(token_match(token, other) for other in b))
    union = len(a) + len(b) - matched
    return matched / union if union else 0.0


def topic_coverage(post_topics: Iterable[str], agent_topics: Iterable[str]) -> float:
    """Asymmetric: what share of *the post's* topics does this agent cover?

    Used by the local synergy engine, where the question is "does this agent have
    a commercial surface for what the post is about", not "are these two topic
    sets similar in size".
    """
    a, b = _topic_tokens(post_topics), _topic_tokens(agent_topics)
    if not a or not b:
        return 0.0
    matched = sum(1 for token in a if any(token_match(token, other) for other in b))
    return matched / len(a)


def has_negative_hit(post_text_or_topics: Iterable[str], negative_topics: Iterable[str]) -> bool:
    """True when the post is about something the agent explicitly excludes.

    Every token of the exclusion phrase must be present in the post, with stem
    tolerance. That precision matters: an agent excluding ``fresh_food_delivery``
    should not be excluded from a general delivery post, while ``food_delivery``
    should indeed catch one. ``two-wheelers`` catches a ``two-wheeler`` post.
    """
    post_tokens = _topic_tokens(post_text_or_topics)
    if not post_tokens:
        return False
    for topic in negative_topics or []:
        topic_tokens = [t for t in _tokens(str(topic).replace("_", " ")) if len(t) >= 2]
        if not topic_tokens:
            continue
        if all(any(token_match(token, other) for other in post_tokens) for token in topic_tokens):
            return True
    return False
