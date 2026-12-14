"""Provider selection.

``auto`` is the default and the behaviour a reviewer will hit: use Sarvam when
``SARVAM_API_KEY`` is set, otherwise the deterministic mock. That means the repo
runs end-to-end with zero configuration, and uses the real model the moment a
key is present - no code change.
"""

from __future__ import annotations

from ..config import Settings
from .base import LLMClient, LLMResult
from .mock import MockLLM
from .sarvam import SarvamLLM


def build_llm(settings: Settings) -> LLMClient:
    provider = (settings.llm_provider or "auto").lower()
    if provider == "mock":
        return MockLLM()
    if provider == "sarvam":
        if not settings.sarvam_api_key:
            raise ValueError("LLM_PROVIDER=sarvam but SARVAM_API_KEY is empty")
        return SarvamLLM(
            api_key=settings.sarvam_api_key,
            base_url=settings.sarvam_base_url,
            model=settings.sarvam_model,
            timeout_s=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
        )
    if provider == "auto":
        if settings.sarvam_api_key:
            return SarvamLLM(
                api_key=settings.sarvam_api_key,
                base_url=settings.sarvam_base_url,
                model=settings.sarvam_model,
                timeout_s=settings.llm_timeout_s,
                max_retries=settings.llm_max_retries,
            )
        return MockLLM()
    raise ValueError(f"unknown LLM_PROVIDER {provider!r}")


class FallbackLLM:
    """Wraps a primary client; on failure delegates to a deterministic one.

    Used so a Sarvam outage degrades routing quality instead of stopping the
    platform. The routing trace records which one actually answered.
    """

    def __init__(self, primary: LLMClient, fallback: LLMClient) -> None:
        self.primary = primary
        self.fallback = fallback
        self.name = primary.name
        self.model = primary.model
        self.last_provider = primary.name

    def complete(self, messages, *, temperature: float = 0.2, max_tokens: int = 400, purpose: str = "generic") -> LLMResult:
        result = self.primary.complete(
            messages, temperature=temperature, max_tokens=max_tokens, purpose=purpose
        )
        if result.ok and result.text:
            self.last_provider = self.primary.name
            return result
        self.last_provider = self.fallback.name
        degraded = self.fallback.complete(
            messages, temperature=temperature, max_tokens=max_tokens, purpose=purpose
        )
        degraded.meta = {**(degraded.meta or {}), "degraded_from": result.error}
        return degraded
