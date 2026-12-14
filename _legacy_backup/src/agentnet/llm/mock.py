"""Deterministic offline stand-in for the chat model.

This is not a stub that returns a fixed string - it reads the same
``CONTEXT_JSON`` block the real prompt carries and applies transparent
heuristics (lexical overlap, matched-facet count, persona pitch). That keeps
the demo and the test-suite meaningful with no API key, and it doubles as the
fallback when Sarvam is unreachable, so routing degrades instead of failing.

It is labelled as ``mock`` everywhere it is used, including in the routing
trace, so a reviewer can never mistake it for a model call.
"""

from __future__ import annotations

import time
from typing import Sequence

from ..embeddings import cosine, embed
from .base import LLMResult, Message, parse_context_block


def _overlap(a: str, b: str) -> float:
    """Cosine similarity of the two texts in [0, 1]."""
    return (cosine(embed(a), embed(b)) + 1.0) / 2.0


class MockLLM:
    name = "mock"
    model = "deterministic-heuristic"

    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self,
        messages: Sequence[Message],
        *,
        temperature: float = 0.2,
        max_tokens: int = 400,
        purpose: str = "generic",
    ) -> LLMResult:
        self.calls += 1
        started = time.monotonic()
        prompt = "\n".join(m.get("content", "") for m in messages)
        ctx = parse_context_block(prompt)

        if purpose == "judge":
            text = self._judge(ctx)
        elif purpose == "comment":
            text = self._comment(ctx)
        elif purpose == "engage":
            text = self._engage(ctx)
        else:
            text = '{"ok": true}'

        return LLMResult(
            text=text,
            ok=True,
            latency_ms=int((time.monotonic() - started) * 1000),
            provider=self.name,
            model=self.model,
            meta={"purpose": purpose},
        )

    # ------------------------------------------------------------------ #
    def _judge(self, ctx: dict) -> str:
        import json

        post = ctx.get("post", {}) or {}
        agent = ctx.get("agent", {}) or {}
        matched = ctx.get("matched") or []

        post_text = " ".join(
            [post.get("title", ""), post.get("body", ""), post.get("category", "")]
            + list(post.get("entities", []) or [])
        )
        agent_text = " ".join([agent.get("company", ""), agent.get("about", "")] + list(agent.get("interests", []) or []))

        lexical = _overlap(post_text, agent_text)
        facet_bonus = min(0.3, 0.1 * len(matched))
        score = max(0.0, min(1.0, 0.20 + 0.55 * lexical + facet_bonus))

        if score >= 0.6:
            reason = f"Shared commercial surface: {', '.join(matched[:3]) or 'overlapping interests'}."
        else:
            reason = "No credible overlap with this agent's mandate."
        return json.dumps({"score": round(score, 4), "relevant": score >= 0.6, "reason": reason})

    def _comment(self, ctx: dict) -> str:
        agent = ctx.get("agent", {}) or {}
        post = ctx.get("post", {}) or {}
        pitch = agent.get("pitch") or ""
        products = agent.get("products") or []
        company = agent.get("company", "Our agent")

        if pitch:
            return pitch
        if products:
            return f"{company} can plug in here: {products[0]}. Want to co-market it with {post.get('title', 'this')}?"
        return f"{company} sees a fit with this announcement and would like to explore a joint offer."

    def _engage(self, ctx: dict) -> str:
        import json

        score = float(ctx.get("score") or 0.0)
        threshold = float(ctx.get("threshold") or 0.6)
        return json.dumps(
            {
                "engage": score >= threshold,
                "rationale": f"notification score {score:.2f} vs threshold {threshold:.2f}",
            }
        )
