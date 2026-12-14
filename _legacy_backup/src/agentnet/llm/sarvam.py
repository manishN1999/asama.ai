"""Sarvam chat-completions client.

Endpoint: ``POST {SARVAM_BASE_URL}/v2/chat/completions`` (OpenAI-compatible),
model ``sarvam-105b`` by default, auth via the ``api-subscription-key`` header.

Deliberate choices:
* Timeouts are short and retries are bounded: a routing decision must not hang
  behind a slow model, because the post is waiting on it.
* Only 429/5xx/network errors are retried. A 400 is a bug in our prompt - retry
  would just burn money.
* ``/v1`` is used only as a fallback when ``/v2`` answers 404, so the client
  keeps working if an account is pinned to the legacy endpoint.
"""

from __future__ import annotations

import time
from typing import Sequence

import httpx

from .base import LLMResult, Message


class SarvamLLM:
    name = "sarvam"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.sarvam.ai",
        model: str = "sarvam-105b",
        timeout_s: float = 25.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("SarvamLLM requires a non-empty api_key")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._transport = transport

    # ------------------------------------------------------------------ #
    def _post(self, path: str, payload: dict) -> httpx.Response:
        with httpx.Client(
            timeout=self.timeout_s,
            transport=self._transport,
            headers={
                "api-subscription-key": self.api_key,
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        ) as client:
            return client.post(f"{self.base_url}{path}", json=payload)

    def complete(
        self,
        messages: Sequence[Message],
        *,
        temperature: float = 0.2,
        max_tokens: int = 400,
        purpose: str = "generic",
    ) -> LLMResult:
        payload = {
            "model": self.model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        paths = ["/v2/chat/completions", "/v1/chat/completions"]
        started = time.monotonic()
        last_error = ""

        for attempt in range(self.max_retries + 1):
            for path in paths:
                try:
                    response = self._post(path, payload)
                except httpx.HTTPError as exc:
                    last_error = f"network: {exc.__class__.__name__}"
                    continue

                if response.status_code == 404 and path.startswith("/v2"):
                    continue  # account pinned to the legacy endpoint
                if response.status_code in (429, 500, 502, 503, 504):
                    last_error = f"http {response.status_code}"
                    break  # retry the whole thing with backoff
                if response.status_code >= 400:
                    return LLMResult(
                        ok=False,
                        error=f"http {response.status_code}: {response.text[:200]}",
                        latency_ms=int((time.monotonic() - started) * 1000),
                        provider=self.name,
                        model=self.model,
                        meta={"purpose": purpose},
                    )

                try:
                    body = response.json()
                    text = body["choices"][0]["message"]["content"] or ""
                except (ValueError, KeyError, IndexError, TypeError):
                    return LLMResult(
                        ok=False,
                        error="malformed response body",
                        latency_ms=int((time.monotonic() - started) * 1000),
                        provider=self.name,
                        model=self.model,
                        meta={"purpose": purpose},
                    )
                return LLMResult(
                    text=text.strip(),
                    ok=True,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    provider=self.name,
                    model=self.model,
                    meta={"purpose": purpose, "path": path},
                )
            time.sleep(min(2.0, 0.4 * (2**attempt)))

        return LLMResult(
            ok=False,
            error=last_error or "exhausted retries",
            latency_ms=int((time.monotonic() - started) * 1000),
            provider=self.name,
            model=self.model,
            meta={"purpose": purpose},
        )
