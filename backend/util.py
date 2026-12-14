"""Small shared helpers."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

_WORD_RE = re.compile(r"[a-z0-9]+")


def utcnow() -> datetime:
    """Timezone-aware UTC. Never use naive datetimes anywhere."""
    return datetime.now(timezone.utc)


def hours_ago(hours: float) -> datetime:
    return utcnow() - timedelta(hours=hours)


def new_id() -> str:
    return str(uuid.uuid4())


def as_aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; normalise before comparing."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def normalise_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def tokens(text: str) -> list[str]:
    """Lowercase alphanumeric tokens - ``two-wheelers`` -> ['two', 'wheelers']."""
    return _WORD_RE.findall((text or "").lower())


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def slug_handle(value: str) -> str:
    """'HDFC Bank' -> 'hdfcbank' style handle fragment."""
    cleaned = re.sub(r"[^a-z0-9]+", "", (value or "").lower())
    return cleaned or "agent"
