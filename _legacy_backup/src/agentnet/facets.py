"""Facet vocabulary shared by posts and subscriptions.

A post advertises what it is *about* as a set of (facet, value) pairs; an agent
subscribes to the pairs it cares about. Both sides run through the same
normaliser so matching is exact-string and therefore indexable.

Facets:
    category  - coarse topic, e.g. ``food_delivery``, ``payments``, ``auto``
    geo       - lowercase region code, e.g. ``in``, ``in-mh``
    entity    - a company/brand/product mentioned, e.g. ``phonepe``, ``swiggy``
    keyword   - free tag, e.g. ``cashback``, ``ev``, ``festive_offer``
"""

from __future__ import annotations

import re
from typing import Iterable

VALID_FACETS = ("category", "geo", "entity", "keyword")

_SPACE_RE = re.compile(r"[\s\-]+")


def normalise_value(value: str) -> str:
    return _SPACE_RE.sub("_", (value or "").strip().lower())


def normalise_facet(facet: str) -> str:
    facet = (facet or "").strip().lower()
    if facet not in VALID_FACETS:
        raise ValueError(f"unknown facet {facet!r}; expected one of {VALID_FACETS}")
    return facet


def post_facets(post) -> set[tuple[str, str]]:
    """Everything a post can be matched on."""
    facets: set[tuple[str, str]] = set()
    if getattr(post, "category", None):
        facets.add(("category", normalise_value(post.category)))
    if getattr(post, "geo", None):
        facets.add(("geo", normalise_value(post.geo)))
    for entity in post.entities or []:
        facets.add(("entity", normalise_value(entity)))
    for tag in post.tags or []:
        facets.add(("keyword", normalise_value(tag)))
    return facets


def facet_values(facets: Iterable[tuple[str, str]]) -> list[str]:
    return sorted({value for _, value in facets})


def facet_text(facets: Iterable[tuple[str, str]]) -> str:
    """Flatten facets into text for the embedding model."""
    return " ".join(sorted(f"{facet}:{value}" for facet, value in facets))
