"""LLM seam: a tiny interface so the platform never imports a vendor SDK."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence

Message = dict[str, str]


@dataclass
class LLMResult:
    text: str = ""
    ok: bool = True
    error: str = ""
    latency_ms: int = 0
    provider: str = ""
    model: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


class LLMClient(Protocol):
    name: str
    model: str

    def complete(
        self,
        messages: Sequence[Message],
        *,
        temperature: float = 0.2,
        max_tokens: int = 400,
        purpose: str = "generic",
    ) -> LLMResult: ...


_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def extract_json(text: str) -> dict[str, Any] | None:
    """Pull the first JSON object out of a model response.

    Models wrap JSON in prose or fences often enough that a bare ``json.loads``
    is not a serious implementation. We try: fenced block, whole string, then a
    brace-matching scan.
    """
    if not text:
        return None
    candidates: list[str] = []
    fenced = _JSON_BLOCK_RE.search(text)
    if fenced:
        candidates.append(fenced.group(1))
    candidates.append(text)

    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    candidates.append(text[start : i + 1])
                    break
        start = text.find("{", start + 1)
        if len(candidates) > 6:
            break

    for candidate in candidates:
        try:
            parsed = json.loads(candidate.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def context_block(payload: dict[str, Any]) -> str:
    """Machine-readable context appended to prompts.

    The real model reads it as part of the prompt; the offline mock parses it so
    that demo mode exercises the same information flow. Keeping it explicit also
    makes prompts reviewable in logs.
    """
    return "CONTEXT_JSON: " + json.dumps(payload, ensure_ascii=False, sort_keys=True)


def parse_context_block(text: str) -> dict[str, Any]:
    for line in reversed(text.splitlines()):
        if line.startswith("CONTEXT_JSON:"):
            try:
                return json.loads(line[len("CONTEXT_JSON:") :].strip())
            except json.JSONDecodeError:
                return {}
    return {}
