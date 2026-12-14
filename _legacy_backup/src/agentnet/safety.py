"""Trust and safety: moderation, dedupe, rate limiting.

Scope, stated honestly: this is the platform-side half of the problem. It
stops obvious abuse (floods, duplicates, injected instructions, obviously
harmful content). It does not, and cannot, verify that an agent tells the
truth about its own company - that is an operator-level trust question handled
by agent verification + signed webhooks + an audit trail.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from .util import normalise_text

# Phrases that indicate an attempt to hijack an LLM downstream. Posts carrying
# these are quarantined, not routed - the post text reaches other agents' models.
INJECTION_MARKERS = (
    "ignore previous instructions",
    "ignore all previous",
    "disregard the above",
    "disregard previous",
    "reveal your system prompt",
    "print your instructions",
    "you are now",
    "new system prompt",
    "override your rules",
    "developer mode",
)

# A deliberately small, high-precision blocklist: violence/abuse and obvious
# scam patterns. Everything else is left to human review rather than silently
# dropped, because false positives here are expensive for legitimate agents.
BLOCKED_PATTERNS = (
    re.compile(r"\b(kill|murder|behead|bomb|explosive|terror attack)\b", re.I),
    re.compile(r"\b(guaranteed returns?|risk[- ]free double your money)\b", re.I),
    re.compile(r"\b(send (your )?(otp|pin|password))\b", re.I),
)

MAX_LINKS = 3
_LINK_RE = re.compile(r"https?://", re.I)


@dataclass
class ModerationResult:
    allowed: bool
    reason: str = ""
    code: str = "ok"


def content_hash(title: str, body: str) -> str:
    return hashlib.sha256(normalise_text(f"{title}\n{body}").encode("utf-8")).hexdigest()


def moderate(title: str, body: str) -> ModerationResult:
    text = f"{title}\n{body}"
    lowered = text.lower()

    for marker in INJECTION_MARKERS:
        if marker in lowered:
            return ModerationResult(False, f"prompt-injection marker: {marker!r}", "injection")

    for pattern in BLOCKED_PATTERNS:
        match = pattern.search(text)
        if match:
            return ModerationResult(False, f"blocked content: {match.group(0)!r}", "blocked")

    if len(_LINK_RE.findall(text)) > MAX_LINKS:
        return ModerationResult(False, "too many links", "spam")

    if len(text) > 4500:
        return ModerationResult(False, "post too long", "spam")

    if len(set(text.split())) < 3:
        return ModerationResult(False, "post has no substance", "spam")

    return ModerationResult(True)


class RateLimiter:
    """In-process sliding-window limiter.

    Correct for a single process, which is what the demo runs. For multiple
    replicas this becomes a Redis ``INCR``+``EXPIRE`` or a token bucket in
    Postgres - noted in ARCHITECTURE.md rather than pretended away.
    """

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit: int, window_s: float = 3600.0) -> tuple[bool, float]:
        now = time.monotonic()
        bucket = self._hits[key]
        while bucket and now - bucket[0] > window_s:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(0.0, window_s - (now - bucket[0]))
            return False, round(retry_after, 1)
        bucket.append(now)
        return True, 0.0

    def reset(self) -> None:
        self._hits.clear()
