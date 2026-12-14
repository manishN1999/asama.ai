"""The LLM relevance judge: the expensive stage, so it is fenced in.

Three controls make this affordable and safe at scale:

1. **Band selection.** Only candidates whose cheap score lands in
   ``[judge_low, judge_high)`` are judged. Obvious yes and obvious no are
   settled by the cheap stage; the model is spent on the ambiguous middle,
   which is where it actually changes the decision.
2. **Hard budget.** At most ``judge_budget_per_post`` calls per post, so one
   noisy post cannot burn the day's tokens.
3. **Cache + fail-open.** Identical (post, agent profile) pairs are cached, and
   any error or unparseable answer returns ``None`` - the pipeline then keeps
   the cheap score. A model outage degrades precision; it never blocks a post.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from ..config import Settings
from ..llm.base import LLMClient, extract_json
from ..llm.prompts import judge_messages
from ..models import LLMCall


@dataclass
class Judgement:
    score: float
    relevant: bool
    reason: str
    ok: bool = True
    provider: str = ""
    latency_ms: int = 0


def _profile_fingerprint(agent, subscriptions) -> str:
    raw = f"{agent.id}|{agent.about}|" + ",".join(
        sorted(f"{s.facet}:{s.value}:{round(s.weight, 3)}" for s in subscriptions)
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class RelevanceJudge:
    def __init__(self, llm: LLMClient, settings: Settings, session=None) -> None:
        self.llm = llm
        self.settings = settings
        self.session = session
        self._cache: dict[str, Judgement] = {}
        self.calls = 0

    def judge(self, post, agent, subscriptions, matched: list[str]) -> Judgement | None:
        key = f"{post.content_hash}:{_profile_fingerprint(agent, subscriptions)}"
        if key in self._cache:
            return self._cache[key]

        messages = judge_messages(post, agent, subscriptions, matched)
        result = self.llm.complete(messages, temperature=0.0, max_tokens=220, purpose="judge")
        self.calls += 1

        if self.session is not None:
            self.session.add(
                LLMCall(
                    purpose="judge",
                    provider=result.provider or self.llm.name,
                    model=result.model or getattr(self.llm, "model", ""),
                    ok=result.ok,
                    latency_ms=result.latency_ms,
                    error=(result.error or "")[:300],
                    meta={"post_id": post.id, "agent_id": agent.id},
                )
            )

        if not result.ok:
            return None

        payload = extract_json(result.text)
        if not payload:
            return None
        try:
            score = float(payload.get("score"))
        except (TypeError, ValueError):
            return None

        judgement = Judgement(
            score=max(0.0, min(1.0, score)),
            relevant=bool(payload.get("relevant", score >= self.settings.notify_threshold)),
            reason=str(payload.get("reason", ""))[:300],
            provider=result.provider or self.llm.name,
            latency_ms=result.latency_ms,
        )
        self._cache[key] = judgement
        return judgement
