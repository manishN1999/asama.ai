"""In-memory event bus for live UI updates (SSE + polling fallback).

Deliberately small and thread-safe: routing runs in request threads, agent
replies run in background tasks, and the SSE stream runs on the event loop, so
subscribers get a plain ``queue.Queue`` rather than an ``asyncio.Queue``.

For a multi-process deployment this becomes Redis pub/sub; the interface
(``publish`` / ``subscribe`` / ``snapshot``) would not change.
"""

from __future__ import annotations

import queue
import threading
from collections import deque
from typing import Any

MAX_RECENT = 200


class EventBus:
    def __init__(self) -> None:
        self._subscribers: list[queue.Queue] = []
        self._lock = threading.Lock()
        self._recent: deque[dict[str, Any]] = deque(maxlen=MAX_RECENT)
        self._seq = 0

    def publish(self, event_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "type": event_type, "data": payload or {}}
            self._recent.append(event)
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber.put_nowait(event)
            except queue.Full:  # a slow client must not block routing
                pass
        return event

    def subscribe(self) -> queue.Queue:
        channel: queue.Queue = queue.Queue(maxsize=500)
        with self._lock:
            self._subscribers.append(channel)
        return channel

    def unsubscribe(self, channel: queue.Queue) -> None:
        with self._lock:
            if channel in self._subscribers:
                self._subscribers.remove(channel)

    def snapshot(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent)[-limit:]

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def reset(self) -> None:
        with self._lock:
            self._recent.clear()
            self._seq = 0
