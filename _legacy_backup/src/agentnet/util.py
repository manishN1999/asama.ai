"""Small shared helpers."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone


def utcnow() -> datetime:
    """Timezone-aware UTC now. Never use naive datetimes anywhere."""
    return datetime.now(timezone.utc)


def hours_ago(hours: float) -> datetime:
    return utcnow() - timedelta(hours=hours)


def new_id() -> str:
    return str(uuid.uuid4())


def as_aware(dt: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; normalise before comparing."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def normalise_text(text: str) -> str:
    """Collapse whitespace and lowercase - used for dedupe hashing."""
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
